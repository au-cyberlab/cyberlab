class SubnetAllocations:
	_instance = None

	# Uses a singleton to ensure there is only one instance of this class.
	def __new__(cls):
		if cls._instance is None:
			cls._instance = super(SubnetAllocations, cls).__new__(cls)
			cls._instance._initialize()
		return cls._instance

	def _initialize(self):
		self.MapSubnetToIP = {}
		self.MapSubnetToSubSubnet = {}

	def GetAssignedIPs(self, subnet):
		if subnet not in self.MapSubnetToIP:
			return []

		return self.MapSubnetToIP[subnet]

	def AddIP(self, subnet, ip):
		# TODO: SHOULD ADD IN CHECKING HERE

		if subnet not in self.MapSubnetToIP:
			self.MapSubnetToIP[subnet] = [ip]

		else:
			self.MapSubnetToIP[subnet].append(ip)

	# Subnets
	def GetAssignedSubSubnets(self, subnet):
		if subnet not in self.MapSubnetToSubSubnet:
			return []

		subsubnets = []
		for subsubnet in self.MapSubnetToSubSubnet[subnet]:
			subsubnets.append(subsubnet["subsubnet"])

		return subsubnets

	def AddSubnet(self, subnet, subsubnet, environment=None):
		# TODO: SHOULD ADD IN CHECKING HERE

		if subnet not in self.MapSubnetToSubSubnet:
			self.MapSubnetToSubSubnet[subnet] = [{"subsubnet": subsubnet, "environment": environment}]

		else:
			self.MapSubnetToSubSubnet[subnet].append({"subsubnet": subsubnet, "environment": environment})

	def GetSubnetFromEnvironment(self, environment):
		for snet in self.MapSubnetToSubSubnet:
			for ssnet in self.MapSubnetToSubSubnet[snet]:
				if ssnet["environment"] == environment:
					return ssnet["subsubnet"]

		return None

# Returns the content of a yaml file given the path
def load_yaml_config(_path):
	import yaml
	with open(_path) as stream:
		return yaml.safe_load(stream)


# Resolves which main Pulumi stack to use based on deployment_config.yml.
# Returns (stack_name, project_name, vpc_name). vpc_name is None for the default,
# or the configured admin environment name when an isolated alt main is enabled.
def get_main_stack_identity(config_path="./configs/deployment_config.yml", networking_stack=False):
	cfg = load_yaml_config(config_path) or {}
	admin = cfg.get("aws_vpc") or {}
	name = admin.get("name")
	stack_type = "Main" if not networking_stack else "Networking"

	if name:
		return f"CyberLab-{stack_type}-{name}-Stack", f"CyberLab-{stack_type}-{name}-Project", name

	return f"CyberLab-{stack_type}-Stack", f"CyberLab-{stack_type}-Project", None

def create_sops_key(folder="./cluster/artifacts"):
	import pexpect
	import os

	process = pexpect.run(f"""kubectl create secret generic sops-age \
			--namespace=flux-system \
			--from-literal=age.agekey="{os.environ.get('AGE_SECRET_KEY')}" \
			--dry-run=client \
			-o yaml""").decode("utf-8")

	with open(f"{folder}/sops-age-secret.yaml", "w+") as f:
		f.write(process)

# Merge two configs, using new to overwrite the base config
def MergeConfigs(new, base):
	"""
	Takes two dicts, and uses the first dictionary to overwrite the second
	"""
	if new is None:
		return base
	
	from copy import deepcopy

	merged = deepcopy(base)

	# loop over every key in the new dict
	for key in new:

		# if they're both dictionaries, then call the function recursively to merge
		if isinstance(new.get(key), dict) and isinstance(base.get(key), dict):
			merged[key] = MergeConfigs(new.get(key), base.get(key))

		# concatenate lists
		elif isinstance(new.get(key), list) and isinstance(base.get(key), list):
			merged[key] = new.get(key) + base.get(key)

		# always prefer new value if it exists
		else:
			merged[key] = new.get(key)

	return merged

def CheckYAMLExists(folder, yaml_file):
	import os
	"""
	Tries all possible combinations (.yaml and .yml) to see if a path exists
	Returns the path if found
	Returns None if not found
	"""
	file_path = os.path.join(folder, yaml_file.split(".")[0])  # removes a .yml or .yaml if there is one.

	if os.path.isfile(file_path):
		return file_path

	if os.path.isfile(file_path + ".yml"):
		return file_path + ".yml"

	if os.path.isfile(file_path + ".yaml"):
		return file_path + ".yaml"

	return None
