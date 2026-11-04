from pathlib import Path
import base64
import os
import hashlib
import hmac
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.asymmetric.rsa import generate_private_key
from cryptography.hazmat.primitives.asymmetric import padding, x25519
from cryptography.hazmat.primitives import serialization, hashes
from cryptography.exceptions import InvalidSignature
from src.shared.logger import Logger

ARTIFACT_FOLDER = Path("../cluster/artifacts/")

# TODO: Turn this script into a class and have the artifacts_folder be a local variable.

# Checks if the keys exists in the artifacts folder or not.
def CheckKeysExist(keyname):
	"""
	Returns 0 if no keys exist
	Returns 1 if only public key exists
	Returns 2 if only private key exists
	Returns 3 if all keys exist
	"""

	PublicKeyPath = ARTIFACT_FOLDER / f"{keyname}-public.pem"
	PrivateKeyPath = ARTIFACT_FOLDER / f"{keyname}.pem"
	ReturnValue = 0

	if PublicKeyPath.exists():
		ReturnValue += 1

	if PrivateKeyPath.exists():
		ReturnValue += 2

	return ReturnValue


# Generates key pair
def GenerateKeys(keyname, key_type="ed25519"):
	if key_type not in ["ed25519", "rsa"]:
		Logger.fatal(f"{key_type} is not supported", title="Unsupported-Key-Type")

	PrivateKeyPath = ARTIFACT_FOLDER / f"{keyname}.pem"
	PublicKeyPath = ARTIFACT_FOLDER / f"{keyname}-public.pem"

	if key_type == "rsa":
		PrivateKey = generate_private_key(
			public_exponent=65537,
			key_size=4096
		)
	else:
		PrivateKey = Ed25519PrivateKey.generate()

	PublicKey = PrivateKey.public_key()

	prKey = PrivateKey.private_bytes(encoding=serialization.Encoding.PEM, format=serialization.PrivateFormat.OpenSSH, encryption_algorithm=serialization.NoEncryption())

	PubKey = PublicKey.public_bytes(encoding=serialization.Encoding.OpenSSH, format=serialization.PublicFormat.OpenSSH)

	with open(PrivateKeyPath, "wb") as file:
		file.write(prKey)

	os.chmod(PrivateKeyPath, 0o600)

	with open(PublicKeyPath, "wb") as file:
		file.write(PubKey)


# Generate public key from an SSH private key
def GeneratePublicKey(keyname):
	PrivateKeyPath = ARTIFACT_FOLDER / f"{keyname}.pem"
	PublicKeyPath = ARTIFACT_FOLDER / f"{keyname}-public.pem"
	with (open(PrivateKeyPath, "rb") as file):
		PrivateKey = serialization.load_ssh_private_key(file.read(), password=None)

	PublicKey = PrivateKey.public_key()
	PubKey = PublicKey.public_bytes(encoding=serialization.Encoding.OpenSSH, format=serialization.PublicFormat.OpenSSH)

	with open(PublicKeyPath, "wb") as file:
		file.write(PubKey)


# Check that the keys work
def CheckKeysWork(keyname, key_type="ed25519"):
	if key_type not in ["ed25519", "rsa"]:
		Logger.fatal(f"{key_type} is not supported", title="Unsupported-Key-Type")

	PrivateKeyPath = ARTIFACT_FOLDER / f"{keyname}.pem"
	PublicKeyPath = ARTIFACT_FOLDER / f"{keyname}-public.pem"

	with (open(PrivateKeyPath, "rb") as file):
		PrivateKey = serialization.load_ssh_private_key(file.read(), password=None)

	with open(PublicKeyPath, "rb") as file:
		PublicKey = serialization.load_ssh_public_key(file.read())

	if key_type == "rsa":
		SignedText = PrivateKey.sign(
			data=b"This is signed text",
			padding=padding.PSS(
				mgf=padding.MGF1(hashes.SHA256()),
				salt_length=padding.PSS.MAX_LENGTH
			),
			algorithm=hashes.SHA256()
		)
	else:
		SignedText = PrivateKey.sign(b"This is signed text")

	# If the error is raised then the keys do not match.
	try:
		if key_type == "rsa":
			PublicKey.verify(
				SignedText,
				b"This is signed text",
				padding=padding.PSS(
					mgf=padding.MGF1(hashes.SHA256()),
					salt_length=padding.PSS.MAX_LENGTH
				),
				algorithm=hashes.SHA256()
			)
		else:
			PublicKey.verify(SignedText, b"This is signed text")
	except InvalidSignature:
		return False

	return True


