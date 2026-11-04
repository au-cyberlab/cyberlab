import base64
import ipaddress
import math
import os
import random
import string
import subprocess
import sys

import yaml


def generate_keypair(count=1):
	keys = []
	for i in range(count):
		privkey = subprocess.check_output("wg genkey", shell=True).decode("utf-8").strip()
		pubkey = subprocess.check_output(f"echo '{privkey}' | wg pubkey", shell=True).decode("utf-8").strip()
		keys.append({
			"private_key": privkey,
			"public_key": pubkey,
			"ip": "",
			"allowed": [],
			"password": ""
		})

	return keys

def use_subnet(last_cidr, num=0):
	min_size = 32-math.ceil(math.log2(num + 2)) # get subnet cidr
	network = ipaddress.ip_network("100.64.128.0/17", strict=False)
	# loop until overlap, then take the first after overlap
	counter = 0
	for subnet in network.subnets(new_prefix=min_size):
		if (counter == 1 and not last_cidr.overlaps(subnet)):
			return subnet
		if (last_cidr.overlaps(subnet)):
			counter += 1
	return list(network.subnets(new_prefix=min_size))[0]

def next_ip(cidr, num=0):
	netaddr = cidr.network_address
	subnets = cidr.subnets(new_prefix=32)
	count = 0
	for subnet in subnets:
		if (netaddr in subnet):
			continue
		if (count == num):
			return subnet
		count += 1
	# calculate the next IP

def generate_password(length=16):
	chars = string.ascii_letters + string.digits

	return "".join(random.choice(chars) for _ in range(length))
	# generate a password

if __name__ == "__main__":
	# r = redis.Redis(host="localhost", port=6379, decode_responses=True)
	output = {}
	subnet = ""
	with open ("config.yml", "r+") as stream:
		config = yaml.safe_load(stream)
	arguments = sys.argv[1:]
	if len(arguments) == 0:
		sys.exit("Expected arguments")
	else:
		count = 10
		password = generate_password()
		key_base = "wireguard-keys:"
		try:
			count = int(arguments[0])
		except ValueError:
			print("Argument provided was not an integer")
			sys.exit(1)
		keys = generate_keypair(count)
		subnet = use_subnet(ipaddress.ip_network(arguments[1]), num=count) # determine the subnet to use
        allowed_subnets = [arguments[2]]
        for name in config.get("allowed", []):
            with open(name, "r") as f:
                allowed_subnets.append(f.readline().replace("\n", ""))
                
		for i in range(len(keys)):
			keys[i]["ip"] = str(next_ip(subnet, i))
			keys[i]["password"] = password
			keys[i]["allowed"].extend(allowed_subnets)
			keys[i]["retrieved"] = False
			# r.hset(key_base + str(i), mapping=keys[i])
			with open(f"../wireguard-confs/wg-{config['name']}-{i}.conf", "w+") as f:
				f.write(f"[Peer]\nPublicKey={keys[i]['public_key']}\nAllowedIPs={keys[i]['ip']}\n")
			with open(f"../wireguard-users/peer-{config['name']}-{i}.conf", "w+") as f:
				f.write(f"""# WireGuard VPN Client Config for CyberLab
# Generated for peer: {config['name']}-peer-{i}

[Interface]
Address = {keys[i]['ip']}
PrivateKey = {keys[i]['private_key']}
DNS = {os.environ.get('DNS', '')}

[Peer]
PublicKey = {os.environ.get('PUB_KEY', '')}
Endpoint = {os.environ.get('PUB_IP', '')}:51820
AllowedIPs = {", ".join(keys[i]["allowed"])}
PersistentKeepalive = 25""")
		with open("password.txt", "w+") as f:
			f.write(password)
		with open("last_subnet", "w+") as f:
			f.write(str(subnet))
		with open(f"{config['name']}", "w+") as f:
			f.write(str(arguments[2]))
		with open("test.yml", "w+") as f:
			yaml.safe_dump(keys, f)
