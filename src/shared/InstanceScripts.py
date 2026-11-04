import abc
import os
import yaml
import base64
from src.shared.LibraryInstaller import Amazon2Installer, AptInstaller, YumInstaller, DnfInstaller, WindowsInstaller, ZypperInstaller
from pathlib import Path

# Decorator used by the common scripts that will either append the script to the overall script or return the script and full file path.
'''
To use. put @commonScriptWrapper(<file name>) above your function declaration.
Then define your function with only self as an argument.
Finally return the functions script and the decorator does the rest for you.

The returnText argument is then passed in when you use the function.
'''


def commonScriptWrapper(FileName):
	def decorator(function):
		def wrapper(self, returnText=False):
			Script = function(self)
			if "~" in FileName:
				filePath = FileName.replace("~", f"/home/{self.machine.user}")

			elif "/" in FileName:
				filePath = FileName

			else:
				filePath = f"/home/{self.machine.user}/{FileName}"

			if returnText:
				return {"text": Script, "filePath": filePath}

			self.script += f'''
{Script}'''

		return wrapper

	return decorator


# Class to create a command to append to a script
class Command:
	def __init__(self, command, user: str = "root", background: bool = False, log_file_name: str = ''):
		self.command = command
		self.user = user
		self.background = background
		self.logFile = log_file_name

		self.updatedCommand = ""

		self.constructCommand()

	def constructCommand(self):
		if self.user != "root":
			self.updatedCommand += f'su - {self.user} -c "{self.command}{self.getLogFile()}"'

		else:
			self.updatedCommand += f"{self.command}{self.getLogFile()}"

		if self.background:
			self.updatedCommand += " &"

		self.updatedCommand += "\n"

	def getLogFile(self):
		if self.logFile == '':
			return ''

		return f" > /home/{self.user}/ansible/logs/{self.logFile}.log 2>&1 ; touch /home/{self.user}/ansible/done/{self.logFile}.done"

	def getCommand(self):
		return self.updatedCommand


