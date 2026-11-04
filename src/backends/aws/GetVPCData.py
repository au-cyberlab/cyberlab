import pulumi
import boto3
import pulumi_aws as aws
import pulumi.automation as auto
import pulumi_command
import tarfile
import os
import sys
from pathlib import Path
from src.shared.key_generator import CheckKeys, GenerateDeterministicVPNClientIP, GenerateDeterministicX25519KeyPairRawBase64
from src.graph.ParseConfig import MakeDaGraph
from src.graph.machine import Machine
from src.shared.logger import Logger
from src.shared.utility import get_main_stack_identity, create_sops_key
from src.shared.errors import ParsePulumiErrors
from src.shared.machine_type import AWSMachineInfo
from src.shared.config import Config
from src.shared.network_connections import cross_deployment_enabled, connection_probes, CROSS_DEPLOYMENT_ROUTER_HOST, CROSS_DEPLOYMENT_ROUTER_ADDRESS


def ConfigureVPN(Graph, User, UserIdentity):
	AnsibleNode = None
	for Node in Graph.nodes():
		if Node.role == "Ansible" and Node.ansible_env:
			AnsibleNode = Node
			break

	if AnsibleNode is None:
		return

	ServerIdentity = Config.getConfig("deployment").get("aws_vpc", {}).get("name", "default")

	EnvironmentsSubnet = AnsibleNode.EnvSubnet
	VPNPeerData = GenerateVPNPeerConfig(
		User,
		UserIdentity or User,
		EnvironmentsSubnet,
		ServerIdentity,
	)

	inventory = AnsibleNode.ansible_env["inv.yml"]
	inventory["jumpboxes"]["hosts"]["main_jumpbox"]["vpn"] = VPNPeerData[
		"server_config"
	]
	AnsibleNode.ansible_env["vpn_client_configs"] = VPNPeerData["client_configs"]

	vpn_client_pool = VPNPeerData["server_config"]["vpn_client_pool"]
	local_jumpbox_router_ip = inventory["jumpboxes"]["hosts"]["local_jumpbox"][
		"ansible_host"
	]

	for Node in Graph.nodes():
		if Node.role == "Jumpbox":
			AddVPNPredefinedRoute(Node, "10.0.0.4", vpn_client_pool)
		elif Node.role in ["Ansible", "EdgeRouter"]:
			AddVPNPredefinedRoute(Node, local_jumpbox_router_ip, vpn_client_pool)

def GetWireGuardKeySeed():
	return os.environ.get("CYBERLAB_WIRGUARD_KEY_SEED")

def GenerateVPNPeerConfig(User, UserIdentity, EnvironmentsSubnet, ServerIdentity):
	peer_name = f"cyberlab-{User}"
	environment_subnets = (
		list(EnvironmentsSubnet)
		if isinstance(EnvironmentsSubnet, (list, tuple, set))
		else [EnvironmentsSubnet]
	)
	
	key_seed = GetWireGuardKeySeed()
	if not key_seed:
		raise ValueError(
			"CYBERLAB_WIRGUARD_KEY_SEED must be set when vpn.deploy is enabled"
		)
	
	vpn_server_ip = "100.64.0.1"
	vpn_client_ip = GenerateDeterministicVPNClientIP(key_seed, UserIdentity)
	vpn_client_pool = "100.64.0.0/16"
	
	server_key_pair = GenerateDeterministicX25519KeyPairRawBase64(
		key_seed, f"wireguard-server:v1:{ServerIdentity}"
	)
	client_key_pair = GenerateDeterministicX25519KeyPairRawBase64(
		key_seed, f"wireguard-client:v1:{UserIdentity}"
	)
	client_private_key = client_key_pair["private_key"]
	client_public_key = client_key_pair["public_key"]
	
	server_config = {
		"enabled": True,
		"vpn_server_ip": vpn_server_ip,
		"vpn_client_pool": vpn_client_pool,
		"server_private_key": server_key_pair["private_key"],
		"server_public_key": server_key_pair["public_key"],
		"peer_name": peer_name,
		"peers": [
			{
				"name": peer_name,
				"public_key": client_public_key,
				"vpn_ip": vpn_client_ip,
				"allowed_subnets": environment_subnets,
			}
		],
	}
	
	client_config = {
		"name": peer_name,
		"interface_address": f"{vpn_client_ip}/32",
		"private_key": client_private_key,
		"allowed_ips": environment_subnets,
		"persistent_keepalive": 25,
	}
	
	client_configs = {peer_name: client_config}
	
	return {"server_config": server_config, "client_configs": client_configs}

def AddVPNPredefinedRoute(Node, next_hop, vpn_client_pool):
	if Node.predefinedRoutes is None:
		Node.predefinedRoutes = {}

	if next_hop not in Node.predefinedRoutes:
		Node.predefinedRoutes[next_hop] = []

	if vpn_client_pool not in Node.predefinedRoutes[next_hop]:
		Node.predefinedRoutes[next_hop].append(vpn_client_pool)

def AddWireGuardIngressRules(security_group_id):
	aws.vpc.SecurityGroupIngressRule(
		"wireguard_ingress_external",
		security_group_id=security_group_id,
		cidr_ipv4="0.0.0.0/0",
		ip_protocol="udp",
		from_port=51820,
		to_port=51820,
		tags=GetTAGS("wireguard-ingress", "Main"),
	)


def GetVPNServerPublicKeyFromGraph(Graph):
	for Node in Graph.nodes():
		if Node.role != "Ansible" or not Node.ansible_env:
			continue
		vpn_config = Node.ansible_env["inv.yml"]["jumpboxes"]["hosts"][
			"main_jumpbox"
		].get("vpn")
		if vpn_config and vpn_config.get("server_public_key"):
			return vpn_config["server_public_key"]
	return None


