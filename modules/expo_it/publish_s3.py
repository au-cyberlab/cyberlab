"""Build EXPO-IT's runtime image and publish a pinned Docker archive to S3."""

import argparse
import gzip
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from src.shared.logger import Logger


def run(*args, **kwargs):
    return subprocess.run(args, check=True, **kwargs)


def validate_upload_credentials(parser):
    has_environment_keys = bool(
        os.environ.get("AWS_ACCESS_KEY_ID") and os.environ.get("AWS_SECRET_ACCESS_KEY")
    )
    has_credentials_file = bool(os.environ.get("AWS_SHARED_CREDENTIALS_FILE"))
    if not has_environment_keys and not has_credentials_file:
        parser.error("Set upload credentials with AWS_ACCESS_KEY_ID/AWS_SECRET_ACCESS_KEY or AWS_SHARED_CREDENTIALS_FILE")


def validate_source(parser, source):
    if not (source / "Dockerfile").is_file():
        parser.error(f"EXPO-IT Dockerfile not found in {source}")
    validate_upload_credentials(parser)
    commit = run("git", "-C", str(source), "rev-parse", "HEAD", capture_output=True, text=True).stdout.strip()
    changes = run("git", "-C", str(source), "status", "--porcelain", capture_output=True, text=True).stdout.strip()
    if changes:
        parser.error("EXPO-IT has uncommitted changes; commit the intended release before publishing")
    return commit


def save_compressed_image(image, archive):
    with archive.open("wb") as output:
        with gzip.GzipFile(fileobj=output, mode="wb", filename="", mtime=0) as compressed:
            process = subprocess.Popen(["docker", "save", image], stdout=subprocess.PIPE)
            try:
                shutil.copyfileobj(process.stdout, compressed)
            finally:
                process.stdout.close()
            if process.wait() != 0:
                raise subprocess.CalledProcessError(process.returncode, process.args)


def build_archive(source, image, archive):
    Logger.info(f"Building {image} from {source}")
    run("docker", "build", "--platform", "linux/amd64", "--target", "runtime", "--tag", image, str(source))
    save_compressed_image(image, archive)
    with archive.open("rb") as content:
        return hashlib.file_digest(content, "sha256").hexdigest()


def existing_archive(args, key):
    result = subprocess.run(
        ["aws", "s3api", "head-object", "--bucket", args.bucket, "--key", key,
         "--region", args.region, "--output", "json"],
        capture_output=True, text=True,
    )
    if result.returncode == 0:
        return True, json.loads(result.stdout).get("Metadata", {}).get("sha256")
    if "(404)" in result.stderr or "Not Found" in result.stderr:
        return False, None
    Logger.error(result.stderr)
    raise SystemExit(result.returncode)


def upload_archive(parser, args, key, archive, digest):
    found, remote_digest = existing_archive(args, key)
    location = f"s3://{args.bucket}/{key}"
    if found:
        if remote_digest != digest:
            parser.error(f"{location} already exists with a different checksum")
        Logger.info(f"Archive already exists at {location}")
        return

    Logger.info(f"Uploading {location}")
    run("aws", "s3", "cp", str(archive), location,
        "--region", args.region, "--only-show-errors", "--metadata", f"sha256={digest}")


def log_archive_settings(args, key, digest, image):
    Logger.info("EXPO-IT archive settings for configs/infrastructure/expo_it.yml:")
    for name, value in (
        ("expo_s3_bucket", args.bucket),
        ("expo_s3_region", args.region),
        ("expo_s3_key", key),
        ("expo_s3_sha256", digest),
        ("expo_s3_image", image),
    ):
        Logger.info(f"{name}: {value}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path(__file__).resolve().parents[3] / "Expo-IT")
    parser.add_argument("--bucket", required=True)
    parser.add_argument("--region", required=True)
    parser.add_argument("--prefix", default="expo-it")
    args = parser.parse_args()

    source = args.source.resolve()
    commit = validate_source(parser, source)
    image = f"expo-it:cyberlab-{commit}"
    prefix = args.prefix.strip("/")
    if not prefix:
        parser.error("--prefix must not be empty")
    key = f"{prefix}/{commit}/image.tar.gz"

    with tempfile.TemporaryDirectory(prefix="expo-it-publish-") as temp:
        archive = Path(temp) / "image.tar.gz"
        digest = build_archive(source, image, archive)
        upload_archive(parser, args, key, archive, digest)

    log_archive_settings(args, key, digest, image)


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        Logger.error(f"Publishing failed: {error}")
        raise SystemExit(error.returncode)