# Base class to represent instance scripts.
class instanceScripts(abc.ABC):

	def __init__(self, machine):
		self.machine = machine
		self.script = "#!/bin/bash\n"
		self.installer = self.GetLibraryInstaller()
		self.CreateScript()

	# Returns the installer to use based on the instances OS
	def GetLibraryInstaller(self):
		if self.machine.installer == "apt":
			return AptInstaller()
		elif self.machine.installer == "amazon2":
			return Amazon2Installer()
		elif self.machine.installer == "yum":
			return YumInstaller()
		elif self.machine.installer == "dnf":
			return DnfInstaller()
		elif self.machine.installer == "windows":
			return WindowsInstaller()
		elif self.machine.installer == "zypper":
			return ZypperInstaller()
		else:
			Logger.error(f"{self.machine.OS} has no known installer '{self.machine.installer}'")

	# Abstract method that is subclassed and used to create the script
	@abc.abstractmethod
	def CreateScript(self):
		# Change this function for each instance type.
		raise NotImplementedError

	# Function creates the code to create a local file containing the output of another method.
	def createLocalFile(self, scriptMethod, appendedCommands: list = None, appendScriptToFile=False, returnScript=False, addBashShebang=False):
		ScriptData = scriptMethod(returnText=True)
		Script = ScriptData["text"]  # self.addEscapeCharacter(ScriptData["text"])

		if appendedCommands is not None:
			if type(appendedCommands) != list:
				appendedCommands = [appendedCommands]

			for command in appendedCommands:
				Script += command.getCommand()

		if appendScriptToFile:
			operator = ">>"

		else:
			operator = ">"

		if '"' in Script:
			apostrophe = "'"
		else:
			apostrophe = '"'

		SheBang = ""
		if addBashShebang:
			SheBang = "#!/bin/bash"

		if returnScript:
			return f'''
echo {apostrophe}{SheBang}
{Script}{apostrophe} {operator} {ScriptData["filePath"]}
'''

		self.script += f'''
echo {apostrophe}{SheBang}
{Script}{apostrophe} {operator} {ScriptData["filePath"]}
'''

	# Returns the text but adds an escape to characters. May not be needed.
	def addEscapeCharacter(self, text):
		CharactersToEscape = ["$", '"']
		for character in CharactersToEscape:
			text = text.replace(character, f"\\{character}")

		return text

	def encodeB64string(self, string):
		return (base64.b64encode(string.replace("<>", "\n  ").encode("utf-8"))).decode("utf-8")


	# Returns the generated script or if the script is empty returns None
	def getScript(self):
		if self.script == "#!/bin/bash\n":
			return None

		return self.script

	# Sets the script back to its original state. Used for testing.
	def resetScript(self):
		self.script = "#!/bin/bash\n"

	# Takes in a list of Commands and appends them to the script.
	def addCommands(self, Commands):
		for Command in Commands:
			self.script += Command.getCommand()

	# Returns the code to use an until statement on the input command. It does not then run the command.
	def rerunUntilSuccess(self, command, time=5, debugMessage="Command failed"):
		return f'''until {command}; do
	echo "{debugMessage}, retrying in {time} seconds"
	sleep {time}
done
'''

	# Adds IPv4 forwarding
	@commonScriptWrapper("IPForward.sh")
	def addIPForward(self):
		return '''echo 'net.ipv4.ip_forward = 1' | sudo tee -a /etc/sysctl.conf
sysctl -p
'''

	# Sets up IPv4 post routing masquerading.
	@commonScriptWrapper("IPMasquerade.sh")
	def addIPMasquerade(self):

		return f'''{self.installer.installIPTables()}
sudo iptables -t nat -A POSTROUTING -o {self.machine.getOutboundIPv4NICName()} -j MASQUERADE
sudo iptables -t nat -L -n -v
'''  # added iptables output to confirm it worked in the install log

	# Adds IPv4 routes
	@commonScriptWrapper("addIPv4Routes.sh")
	def addIPv4Routes(self):
		Script = ""
		if self.machine.predefinedRoutes is None:
			return Script

		for via_ip in self.machine.predefinedRoutes:
			for subnet in self.machine.predefinedRoutes[via_ip]:
				Script += f'''sudo ip route add {subnet} via {via_ip}
'''

		return Script

	# Adds a private SSH key and sets it as default.
	@commonScriptWrapper("addPrivateSSHKey.sh")
	def addSSHPrivateKey(self):
		User = self.machine.user

		if self.machine.privateKey is None:
			return ""

		if type(self.machine.privateKey) is list:
			ReturnText = ""
			for Key in self.machine.privateKey:
				keyName = Key.name

				ReturnText += f'''echo "{self.machine.readPrivateSSHKey(Key)}" > /home/{User}/.ssh/{keyName}
					sudo chmod 600 /home/{User}/.ssh/{keyName}
					sudo chown {User}:{User} /home/{User}/.ssh/{keyName}
'''

			return ReturnText

		else:
			keyName = self.machine.privateKey.name

			return f'''echo "{self.machine.readPrivateSSHKey()}" > /home/{User}/.ssh/{keyName}
	echo "IdentityFile /home/{User}/.ssh/{keyName}" > /home/{User}/.ssh/config
	sudo chmod 600 /home/{User}/.ssh/{keyName} /home/{User}/.ssh/config
	sudo chown {User}:{User} /home/{User}/.ssh/{keyName} /home/{User}/.ssh/config
	'''

	# Adds a public SSH key to the authorised keys.
	@commonScriptWrapper("addPublicSSHKey.sh")
	def addSSHPublicKey(self):
		User = self.machine.user

		if self.machine.publicKey is None:
			return ""

		return f'''echo "{self.machine.readPublicSSHKey()}" >> /home/{User}/.ssh/authorized_keys
sudo chmod 600 /home/{User}/.ssh/authorized_keys
sudo chown {self.machine.user} /home/{User}/.ssh/authorized_keys
	'''

	# Sets up VNC on an instance.
	# I am not sure if this will work on Ubuntu or not
	@commonScriptWrapper("SetupVNC.sh")
	def addVNC(self):

		return f'''{self.installer.installTigerVNC()}

sudo bash -c "echo PREFERRED=/usr/bin/mate-session > /etc/sysconfig/desktop"

mkdir /home/{self.machine.user}/.vnc
echo "dikcu2-vuzCif-zebdut" | vncpasswd -f > /home/{self.machine.user}/.vnc/passwd
sudo chmod 600 /home/{self.machine.user}/.vnc/passwd
sudo mkdir /etc/tigervnc
sudo bash -c "echo localhost > /etc/tigervnc/vncserver-config-mandatory"

sudo cp /lib/systemd/system/vncserver@.service /etc/systemd/system/vncserver@.service
sudo sed -i "s/<USER>/{self.machine.user}/" /etc/systemd/system/vncserver@.service
sudo systemctl daemon-reload
sudo systemctl enable --now vncserver@:1
'''

	# Installs Firefox
	@commonScriptWrapper("InstallFirefox.sh")
	def addFirefox(self):

		return f'''{self.installer.installFirefox()}
'''

	# Returns the quagga zebra configuration file.
	@commonScriptWrapper("/etc/quagga/zebra.conf")
	def QuaggaZebraConfig(self):
		Interfaces = ""
		for Interface in self.machine.interfaces:
			Interfaces += f'''interface {Interface}
  ip address {self.machine.GetAddressWithSubnet(self.machine.interfaces[Interface]["ipv4"][0]["address"])}
!
'''
		return f'''
!
{Interfaces}
ip forwarding
log file /var/log/quagga/zebra.log
'''

	# Returns the quagga BGP configuration file.
	@commonScriptWrapper("/etc/quagga/bgpd.conf")
	def QuaggaBGPdConfig(self):

		Neighbours = ""
		Networks = ""

		for Neighbour in self.machine.neighbours:
			Neighbours += f'''  neighbor {Neighbour} remote-as {self.machine.routerIDMap.getRouterID(Neighbour)}
'''
			if "Router" in self.machine.role:
				Neighbours += f'''  neighbor {Neighbour} next-hop-self
'''

		for Network in self.machine.connectedNetworks:
			Networks += f'''  network {Network}
'''

		return f'''
router bgp {self.machine.routerID}
  bgp router-id {self.machine.interfaces["eth0"]["ipv4"][0]["address"]}
{Neighbours}
{Networks}
log file /var/log/quagga/bgpd.log
'''

	# Installs, configures, enables and runs Quagga BGP
	@commonScriptWrapper("InstallBGP.sh")
	def addBGP(self):

		return f'''
{self.rerunUntilSuccess(command=self.installer.installQuagga(), time=10, debugMessage="Quagga install error")}
{self.createLocalFile(self.QuaggaZebraConfig, appendScriptToFile=True, returnScript=True)}
{self.createLocalFile(self.QuaggaBGPdConfig, returnScript=True)}
sudo chown quagga:quagga /etc/quagga/bgpd.conf /etc/quagga/zebra.conf
sudo chmod 640 /etc/quagga/bgpd.conf /etc/quagga/zebra.conf

sudo systemctl enable zebra
sudo systemctl enable bgpd

sudo systemctl start zebra
sudo systemctl start bgpd
'''

	# Creates a local symlink to the AWS user-data script and log.
	@commonScriptWrapper("SymLinkCloudScript.sh")
	def symLinkCloudScrips(self):
		return f'''ln -s /var/log/cloud-init-output.log /home/{self.machine.user}/user-data-log.log
ln -s /var/lib/cloud/instances/i-*/user-data.txt /home/{self.machine.user}/user-data-script.txt
'''
	# Adds Ansible
	@commonScriptWrapper("addAnsible.sh")
	def addAnsible(self):

		def GetAnsibleInventory():
			data = ""
			for FileName in self.machine.ansible_env:
				if "vars" in FileName:
					FilePath = Path(os.path.join("~/ansible/inventory", FileName))
					data += f'''mkdir -p {FilePath.parent}
echo "{self.encodeB64string(yaml.safe_dump(self.machine.ansible_env[FileName]).replace('"', '').replace("'", ''))}" | base64 -d > ~/ansible/inventory/{FileName}\n\n'''
				else:
					FilePath = Path(os.path.join("~/ansible/inventory", FileName))
					data += f'''mkdir -p {FilePath.parent}
echo "{yaml.safe_dump(self.machine.ansible_env[FileName])}" > ~/ansible/inventory/{FileName}
'''
			return data

		return f'''{self.installer.installAnsible()}

{GetAnsibleInventory()}

sudo chown -R {self.machine.user}:{self.machine.user} /home/{self.machine.user}/ansible/inventory

'''

	# Adds Ansible config file
	@commonScriptWrapper("~/.ansible.cfg")
	def SetAnsibleInventory(self):
		return f'''[defaults]
inventory = /home/{self.machine.user}/ansible/inventory/inv.yml
interpreter_python = /usr/bin/python3
vault_password_file = /tmp/.password
forks = 20
'''

	# Adds Ansible vault password file
	@commonScriptWrapper("/tmp/.password")
	def SetAnsibleVaultPass(self):
		return self.machine.vault.password

	@commonScriptWrapper("~/.bash_aliases")
	def AddBashAliases(self):
		return """alias pull-repo="ansible-playbook ansible/playbooks/environment_setup/pull.yml"
alias setup="ansible-playbook ansible/playbooks/modules/setup_modules.yml"
"""

	# Returns the Ansible ssh configuration file.
	@commonScriptWrapper(f"~/.ssh/config")
	def AnsibleSSHConfig(self):
		return f'''Host 10.0.0.4
  IdentityFile /home/{self.machine.user}/.ssh/cyberlab-jumpbox-ssh-key.pem
  User {self.machine.user}
  StrictHostKeyChecking no

Host {" ".join(subnet.split("/")[0][:-1] + "*" for subnet in self.machine.EnvSubnet)}
  IdentityFile /home/{self.machine.user}/.ssh/{self.machine.privateKey[0].name}
  User {self.machine.user}
  StrictHostKeyChecking no
'''

	# Adds the ansible playbooks
	@commonScriptWrapper("addAnsiblePlaybooks.sh")
	def AddAnsiblePlaybooks(self):
		def GetAllPlaybooks(playbook_path):
			_playbooks = []

			for file in os.listdir(playbook_path):
				playbook_full_path = os.path.join(playbook_path, file)

				if os.path.isdir(playbook_full_path):
					_playbooks.extend(GetAllPlaybooks(playbook_full_path))

				else:
					_playbooks.append(playbook_full_path)

			return _playbooks

		# Only pulls the environment setup playbooks to reduce file size
		#playbooks = GetAllPlaybooks("./ansible/playbooks")

		playbooks = GetAllPlaybooks("./ansible/playbooks/environment_setup")

		AnsiblePlaybooks = {}
		return_text = ""

		for playbook in playbooks:
			with open(playbook, "r") as file:
				AnsiblePlaybooks[playbook.replace("./ansible/playbooks", "playbooks")] = file.read()

		filesToCreate = []
		for filepath in AnsiblePlaybooks:
			if "/".join(filepath.split("/")[:-1]) not in filesToCreate:
				filesToCreate.append("/".join(filepath.split("/")[:-1]))

		for file in filesToCreate:
			return_text += f'''mkdir -p /home/{self.machine.user}/ansible/{file}
'''

		for playbook in AnsiblePlaybooks:
			return_text += f'''
echo "{self.addEscapeCharacter(AnsiblePlaybooks[playbook])}" > /home/{self.machine.user}/ansible/{playbook}
'''

		return_text += f'''
sudo chown -R {self.machine.user}:{self.machine.user} /home/{self.machine.user}/ansible
'''

		return return_text

	@commonScriptWrapper("sops-age-secret.yaml")
	def addAnsible_sop_age_secret(self):
		return self.machine.getSopsAgeSecret()

	# Sets up environment SSH connections
	@commonScriptWrapper("setupSSHConnections.sh")
	def setupEnvSSH(self):
		def GetDeleteScript():
			script = f'''#!/bin/bash

TARGET_USER=$1
JUMP_IP=$2
REGEX_JUMP_IP=$(echo "$JUMP_IP" | sed "s/\./\\./g")
REGEX_ENV_SUBNET="10\.0\.$(echo $JUMP_IP | cut -d. -f4)\.\*.*"
REGEX_ANSIBLE_IP="10\.0\.$(echo $JUMP_IP | cut -d. -f4)\.[0-9][0-9]*"

# Remove the user ip mapping from the cyberlab mapping file
sudo sed -i "/$TARGET_USER $REGEX_JUMP_IP/d" /etc/cyberlab/mappings

# Remove the finger print from ssh known hosts
touch /home/{self.machine.user}/.ssh/known_hosts
sudo sed -i "/$REGEX_JUMP_IP/d" /home/{self.machine.user}/.ssh/known_hosts

# Remove the ssh config, Chat GPT generated this for me.
sudo sed -i "/^Host $REGEX_JUMP_IP\$/,/^Host /''' + '{ /^Host $REGEX_JUMP_IP\$/d; /^Host /!d }"' + f''' /home/{self.machine.user}/.ssh/config
sudo sed -i "/^Host $REGEX_ENV_SUBNET\$/,/^Host /''' + '{ /^Host $REGEX_ENV_SUBNET\$/d; /^Host /!d }"' + f''' /home/{self.machine.user}/.ssh/config
sudo sed -i "/^Host $REGEX_ANSIBLE_IP\$/,/^Host /''' + '{ /^Host $REGEX_ANSIBLE_IP\$/d; /^Host /!d }"' + f''' /home/{self.machine.user}/.ssh/config

# If this GitHub user has another active deployment, keep the shared jumpbox user and VPN peer.
if grep -q "^$TARGET_USER " /etc/cyberlab/mappings; then
	exit 0
fi

# Remove the shared user VPN peer when this was their last active deployment.
if [ -n "$TARGET_USER" ]; then
	sudo rm -f /etc/cyberlab/wireguard/fragments/10-$TARGET_USER.conf
	sudo /usr/local/bin/cyberlab-reload-wireguard.sh || true
fi

# Terminate any open ssh connections to the user
sudo pkill -u "$TARGET_USER" || true

# Wait for all processes to be killed
for i in {"{1..10}"}; do pgrep -u "$TARGET_USER" >/dev/null 2>&1 || break; sleep 1; done

# If they are not killed try again but better
pgrep -u "$TARGET_USER" >/dev/null 2>&1 && sudo pkill -9 -u "$TARGET_USER" 2>/dev/null || true
sleep 2

# Remove the user and their home directory
if getent passwd "$TARGET_USER" > /dev/null 2>&1; then
	sudo userdel -r "$TARGET_USER"
fi

'''
			return script

		def VNCBashSub():
			return "{VNC_PORT#'\\''VNC:'\\''}"

		return f'''echo "
Match User cyberlab-*
    ForceCommand /usr/local/bin/cyberlab-user.sh
    PermitTTY yes
    AllowTcpForwarding yes
" >> /etc/ssh/sshd_config

sudo systemctl reload sshd

echo '{GetDeleteScript()}' > /home/{self.machine.user}/delete.sh
sudo chmod +x /home/{self.machine.user}/delete.sh

echo '#!/bin/bash
set -euo pipefail

ENV_NAME="$USER"

MAPPING_FILE="/etc/cyberlab/mappings"

if ! grep -q "^$ENV_NAME " "$MAPPING_FILE"; then
    echo "Unknown environment: $ENV_NAME"
    exit 1
fi

read _ JUMPBOX_IP JUMPBOX_USER JUMPBOX_KEY VNC_PORT <<<"$(grep "^$ENV_NAME " "$MAPPING_FILE")"

if [[ $JUMPBOX_USER == "50"* ]]; then
	temp=$VNC_PORT
	VNC_PORT=$JUMPBOX_USER
	JUMPBOX_USER=$JUMPBOX_KEY
	JUMPBOX_KEY=$temp
fi

VNC_ARG="50000:localhost:5901"
if [[ $VNC_PORT == "VNC:5"* ]]; then
    VNC_ARG="${VNCBashSub()}:localhost:5901"
fi

exec ssh -o StrictHostKeyChecking=no -i "$JUMPBOX_KEY" -L "$VNC_ARG" "$JUMPBOX_USER@$JUMPBOX_IP"\
' > /usr/local/bin/cyberlab-user.sh

sudo chmod +x /usr/local/bin/cyberlab-user.sh

sudo mkdir /etc/cyberlab/
sudo touch /etc/cyberlab/mappings
sudo chmod 644 /etc/cyberlab/mappings
'''

	# Sets up the right python version on Ubuntu machines to use ansible
	@commonScriptWrapper("SetupPython.sh")
	def setupPython(self):
		return self.installer.installPython()