def GetGraphEnvironmentSubnet(Graph):
	for Node in Graph.nodes():
		if Node.role == "Ansible" and getattr(Node, "EnvSubnet", None):
			return Node.EnvSubnet
	return None


def CheckUserDeploymentLimit(subnets, deployment_user, workflow_branch):
	for subnet in subnets:
		tags = {tag["Key"]: tag["Value"] for tag in subnet.get("Tags", [])}
		if tags.get("deployment_user") != deployment_user:
			continue

		existing_branch = tags.get("deployed_branch")
		if existing_branch != workflow_branch:
			Logger.fatal(
				f"User {deployment_user} already has an active deployment with branch {existing_branch or 'unknown'}. Destroy it before deploying another branch.",
				title="User-Deployment-Limit",
			)


def GetUserDeploymentVPNAllowedIPs(vpc_id, deployment_user, current_env_subnet=None):
	allowed_ips = set()
	if current_env_subnet:
		if isinstance(current_env_subnet, (list, tuple, set)):
			allowed_ips.update(current_env_subnet)
		else:
			allowed_ips.add(current_env_subnet)

	try:
		ec2 = boto3.client("ec2")
		response = ec2.describe_subnets(
			Filters=[
				{"Name": "vpc-id", "Values": [vpc_id]},
				{"Name": "tag:deployment_user", "Values": [deployment_user]},
			]
		)
	except Exception as e:
		Logger.warn(f"Failed to discover existing deployment subnets for VPN config: {e}")
		return sorted(allowed_ips)

	for subnet in response.get("Subnets", []):
		cidr = subnet.get("CidrBlock", "")
		parts = cidr.split(".")
		if len(parts) < 4 or parts[0] != "10" or parts[1] != "0" or parts[2] == "0":
			continue
		allowed_ips.add(f"10.0.{parts[2]}.0/24")

	return sorted(allowed_ips)


def UpdateVPNClientAllowedIPs(Graph, allowed_ips):
	if not allowed_ips:
		return
	for Node in Graph.nodes():
		if (
			Node.role == "Ansible"
			and Node.ansible_env
			and "vpn_client_configs" in Node.ansible_env
		):
			for client_config in Node.ansible_env["vpn_client_configs"].values():
				client_config["allowed_ips"] = allowed_ips


def WriteVPNClientArtifacts(Graph, ARTIFACT_FOLDER, endpoint, server_public_key):
	vpn_folder = ARTIFACT_FOLDER / "vpn"
	os.makedirs(vpn_folder, exist_ok=True)

	for Node in Graph.nodes():
		if (
			Node.role == "Ansible"
			and Node.ansible_env
			and "vpn_client_configs" in Node.ansible_env
		):
			inventory = Node.ansible_env.get("inv.yml", {})
			dns_server_ip = (
				inventory.get("clusters", {})
				.get("children", {})
				.get("dns_env", {})
				.get("hosts", {})
				.get("dns_server", {})
				.get("ansible_host")
			)
			dns_line = f"DNS = {dns_server_ip}\n" if dns_server_ip else ""

			for peer_name, client_config in Node.ansible_env[
				"vpn_client_configs"
			].items():
				config_content = f"""# WireGuard VPN Client Config for CyberLab
# Generated for peer: {peer_name}

[Interface]
Address = {client_config["interface_address"]}
PrivateKey = {client_config["private_key"]}
{dns_line}
[Peer]
PublicKey = {server_public_key}
Endpoint = {endpoint}:51820
AllowedIPs = {", ".join(client_config["allowed_ips"])}
PersistentKeepalive = {client_config["persistent_keepalive"]}
"""

				config_file = vpn_folder / f"{peer_name}.conf"
				with open(config_file, "w") as f:
					f.write(config_content)

				Logger.info(f"Generated VPN client config: {config_file}")
			break


def WriteVPNArtifacts(Graph, ARTIFACT_FOLDER, public_ip):
	server_public_key = GetVPNServerPublicKeyFromGraph(Graph)
	if not server_public_key:
		Logger.warn("WireGuard server public key was not generated")
		return

	WriteVPNClientArtifacts(Graph, ARTIFACT_FOLDER, public_ip, server_public_key)


def CreateNewStack(_StackName):
	Stack = auto.create_stack(
		stack_name=_StackName,
		project_name=_StackName.replace("Stack", "Project"),
		program=CreateEnv
	)

	Stack.set_config("aws:region", auto.ConfigValue(value="ap-southeast-2"))

	return Stack


