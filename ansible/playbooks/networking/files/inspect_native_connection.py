#!/usr/bin/env python3
"""Read-only native IPv4 attachment probe. No route/firewall/FRR changes."""

import argparse
from ipaddress import IPv4Address
import json
import re
import subprocess
import sys


def run(argv):
    try:
        result = subprocess.run(argv, capture_output=True, text=True, timeout=15)
        return {"rc": result.returncode, "stdout": result.stdout.strip(), "stderr": result.stderr.strip()}
    except (OSError, subprocess.TimeoutExpired) as error:
        return {"rc": 1, "stdout": "", "stderr": str(error)}


def route_facts(interfaces, routes, interface, local_address, peer_address):
    attachment = next((item for item in interfaces if item["ifname"] == interface), None)
    if attachment is None or not any(
        address.get("local") == local_address for address in attachment.get("addr_info", [])
    ):
        raise ValueError("Requested source address is not assigned to the requested interface")
    if len(routes) != 1 or routes[0].get("dev") != interface:
        raise ValueError("Selected route does not use the requested interface")
    route = routes[0]
    if route.get("table", "main") not in ("main", 254):
        raise ValueError("Selected route uses an unsupported routing table")
    return {
        "transport": "native", "link_layer": "l3",
        "interface": interface, "local_address": local_address,
        "peer_address": peer_address, "mtu": attachment["mtu"],
        "routing_table": "main", "route": route,
        "next_hop": route.get("gateway", peer_address),
        "directly_connected": "gateway" not in route,
        # Successful unicast does not establish NBMA/OSPF support or isolation.
        "verified_capabilities": ["ipv4_unicast"],
    }


def inspect(interface, local_address, peer_address):
    diagnostics = {
        "interfaces": run(["ip", "-j", "address", "show", "dev", interface]),
        "selected_route": run(["ip", "-j", "route", "get", peer_address, "from", local_address]),
        "routes": run(["ip", "-j", "route", "show", "table", "all"]),
        "rules": run(["ip", "-j", "rule", "show"]),
        "nat_rules": run(["iptables", "-t", "nat", "-S"]),
        "forwarding": run(["sysctl", "-n", "net.ipv4.ip_forward"]),
    }
    report = {"diagnostics": diagnostics, "success": False}
    try:
        for name, result in diagnostics.items():
            if result["rc"] != 0:
                raise ValueError(f"Unable to collect {name}: {result['stderr']}")
        report.update(route_facts(
            json.loads(diagnostics["interfaces"]["stdout"]),
            json.loads(diagnostics["selected_route"]["stdout"]),
            interface, local_address, peer_address,
        ))
        diagnostics["ping"] = run(["ping", "-n", "-c", "3", "-W", "2", "-I", local_address, peer_address])
        report["success"] = diagnostics["ping"]["rc"] == 0
        if not report["success"]:
            report["verified_capabilities"] = []
            report["error"] = "Peer did not answer source-bound ICMP probes"
    except (ValueError, KeyError, TypeError) as error:
        report["error"] = str(error)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--interface", required=True)
    parser.add_argument("--local-address", required=True, type=IPv4Address)
    parser.add_argument("--peer-address", required=True, type=IPv4Address)
    args = parser.parse_args()
    if not re.fullmatch(r"[a-zA-Z0-9_.-]{1,15}", args.interface):
        parser.error("Invalid Linux interface name")
    if args.local_address == args.peer_address:
        parser.error("The peer must differ from the local address")
    report = inspect(args.interface, str(args.local_address), str(args.peer_address))
    print(json.dumps(report, indent=2))
    return 0 if report["success"] else 1


if __name__ == "__main__":
    sys.exit(main())
