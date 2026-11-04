from src.shared.utility import load_yaml_config
from src.shared.logger import Logger

class Config:
	_data = {}
	_protected = []

	def __init__(self, data):
		self._dictionary = data
		for key, value in data.items():
			if isinstance(value, dict):
				value = Config(value)
			elif isinstance(value, list):
				value = [Config(i) if isinstance(i, dict) else i for i in value]
			setattr(self, key, value)

	@classmethod
	def getConfig(cls, key=""):
		return cls._data.get(key, None)

	def getSubConfig(self, key=""):
		return self._dictionary.get(key, None)

	@classmethod
	def load(cls, path, name=""):
		Logger.debug(f"Loading {name} config from {path}")
		config = load_yaml_config(path)
		cls.addConfig(data=config, name=name)
		cls._protected.append(name)
		if name == "images":
			map_image_id_to_image("image_id_map")
			cls._protected.append("image_id_map")

	@classmethod
	def addConfig(cls, data, name=""):
		Logger.debug(f"Adding configuration data for {name}")
		if name == "":
			Logger.error("No name provided. Cannot load config")
			return
		cls._data[name] = data
		sub_config = Config(data)
		setattr(cls, name, sub_config)

	def __getitem__(self, key):
		if self._dictionary.get(key):
			return getattr(self._dictionary, key, None)
		return None

	def doNothing(self, **args):
		return None

	def __getattribute__(self, name):
		cls = object.__getattribute__(self, "__class__")
		if name in cls._protected:
			return None

		if not isinstance(object.__getattribute__(self, name), classmethod):
			return object.__getattribute__(self, name)

		if isinstance(object.__getattribute__(cls, name), classmethod):
			return object.__getattribute__(cls, "doNothing")

		return object.__getattribute__(self, name)

	@classmethod
	def __class_getitem__(cls, key):
		return cls._data.get(key, None)

	@classmethod
	def __class_setitem__(cls, key, value):
		cls._data[key] = value
		key = key.replace(".", "_")  # make sure valid characters
		if isinstance(value, dict):
			value = Config(value)
		elif isinstance(value, list):
			value = [Config(i) if isinstance(i, dict) else i for i in value]
		setattr(cls, key, value)

	@classmethod
	def __class_delitem__(cls, key):
		if key in cls._data:
			del cls._data[key]
			delattr(cls, key)

def map_image_id_to_image(config_name="image_id_map"):
	images = Config.getConfig("images")
	expanded_images = {}
	for image in images:
		for version in images[image]["images"]:
			for backend in images[image]["images"][version]:
				image_id = images[image]["images"][version][backend]
				expanded_images[image_id] = {
					"installer": images[image]["installer"],
					"user": images[image]["user"],
					"type": f"{image}-{version}",
					"image": image_id
				}
	Config.addConfig(data=expanded_images, name=config_name)