def CreateMain():
	vpc_tags = GetTAGS(f"CyberLab-{f'{VPC_NAME}' if VPC_NAME else 'dev'}-env-vpc", "Main")
	vpc_tags["cyberlab:role"] = "main"
	vpc_tags["cyberlab:main-stack"] = MAIN_STACK_NAME
	VPC = aws.ec2.Vpc("Testing VPC", cidr_block="10.0.0.0/16", tags=vpc_tags)
	GATEWAY = aws.ec2.InternetGateway("gw", vpc_id=VPC.id, tags=GetTAGS("CyberLab-dev-env-gateway", "Main"))

	SG_External = aws.ec2.SecurityGroup("jumpbox-external-sg", name="pulumi-CyberLab-security-group-external", vpc_id=VPC.id, tags=GetTAGS("CyberLab-dev-env-security-group-external", "Main"))
	SG_Internal = aws.ec2.SecurityGroup("all-instance-sg", name="pulumi-CyberLab-security-group-internal", vpc_id=VPC.id, tags=GetTAGS("CyberLab-dev-env-security-group-internal", "Main"))

	SSH_Ingress_External = aws.vpc.SecurityGroupIngressRule("ssh_ingress_external", security_group_id=SG_External.id, cidr_ipv4="0.0.0.0/0", ip_protocol="tcp", from_port="22", to_port="22", tags=GetTAGS("ssh-ingress", "Main"))
	AddWireGuardIngressRules(SG_External.id)
	All_Egress_To_Internal = aws.vpc.SecurityGroupEgressRule("all_egress_to_internal", security_group_id=SG_External.id, cidr_ipv4=VPC.cidr_block, ip_protocol="-1", from_port=None, to_port=None, tags=GetTAGS("all-egress-to-internal", "Main"))

	HTTPS_egress_External = aws.vpc.SecurityGroupEgressRule("https_egress_external", security_group_id=SG_External.id, cidr_ipv4="0.0.0.0/0", ip_protocol="tcp", from_port=443, to_port=443, tags=GetTAGS("https-egress", "Main"))
	HTTP_egress_External = aws.vpc.SecurityGroupEgressRule("http_egress_external", security_group_id=SG_External.id, cidr_ipv4="0.0.0.0/0", ip_protocol="tcp", from_port=80, to_port=80, tags=GetTAGS("http-egress", "Main"))
	NTP_egress_External = aws.vpc.SecurityGroupEgressRule("ntp_egress_external", security_group_id=SG_External.id, cidr_ipv4="169.254.169.123/32", ip_protocol="udp", from_port=123, to_port=123, tags=GetTAGS("ntp-egress", "Main"))
	Ping_egress_External = aws.vpc.SecurityGroupEgressRule("ping_egress_external", security_group_id=SG_External.id, cidr_ipv4="1.1.1.1/32", ip_protocol="icmp", from_port="-1", to_port="-1", tags=GetTAGS("icmp-egress", "Main"))

	All_Ingress_Internal = aws.vpc.SecurityGroupIngressRule("all_ingress_internal", security_group_id=SG_Internal.id, cidr_ipv4="0.0.0.0/0", ip_protocol="-1", from_port=None, to_port=None, tags=GetTAGS("all-internal-ingress", "Main"))
	All_Egress_Internal = aws.vpc.SecurityGroupEgressRule("all_egress_internal", security_group_id=SG_Internal.id, cidr_ipv4="0.0.0.0/0", ip_protocol="-1", from_port=None, to_port=None, tags=GetTAGS("all-internal-egress", "Main"))

	with open(ARTIFACT_FOLDER / "cyberlab-jumpbox-admin-key-public.pem", "r") as f:
		main_admin_key_name = f"cyberlab-main-jumpbox-admin-ssh-key{f'-{VPC_NAME}' if VPC_NAME else ''}"
		user_ssh_key = aws.ec2.KeyPair("main-jumpbox-key-pair", key_name=main_admin_key_name, public_key=f.read())

	Gateway_Subnet = aws.ec2.Subnet("GW_Subnet", vpc_id=VPC.id, cidr_block="10.0.0.240/28", tags=GetTAGS("CyberLab-dev-env-gateway-subnet", "Main"))
	Main_10_0_0_Subnet = aws.ec2.Subnet("Main_10_0_0_Sub", vpc_id=VPC.id, cidr_block="10.0.0.0/25", tags=GetTAGS("CyberLab-dev-env-10-0-0-subnet", "Main"))

	Gateway_Jumpbox_Interface = aws.ec2.NetworkInterface("Jump_GW_Iface", subnet_id=Gateway_Subnet.id, private_ips=["10.0.0.244"], security_groups=[SG_External.id], source_dest_check=False, tags=GetTAGS("CyberLab-dev-env-jump-gw-iface", "Main"))
	Lab_Jumpbox_Interface = aws.ec2.NetworkInterface("Jump_Lab_Iface", subnet_id=Main_10_0_0_Subnet.id, private_ips=["10.0.0.4"], security_groups=[SG_Internal.id], source_dest_check=False, tags=GetTAGS("CyberLab-dev-env-jump-lab-iface", "Main"))

	Gateway_Subnet_RT = aws.ec2.RouteTable("Gateway_Subnet_RT", vpc_id=VPC.id, routes=[{"cidr_block": "0.0.0.0/0", "gateway_id": GATEWAY.id}], tags=GetTAGS("CyberLab-dev-env-gateway-sub-rt", "Main"))
	Main_10_0_0_Subnet_RT = aws.ec2.RouteTable("Main_10_0_0_Subnet_RT", vpc_id=VPC.id, routes=[{"cidr_block": "0.0.0.0/0", "network_interface_id": Lab_Jumpbox_Interface.id}], tags=GetTAGS("CyberLab-dev-env-10-0-0-sub-rt", "Main"))

	RT_Association_1 = aws.ec2.RouteTableAssociation("RT_Association_1", subnet_id=Gateway_Subnet.id, route_table_id=Gateway_Subnet_RT.id)
	RT_Association_2 = aws.ec2.RouteTableAssociation("RT_Association_2", subnet_id=Main_10_0_0_Subnet.id, route_table_id=Main_10_0_0_Subnet_RT.id)

	Main_Jumpbox = Machine(role="MainJumpbox",
							   AWSInstanceType="t3.large",
							   operatingSystem={"image": "ubuntu-22.04"},
							   size=20,
							   name="Jumpbox_Instance")

	Jumpbox_Instance = aws.ec2.Instance(Main_Jumpbox.name,
										ami=Main_Jumpbox.ami,
										instance_type=Main_Jumpbox.AWSInstanceType,
										key_name=user_ssh_key.key_name,
										network_interfaces=[{"network_interface_id": Gateway_Jumpbox_Interface.id, "device_index": 0}, {"network_interface_id": Lab_Jumpbox_Interface.id, "device_index": 1}],
										root_block_device={"delete_on_termination": True,
														   "volume_size": Main_Jumpbox.size,
														   "volume_type": "gp3",
														   "encrypted": False,
														   },
										user_data=Main_Jumpbox.GetInstanceScripts(),
										tags=GetTAGS("CyberLab-dev-env-jumpbox-instance", "Main"),
										volume_tags=GetTAGS("CyberLab-dev-env-jumpbox-volume", "Main"))
	# Gives the jumpbox a public IP
	Jumpbox_Public_IP = aws.ec2.Eip("Jumpbox_Public_IP", network_interface=Gateway_Jumpbox_Interface.id, tags=GetTAGS("CyberLab-dev-env-public-ip", "Main"), opts=pulumi.ResourceOptions(depends_on=[Jumpbox_Instance]))

	pulumi.export("vpc_id", VPC.id)
	pulumi.export("sg_id", SG_Internal.id)
	pulumi.export("jumpbox_internal_iface_id", Lab_Jumpbox_Interface.id)
	pulumi.export("main_subnet_id", Main_10_0_0_Subnet.id)
	pulumi.export("main_subnet_rt_id", Main_10_0_0_Subnet_RT.id)
	pulumi.export("public_ip", Jumpbox_Public_IP.public_ip)
	pulumi.export("admin_key_name", user_ssh_key.key_name)

