import os
import sys
import rustworkx

from rustworkx.visualization import graphviz_draw
from pathlib import Path
from copy import deepcopy

from src.graph.machine import Machine
from src.graph.edge import Edge
from src.shared.utility import SubnetAllocations, load_yaml_config, MergeConfigs, CheckYAMLExists
from src.shared.machine_type import AWSMachineInfo
from src.shared.logger import Logger
from src.shared.vault import AnsibleVault, generate_vault_password
from src.shared.config import Config
from src.shared.modules import Module
from src.shared.lab import Lab
from src.shared.network_connections import cross_deployment_settings, default_dns_name, deployment_dns_names, CROSS_DEPLOYMENT_ROUTER_ADDRESS, FIRST_ENV_OCTET, ENV_OCTET_LIMIT

# To ensure defaults are added.
def Create_ec2_instance(InstanceData, environment_vars=None, host_vars=None):
	def GetMainURIName():
		if InstanceData["role"] in ["Jumpbox", "Ansible"]:
			return f'{InstanceData["name"]}.lab'

		elif InstanceData["role"] == "Subnet":
			return f'subnet.{InstanceData["environment"]}.lab'

		elif InstanceData["role"] == "EdgeRouter":
			return f'router.{InstanceData["environment"]}.lab'

		else:
			return f'{InstanceData["name"]}.{InstanceData["environment"]}.lab'

	def CheckIfMainURIExists():
		MainURIName = GetMainURIName().lower()
		for uriObject in InstanceData["uri"]:
			if uriObject["name"].lower() == MainURIName:
				return True
		return False

	def CheckIfFullImageConfig(config):
		if not isinstance(config, dict):
			return False
		# assume it is a dictionary

		# if any fields are missing, then there is not enough information and we assume that we are simply looking with a given "image" field
		if not config.get("image"):
			return False
		if not config.get("type"):
			return False
		if not config.get("user"):
			return False
		if not config.get("installer"):
			return False
		return True

	if "dependencies" not in InstanceData:
		InstanceData["dependencies"] = None

	if "size" not in InstanceData:
		InstanceData["size"] = 10

	if "role" not in InstanceData:
		InstanceData["role"] = "undefined"

	if "machine_type" not in InstanceData:
		InstanceData["machine_type"] = "t3.medium"

	if "os" not in InstanceData:
		InstanceData["os"] = {"image": "ubuntu-22.04"}

	elif isinstance(InstanceData["os"], dict):
		if CheckIfFullImageConfig(InstanceData["os"]):
			InstanceData["os"]["full"] = True
			Logger.warn(f"Identified full image configuration on {InstanceData['name']}. If this is incorrect the system will not deploy correctly.")
			if InstanceData["os"]["image"].split("-")[0] not in Config.getConfig("images"):
				Logger.warn(f"Identified custom image {InstanceData['os']['image']}")

		elif "image" not in InstanceData["os"]:
			InstanceData["os"]["image"] = "ubuntu-22.04"

	elif isinstance(InstanceData["os"], str) and InstanceData["os"].split("-")[0] in Config.getConfig("images"):
		Logger.warn(f"Instance {InstanceData['name']} has it's os configuration wrong. Please set os.image, not os directly")
		InstanceData["os"] = {"image": InstanceData["os"]}

	else:
		Logger.fatal(f"Input os for machine {InstanceData['name']} is not compatible: {InstanceData['os']}", title="Invalid-os-Configuration")

	if "environment" not in InstanceData:
		InstanceData["environment"] = None

	if InstanceData.get("uri"):
		if not CheckIfMainURIExists():
			InstanceData["uri"].append({"name": GetMainURIName()})

	else:
		InstanceData["uri"] = [{"name": GetMainURIName()}]

	if environment_vars is not None:
		environment_vars["main_uri"] = GetMainURIName().replace(".lab", "")
	else:
		environment_vars = {
			"main_uri": GetMainURIName().replace(".lab", "")
		}

	return Machine(role=InstanceData["role"],
					   AWSInstanceType=InstanceData["machine_type"],
					   operatingSystem=InstanceData["os"],
					   size=InstanceData["size"],
					   name=InstanceData["name"],
					   uri=InstanceData["uri"],
					   environment=InstanceData["environment"],
					   environment_vars=environment_vars,
					   host_vars=host_vars,
					   )


def CreateEdge(Graph, headNode, tailNode):
	return Edge(headNode=Graph.get_node_data(headNode), tailNode=Graph.get_node_data(tailNode))


# Adds in kubernetes cluster connections to the graph
def AddKubernetesConnections(Graph):
	def GetMasterInstance(_ClusterInstances):
		for _instance in _ClusterInstances:
			if Graph.get_node_data(_instance).role == "Master":
				return _instance

		return None

	def FindRouterSubnetNode():
		for NodeIndex in Graph.node_indexes():
			if Graph[NodeIndex].role == "Subnet" and Graph[NodeIndex].environment == "RouterSubnet":
				return NodeIndex

	EdgeRouters = Graph.neighbors_undirected(FindRouterSubnetNode())

	for EdgeRouter in EdgeRouters:
		if Graph[EdgeRouter].role == "Jumpbox":
			continue

		ClusterInstances = GetNodeNeighbours(Graph, EdgeRouter)

		MasterInstance = GetMasterInstance(ClusterInstances)

		if MasterInstance is None:
			continue

		for Instance in ClusterInstances:
			if Graph.get_node_data(Instance).role == "Worker":
				Graph.add_edge(MasterInstance, Instance, CreateEdge(Graph, MasterInstance, Instance))


