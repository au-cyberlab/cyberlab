from copy import deepcopy
import os

from src.shared.utility import load_yaml_config, MergeConfigs
from src.shared.logger import Logger

class Module:
	module_folder_path = os.path.abspath("./modules")
	valid_kinds = ["system", "installer", "patch"]

	def __init__(self, module):
		self.system = module
		self.module_path = os.path.join(self.module_folder_path, module)
		self.ensure_mandatory_files()
		self.manifest = load_yaml_config(os.path.join(self.module_path, "manifest.yml"))
		self.kind = None
		self.machines = {}
		self.vars = {"environment": {}, "host": {}}
		self.dependencies = {"system": {"local": [], "external": []}, "installer": [], "patch": [], "package": {}}
		self.create_module()

	# Ensures module exists and that it contains a manifest.yml and machines.yml file
	def ensure_mandatory_files(self):
		if not os.path.isdir(self.module_path):
			Logger.fatal(f"{self.system} was not found in modules", title="Module-Not-Found")

		if not os.path.isfile(os.path.join(self.module_path, "manifest.yml")):
			Logger.fatal(f"{self.system} has no manifest file.", title="Missing-Manifest-File")

	# Runs on initialisation and creates the module
	def create_module(self):
		self.kind = self.manifest.get("kind", "").lower()

		if self.kind is None or self.kind not in self.valid_kinds:
			Logger.fatal(f"Module {self.system} manifest has no field 'kind' or field is invalid", title="Bad-Kind-Specification")

		if self.kind in ["system", "management"]:
			if not os.path.isfile(os.path.join(self.module_path, "machines.yml")):
				Logger.fatal(f"{self.system} is kind {self.kind} and has no machine specification file.", title="Missing-Machine-File")
			self.load_machines()

		if os.path.isfile(os.path.join(self.module_path, "values.yml")):
			self.load_values()

		self.load_dependencies()

	# Loads the environment and host variables as well as ports from values.yml
	def load_values(self):
		values_config = load_yaml_config(os.path.join(self.module_path, "values.yml"))

		if values_config.get("environment_vars") is not None:
			self.vars["environment"] = {**values_config.get("environment_vars")}

		self.vars["environment"]["env"] = self.system

		if values_config.get("host_vars"):
			for machine, variables in values_config.get("host_vars").items():
				if machine not in self.machines:
					Logger.fatal(f"host var set for {machine} in module {self.system} but {machine} does not exist as a machine there", title="Host-Var-Machine-Missing")

				self.vars["host"][machine] = {**variables}

		if values_config.get("ports"):
			self.load_ports(values_config.get("ports"))

	# Loads the input port config into the appropriate machines
	def load_ports(self, port_config):
		for name, svc in port_config.items():
			machine = svc.get("machine", False)
			if not machine:
				Logger.fatal(f"Port service {name} in module {self.system} has no associated machine", title="Port-Missing-Machine")

			if machine not in self.machines:
				Logger.fatal(f"Port service {name} set for {machine} in module {self.system} but {machine} does not exist as a machine there", title="Port-Machine-Missing")

			if not svc.get("port", False):
				Logger.fatal(f"Port service {name} in module {self.system} is missing which port it is associated with", title="Port-Missing-Port")

			if not svc.get("protocol", False):
				Logger.fatal(f"Port service {name} in module {self.system} is missing protocol", title="Port-Missing-Protocol")

			if not svc.get("service", False):
				Logger.fatal(f"Port service {name} in module {self.system} is missing service (http, https, etc)", title="Port-Missing-Service")

			svc["name"] = name

			for uri_index in range(len(self.machines[machine]['uri'])):
				existing_uri = self.machines[machine]['uri'][uri_index]

				# If service name already exists replace it with the new one
				if svc["name"] == existing_uri["name"]:
					self.machines[machine]['uri'].pop(uri_index)
					break

				# If service port and protocol exists replace it with the new one
				if svc["port"] == existing_uri["port"] and svc["protocol"] == existing_uri["protocol"]:
					self.machines[machine]['uri'].pop(uri_index)
					break

			self.machines[machine]['uri'].append(svc)

	# Loads the machines from machiens.yml
	def load_machines(self):
		machine_config = load_yaml_config(os.path.join(self.module_path, "machines.yml"))

		if len(machine_config) == 0:
			Logger.fatal(f"{self.system} should have machines but it's machines.yml is empty", title="Empty-Machine-Config")

		for machine in machine_config:
			machine_count = machine_config[machine].get("count", 1)

			for i in range(machine_count):
				name = machine_config[machine].get("name", machine)
				if machine_count > 1:
					name = name + f"_{i+1}"

				if name in self.machines:
					Logger.fatal(f"machine name: {name} already in the list of machine for module {self.system}. Check for duplicate names specifically look at naming conventions when using count to have multiple duplicate machines", title="Duplicate-Machine-Name")

				# Deep copy on count duplication to ensure objects are different
				if machine_count > 1:
					self.machines[name] = deepcopy(machine_config[machine])

				else:
					self.machines[name] = machine_config[machine]

				# Ensure name and default values are always present
				self.machines[name]["name"] = name
				self.machines[name]["uri"] = []

	# Loads the dependencies from the manifest file
	def load_dependencies(self, dependency=None):
		if dependency is None:
			dependencies = self.manifest.get("dependencies", [])
		
		else:
			dependencies = dependency

		# Ensure the dependency types are lowercase
		for dependency_type in [dep_type.lower() for dep_type in dependencies]:
			if dependency_type not in self.valid_kinds and dependency_type != "package":
				Logger.warn(f"Unknown dependency type {dependency_type} in module {self.system}, skipping this dependency type")
				continue

			if dependency_type == "system":
				for system_dependency_type in dependencies[dependency_type]:
					if system_dependency_type not in ["local", "external"]:
						Logger.warn(f"Unknown system dependency type {system_dependency_type} in module {self.system}, skipping this system dependency type")
						continue

					for system_dependency in dependencies[dependency_type][system_dependency_type]:
						self.dependencies["system"][system_dependency_type].append(system_dependency)

				continue
			if dependency_type == "package":
				for dependency in dependencies[dependency_type]:
					self.dependencies["package"][dependency] = dependencies["package"][dependency]
				continue

			if dependency_type in ["installer", "patch"]:
				for dependency in dependencies[dependency_type]:
					dependency_module = Module(dependency)
					self.vars = MergeConfigs(self.vars, dependency_module.vars)
					if dependency_module.dependencies.get("package", None) is not None:
						for sub_dependency in dependency_module.dependencies["package"]:
							self.dependencies["package"][sub_dependency] = dependency_module.dependencies["package"][sub_dependency]
			i = 0
			while i < len(dependencies[dependency_type].keys()):
				dependency = list(dependencies[dependency_type].keys())[i]
				version = dependencies[dependency_type][dependency]

				if version != "latest":
					Logger.warn(f"Dependency {dependency}, of type {dependency_type}, within module {self.system} has version {version}. Currently only version 'latest' can be handled. Full version support will come later on.")
				# version handling can be done when modules are split into separate repositories
				for sub_dependency_type in dependency_module.dependencies:
					if sub_dependency_type not in ["installer", "patch"]:
						continue
					for sub_dependency in dependency_module.dependencies[sub_dependency_type]:
						if sub_dependency not in self.dependencies[sub_dependency_type]:
							self.dependencies[sub_dependency_type].append(sub_dependency)

				self.dependencies[dependency_type].append(dependency)
				i += 1

	# Updates the configuration of the module
	def update_config(self, config):
		self.machines = MergeConfigs(config.get("machines", {}), self.machines)
		self.vars["environment"] = MergeConfigs(config.get("environment_vars", {}), self.vars["environment"])
		self.vars["host"] = MergeConfigs(config.get("host_vars", {}), self.vars["host"])
		for machine in self.vars["host"]:
			if machine not in self.machines:
				Logger.fatal(f"host var set for {machine} in module {self.system} but {machine} does not exist as a machine there", title="Host-Var-Machine-Missing")

		if "ports" in config:
			self.load_ports(config["ports"])

	# Function to be run after configuration finished to do any extra steps it needs
	def finished_config(self):
		# Add patches and installer to environment variables
		self.vars["environment"]["patches"] = self.dependencies["patch"]
		self.vars["environment"]["installers"] = self.dependencies["installer"]
		self.vars["environment"]["packages"] = self.dependencies["package"]

		# Add host vars to each machine
		for host_machine in self.vars["host"]:
			self.machines[host_machine]["vars"] = self.vars["host"][host_machine]