class windowsScripts(instanceScripts):
	def CreateScript(self):
		self.script = "<powershell>\n"
		self.script += "Set-Service -Name sshd -StartupType 'Automatic'\n"
		self.script += "Start-Service sshd\n"
		self.script += 'New-NetFirewallRule -Name sshd -DisplayName "Allow SSH" -Enabled True -Direction Inbound -Protocol TCP -Action Allow -LocalPort 22\n'
		self.script += """
$shellParams = @{
    Path         = 'HKLM:\\SOFTWARE\\OpenSSH'
    Name         = 'DefaultShell'
    Value        = 'C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe'
    PropertyType = 'String'
    Force        = $true
}
New-ItemProperty @shellParams
        """
		self.script += '$Password = ConvertTo-SecureString "password" -AsPlainText -Force\n'
		self.script += 'net user Administrator p@ssw0rd\n'
		self.script += f'New-Item -Path \\ProgramData\\ssh\\administrators_authorized_keys -ItemType "File" -value "{self.machine.publicKey}"\n'
		self.script += f"""$text = @"
{self.installer.installPython()}
"@
$text | Set-Content -Path "C:\\install_python.ps1"
"""
		self.script += f"""$text = @"
{self.installer.installFirefox()}
"@
$text | Set-Content -Path "C:\\install_firefox.ps1"
"""
		self.script += "Restart-Computer"
		self.script += "\n</powershell>"

