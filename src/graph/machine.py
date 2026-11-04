from src.shared.InstanceScripts import *
from src.shared.config import Config
from src.shared.machine_type import AWSMachineInfo, AWSMachineType
from src.shared.logger import Logger

import io
import zipfile
import base64
from typing import Any


# Class keeps track of the BGP router IDs
class router_id_map:
	_instance = None

	# Uses a singleton to ensure there is only one instance of this class.
	def __new__(cls):
		if cls._instance is None:
			cls._instance = super(router_id_map, cls).__new__(cls)
			cls._instance._initialize()
		return cls._instance

	def _initialize(self):
		self.routerIDMap = {}
		self.routerIDCounter = 0

	# Takes in an ec2_instances interfaces and adds them to the router ID map.
	def addRouterIPs(self, ipAddress, ID=None):
		RouterID = -1

		if ipAddress in self.routerIDMap:
			RouterID = self.routerIDMap[ipAddress]

		if ID is not None:
			RouterID = ID

		if RouterID == -1:
			self.routerIDCounter += 1
			RouterID = self.routerIDCounter

		self.routerIDMap[ipAddress] = RouterID

		return RouterID

	# Returns the router ID of a given IP address.
	def getRouterID(self, ip):
		if ip not in self.routerIDMap:
			return None

		return self.routerIDMap[ip]