def CreateNetworkingStack():
	sg_id = MainStackOutputs["sg_id"].value
	main_subnet_id = MainStackOutputs["main_subnet_id"].value
	if "admin_key_name" in MainStackOutputs:
		admin_key_name = MainStackOutputs["admin_key_name"].value
	else:
		# Older main stacks predate this output. Read the existing instance key
		# rather than recreating the main stack just to add an output.
		admin_key_name = aws.ec2.get_instance(filters=[{
			"name": "network-interface.network-interface-id",
			"values": [MainStackOutputs["jumpbox_internal_iface_id"].value],
		}]).key_name
	if not admin_key_name:
		raise ValueError("The main jumpbox must have an SSH key pair for the cross-deployment router")

	Router_Interface = aws.ec2.NetworkInterface("Cross_Deployment_Router_Iface", subnet_id=main_subnet_id, private_ips=[CROSS_DEPLOYMENT_ROUTER_ADDRESS], security_groups=[sg_id], source_dest_check=False, tags=GetTAGS("CyberLab-dev-env-cross-deployment-router-iface", "Main"))

	Router_Machine = Machine(role="Cross_Deployment_Router",
						AWSInstanceType="t3.large",
						operatingSystem={"image": "ubuntu-22.04"},
						size=20,
						name="Cross_Deployment_Router")

	Router_Instance = aws.ec2.Instance(Router_Machine.name,
									ami=Router_Machine.ami,
									instance_type=Router_Machine.AWSInstanceType,
									key_name=admin_key_name,
									network_interfaces=[{"network_interface_id": Router_Interface.id, "device_index": 0}],
									root_block_device={"delete_on_termination": True,
														"volume_size": Router_Machine.size,
														"volume_type": "gp3",
														"encrypted": False,
														},
									user_data_base64=Router_Machine.GetInstanceScripts(),
									tags=GetTAGS("CyberLab-dev-env-cross-deployment-router", "Main"),
									volume_tags=GetTAGS("CyberLab-dev-env-cross-deployment-router-volume", "Main"))

	# GetInstanceScripts is already base64 encoded; use user_data_base64 above.
	pulumi.export("stack_up", True)
	pulumi.export("cross_deployment_router_instance_id", Router_Instance.id)
	pulumi.export("cross_deployment_router_interface_id", Router_Interface.id)
	pulumi.export("cross_deployment_router_private_ip", Router_Interface.private_ip)
	pulumi.export("cross_deployment_router_interface", "ens5")
	pulumi.export("cross_deployment_router_user", Router_Machine.user)


def ConfigureCrossDeploymentProbe(Graph, outputs):
	ansible_node = next(node for node in Graph.nodes() if node.role == "Ansible")
	jumpbox = next(node for node in Graph.nodes() if node.role == "Jumpbox")
	interface, address_index = jumpbox.GetInterfaceAndIPv4IndexFromSubnet("10.0.0.0/25")
	
	connections = [{
		"id": "cross-deployment-router-management", "transport": "native",
		"endpoints": [
			{"host": jumpbox.ansible_name, "interface": interface,
			 "address": jumpbox.interfaces[interface]["ipv4"][address_index]["address"]},
			{"host": CROSS_DEPLOYMENT_ROUTER_HOST, "interface": outputs["cross_deployment_router_interface"].value,
			 "address": outputs["cross_deployment_router_private_ip"].value},
		],
	}]
	
	probes = connection_probes(connections)
	inventory = ansible_node.ansible_env["inv.yml"]
	inventory["connection_endpoints"] = {"hosts": {
		jumpbox.ansible_name: {"connection_probes": probes[jumpbox.ansible_name]},
	}}
	# The router is not an inventory host (see ParseConfig); inspect_connections.yml
	# adds it from these settings.
	inventory["ansible"]["hosts"]["ansible_machine"].setdefault("cross_deployment_router", {}).update({
		"ansible_host": outputs["cross_deployment_router_private_ip"].value,
		"os_user": outputs["cross_deployment_router_user"].value,
		"ansible_user": outputs["cross_deployment_router_user"].value,
		"ansible_ssh_private_key_file": f"/home/{ansible_node.user}/.ssh/cyberlab-jumpbox-admin-key.pem",
		"ansible_ssh_common_args": "-o StrictHostKeyChecking=accept-new",
		"connection_probes": probes[CROSS_DEPLOYMENT_ROUTER_HOST],
	})


