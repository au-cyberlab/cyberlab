import abc


# completely an abstract class to define what we can install which is then subclassed for the specific OS type.
class libraryInstaller(abc.ABC):

	@abc.abstractmethod
	def installIPTables(self):
		raise NotImplementedError

	@abc.abstractmethod
	def installTigerVNC(self):
		raise NotImplementedError

	@abc.abstractmethod
	def installFirefox(self):
		raise NotImplementedError

	@abc.abstractmethod
	def installAnsible(self):
		raise NotImplementedError

	@abc.abstractmethod
	def installUnzip(self):
		raise NotImplementedError

	@abc.abstractmethod
	def installPython(self):
		raise NotImplementedError


# Class for installing libraries on an Amazon2 instance
class Amazon2Installer(libraryInstaller):
	def installIPTables(self):
		return "sudo yum install -y iptables-services"

	def installTigerVNC(self):
		return '''sudo amazon-linux-extras install mate-desktop1.x -y
sudo yum install tigervnc-server -y'''

	def installFirefox(self):
		return '''sudo yum install firefox mesa-dri-drivers mesa-libGL -y
sudo amazon-linux-extras install firefox -y'''

	def installAnsible(self):
		return '''sudo yum install python3 python3-pip -y
pip3 install ansible
'''

	def installUnzip(self):
		return ""

	def installPython(self):
		return ""

# Class for installing libraries on an Ubuntu instance
class AptInstaller(libraryInstaller):
	def installIPTables(self):
		return "sudo apt-get install iptables -y"

	def installTigerVNC(self):
		return "sudo apt-get install tigervnc-standalone-server -y"

	def installFirefox(self):
		return "sudo apt-get install firefox -y"

	def installAnsible(self):
		return '''sudo apt-get install python3 python3-pip -y
pip3 install ansible
'''

	def installUnzip(self):
		return """until sudo apt-get update; do
	echo "Failed to update cache, retrying in 5 seconds"
	sleep 5
done
sudo apt-get install -y unzip
"""

	def installPython(self):
		return '''
sudo add-apt-repository ppa:deadsnakes/ppa -y
sudo apt-get install python3.9 -y

sudo update-alternatives --install /usr/bin/python3 python3 /usr/bin/python3.9 1
sudo update-alternatives --set python3 /usr/bin/python3.9
'''

class YumInstaller(libraryInstaller):
	def installIPTables(self):
		return """sudo yum install -y iptables-services
sudo systemctl disable firewalld
sudo systemctl stop firewalld
"""

	def installTigerVNC(self):
		return "sudo yum install -y tigervnc-server"

	def installFirefox(self):
		return "sudo yum install -y firefox"

	def installAnsible(self):
		return """sudo yum install -y python3 python3-pip
pip3 install ansible
"""

	def installUnzip(self):
		return "sudo yum install -y unzip"

	def installPython(self):
		return """sudo yum install python3.12"""

class DnfInstaller(libraryInstaller):
	def installIPTables(self):
		return """sudo dnf install -y iptables-services
sudo systemctl disable firewalld
sudo systemctl stop firewalld
"""

	def installTigerVNC(self):
		return "sudo dnf install -y tigervnc-server"

	def installFirefox(self):
		return "sudo dnf install -y firefox"

	def installAnsible(self):
		return """sudo dnf install -y python3 python3-pip
   pip3 install ansible
   """

	def installUnzip(self):
		return "sudo dnf install -y unzip"

	def installPython(self):
		return ""

class ZypperInstaller(libraryInstaller):
	def installIPTables(self):
		return ""

	def installTigerVNC(self):
		return "sudo zypper install tigervnc tigervnc-vncviewer -y"

	def installFirefox(self):
		return "sudo zypper install MozillaFirefox -y"

	def installAnsible(self):
		return """sudo zypper install python3 python3-pip -y
pip3 install ansible"""

	def installUnzip(self):
		return """
rm /etc/SUSEConnect
rm -f /etc/zypp/{repos,services,credentials}.d/*
rm -f /usr/lib/zypp/plugins/services/*
sed -i '/^# Added by SMT reg/,+1d' /etc/hosts
/usr/sbin/registercloudguest --force-new
sudo zypper ref
sudo zypper install -y unzip
"""

	def installPython(self):
		return "sudo zypper install python3 -y"

class WindowsInstaller(libraryInstaller):
	def installIPTables(self):
		return """
Set-NetIPInterface -Forwarding Enabled
reg add HKLM\\SYSTEM\\CurrentControlSet\\Services\\Tcpip\\Parameters /v IPEnableRouter /D 1 /f

"""

	def installTigerVNC(self):
		return ""

	def installFirefox(self):
		return """
`$installerPath = "$env:TEMP\\firefox.exe"
`$url = "https://download.mozilla.org/?product=firefox-latest&os=win64&lang=en-US"
Invoke-WebRequest -Uri `$url -OutFile `$installerPath -UseBasicParsing
Start-Process -FilePath `$installerPath -ArgumentList "/S"
Remove-Item -Force `$installerPath
"""

	def installAnsible(self):
		return ""

	def installUnzip(self):
		return ""

	def installPython(self):
		return """
`$url = "https://www.python.org/ftp/python/3.13.0/python-3.13.0-amd64.exe"
`$installerPath = "$env:TEMP\\python-installer.exe"
Invoke-WebRequest -Uri `$url -OutFile `$installerPath
Start-Process -FilePath `$installerPath -ArgumentList "/quiet InstallAllUsers=1 PrependPath=1 Include_test=0" -Wait
Remove-Item `$installerPath
"""