# Class represents an ec2 instance.
class Machine():

	def __init__(self,
				 role: str = None,
				 AWSInstanceType: str = None,
				 operatingSystem: dict = None,
				 size: int = None,
				 environment: str = None,
				 name: str = None,
				 uri: dict = None,
				 neighbours: list = None,
				 environment_vars: dict = None,
				 host_vars: dict = None,
				 ):

		self.role = role
		self.name = name
		self.AWSInstanceType = AWSInstanceType
		os = self.getImage(image_dict=operatingSystem, backend=Config["deployment"]["backend"])
		self.ami = os["image"]
		self.size = size
		self.OS = os["type"]
		self.name = name
		self.environment = environment
		self.neighbours = neighbours
		self.branch = None
		self.environment_vars = self.CheckEnvironmentVars(environment_vars)
		self.installer = os["installer"].lower()

		self.instanceScript = None
		self.user = os["user"]

		self.interfaces = {}
		self.gatewaySubnet = None

		self.pulumi_subnet = None
		self.pulumi_route_table = None
		self.DefaultRouteIfaceID = None
		self.IngressRouteIfaceID = None

		self.SubnetNodeSubnet = None
		self.pulumi_instance = None

		self.pulumi_interfaces = {}

		self.neighbours = []
		self.connectedNetworks = None
		self.workerIPs = []

		self.predefinedRoutes = None
		self.privateKey = None
		self.publicKey = None

		self.routerIDMap = router_id_map()

		self.routerID = None

		self.EnvSubnet = None
		self.jumpboxip = None

		self.ansible_env = None
		self.ansible_host_vars = {}
		self.user_host_vars = host_vars
		self.addUserHostVars()
		self.ansible_name = None
		self.URIs = uri
		self.AddDefaultsToURIs()
		self.LSDeployment = False
		if self.role != "Subnet":
			self.fallbacks = self.getFallbacks()
			Logger.debug(f"Fallbacks for {self.name} selected: {', '.join(self.fallbacks)}")
		self.vault = None

		'''
		interface["eth0"]["ipv4"][0]["subnet"] = "10.0.2.0/28"
						   		   ["ipv4"] = "10.0.2.12"
		'''
	def AddDefaultsToURIs(self):
		if self.URIs is None:
			return None

		for uriObject in self.URIs:
			# Ensure name is lower case
			uriObject["name"] = uriObject["name"].lower()

			if uriObject["name"][-4:] != ".lab":
				uriObject["name"] += f".{self.environment}.lab"

			if "port" in uriObject:
				if "service" not in uriObject:
					uriObject["service"] = "http"

				if "protocol" not in uriObject:
					uriObject["protocol"] = "tcp"


	# Determines the instance script class to use based on the instance type. Then creates the instance script.
	# Should only be run after all ec2_instances are created so that all routerIDs are present.
	def determineNecessaryScript(self):
		if self.role == "Jumpbox":
			# self.instanceScript = jumpboxScripts(self)
			self.instanceScript = EnvJumpboxScripts(self)

		elif "Router" in self.role:
			self.instanceScript = routerScripts(self)

		# Need to make scripts for main jumpbox. Also want a way to easily create other script classes. Like the load custom classes in CORE.
		elif self.role == "MainJumpbox":
			self.instanceScript = MainJumpboxScripts(self)

		elif self.role == "Ansible":
			self.instanceScript = AnsibleScripts(self)

		elif "windows" in self.OS:
			self.instanceScript = windowsScripts(self)

		elif self.role == "None":
			self.instanceScript = BasicConfigurationScripts(self)
		
		elif self.role == "Cross_Deployment_Router":
			self.instanceScript = CrossDeploymentRouterScripts(self)

		else:
			self.instanceScript = BasicConfigurationScripts(self)

	def GetInstanceScripts(self, Debug=False):
		if self.instanceScript is None:
			self.determineNecessaryScript()

		# When debugging print the script before compressing and encoding.
		if Debug:
			return self.instanceScript.script
		if "windows" not in self.OS:
			Script = io.BytesIO()
			with zipfile.ZipFile(Script, "w", zipfile.ZIP_DEFLATED) as file:
				file.writestr("instance_script.sh", self.instanceScript.script)
			Runner = f'''#!/bin/bash
echo "{base64.b64encode(Script.getvalue()).decode("utf-8")}" | base64 -d > /tmp/instance_script.zip
{self.instanceScript.installer.installUnzip()}
unzip -p /tmp/instance_script.zip > /tmp/instance_script.sh
chmod +x /tmp/instance_script.sh
/tmp/instance_script.sh
'''
		else:
			Runner = self.instanceScript.script
		return base64.b64encode(Runner.encode("utf-8")).decode("utf-8")






	def CheckEnvironmentVars(self, env_vars):
		if self.role == "Master":
			if env_vars is None:
				env_vars = {"Branch": None, "install_k9s": False, "install_flux": False}

			else:
				if "Branch" not in env_vars:
					env_vars["Branch"] = None

				self.branch = env_vars["Branch"]

				if "install_k9s" not in env_vars:
					env_vars["install_k9s"] = False

				if "install_flux" not in env_vars:
					env_vars["install_flux"] = False

		return env_vars

	def GetConnectionName(self):
		if self.role == "Subnet":
			return self.name

		else:
			a = f"{self.GetURI()}\n"
			for interface in self.interfaces:
				a += f"{interface}: {self.interfaces[interface]['ipv4'][0]['address']}\n"

			return a

	def GetConName(self):
		if self.environment is None or self.role == "Subnet":
			return self.name

		else:
			return f"{self.environment}-{self.name}"

	def GetURI(self):
		if self.environment is None or self.role == "Subnet":
			return self.name

		elif self.name == "EdgeRouter":
			return f"{self.environment}-{self.name}"

		else:
			return f"{self.name}.{self.environment}.lab"


	def AddIPv4Address(self, subnet, ipAddress, interfaceName=None, environment=None):
		if "ubuntu" in self.OS:
			InterfaceName = f"ens{5+len(self.interfaces)}"
		else:
			InterfaceName = f"eth{len(self.interfaces)}"

		if interfaceName is not None:
			InterfaceName = interfaceName

		if InterfaceName not in self.interfaces:
			self.interfaces[InterfaceName] = {"ipv4": []}

		elif "ipv4" not in self.interfaces[InterfaceName]:
			self.interfaces[InterfaceName]["ipv4"] = []

		self.interfaces[InterfaceName]["ipv4"].append({"subnet": subnet, "address": ipAddress, "environment": environment})
		self.add_host_vars("networking.yml", {"interfaces": {InterfaceName: {"ipv4": ipAddress, "mask": subnet.split("/")[1]}}})

		# If the address is for the local jumpboxes connection to the main jumpbox, then just broadcast this address not the whole subnet.
		if subnet == "10.0.0.0/25":
			self.add_host_vars("networking.yml", {"networks": [ipAddress + "/32"]})

		else:
			self.add_host_vars("networking.yml", {"networks": [subnet]})

		if self.routerID is None:
			self.routerID = self.routerIDMap.addRouterIPs(ipAddress)

		else:
			self.routerIDMap.addRouterIPs(ipAddress, self.routerID)

		return InterfaceName

	def AddGatewayInterface(self, subnet, ipAddress, interfaceName=None):
		if self.role != "Jumpbox":
			return None

		self.gatewaySubnet = subnet
		self.AddIPv4Address(subnet=subnet, ipAddress=ipAddress, interfaceName=interfaceName)

		return True

	def GetAllAssociatedSubnets(self, WithEnvironments=False):
		if WithEnvironments:
			subnets = {}
		else:
			subnets = []

		for interface in self.interfaces:
			for ipv4Data in self.interfaces[interface]["ipv4"]:
				subnet = ipv4Data["subnet"]
				if subnet not in subnets:
					if WithEnvironments:
						subnets[subnet] = ipv4Data["environment"]
					else:
						subnets.append(subnet)

		return subnets

	def addNeighbour(self, OtherNode):
		OtherNodeSubnets = OtherNode.GetAllAssociatedSubnets()
		MySubnets = self.GetAllAssociatedSubnets()

		CommonSubnet = list(set(MySubnets).intersection(OtherNodeSubnets))[0]
		neighbour_ip = OtherNode.GetIPFromSubnet(CommonSubnet)

		self.neighbours.append(neighbour_ip)
		self.add_host_vars("networking.yml", {"neighbours": [neighbour_ip]})
		if "Router" in OtherNode.role:
			self.add_host_vars("networking.yml", {"next_hop_self": [neighbour_ip]})

	def GetIPFromSubnet(self, subnet):
		if self.role == "Subnet":
			return ""

		for interface in self.interfaces:
			for ipv4Data in self.interfaces[interface]["ipv4"]:
				if subnet == ipv4Data["subnet"]:
					return ipv4Data["address"]

	def GetInterfaceAndIPv4IndexFromSubnet(self, subnet):
		if self.role == "Subnet":
			return None, None

		for interface in self.interfaces:
			for ipv4Index in range(len(self.interfaces[interface]["ipv4"])):
				if subnet == self.interfaces[interface]["ipv4"][ipv4Index]["subnet"]:
					return interface, ipv4Index

		return None, None

	def GetPulumiInterfaces(self):
		PulumiInterfaces = []
		for iFace in self.pulumi_interfaces:
			if "ubuntu" in self.OS:
				PulumiInterfaces.append({"network_interface_id": self.pulumi_interfaces[iFace].id, "device_index": int(iFace.replace("ens", ""))-5})
			else:
				PulumiInterfaces.append({"network_interface_id": self.pulumi_interfaces[iFace].id, "device_index": int(iFace.replace("eth", ""))})

		return PulumiInterfaces

	def AddWorkerIP(self, WorkerIP):
		self.workerIPs.append(WorkerIP)

	# Returns the contents of the sops age secret
	def getSopsAgeSecret(self):
		with open("./cluster/artifacts/sops-age-secret.yaml", "r") as f:
			return f.read()

	def readPrivateSSHKey(self, Key=None):
		if self.privateKey is None:
			return None

		if type(self.privateKey) == list and Key is not None:
			with open(Key, "r") as file:
				return file.read()

		with open(self.privateKey, "r") as file:
			return file.read()

	def addPrivateSSHKey(self, key):
		self.privateKey = key

	def GetAddressWithSubnet(self, ip):
		if self.role == "Subnet":
			return ""

		for interface in self.interfaces:
			for ipv4Data in self.interfaces[interface]["ipv4"]:
				if ip == ipv4Data["address"]:
					return ipv4Data["address"] + "/" + ipv4Data["subnet"].split("/")[1]

	def AddAnsibleInventory(self, ansible_env):
		self.ansible_env = ansible_env

	def GetPulumiInstance(self):
		return self.pulumi_instance

	def addUserHostVars(self):
		if self.user_host_vars is not None:
			self.add_host_vars("user_defined.yml", self.user_host_vars)

	def add_host_vars(self, file, data):
		# data should always be a dictionary.

		if file not in self.ansible_host_vars:
			self.ansible_host_vars[file] = {}

		for key, value in data.items():
			if key in self.ansible_host_vars[file]:
				if type(value) == dict:
					self.ansible_host_vars[file][key].update(value)

				elif type(value) == list:
					self.ansible_host_vars[file][key] += value

				else:
					Logger.debug(f"on machine: {self.GetConName()}, key already exists: {key}, on file {file} overwriting {self.ansible_host_vars[file][key]}, with {value}")
					self.ansible_host_vars[file][key] = value

			else:
				self.ansible_host_vars[file][key] = value
		if "windows" in self.OS:
			self.ansible_host_vars[file]["become_method"] = "runas"
			self.ansible_host_vars[file]["ansible_shell_type"] = "powershell"
			self.ansible_host_vars[file]["remote_tmp"] = "C:\\temp"

	def getOutboundIPv4NICName(self):
		def getNICWithEnv(_env):
			for interface in self.interfaces:
				for ipv4_data in self.interfaces[interface]["ipv4"]:
					if ipv4_data['environment'] == _env:
						return interface

			return None

		if len(self.interfaces) == 0:
			if "ubuntu" in self.OS:
				return "ens5"
			else:
				return "eth0"

		# Check if instances is connected to the admin subnet and return that interface if it is.
		for env in (None, "RouterSubnet"):
			NICName = getNICWithEnv(env)
			if NICName is not None:
				return NICName


		return [interface for interface in self.interfaces][0]

	def getFallbacks(self):
		# To stop AWSMachineInfo.pull() from being run before the az is known.
		if "Jumpbox" in self.role:
			return []

		backend = Config["deployment"]["backend"]

		if self.AWSInstanceType is None:
			self.AWSInstanceType = "t3.medium"

		if backend == "aws":
			machine_types = AWSMachineInfo()

		machine_types.pull()
		return machine_types.fallbacks(self.AWSInstanceType)

	def getImage(self, image_dict=None, backend="aws"):
		if image_dict is None:
			image_dict = {"image": "ubuntu-22.04"}

		ImageTypes = Config.getConfig("images")
		ImageIDs = Config.getConfig("image_id_map")

		if image_dict.get("full", False):
			if image_dict["image"].split("-")[0] in ImageTypes:
				Logger.warn(f"For machine {self.name} - If you are using our image catalogue only define the image (not user, installer or type). Using values from images.yml.")
			else:
				return image_dict

		image = image_dict.get("image", "ubuntu-22.04")
		# For if the image is already a backend specific image
		if ImageIDs.get(image):
			Logger.info(f"For instance: {self.name} - Specified image {image} is for {ImageIDs[image].get('type')}")
			return ImageIDs[image]

		os = image
		version = ""
		if "-" in image:
			os, version = image.split("-")

		imageID = ""
		if ImageTypes.get(os):
			# Image version is known and we have the backend specific image we need
			if ImageTypes[os]["images"].get(version) and backend in ImageTypes[os]["images"][version]:
				imageID = ImageTypes[os]["images"][version].get(backend)
				Logger.debug(f"Found image {imageID} for {os}-{version}")
			else:
				for v in ImageTypes[os]["images"]:
					if ImageTypes[os]["images"][v].get(backend):
						imageID = ImageTypes[os]["images"][v].get(backend)
						Logger.warn(f"For machine {self.name} - Substituting {image} for {os}-{v}")
						break

		# No backend specific image was found
		if imageID == "":
			Logger.fatal(f"For machine {self.name} - Failed to find a suitable image for {image} for backend {backend}.", title="Invalid-Image-Configuration")

		return ImageIDs[imageID]