def GetTAGS(name, _WorkflowBranch=None):
	if _WorkflowBranch is None:
		_WorkflowBranch = WorkflowBranch

	if _WorkflowBranch == "Main":
		_DeploymentUser = "N/A"

	else:
		_DeploymentUser = DeploymentUser

	return {
		"deployment_user": _DeploymentUser,
		"deployed_branch": _WorkflowBranch,
		"Name": name
	}


def CheckStack(networking_stack=False):
	stack_name, project_name, vpc_name = get_main_stack_identity(networking_stack=networking_stack)
	stack_creation_function = CreateMain if not networking_stack else CreateNetworkingStack
	
	try:
		# If the Stack is already up then we just need to get the reference to it
		_Stack = auto.select_stack(
			stack_name=stack_name,
			project_name=project_name,
			program=stack_creation_function
		)
		if not networking_stack and "public_ip" not in _Stack.outputs():
			Logger.info(f"Main stack '{stack_name}' exists but not up")
			_Stack.up()

		if networking_stack and not {"stack_up", "cross_deployment_router_private_ip", "cross_deployment_router_interface", "cross_deployment_router_user"}.issubset(_Stack.outputs()):
			Logger.info(f"Networking stack '{stack_name}' needs probe outputs")
			_Stack.up()

		else:
			Logger.info(f"Stack '{stack_name}' is up")

	except auto.StackNotFoundError:
		Logger.info(f"Creating new stack '{stack_name}'")

		# If the Main stack is not up then we need to create the main stack and push it up.
		_Stack = auto.create_stack(
			stack_name=stack_name,
			project_name=project_name,
			program=stack_creation_function
		)

		_Stack.set_config("aws:region", auto.ConfigValue(value="ap-southeast-2"))
		_Stack.up()

	return _Stack


def CreateMainKeys():
	# Push SSH key for users to use when they access the CyberLab.
	with open(ARTIFACT_FOLDER / "cyberlab-jumpbox-ssh-key.pem", "w") as file:
		file.write(os.environ.get("JUMPBOX_PRIVATE_KEY"))
	os.chmod(ARTIFACT_FOLDER / "cyberlab-jumpbox-ssh-key.pem", 0o600)

	CheckKeys(ARTIFACT_FOLDER, "cyberlab-jumpbox-ssh-key")

	# Push private SSH key for admins to use on the main jumpbox.
	with open(ARTIFACT_FOLDER / "cyberlab-jumpbox-admin-key.pem", "w") as file:
		file.write(os.environ.get("JUMPBOX_ADMIN_PRIVATE_KEY"))
	os.chmod(ARTIFACT_FOLDER / "cyberlab-jumpbox-admin-key.pem", 0o600)

	CheckKeys(ARTIFACT_FOLDER, "cyberlab-jumpbox-admin-key")


