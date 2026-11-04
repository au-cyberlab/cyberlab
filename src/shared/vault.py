import os
import hashlib
import random
from ansible.constants import DEFAULT_VAULT_ID_MATCH
from ansible.parsing.vault import VaultLib, VaultSecret
from src.shared.logger import Logger

def generate_vault_password(Branch, User):
	Logger.debug("Generating new vault password")
	hex_string = hashlib.sha256((Branch + User).encode("utf-8")).hexdigest()

	# random length, min 32, max 64
	start = random.randint(0, 15)
	end = random.randint(48, 63)

	return hex_string[start:end]

class AnsibleVault:
	def __init__(self, _password=""):
		if _password:
			self.update_vault(_password)
		else:
			self.password = ""
			self.library = None

	def update_vault(self, _password):
		self.password = _password
		self.library = VaultLib([(DEFAULT_VAULT_ID_MATCH, VaultSecret(self.password.encode("utf-8")))])

	def encrypt(self, plaintext):
		if plaintext is None:
			return plaintext

		if not self.password:
			Logger.warn("Password not present.")
			return ""

		encrypted = self.library.encrypt(plaintext).decode('utf-8')[:-1].replace('\n', '<>')
		encrypted = f"!vault | <>{encrypted}"

		return encrypted

	def decrypt(self, encrypted):
		if not self.password:
			Logger.warn("Password not present.")
			return ""

		return self.library.decrypt(encrypted).decode("utf-8")