# Gets the node neighbours by pivoting off of subnet nodes.
def GetNodeNeighbours(Graph, node):
	NodeNeighbours = Graph.neighbors_undirected(node)
	Neighbours = []

	for NodeNeighbour in NodeNeighbours:

		# If an adjacent node is a subnet node, then get all the subnet node's neighbours
		if Graph.get_node_data(NodeNeighbour).role == "Subnet":

			# Recursive call. Works because a subnet node should never be connected to another subnet node so the recursion will stop after 1.
			SubnetNeighbours = GetNodeNeighbours(Graph, NodeNeighbour)

			for SubnetNeighbour in SubnetNeighbours:
				if SubnetNeighbour not in Neighbours and SubnetNeighbour != node:
					Neighbours.append(SubnetNeighbour)

		# If the node is not a subnet node, add it to the neighbour list if the connection type between them is networking.
		# Connections to subnet nodes are always networking connections, so we don't need to check their connection types.
		else:
			if NodeNeighbour not in Neighbours:
				if Graph.has_edge(NodeNeighbour, node) and Graph.get_edge_data(NodeNeighbour, node).connectionType == "Networking":
					Neighbours.append(NodeNeighbour)

				elif Graph.has_edge(node, NodeNeighbour) and Graph.get_edge_data(node, NodeNeighbour).connectionType == "Networking":
					Neighbours.append(NodeNeighbour)

	return Neighbours


def CidrMaskForHostCount(host_count):
	# AWS reserves 5 IPs in every subnet (first 4 + last 1). /28 is the AWS minimum.
	for mask in (28, 27, 26, 25, 24):
		if (2 ** (32 - mask)) - 5 >= host_count:
			return mask
	raise ValueError(f"{host_count} hosts exceeds the /24 maximum of 251 usable IPs")


def PlanSubnetSizes(Graph):
	env_sizes = {}
	router_size = 0
	for NodeIndex in Graph.node_indexes():
		Node = Graph.get_node_data(NodeIndex)
		if Node.role in ("Subnet", "Gateway"):
			continue
		if Node.role in ("Jumpbox", "Ansible"):
			router_size += 1
		elif Node.role == "EdgeRouter":
			# EdgeRouter has one interface in the router subnet and a second in its env subnet.
			router_size += 1
			env_sizes[Node.environment] = env_sizes.get(Node.environment, 0) + 1
		else:
			env_sizes[Node.environment] = env_sizes.get(Node.environment, 0) + 1
	return env_sizes, router_size


def NextFreeOctet(taken_octets, start=FIRST_ENV_OCTET, limit=ENV_OCTET_LIMIT):
	# Skip the admin range (0-5).
	for octet in range(start, limit):
		if octet not in taken_octets:
			return octet
	raise RuntimeError(f"Out of /24s: no free third octet in [{start}, {limit})")