def CreateEnv():
	Logger.debug("Updating pulumi stack")
	vpc_id = MainStackOutputs["vpc_id"].value
	sg_id = MainStackOutputs["sg_id"].value
	main_subnet_id = MainStackOutputs["main_subnet_id"].value
	main_subnet_rt_id = MainStackOutputs["main_subnet_rt_id"].value

	# Generate new keys for this environment.
	CheckKeys(ARTIFACT_FOLDER, f"cyberlab-{WorkflowBranch}-key")
	CheckKeys(ARTIFACT_FOLDER, f"cyberlab-{WorkflowBranch}-rsa-key", key_type="rsa")
	CheckKeys(ARTIFACT_FOLDER, f"cyberlab-{WorkflowBranch}-ansible-key")

	if LSDeployment:
		SSHAccessKey = f"cyberlab-{DeploymentUser}-ssh-key"
		CheckKeys(ARTIFACT_FOLDER, SSHAccessKey)

	else:
		SSHAccessKey = "cyberlab-jumpbox-ssh-key"

	for Node in Graph.nodes():
		if Node.role == "Ansible":
			Node.addPrivateSSHKey([ARTIFACT_FOLDER / a for a in [f"cyberlab-{WorkflowBranch}-rsa-key.pem", f"cyberlab-{WorkflowBranch}-key.pem", f"cyberlab-{WorkflowBranch}-ansible-key.pem", "cyberlab-jumpbox-ssh-key.pem", "cyberlab-jumpbox-admin-key.pem"]])
			Node.ansible_env["inv.yml"]["ansible"]["hosts"]["ansible_machine"]["local_ssh_key"] = f"cyberlab-{WorkflowBranch}-key.pem"
			Node.ansible_env["inv.yml"]["ansible"]["hosts"]["ansible_machine"]["rsa_ssh_key"] = f"cyberlab-{WorkflowBranch}-rsa-key.pem"
			Node.ansible_env["inv.yml"]["ansible"]["hosts"]["ansible_machine"]["main_jump_ssh_key"] = "cyberlab-jumpbox-admin-key.pem"
			Node.ansible_env["inv.yml"]["ansible"]["hosts"]["ansible_machine"]["ansible_ssh_key"] = f"cyberlab-{WorkflowBranch}-ansible-key.pem"
			Node.ansible_env["inv.yml"]["ansible"]["hosts"]["ansible_machine"]["user_main_jump_ssh_key"] = f"{SSHAccessKey}.pem"

			Node.ansible_env["group_vars/all/vars.yml"]["branch"] = FullWorkflowBranch

			with open(ARTIFACT_FOLDER / f"{SSHAccessKey}-public.pem", "r") as f:
				Node.ansible_env["inv.yml"]["ansible"]["hosts"]["ansible_machine"]["main_jump_user_pub_ssh"] = f.read()

			if LSDeployment:
				Node.LSDeployment = True

	with open(ARTIFACT_FOLDER / f"cyberlab-{WorkflowBranch}-key-public.pem", "r") as f:
		NewEnvironmentSSHKey = aws.ec2.KeyPair("New-Env-key-pair", key_name=f"cyberlab-{WorkflowBranch}-key", public_key=f.read())

	with open(ARTIFACT_FOLDER / f"cyberlab-{WorkflowBranch}-ansible-key-public.pem", "r") as f:
		NewEnvironmentAnsibleSSHKey = aws.ec2.KeyPair("New-Env-Ansible-key-pair", key_name=f"cyberlab-{WorkflowBranch}-ansible-key", public_key=f.read())

	with open(ARTIFACT_FOLDER / f"cyberlab-{WorkflowBranch}-rsa-key-public.pem", "r") as f:
		NewEnvironmentRSASSHKey = aws.ec2.KeyPair("New-Env-RSA-key-pair", key_name=f"cyberlab-{WorkflowBranch}-rsa-key", public_key=f.read())

	Logger.debug("Created SSH keys")

	SubnetNodes = [Node for Node in Graph.nodes() if Node.role == "Subnet"]

	Subnets = []
	for SubnetNode in SubnetNodes:
		SubnetNode.pulumi_subnet = aws.ec2.Subnet(f"{WorkflowBranch}_{SubnetNode.environment}_Subnet", vpc_id=vpc_id, cidr_block=SubnetNode.SubnetNodeSubnet, tags=GetTAGS(f"CyberLab-{WorkflowBranch}-{SubnetNode.environment}-subnet"))
		Subnets.append(SubnetNode.SubnetNodeSubnet)

	Logger.info("Created subnets")
	Logger.debug(f"Subnets: {', '.join(Subnets)}")

	for Edge in Graph.edges():
		if Edge.connectionType == "Cluster":
			continue

		SubnetNode, OtherNode = GetSubnetNodeAndOtherNode(Edge)

		interface, ipv4Index = OtherNode.GetInterfaceAndIPv4IndexFromSubnet(SubnetNode.SubnetNodeSubnet)
		IPAddress = OtherNode.interfaces[interface]["ipv4"][ipv4Index]["address"]

		OtherNode.pulumi_interfaces[interface] = aws.ec2.NetworkInterface(f"{WorkflowBranch}_{OtherNode.GetConName()}_{interface}_Iface",
																		  subnet_id=SubnetNode.pulumi_subnet.id,
																		  private_ips=[IPAddress],
																		  security_groups=[sg_id],
																		  source_dest_check=False,
																		  tags=GetTAGS(f"CyberLab-{WorkflowBranch}-{OtherNode.GetConName()}-{interface}-iface"))

		if OtherNode.role == "Jumpbox":
			interface2, ipv4Index2 = OtherNode.GetInterfaceAndIPv4IndexFromSubnet("10.0.0.0/25")
			IPAddress2 = OtherNode.interfaces[interface2]["ipv4"][ipv4Index2]["address"]
			OtherNode.pulumi_interfaces[interface2] = aws.ec2.NetworkInterface(f"{WorkflowBranch}_jumpbox_out_Iface",
																			   subnet_id=main_subnet_id,
																			   private_ips=[IPAddress2],
																			   security_groups=[sg_id],
																			   source_dest_check=False,
																			   tags=GetTAGS(f"CyberLab-{WorkflowBranch}-{OtherNode.GetConName()}-{interface2}-iface"))

			SubnetNode.DefaultRouteIfaceID = OtherNode.pulumi_interfaces[interface].id
			OtherNode.IngressRouteIfaceID = OtherNode.pulumi_interfaces[interface2].id
			Jbox_IP = IPAddress2

		elif OtherNode.role == "EdgeRouter" and SubnetNode.environment != "RouterSubnet":
			SubnetNode.DefaultRouteIfaceID = OtherNode.pulumi_interfaces[interface].id

	Logger.info("Created interfaces")

	RT_Counter = 1
	for SubnetNode in SubnetNodes:
		SubnetNode.pulumi_route_table = aws.ec2.RouteTable(f"{WorkflowBranch}_{SubnetNode.environment}_Subnet_RT", vpc_id=vpc_id, routes=[{"cidr_block": "0.0.0.0/0", "network_interface_id": SubnetNode.DefaultRouteIfaceID}], tags=GetTAGS(f"CyberLab-{WorkflowBranch}-{SubnetNode.environment}-subnet-rt"))
		aws.ec2.RouteTableAssociation(f"RT_Association_{RT_Counter}", subnet_id=SubnetNode.pulumi_subnet.id, route_table_id=SubnetNode.pulumi_route_table.id)
		RT_Counter += 1

	Logger.info("Created routing tables")

	JumpboxNode = [a for a in Graph.nodes() if a.role == "Jumpbox"][0]
	Route_Counter = 0
	for Subnet in Subnets:
		aws.ec2.Route(f"CyberLab-Main-Subnet-{WorkflowBranch}-Route-{Route_Counter}", route_table_id=main_subnet_rt_id, destination_cidr_block=Subnet, network_interface_id=JumpboxNode.IngressRouteIfaceID)
		Route_Counter += 1

	Logger.info("Updated main routing table")

	D2CommandDependencies = []

	Logger.info("Attempting to deploy these instances:")

	for Node in Graph.nodes():
		if Node.role == "Subnet":
			continue

		if Node.role == "Ansible":
			SSHKeyName = NewEnvironmentAnsibleSSHKey.key_name
		else:
			SSHKeyName = NewEnvironmentSSHKey.key_name

		if "windows" in Node.OS:
			SSHKeyName = NewEnvironmentRSASSHKey.key_name
			with open(ARTIFACT_FOLDER / f"cyberlab-{WorkflowBranch}-rsa-key-public.pem", "r") as f:
				Node.publicKey = f.read()
		Logger.info(f"  CyberLab-{WorkflowBranch}-{Node.GetConName()}-instance")

		Node.pulumi_instance = aws.ec2.Instance(f"{WorkflowBranch}_{Node.GetConName()}_Instance",
												ami=Node.ami,
												instance_type=Node.AWSInstanceType,
												key_name=SSHKeyName,
												network_interfaces=Node.GetPulumiInterfaces(),
												root_block_device={"delete_on_termination": True,
																   "volume_size": Node.size,
																   "volume_type": "gp3",
																   "encrypted": False,
																   },
												user_data_base64=Node.GetInstanceScripts(),
												tags=GetTAGS(f"CyberLab-{WorkflowBranch}-{Node.GetConName()}-instance"),
												volume_tags=GetTAGS(f"CyberLab-{WorkflowBranch}-{Node.GetConName()}-volume"))

		if Node.role in ["Jumpbox", "Ansible"]:
			D2CommandDependencies.append(Node.GetPulumiInstance())

	if os.path.exists(ARTIFACT_FOLDER / "cyberlab-jumpbox-admin-key.pem"):
		os.remove(ARTIFACT_FOLDER / "cyberlab-jumpbox-admin-key.pem")

	if os.path.exists(ARTIFACT_FOLDER / "cyberlab-jumpbox-admin-key-public.pem"):
		os.remove(ARTIFACT_FOLDER / "cyberlab-jumpbox-admin-key-public.pem")

	connection = pulumi_command.remote.ConnectionArgs(
		host=public_ip,
		user="ubuntu",
		private_key=os.environ.get("JUMPBOX_ADMIN_PRIVATE_KEY"),
	)

	cleanup = pulumi_command.remote.Command(
		"cleanup-before-destroy",
		connection=connection,
		delete=f"./delete.sh cyberlab-{DeploymentUser} {Jbox_IP}",
		opts=pulumi.ResourceOptions(depends_on=D2CommandDependencies),
	)

	WaitForEnv = pulumi_command.remote.Command(
		"wait-for-env-to-be-ready",
		connection=connection,
		create=f"while [ ! -f ~/EnvReady ]; do sleep 5; done; rm  ~/EnvReady",
		opts=pulumi.ResourceOptions(depends_on=D2CommandDependencies),
	)