def _FormatX25519KeyPairRawBase64(PrivateKey):
	PublicKey = PrivateKey.public_key()
	return {
		"private_key": base64.b64encode(
			PrivateKey.private_bytes(
				encoding=serialization.Encoding.Raw,
				format=serialization.PrivateFormat.Raw,
				encryption_algorithm=serialization.NoEncryption(),
			)
		).decode("utf-8"),
		"public_key": base64.b64encode(
			PublicKey.public_bytes(
				encoding=serialization.Encoding.Raw,
				format=serialization.PublicFormat.Raw,
			)
		).decode("utf-8"),
	}


def GenerateX25519KeyPairRawBase64():
	return _FormatX25519KeyPairRawBase64(x25519.X25519PrivateKey.generate())


def GenerateDeterministicX25519KeyPairRawBase64(seed, identity):
	if not seed:
		raise ValueError("A key seed is required to generate deterministic WireGuard keys")

	key_bytes = bytearray(
		hmac.new(
			seed.encode("utf-8"),
			identity.encode("utf-8"),
			hashlib.sha256,
		).digest()
	)

	# Clamp the scalar in the same way X25519/WireGuard private keys are clamped.
	key_bytes[0] &= 248
	key_bytes[31] &= 127
	key_bytes[31] |= 64

	return _FormatX25519KeyPairRawBase64(
		x25519.X25519PrivateKey.from_private_bytes(bytes(key_bytes))
	)


def GenerateDeterministicVPNClientIP(seed, identity):
	if not seed:
		raise ValueError("A key seed is required to generate deterministic WireGuard client IPs")

	digest = hmac.new(
		seed.encode("utf-8"),
		f"wireguard-client-ip:v1:{identity}".encode("utf-8"),
		hashlib.sha256,
	).digest()

	# Use 100.64.1.2 through 100.64.255.254. 100.64.0.1 is reserved for the server.
	host_number = int.from_bytes(digest[:4], "big") % (255 * 253)
	third_octet = 1 + (host_number // 253)
	fourth_octet = 2 + (host_number % 253)

	return f"100.64.{third_octet}.{fourth_octet}"


# Entry point to check if you have keys and if not generate them, then test they work.
def CheckKeys(artifacts_folder, keyname, key_type="ed25519"):
	global ARTIFACT_FOLDER
	ARTIFACT_FOLDER = artifacts_folder

	if key_type not in ["ed25519", "rsa"]:
		Logger.fatal(f"{key_type} is not supported", title="Unsupported-Key-Type")

		# Check if the keys exist and if they don't or the public key is missing generate the appropriate keys
	if CheckKeysExist(keyname) == 0:
		GenerateKeys(keyname, key_type=key_type)

	elif CheckKeysExist(keyname) == 2:
		GeneratePublicKey(keyname)

	# Keys should now exist. So check that they work.
	# If we only have a public key, then we will upload that and assume you want to keep the private a secret.
	if CheckKeysExist(keyname) != 1:
		if not CheckKeysWork(keyname, key_type):
			Logger.error(f"Failed to verify {keyname} key")
			return False

	return True


if __name__ == "__main__":
	CheckKeys(Path("./cluster/artifacts"), "test-rsa", key_type="rsa")