def PackSubnets(env_sizes, router_size, AllocatedSubnets):
	# A /24 is considered taken if any AWS subnet has that third octet.
	taken_env_octets = set(int(subnet.split(".")[2]) for subnet in AllocatedSubnets)

	env_octet = NextFreeOctet(taken_env_octets)
	taken_env_octets.add(env_octet)
	used_octets = [env_octet]

	router_mask = CidrMaskForHostCount(router_size)
	router_start = 256 - (2 ** (32 - router_mask))
	router_cidr = f"10.0.{env_octet}.{router_start}/{router_mask}"

	octet_extents = {}
	env_to_cidr = {}

	if router_start > 0:
		octet_extents[env_octet] = {"low": 0, "high": router_start}

	# Best-fit-decreasing: place largest envs first to reduce fragmentation.
	sorted_envs = sorted(env_sizes.items(), key=lambda kv: -kv[1])

	for env_name, host_count in sorted_envs:
		try:
			subnet_mask = CidrMaskForHostCount(host_count)
		except ValueError as e:
			raise ValueError(f"Environment '{env_name}' needs {host_count} hosts which exceeds the /24 maximum") from e

		subnet_block = 2 ** (32 - subnet_mask)

		placed = False
		for octet in octet_extents:
			aligned_low = ((octet_extents[octet]["low"] + subnet_block - 1) // subnet_block) * subnet_block
			if aligned_low + subnet_block <= octet_extents[octet]["high"]:
				env_to_cidr[env_name] = f"10.0.{octet}.{aligned_low}/{subnet_mask}"
				placed = True

				# octet is full
				if octet_extents[octet]["low"] + subnet_block == octet_extents[octet]["high"]:
					octet_extents.pop(octet)
					break

				if octet_extents[octet]["low"] < aligned_low:
					octet_extents[octet]["high"] = aligned_low

				if aligned_low + subnet_block < octet_extents[octet]["high"]:
					octet_extents[octet]["low"] = aligned_low + subnet_block

				break

		# If it can't be placed in an existing subnet. Start a new one
		if not placed:
			new_oct = NextFreeOctet(taken_env_octets)
			taken_env_octets.add(new_oct)
			used_octets.append(new_oct)
			env_to_cidr[env_name] = f"10.0.{new_oct}.0/{subnet_mask}"
			if subnet_block < 256:
				octet_extents[new_oct] = {"low": subnet_block, "high": 256}

	return {
		"router_cidr": router_cidr,
		"envs": env_to_cidr,
		"env_octet": env_octet,
		"used_octets": used_octets,
	}

def AllocateIPAddresses(Graph, SubnetPlan, User):
	JumpboxToMainJumpboxSubnet = "10.0.0.0/25"
	RoutersSubnet = SubnetPlan["router_cidr"]
	env_octet = SubnetPlan["env_octet"]
	deployment_subnets = [f"10.0.{o}.0/24" for o in SubnetPlan["used_octets"]]
	deployment_ssh_globs = [f"10.0.{o}.*" for o in SubnetPlan["used_octets"]]
	groups = []

	AnsibleInventory = {}
	AnsibleInventory["jumpboxes"] = {"hosts": {}}
	AnsibleInventory["ansible"] = {"hosts": {}}
	AnsibleInventory["edge_routers"] = {"hosts": {}}
	AnsibleInventory["clusters"] = {"children": {}, "vars": {"nodes": {}, "envs": []}}

	AnsibleInventory["jumpboxes"]["hosts"]["main_jumpbox"] = {"ansible_host": "10.0.0.4", "env_user": f"cyberlab-{User}", "os_user": "ubuntu", "vnc_port": 50000 + env_octet}
	CrossDeploySettings = cross_deployment_settings(Config.getConfig("deployment"))
	cross_deployment = CrossDeploySettings is not None
	# The router is shared by every member, so it is not an inventory host here:
	# modules that loop over groups['all'] would otherwise configure it as one of
	# this deployment's machines. cross_deployment_router.yml adds it with
	# add_host from these settings, on the Ansible machine below.
	CrossDeployRouter = None
	if cross_deployment:
		CrossDeployRouter = {"ansible_host": CROSS_DEPLOYMENT_ROUTER_ADDRESS, "os_user": "ubuntu", "connection_group": CrossDeploySettings["group"], "tunnel_pool": CrossDeploySettings["tunnel_pool"], "tunnel_transport": CrossDeploySettings["transport"], "dns_name": default_dns_name(env_octet), "dns_names": deployment_dns_names()}
	
	deps = load_yaml_config("./ansible/playbooks/dependencies.yml")

	for NodeIndex in Graph.node_indexes():
		Node = Graph.get_node_data(NodeIndex)

		if Node.role in ["Subnet", "Gateway"]:
			continue

		if Node.role == "Jumpbox":
			AnsibleInventory["jumpboxes"]["hosts"]["local_jumpbox"] = {"os_user": Node.user, "uri": Node.URIs, "os": Node.OS}

			IPAddress = f"10.0.0.{env_octet}"
			Node.AddIPv4Address(subnet=JumpboxToMainJumpboxSubnet, ipAddress=IPAddress)
			AnsibleInventory["jumpboxes"]["hosts"]["local_jumpbox"]["other_ip"] = IPAddress
			Node.ansible_name = "local_jumpbox"

			IPAddress = FindAddress(RoutersSubnet)
			Node.AddIPv4Address(subnet=RoutersSubnet, ipAddress=IPAddress, environment="RouterSubnet")
			AnsibleInventory["jumpboxes"]["hosts"]["local_jumpbox"]["ansible_host"] = IPAddress
			AnsibleInventory["jumpboxes"]["hosts"]["local_jumpbox"]["env_subnet"] = deployment_subnets

		elif Node.role == "EdgeRouter":
			AnsibleInventory["edge_routers"]["hosts"][Node.environment + "_router"] = {"os_user": Node.user, "uri": Node.URIs, "os": Node.OS}
			IPAddress = FindAddress(RoutersSubnet)
			Node.AddIPv4Address(subnet=RoutersSubnet, ipAddress=IPAddress, environment="RouterSubnet")
			AnsibleInventory["edge_routers"]["hosts"][Node.environment + "_router"]["ansible_host"] = IPAddress
			Node.ansible_name = Node.environment + "_router"

			EnvSubnet = SubnetPlan["envs"][Node.environment]
			IPAddress = FindAddress(EnvSubnet)
			Node.AddIPv4Address(subnet=EnvSubnet, ipAddress=IPAddress, environment=Node.environment)
			AnsibleInventory["edge_routers"]["hosts"][Node.environment + "_router"]["other_ip"] = IPAddress

		elif Node.role == "Ansible":
			AnsibleInventory["ansible"]["hosts"]["ansible_machine"] = {"os_user": Node.user, "uri": Node.URIs, "os": Node.OS, "cross_deployment": cross_deployment}
			if CrossDeployRouter is not None:
				AnsibleInventory["ansible"]["hosts"]["ansible_machine"]["cross_deployment_router"] = CrossDeployRouter
			IPAddress = FindAddress(RoutersSubnet)
			Node.AddIPv4Address(subnet=RoutersSubnet, ipAddress=IPAddress, environment="RouterSubnet")
			AnsibleInventory["ansible"]["hosts"]["ansible_machine"]["ansible_host"] = IPAddress
			Node.ansible_name = "ansible_machine"

			Node.EnvSubnet = deployment_subnets
			Node.jumpboxip = f"10.0.0.{env_octet}"
			AnsibleInventory["ansible"]["hosts"]["ansible_machine"]["ssh_subnet"] = deployment_ssh_globs
			AnsibleInventory["ansible"]["vars"] = Node.environment_vars

		else:
			if Node.environment + "_env" not in AnsibleInventory["clusters"]["children"]:
				AnsibleInventory["clusters"]["children"][Node.environment + "_env"] = {"hosts": {}, "vars": {"labs": Node.environment}}

				# Add all environment variables to ansible group
				if Node.environment_vars is not None:
					for env_var in Node.environment_vars:
						AnsibleInventory["clusters"]["children"][Node.environment + "_env"]["vars"][env_var] = Node.environment_vars[env_var]
			EnvSubnet = SubnetPlan["envs"][Node.environment]
			IPAddress = FindAddress(EnvSubnet)
			Node.AddIPv4Address(subnet=EnvSubnet, ipAddress=IPAddress, environment=Node.environment)
			AnsibleInventory["clusters"]["children"][Node.environment + "_env"]["hosts"][Node.environment + "_" + Node.name] = {"ansible_host": IPAddress, "os_user": Node.user, "uri": Node.URIs, "role": Node.role, "os": Node.OS}
			Node.ansible_name = Node.environment + "_" + Node.name

			if Node.environment not in AnsibleInventory["clusters"]["vars"]["envs"] and Node.environment != "dns":
				AnsibleInventory["clusters"]["vars"]["envs"].append(Node.environment)

			if Node.role.lower() == "master":
				AnsibleInventory["clusters"]["children"][Node.environment + "_env"]["vars"]["master_ip"] = IPAddress
				AnsibleInventory["clusters"]["children"][Node.environment + "_env"]["vars"]["master_instance"] = Node.environment + "_" + Node.name

			if Node.role.lower() == "worker":
				if "worker_ips" not in AnsibleInventory["clusters"]["children"][Node.environment + "_env"]["vars"]:
					AnsibleInventory["clusters"]["children"][Node.environment + "_env"]["vars"]["worker_ips"] = []

				AnsibleInventory["clusters"]["children"][Node.environment + "_env"]["vars"]["worker_ips"].append(IPAddress)

	for env in AnsibleInventory["clusters"]["children"]:
		if env == "dns_env":
			continue
		env_name = env.replace("_env", "")
		if not AnsibleInventory["clusters"]["children"][env]["vars"].get("child_envs"):
			continue
		for key in AnsibleInventory["clusters"]["children"][env]["vars"]["child_envs"]:
			AnsibleInventory[f"{env_name}-{key}_env"] = {
				"hosts": {},
				"vars": {}
			}

			type = AnsibleInventory["clusters"]["children"][env]["vars"][key]["env"]

			for host in AnsibleInventory["clusters"]["children"][env]["hosts"]:
				if f"{env_name}_{key}_" in host:
					AnsibleInventory[f"{env_name}-{key}_env"]["hosts"][host] = AnsibleInventory["clusters"]["children"][env]["hosts"][host]
					if "master" == AnsibleInventory["clusters"]["children"][env]["hosts"][host]["role"]:
						AnsibleInventory["clusters"]["children"][env]["vars"][key]["environment_vars"]["master_instance"] = host
						AnsibleInventory["clusters"]["children"][env]["vars"][key]["environment_vars"]["master_ip"] = AnsibleInventory["clusters"]["children"][env]["hosts"][host]["ansible_host"]

					elif "worker" == AnsibleInventory["clusters"]["children"][env]["hosts"][host]["role"]:
						if "worker_ips" not in AnsibleInventory["clusters"]["children"][env]["vars"][key]["environment_vars"]:
							AnsibleInventory["clusters"]["children"][env]["vars"][key]["environment_vars"]["worker_ips"] = []

						AnsibleInventory["clusters"]["children"][env]["vars"][key]["environment_vars"]["worker_ips"].append(AnsibleInventory["clusters"]["children"][env]["hosts"][host]["ansible_host"])

			if AnsibleInventory.get(type) is None:
				AnsibleInventory[type] = {"children": {}}
			AnsibleInventory[type]["children"][f"{env_name}-{key}_env"] = ""

			AnsibleInventory[f"{env_name}-{key}_env"]["vars"] = AnsibleInventory["clusters"]["children"][env]["vars"][key].pop("environment_vars", {})
			AnsibleInventory[f"{env_name}-{key}_env"]["vars"]["env"] = AnsibleInventory["clusters"]["children"][env]["vars"][key].pop("env", type)
			if "repo_folder" not in AnsibleInventory[f"{env_name}-{key}_env"]["vars"]:
				AnsibleInventory[f"{env_name}-{key}_env"]["vars"]["repo_folder"] = f"/opt/{type}"
			AnsibleInventory["clusters"]["children"][env]["vars"].pop(key)
			groups.append(f"{env_name}-{key}_env")


	for Node in Graph.nodes():
		if Node.role == "Subnet":
			if Node.environment == "RouterSubnet":
				Node.SubnetNodeSubnet = RoutersSubnet
			else:
				Node.SubnetNodeSubnet = SubnetPlan["envs"][Node.environment]

		elif Node.role == "Ansible":
			groups.append("dns_env")
			Node.environment_vars["systems"] = deepcopy(groups)
			Node.AddAnsibleInventory({"inv.yml": AnsibleInventory})

def AddSubnetsToLinks(Graph):
	def GetSimilarSubnet(NodeA, NodeB):
		if NodeA.role == "Subnet" or NodeB.role == "Subnet":
			return None

		NodeASubnets = NodeA.GetAllAssociatedSubnets()
		NodeBSubnets = NodeB.GetAllAssociatedSubnets()

		for Subnet in NodeASubnets:
			if Subnet in NodeBSubnets:
				return Subnet

	def GetSubnetNode(_Edge, AndOtherNode=False):
		if _Edge.headNode.role == "Subnet":
			if not AndOtherNode:
				return _Edge.headNode
			return _Edge.headNode, _Edge.tailNode

		if not AndOtherNode:
			return Edge.tailNode

		return Edge.tailNode, _Edge.headNode

	for Edge in Graph.edges():

		if Edge.connectionType in ["Cluster"]:
			continue

		elif Edge.connectionType == "Gateway":
			Edge.subnet = Edge.headNode.gatewaySubnet
			continue

		LinkSubnet = GetSimilarSubnet(Edge.tailNode, Edge.headNode)

		if LinkSubnet is not None:
			Edge.subnet = LinkSubnet

		else:
			SubnetNode, OtherNode = GetSubnetNode(Edge, AndOtherNode=True)

			if len(OtherNode.GetAllAssociatedSubnets()) == 1:
				Edge.subnet = OtherNode.GetAllAssociatedSubnets()[0]

			LinkSubnet = OtherNode.GetAllAssociatedSubnets(WithEnvironments=True)
			for Subnet in LinkSubnet:
				if LinkSubnet[Subnet] == SubnetNode.environment:
					Edge.subnet = Subnet

		if Edge.subnet is None:
			Logger.warn(msg="Edge has no subnet")


def FindAddress(subnet):
	UsedIPs = SubnetAllocations().GetAssignedIPs(subnet)

	Mask = subnet.split("/")[1]
	NumberOfAddresses = 2 ** (32 - int(Mask))

	if len(UsedIPs) + 5 >= NumberOfAddresses:
		return "SUBNET FULL"

	SubnetOctets = subnet.replace(f"/{Mask}", "").split(".")

	IPAddress = ""
	for FourthOctetValue in range(int(SubnetOctets[3]) + 4, int(SubnetOctets[3]) + NumberOfAddresses - 1):
		SubnetOctets[3] = str(FourthOctetValue)
		IPAddress = ".".join(SubnetOctets)
		if IPAddress not in UsedIPs:
			break

	SubnetAllocations().AddIP(subnet, IPAddress)
	return IPAddress


def node_attr(node):
	if node.role == "Subnet":
		return {'color': 'black', 'fillcolor': 'black', 'style': 'filled', "shape": "square", "label": node.GetConnectionName(), "width": "0.01", "height": "0.01", "fixedsize": "true"}

	colour_config = Config.getConfig("colours")
	colours = colour_config["colours"]
	key = node.role.lower()
	if colours.get(key) is None:
		key = "default"
	return {'color': colours[key]["color"], 'fillcolor': colours[key]["color"] if colours[key].get("fillcolor") is None else colours[key]["fillcolor"], 'style': 'filled', "shape": "square", "label": node.GetConnectionName()}

def edge_attr(edge):
	if edge.connectionType == "Cluster":
		return {"label": edge.connectionType, "style": "dashed", "arrowsize": "0.5"}

	else:
		return {"arrowsize": "0.5"}

def ParseHostVars(config):
	if config.get("host_vars") is not None:
		for instance in config["host_vars"]:
			if config["machines"].get(instance) is None:
				Logger.warn(msg=f"{instance} is not a valid machine!")
			else:
				config["machines"][instance]["vars"] = MergeConfigs(config["host_vars"][instance], config["machines"][instance]["vars"])

	return config


def CheckIfIllegalFile(env_base_folder_path, file_name):
	base_path = CheckYAMLExists(env_base_folder_path, file_name)
	if base_path is None:
		Logger.fatal(msg=f"Could not find file: {file_name} in base_configs directory. Exiting", title="Invalid-Base-Config")

	if "main" in file_name or "dns" in file_name:
		Logger.fatal(msg=f"Creating replicas of {file_name} is not permitted. Exiting.", title="Invalid-Base-Config")

	return base_path

def GetEnvToDeploy(Zone):

	# Given a machines data function returns the backend specific machine to the used
	def get_machine_candidates(machine_data, _machine_name):
		instance_backend = backend
		machine_details = {}
		machine_type = None

		if machine_data.get("type") and len(machine_data["type"]) > 0:
			if machine_data["type"].get(backend):
				machine_type = machine_data["type"].get(backend)
				machine_details = machine_types.input_type(machine_type)

			else:
				instance_backend = [_backend for _backend in machine_data["type"]][0]
				machine_type = machine_data["type"][instance_backend]
				if len(machine_data.get("specs", {})) == 0:
					Logger.fatal(f"No {backend} machine type or specs for {_machine_name}. Exiting", title="No-Machine-Type-Data")

		if machine_details.get("type", "") == "instance":
			Logger.debug(f"{_machine_name}: Selected machine type: {machine_type}")
			return machine_type

		machine_specs = machine_data.get("specs", {})

		# Both return None if no class or category present
		machine_specs["machine_class"] = machine_details.get("class")
		machine_specs["category"] = machine_details.get("category")

		machine_type = machine_types.auto_select(machine_specs, num=1)[0]
		Logger.debug(f"{_machine_name}: Selected machine type: {machine_type}")

		return machine_types.auto_select(machine_specs, num=1)[0]

	# Cache the modules to save time. Returns the module object
	def cache_modules(_module_name):

		if _module_name in loaded_modules:
			_module = deepcopy(loaded_modules[_module_name])

		else:
			_module = Module(_module_name)
			loaded_modules[_module_name] = deepcopy(_module)

		return _module

	# Given a lab config adds to labs dictionary
	def parse_lab(file):
		full_lab_config = load_yaml_config(file)

		if not full_lab_config.get("labs", False):
			Logger.fatal(f"{file.name} config has no configurations. Did you forget to put them there?", title="Missing-Labs")

		for lab_name, lab_config in full_lab_config.get("labs").items():
			if "systems" not in lab_config or len(lab_config["systems"]) < 1:
				Logger.fatal(f"{file.name} has no systems. Did you forget to put them there?", title="Missing-Systems")

			if not isinstance(lab_config["systems"], list):
				Logger.fatal(f"{file.name} has lab {lab_name} with systems that are not in a list. Make them a list please", title="System-Config-Not-List")

			labs[lab_name] = Lab(lab_name, lab_vars=lab_config.get("lab_vars", None))

			if "EdgeRouter" in lab_config:
				# You can set the edge router module in the edge router config
				edge_router_module = lab_config["EdgeRouter"].get("module", "default_router")

				edge_router = cache_modules(edge_router_module)
				edge_router.update_config({"machines": {"EdgeRouter": lab_config["EdgeRouter"]}})

				labs[lab_name].set_edge_router(edge_router)

			for system in lab_config["systems"]:
				if "system" not in system:
					Logger.fatal(f"{file.name} has lab {lab_name} with a system that has no system defined. Please make user to use 'system: module' in your list of systems", title="System-Config-Not-List")

				if system["system"] in ["main", "dns"]:
					Logger.fatal(f"{file.name} is trying to add main or dns system. This is not permitted.", title="Invalid-System-Copy")

				system_name = system.get("name", system["system"])
				labs[lab_name].add_module(system_name, cache_modules(system["system"]), system.get("config", None), system.get("patch", None))
				labs[lab_name].replicate_module(system_name, system.get("replicas", 1))
				available_systems.add(system["system"])

			lab_replicas = lab_config.get("replicas", 1)

			# If replicas is set to 1 then this skips
			for i in range(1, lab_replicas):
				new_name = lab_name + f"_{i}"
				labs[new_name] = deepcopy(labs[lab_name])
				labs[new_name].name = new_name

	# Loads the deployment config file
	deployment_config = Config.getConfig("deployment")
	loaded_modules = {}
	labs = {}
	available_systems = set()

	backend = deployment_config.get("backend")
	if backend == "aws":
		machine_types = AWSMachineInfo(Zone)

	else:
		Logger.fatal(f"Backend {backend} is not an accepted back end yet.", title="Unknown-Backend")
		machine_types = None

	# Pull the machine data for our backend
	machine_types.pull()

	# Ensures that there are environments to run
	if deployment_config["environments"].get("systems") is None:
		Logger.fatal("You need to add an environment to run in your deployment config", title="No-Environment-To-Deploy")

	# If general not set in config set it here as a blank dict to not cause any errors later
	if "general" not in deployment_config:
		deployment_config["general"] = {}

	# If dns not in deployment config add it because it is enabled by default
	if "dns" not in deployment_config:
		deployment_config["dns"] = {"deploy": True, "dnssec": False}

	auto_include_dependencies = deployment_config["general"].get("auto_include", True)
	error_on_missing_dependencies = deployment_config["general"].get("no_missing_deps", False)

	# Ensure no duplicate systems. To have duplicates make a lab config
	deployment_config["environments"]["systems"] = list(set(deployment_config["environments"]["systems"]))

	lab_config_folder = deployment_config["environments"]["folder"]
	lab_config_path = os.path.join(os.path.abspath("./configs"), lab_config_folder)

	# Load Default Config for Ansible Machine and Jumpbox Machine
	labs["default"] = Lab("default")
	labs["default"].add_module("main", cache_modules("main"), config={"environment_vars": {"config": deployment_config}})

	# Add dns to the default lab so it can be in the router subnet
	if deployment_config["dns"].get("deploy"):
		labs["default"].add_module("dns", cache_modules("dns"), config={"environment_vars": deployment_config["dns"]})
		available_systems.add("dns")

	for lab_file in deployment_config["environments"]["systems"]:
		if CheckYAMLExists(lab_config_path, lab_file) is not None:
			parse_lab(CheckYAMLExists(lab_config_path, lab_file))

		else:
			lab_file = lab_file.replace(".yml", "")
			labs[lab_file] = Lab(lab_file)
			labs[lab_file].add_module(lab_file, cache_modules(lab_file))
			available_systems.add(lab_file)

	# Add in the dependencies and set the machines
	lab_names = [lab_name for lab_name in labs]
	lab_index = 0
	while lab_index < len(lab_names):
		lab = lab_names[lab_index]

		dep_index = 0
		# Start with local dependencies as Local dependencies may add external ones but the reverse is not true
		while dep_index < len(labs[lab].dependencies["local"]):
			if labs[lab].dependencies["local"][dep_index] not in labs[lab].systems:
				dependency = labs[lab].dependencies["local"][dep_index]
				if error_on_missing_dependencies:
					Logger.fatal(f"You have set it to error on missing dependency and {lab} is missing local dependency: {dependency}", title="Error-Missing-Dependency")

				if dependency in ["main", "dns"]:
					Logger.fatal(f"Making copies of main or dns are not permitted with dependencies. {lab} is trying to add {dependency}", title="Bad-Dependency")

				if not auto_include_dependencies:
					break

				labs[lab].add_module(dependency, cache_modules(dependency))
				available_systems.add(dependency)

			dep_index += 1

		dep_index = 0
		while dep_index < len(labs[lab].dependencies["external"]):
			if labs[lab].dependencies["external"][dep_index] not in available_systems:
				dependency = labs[lab].dependencies["external"][dep_index]
				if error_on_missing_dependencies:
					Logger.fatal(f"You have set it to error on missing dependency and {lab} is missing external dependency: {dependency}", title="Error-Missing-Dependency")

				if dependency in ["main", "dns"]:
					Logger.fatal(f"Making copies of main or dns are not permitted with dependencies. {lab} is trying to add {dependency}", title="Bad-Dependency")

				if not auto_include_dependencies:
					break

				if CheckYAMLExists(lab_config_path, dependency) is not None:
					parse_lab(CheckYAMLExists(lab_config_path, dependency))

				else:
					labs[dependency] = Lab(dependency)
					labs[dependency].add_module(dependency, cache_modules(dependency))
					available_systems.add(dependency)

			dep_index += 1

		# Continue the while loop if the number of lab sdid not change
		if len(lab_names) == len([lab_name for lab_name in labs]):
			lab_index += 1
			continue

		# Append any newly created labs into the list of lab names
		for lab_name in labs:
			if lab_name not in lab_names:
				lab_names.append(lab_name)

		lab_index += 1

	# Add in the instance types and router instances
	for lab in labs:
		# Add edge routers if they are missing
		if labs[lab].edge_router is None:
			labs[lab].edge_router = cache_modules("default_router")

		edge_router = labs[lab].edge_router.machines["EdgeRouter"]
		edge_router["machine_type"] = get_machine_candidates(edge_router, f"{lab}-EdgeRouter")

		# Set the instance type and tell the module it is finished configuring
		for module_name, module in labs[lab].modules.items():
			for machine_name, machine in module.machines.items():
				machine["machine_type"] = get_machine_candidates(machine, f"{lab}-{module_name}_{machine_name}")

			module.finished_config()

	return labs

# Function converts the new environments into the old format so everything else works
def transform_new_to_old(labs):
	environments = {}

	# Do default here beforehand to ensure ansible can be touched by others
	environments["Default"] = {"machines": {}, "config_file_paths": set([labs["default"].modules["main"].module_path])}
	ansible_machine = {}
	for machine_name, machine in labs["default"].modules["main"].machines.items():
		if machine_name == "Ansible":
			environments["Default"]["machines"][machine_name] = machine
			ansible_machine = environments["Default"]["machines"][machine_name]
			ansible_machine["environment_vars"] = labs["default"].modules["main"].vars["environment"]
			ansible_machine["environment_vars"]["systems"] = []

		else:
			environments["Default"]["machines"][machine_name] = machine

	if "dns" in labs["default"].modules:
		environments["dns"] = {"machines": {}, "config_file_paths": set([labs["default"].modules["dns"].module_path])}
		for machine_name, machine in labs["default"].modules["dns"].machines.items():
			environments["dns"]["machines"][machine_name] = machine
			environments["dns"]["environment_vars"] = labs["default"].modules["dns"].vars["environment"]
			environments["dns"]["environment_vars"]["env"] = "dns"
			ansible_machine["environment_vars"]["systems"].append("dns_env")

	for lab in labs:
		if lab == "default":
			continue

		environments[lab] = {
			"machines": {},
			"config_file_paths": set(),
			"environment_vars": {
					"child_envs": [],
				 	"local_deps": labs[lab].dependencies["local"],
				 	"types": labs[lab].systems,
					"lab_name": lab
				}
			}
		for module_name, module in labs[lab].modules.items():
			environments[lab]["config_file_paths"].add(module.module_path)
			environments[lab]["environment_vars"]["child_envs"].append(module_name)
			environments[lab]["environment_vars"][module_name] = {"env": module.system, "environment_vars": module.vars["environment"]}
			environments[lab]["EdgeRouter"] = labs[lab].edge_router.machines["EdgeRouter"]


			for machine_name, machine in module.machines.items():
				environments[lab]["machines"][f"{module_name}_{machine_name}"] = machine

	return environments

def CreateGraph(Branch, Zone):
	def GetHostVars(_Env, _instance):
		_host_vars = {}

		if "host_vars" in _Env and _instance["name"] in _Env["host_vars"]:
			_host_vars.update(_Env["host_vars"][_instance])

		if "vars" in _instance:
			_host_vars.update(_instance["vars"])

		return _host_vars

	labs = GetEnvToDeploy(Zone)
	environments = transform_new_to_old(labs)

	# creates the graph
	Graph = rustworkx.PyDiGraph()

	# Adds the Jumpbox and ansible instance from the default configuration file.
	JumpboxNode = Graph.add_node(Create_ec2_instance(environments["Default"]["machines"]["Jumpbox"]))
	AnsibleNode = Graph.add_node(Create_ec2_instance(environments["Default"]["machines"]["Ansible"], environment_vars=environments["Default"]["machines"]["Ansible"]["environment_vars"]))

	# Adds a router subnet node.
	RouterSubnetNode = Graph.add_node(Create_ec2_instance({"role": "Subnet", "name": "", "environment": "RouterSubnet"}))

	# adds edges between the Jumpbox and subnet node, and ansible and subnet node.
	Graph.add_edge(RouterSubnetNode, JumpboxNode, CreateEdge(Graph, RouterSubnetNode, JumpboxNode))
	Graph.add_edge(AnsibleNode, RouterSubnetNode, CreateEdge(Graph, AnsibleNode, RouterSubnetNode))

	# Adds all the defined environment nodes
	for Env in environments:

		# Default has already been added so we skip it.
		if Env == "Default":
			continue

		if environments[Env].get("EdgeRouter"):
			environments[Env]["EdgeRouter"]["name"] = "EdgeRouter"
			environments[Env]["EdgeRouter"]["environment"] = Env
			host_vars = GetHostVars(environments[Env], environments[Env]["EdgeRouter"])
			EnvEdgeRouter = Graph.add_node(Create_ec2_instance(environments[Env]["EdgeRouter"], host_vars=host_vars))

		else:
			EnvEdgeRouter = Graph.add_node(Create_ec2_instance({"role": "EdgeRouter", "name": "EdgeRouter", "environment": Env}))

		Graph.add_edge(EnvEdgeRouter, RouterSubnetNode, CreateEdge(Graph, EnvEdgeRouter, RouterSubnetNode))

		EnvSubnetNode = Graph.add_node(Create_ec2_instance({"role": "Subnet", "name": "", "environment": Env}))
		Graph.add_edge(EnvSubnetNode, EnvEdgeRouter, CreateEdge(Graph, EnvSubnetNode, EnvEdgeRouter))

		for machine in environments[Env]["machines"]:
			environments[Env]["machines"][machine]["name"] = machine
			environments[Env]["machines"][machine]["environment"] = Env

			if "environment_vars" in environments[Env]:
				environment_vars = environments[Env]["environment_vars"]

			# Can use either environment_vars or group_vars
			elif "group_vars" in environments[Env]:
				environment_vars = environments[Env]["group_vars"]

			else:
				environment_vars = {}

			host_vars = GetHostVars(environments[Env], environments[Env]["machines"][machine])

			machineNode = Graph.add_node(Create_ec2_instance(environments[Env]["machines"][machine], environment_vars, host_vars))
			Graph.add_edge(machineNode, EnvSubnetNode, CreateEdge(Graph, machineNode, EnvSubnetNode))

	return Graph


def AddNeighbours(Graph):
	for NodeIndex in Graph.node_indexes():
		if Graph.get_node_data(NodeIndex).role == "Subnet":
			continue

		NeighbourIndexes = GetNodeNeighbours(Graph, NodeIndex)
		for NeighbourIndex in NeighbourIndexes:
			if Graph.has_edge(NodeIndex, NeighbourIndex):
				if Graph.get_edge_data(NodeIndex, NeighbourIndex).connectionType == "Cluster":
					continue

			if Graph.has_edge(NeighbourIndex, NodeIndex):
				if Graph.get_edge_data(NeighbourIndex, NodeIndex).connectionType == "Cluster":
					continue

			if Graph.get_node_data(NodeIndex).role == "Worker" and Graph.get_node_data(NeighbourIndex).role == "Worker":
				continue

			Graph.get_node_data(NeighbourIndex).addNeighbour(Graph.get_node_data(NodeIndex))


def AddConnectedNetworks(Graph):
	for Node in Graph.nodes():
		Node.connectedNetworks = Node.GetAllAssociatedSubnets()


def AddWorkerData(Graph):
	for NodeIndex in Graph.node_indexes():
		if Graph.get_node_data(NodeIndex).role != "Master":
			continue

		for Edge in Graph.out_edges(NodeIndex):
			if Edge[2].connectionType == "Cluster":
				WorkerIP = Graph.get_node_data(Edge[1]).GetIPFromSubnet(Graph.get_node_data(Edge[1]).GetAllAssociatedSubnets()[0])
				Graph.get_node_data(NodeIndex).AddWorkerIP(WorkerIP)

# return a graph with only the networking edges
def NetworkingGraph(Graph):
	for NodeIndex in Graph.node_indexes():
		for Edge in Graph.out_edges(NodeIndex):
			if Edge[2].connectionType == "Cluster":
				Graph.remove_edge(Edge[0], Edge[1])
	return Graph


def CreateExtendedAnsibleInventory(Graph, Branch, User):

	# creates secrets and adds them to the yaml file
	def CreateAnsibleSecrets(_secrets, group="all"):
		AnsibleNode.ansible_env[f"group_vars/{group}/secrets.yml"] = {}
		for name, env_var in _secrets.items():

			# attempt to pull from environment
			encrypted_value = AnsibleNode.vault.encrypt(os.environ.get(env_var, None))

			# should not error, but just continue with None value
			if encrypted_value is None:
				Logger.warn(f"Unable to get anything from environment variable: {env_var}. This will not be put into the inventory")
			else:
				Logger.debug(f"Successfully encrypted value for {name}")
				AnsibleNode.ansible_env[f"group_vars/{group}/secrets.yml"][name] = encrypted_value

	for AnsibleNode in Graph.nodes():
		if AnsibleNode.role == "Ansible":
			password = generate_vault_password(Branch, User)

			AnsibleNode.vault = AnsibleVault(password)

			# we need some way to properly pass through these secrets for each machine
			secrets = load_yaml_config("./configs/global_secrets.yml")

			CreateAnsibleSecrets(secrets)

			# Create the all.yml file:

			AnsibleNode.ansible_env["group_vars/all/vars.yml"] = {}  # create a general variable file for all global variables

			AnsibleNode.ansible_env["group_vars/all/bgp.yml"] = {"BGP_IDs": AnsibleNode.routerIDMap.routerIDMap}

			for node in Graph.nodes():
				if node.role in ["Subnet"]:
					continue

				for File in node.ansible_host_vars:
					AnsibleNode.ansible_env[f'host_vars/{node.ansible_name}/{File}'] = node.ansible_host_vars[File]

			break


def MakeDaGraph(AllocatedSubnets, ARTIFACT_FOLDER, Branch, User, Zone):
	_Graph = CreateGraph(Branch, Zone)

	AddKubernetesConnections(_Graph)

	env_sizes, router_size = PlanSubnetSizes(_Graph)
	SubnetPlan = PackSubnets(env_sizes, router_size, AllocatedSubnets)

	AllocateIPAddresses(_Graph, SubnetPlan, User)

	AddSubnetsToLinks(_Graph)

	AddNeighbours(_Graph)

	AddConnectedNetworks(_Graph)

	AddWorkerData(_Graph)

	CreateExtendedAnsibleInventory(_Graph, Branch, User)

	graphviz_draw(NetworkingGraph(_Graph), node_attr_fn=node_attr, edge_attr_fn=edge_attr, method="dot", filename=ARTIFACT_FOLDER / "NetworkMap.png")

	return _Graph


# Used for testing.
if __name__ == "__main__":
	import yaml

	# Used for local testing only.
	# When True: no local files are created.
	# When False: logs, Ansible inventory and the Ansible instance script is saved locally.
	terminal_output_only = True

	if terminal_output_only:
		Logger.disableNotifs()
		Logger.disableLogWrites()
		Logger.init("debug")

	ARTIFACT_FOLDER = Path("./cluster/artifacts")
	WorkflowBranch = "pulumi-testing-branch"

	base_folder = os.path.abspath("./configs")
	configs = {
		"deployment": "deployment_config.yml",
		"images": "images.yml",
		"colours": "colour_config.yml"
	}
	for name, path in configs.items():
		Config.load(path=os.path.join(base_folder, path), name=name)

	Graph = MakeDaGraph(["10.0.0.240/28"], ARTIFACT_FOLDER, WorkflowBranch, "FamousPond", "ap-southeast-2b")

	for Node in Graph.nodes():
		if Node.role == "Ansible":
			Node.addPrivateSSHKey([ARTIFACT_FOLDER / f"cyberlab-{WorkflowBranch}-key.pem", ARTIFACT_FOLDER / "cyberlab-jumpbox-ssh-key.pem"])

			if terminal_output_only:
				print(Node.GetInstanceScripts(Debug=True))

			else:
				os.makedirs("development", exist_ok=True)
				# debug files for inventory and instance scripts respectively
				#print(Node.ansible_env)
				with open("./development/inv.yml", "w") as f:
					data = yaml.safe_dump(Node.ansible_env, sort_keys=False)
					f.write(data)
				with open("./development/instance_scripts.sh", "w") as f:
					f.write(Node.GetInstanceScripts(Debug=True))
