from copy import deepcopy

from src.shared.logger import Logger

# each lab is a subnet
class Lab:
	def __init__(self, name, lab_vars=None):
		self.name = name
		self.modules = {}
		self.systems = []
		self.dependencies = {"local": [], "external": []}
		self.lab_vars = lab_vars if lab_vars is not None else {}
		self.edge_router = None

	def add_module(self, name, module, config=None, patch=None):
		self.modules[name] = module
		self.systems.append(module.system)

		# Update Module with lab specifications
		if config is not None:
			self.modules[name].update_config(config)
		
		# Update Module with patch
		if patch is not None:
			self.modules[name].load_dependencies({"patch": patch})

		# Add any local system dependencies
		for local_system_dependency in self.modules[name].dependencies["system"]["local"]:
			if local_system_dependency not in self.dependencies["local"]:
				self.dependencies["local"].append(local_system_dependency)

		# Add any external system dependencies
		for external_system_dependency in self.modules[name].dependencies["system"]["external"]:
			if external_system_dependency not in self.dependencies["external"]:
				self.dependencies["external"].append(external_system_dependency)

	def set_edge_router(self, router_module):
		self.edge_router = router_module

	def replicate_module(self, module_name, replications):
		if module_name not in self.modules:
			Logger.fatal(f"Trying to replicate {module_name} module before it has been added to lab {self.name}", "Cart-Before-Horse")

		for i in range(1, replications):
			new_name = f"{module_name}{i}"
			self.modules[new_name] = deepcopy(self.modules[module_name])