def GetSubnetNodeAndOtherNode(Edge):
	if Edge.headNode.role == "Subnet":
		return Edge.headNode, Edge.tailNode

	return Edge.tailNode, Edge.headNode


def DeleteMainStack(Cont=False):
	_MainStack = auto.select_stack(
		stack_name=MAIN_STACK_NAME,
		project_name=MAIN_PROJECT_NAME,
		program=CreateMain
	)
	_MainStack.destroy()
	_MainStack.workspace.remove_stack(MAIN_STACK_NAME)

	if Cont:
		return None

	sys.exit("Bye")


def UseNextFallback(instance_name):
	for node in Graph.nodes():
		if node.GetConName() == instance_name:
			if node.fallbacks is not None:
				if len(node.fallbacks) == 0:
					Logger.fatal("All fallbacks failed to deploy", title="Instance-Type-Incompatible")

				fallback = node.fallbacks.pop(0)

				while fallback == node.AWSInstanceType:
					if len(node.fallbacks) == 0:
						Logger.fatal("All fallbacks failed to deploy", title="Instance-Type-Incompatible")

					fallback = node.fallbacks.pop(0)

				Logger.warn(f"Replacing {node.AWSInstanceType} with {fallback}")
				node.AWSInstanceType = fallback
				break

			else:
				Logger.fatal("No fallbacks found", title="Instance-Type-Incompatible")


def DeployStack():
	GeneralConfigs = DeploymentConfig.get("general")

	Logger.info(f"Creating Stack 'CyberLab-{WorkflowBranch}-Stack'")
	Stack = auto.create_or_select_stack(
		stack_name=f"CyberLab-{WorkflowBranch}-Stack",
		project_name=f"CyberLab-{WorkflowBranch}-Project",
		program=CreateEnv
	)
	Logger.info("Resetting stack")
	Stack.destroy()
	Logger.debug("Reset stack")

	while True:
		try:
			Stack.up()
			Logger.info(f"Stack 'CyberLab-{WorkflowBranch}-Stack' is up.")
			return

		except auto.CommandError as e:
			parsed_errors = ParsePulumiErrors(e, WorkflowBranch)

			exit_error = True
			updated_instance = []
			for error in parsed_errors:
				if error is None:
					continue

				error.display()

				if "Instance" in error.object:
					# In case multiple errors from the same instance occur
					if error.item in updated_instance:
						continue

					# probably an instance deployment error
					if "The requested configuration is currently not supported." in str(error):
						updated_instance.append(error.item)
						UseNextFallback(error.item)
						exit_error = False

			if exit_error:
				Logger.fatal("Unhandled Pulumi Error. See logs", title="Pulumi-Error")

			Stack = auto.create_or_select_stack(
			   	stack_name=f"CyberLab-{WorkflowBranch}-Stack",
			   	project_name=f"CyberLab-{WorkflowBranch}-Project",
			   	program=CreateEnv
			)


