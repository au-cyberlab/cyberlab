import argparse
import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest


SCRIPT = Path(__file__).resolve().parents[1] / "publish_s3.py"


def load_publisher():
    spec = importlib.util.spec_from_file_location("expo_publish_s3", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_existing_matching_archive_is_not_uploaded(monkeypatch, tmp_path):
    publisher = load_publisher()
    uploads = []
    monkeypatch.setattr(publisher, "existing_archive", lambda args, key: (True, "abc"))
    monkeypatch.setattr(publisher, "run", lambda *args: uploads.append(args))
    args = SimpleNamespace(bucket="example", region="ap-southeast-2")

    publisher.upload_archive(argparse.ArgumentParser(), args, "image.tar.gz", tmp_path / "image.tar.gz", "abc")

    assert uploads == []


def test_existing_archive_without_matching_checksum_is_rejected(monkeypatch, tmp_path):
    publisher = load_publisher()
    monkeypatch.setattr(publisher, "existing_archive", lambda args, key: (True, None))
    args = SimpleNamespace(bucket="example", region="ap-southeast-2")

    with pytest.raises(SystemExit, match="2"):
        publisher.upload_archive(argparse.ArgumentParser(), args, "image.tar.gz", tmp_path / "image.tar.gz", "abc")