# Class creates the script for a router.
class routerScripts(instanceScripts):

	def CreateScript(self):
		self.addIPForward()
		self.addIPv4Routes()
		self.symLinkCloudScrips()

# Class creates the script for a jump box.
class jumpboxScripts(instanceScripts):

	def CreateScript(self):
		self.addIPForward()
		self.addIPMasquerade()
		self.addIPv4Routes()
		self.addSSHPrivateKey()
		self.addFirefox()
		self.createLocalFile(self.addVNC, addBashShebang=True)
		self.addCommands([Command(f"chown {self.machine.user}:{self.machine.user} /home/{self.machine.user}/SetupVNC.sh"),
						  Command(f"bash /home/{self.machine.user}/SetupVNC.sh", user=self.machine.user, background=True)
						  ])

# Class creates the script for instances with an Unknown Role
class BasicConfigurationScripts(instanceScripts):

	def CreateScript(self):
		self.addIPForward()
		self.addIPv4Routes()
		self.addCommands(Commands=[Command(f"touch /home/{self.machine.user}/NO-ROLE-DEFINED", user=self.machine.user)])
		self.symLinkCloudScrips()

# Class creates the script for the main jump box in the AWS test environment
class MainJumpboxScripts(instanceScripts):

	def CreateScript(self):
		self.addIPForward()
		self.addIPMasquerade()
		self.addIPv4Routes()
		self.setupEnvSSH()
		self.symLinkCloudScrips()