if __name__ == "__main__":
	base_folder = os.path.abspath("./configs")
	configs = {
		"deployment": "deployment_config.yml",
		"images": "images.yml",
		"colours": "colour_config.yml"
	}
	for name, path in configs.items():
		Config.load(path=os.path.join(base_folder, path), name=name)

	DeploymentConfig = Config.getConfig("deployment")
	CrossDeploymentEnabled = cross_deployment_enabled(DeploymentConfig)

	Logger.init(DeploymentConfig.get("general", {}).get("log_level", "info"))
	Logger.info("Parsing configurations")

	DeploymentUser = os.environ.get("ACTION_RUNNER")
	DeploymentUserIdentity = os.environ.get("ACTION_RUNNER_ID") or DeploymentUser
	WorkflowBranch = os.environ.get("WORKFLOW_BRANCH").replace("/", "-")
	FullWorkflowBranch = os.environ.get("WORKFLOW_BRANCH_FULL").replace("refs/heads/", "")

	ARTIFACT_FOLDER = Path("./cluster/artifacts/")
	ARTIFACT_FOLDER.mkdir(exist_ok=True, parents=True)

	create_sops_key()

	if WorkflowBranch is not None and WorkflowBranch.upper() == "MAIN":
		Logger.fatal(msg="Don't run this action on the main branch", title="No-main-branch")

	LSConfig = DeploymentConfig.get("LS-Training")
	LSDeployment = False

	if LSConfig is not None and LSConfig.get("enable"):
		LSDeployment = True
		DeploymentUser = LSConfig["user"]
		DeploymentUserIdentity = DeploymentUser
		Logger.info(f"Using LS Deployment with user {DeploymentUser}")

	Logger.debug("Parsed configs")
	MAIN_STACK_NAME, MAIN_PROJECT_NAME, VPC_NAME = get_main_stack_identity()

	CreateMainKeys()
	MainStack = CheckStack()

	Logger.info("Main stack is up")

	MainStackOutputs = MainStack.outputs()
	public_ip = MainStackOutputs["public_ip"].value
	subnets = []
	zone = ""

	if "vpc_id" in MainStackOutputs:
		vpc_id = MainStackOutputs["vpc_id"].value
		ec2 = boto3.client("ec2")

		response = ec2.describe_subnets(
			Filters=[
				{"Name": "vpc-id", "Values": [vpc_id]}
			]
		)

		CheckUserDeploymentLimit(response["Subnets"], DeploymentUser, WorkflowBranch)
		subnets = [subnet["CidrBlock"] for subnet in response["Subnets"]]
		zone = response["Subnets"][0]["AvailabilityZone"]

		Logger.debug(f"Using availability zone: {zone}")
		Logger.debug(f"Existing subnets: {subnets}")

		Logger.debug("Pulling Availability Zone Data")
		machine_types = AWSMachineInfo(zone)
		machine_types.pull()
	else:
		Logger.fatal("VPC id not in the outputs", title="No-VPC-ID")

	if len(subnets) == 0:
		Logger.fatal("No subnets found", title="No-Subnets")

	if zone == "":
		Logger.fatal("Availability zone not found")

	# Initialise the optional router only after the actual VPC availability zone
	# and machine catalogue are known.
	if CrossDeploymentEnabled:
		NetworkingStack = CheckStack(networking_stack=True)

	Logger.info("Making graph")
	Graph = MakeDaGraph(subnets, ARTIFACT_FOLDER, WorkflowBranch, DeploymentUser, zone)
	ConfigureVPN(Graph, DeploymentUser, DeploymentUserIdentity)
	if CrossDeploymentEnabled:
		ConfigureCrossDeploymentProbe(Graph, NetworkingStack.outputs())
	
	Logger.info("Graph created")
	UpdateVPNClientAllowedIPs(
		Graph,
		GetUserDeploymentVPNAllowedIPs(
			vpc_id,
			DeploymentUser,
			GetGraphEnvironmentSubnet(Graph),
		),
	)
	vnc_port = 0
	for Node in Graph.nodes():
		if Node.role == "Ansible":
			vnc_port = Node.ansible_env["inv.yml"]["jumpboxes"]["hosts"]["main_jumpbox"]["vnc_port"]
			Node.ansible_env["inv.yml"]["jumpboxes"]["hosts"]["main_jumpbox"]["public_ip"] = public_ip
	DeployStack()
	WriteVPNArtifacts(Graph, ARTIFACT_FOLDER, public_ip)



	key = "cyberlab-jumpbox-ssh-key.pem"
	if LSDeployment:
		key = f"cyberlab-{DeploymentUser}-ssh-key.pem"

	Logger.info(f"Public IP: {public_ip}")
	Logger.info(f"Your username: cyberlab-{DeploymentUser}")
	Logger.info(f"ssh -i {key} cyberlab-{DeploymentUser}@{public_ip}")
	if vnc_port != 0:
		Logger.info("To access your environment using VNC. Create an SSH tunnel with this command:")
		Logger.info(f"ssh -i {key} -L 5901:localhost:{vnc_port} cyberlab-{DeploymentUser}@{public_ip}")
		Logger.info("Then connect to your VNC server at: vnc://127.0.0.1:5901, Ask James for the password")
		Logger.info(f"VNC Port: {vnc_port}")
	Logger.notice(title="SSH command", msg=f"ssh -i {key} cyberlab-{DeploymentUser}@{public_ip}")

	with tarfile.open("cluster.tar.gz", "w:gz") as tar:
		tar.add(ARTIFACT_FOLDER, arcname="artifacts")