# Class creates the script for the main jump box in the AWS test environment
class EnvJumpboxScripts(instanceScripts):

	def CreateScript(self):
		self.addIPForward()
		self.addIPMasquerade()
		self.addIPv4Routes()
		self.addFirefox()
		# VNC has been removed by default. To enable it uncomment this and change the password on line #264
		# self.createLocalFile(self.addVNC, addBashShebang=True)
		# self.addCommands(Commands=[Command(f"chown {self.machine.user}:{self.machine.user} /home/{self.machine.user}/SetupVNC.sh"),
		# 						   Command(f"bash /home/{self.machine.user}/SetupVNC.sh", user=self.machine.user, background=True)
		# 						   ])
		self.symLinkCloudScrips()

# Class creates the scripts for the cross-deployment router
class CrossDeploymentRouterScripts(instanceScripts):
	
	def CreateScript(self):
		self.addIPForward()
		self.symLinkCloudScrips()


# Class creates the script for an Ansible machine
class AnsibleScripts(instanceScripts):

	def CreateScript(self):
		self.addIPForward()
		self.addIPv4Routes()
		self.addSSHPrivateKey()
		self.createLocalFile(self.addAnsible, addBashShebang=True)
		self.createLocalFile(self.addAnsible_sop_age_secret)
		self.createLocalFile(self.SetAnsibleInventory)
		self.createLocalFile(self.SetAnsibleVaultPass)
		self.createLocalFile(self.AddBashAliases)
		self.AddAnsiblePlaybooks()
		self.symLinkCloudScrips()

		# EnvSubnet is a list of /24s (a deployment can span several), so add a route for each.
		RouteRetries = "\n   ".join(f"ssh -i  /home/{self.machine.user}/.ssh/cyberlab-jumpbox-admin-key.pem ubuntu@10.0.0.4 'sudo ip route replace {subnet} via {self.machine.jumpboxip}'" for subnet in self.machine.EnvSubnet)

		b = f'''counter=0
until ping -c1 -W1 1.1.1.1 > /dev/null 2>&1; do
  sleep 2
  if (( $counter == 0 )); then
    echo 'Adding route to this subnet'
    {RouteRetries}
  elif (( $counter == 10 )); then
    ssh -i /home/{self.machine.user}/.ssh/cyberlab-jumpbox-admin-key.pem ubuntu@10.0.0.4 'touch ~/EnvReady'
    break
 fi
 counter=$((counter + 1))
done
'''

		commands = [Command(f"chown -R {self.machine.user}:{self.machine.user} /home/{self.machine.user}/.ssh"),
					Command(b),
					Command(f"apt update; apt install python3-pip -y"),
					Command(f"bash /home/{self.machine.user}/addAnsible.sh", user=self.machine.user),
					Command(f"ansible-playbook /home/{self.machine.user}/ansible/playbooks/environment_setup/setup.yml", user=self.machine.user),
					Command(f"mkdir -p /home/{self.machine.user}/ansible/done", user=self.machine.user),
					Command(f"mkdir -p /home/{self.machine.user}/ansible/logs", user=self.machine.user),
					]
		new_commands = self.AddPlaybookCommands()
		commands += new_commands

		self.addCommands(Commands=commands)

	def AddPlaybookCommands(self):
		commands = []
		playbook_path = f"/home/{self.machine.user}/ansible/playbooks"

		if self.machine.ansible_env["inv.yml"]["jumpboxes"]["hosts"]["main_jumpbox"].get("vpn"):
			commands.append(Command(
				f"ansible-playbook {playbook_path}/networking/wireguard_install.yml",
				user=self.machine.user,
				log_file_name="wireguard_install",
			))
			commands.append(Command(
				f"ansible-playbook {playbook_path}/networking/wireguard_setup.yml",
				user=self.machine.user,
				log_file_name="wireguard_setup",
			))

		commands.append(Command(
			f"ansible-playbook {playbook_path}/environment_setup/finalize_env.yml",
			user=self.machine.user,
			log_file_name="finalize_env",
		))

		commands.append(Command(f"ansible-playbook {playbook_path}/networking/BGP.yml", user=self.machine.user, log_file_name="BGP_networking"))
		if self.machine.ansible_env["inv.yml"]["ansible"]["hosts"]["ansible_machine"].get("cross_deployment", False):
			commands.append(Command(f"ansible-playbook {playbook_path}/networking/cross_deployment_router.yml", user=self.machine.user, log_file_name="cross-deployment-router"))
		
		commands.append(Command(f"ansible-playbook {playbook_path}/modules/setup_modules.yml", user=self.machine.user, log_file_name="module-setup"))
		return commands
