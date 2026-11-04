#!/usr/bin/env python3
"""Tunnels, per-group VRFs and per-group DNS for cross-deployment networking.

The cross-deployment router keeps a registry of groups (one VRF and routing table each)
and member jumpboxes (one point-to-point tunnel and /31 each, plus the member's
DNS name and server). cross_deployment_router.yml runs `join` on the router and
`set-member` on the jumpbox; `apply` builds the links and DNS from the saved
state and also runs at boot from cross-deployment-tunnels.service.
"""

import argparse
import fcntl
from ipaddress import IPv4Network
import json
import os
import subprocess
import sys

# Every deployment's controller installs this file on the one cross-deployment router,
# so cross_deployment_router.yml only replaces an installed copy with a newer VERSION.
# Raise it whenever the file changes, and keep older command-line calls working.
VERSION = 6

STATE_DIR = "/etc/cyberlab/cross-deployment"
REGISTRY = os.path.join(STATE_DIR, "registry.json")
MEMBER = os.path.join(STATE_DIR, "member.json")
DNS_DIR = os.path.join(STATE_DIR, "dns")
COREDNS = "/usr/bin/coredns"
FIRST_TABLE = 1001
MEMBER_TUNNEL = "xd-router"
DEFAULT_TRANSPORT = "gre"


def create_gre(ip, name, local, remote):
    ip(["ip", "link", "add", name, "type", "gre", "local", local, "remote", remote, "ttl", "255"])


# Each transport builds a point-to-point link between two addresses; the VRF
# and OSPF setup on top is the same for all of them. "kind" is the link type
# `ip -d link` reports, used to recognise links this helper made.
TRANSPORTS = {"gre": {"kind": "gre", "create": create_gre}}


def transport_for(name):
    if name not in TRANSPORTS:
        raise ValueError(f"Unsupported tunnel transport {name!r}; supported: {', '.join(TRANSPORTS)}")
    return TRANSPORTS[name]


def join(registry, group, member, pool, transport=DEFAULT_TRANSPORT, dns_name=None, dns_server=None):
    transport_for(transport)
    registry = {"pool": registry.get("pool") or pool, "groups": dict(registry.get("groups", {})),
                "members": dict(registry.get("members", {}))}
    if registry["pool"] != pool:
        raise ValueError(f"Tunnel pool is {registry['pool']}; it cannot change while members exist")
    current = registry["members"].get(member)
    if current and current["group"] == group and current.get("transport", DEFAULT_TRANSPORT) == transport:
        registry["members"][member] = dict(current, dns_name=dns_name, dns_server=dns_server)
        return registry, entry_for(registry, member)
    if current:
        registry, _ = leave(registry, member)
        registry["pool"] = pool

    if group not in registry["groups"]:
        used = {details["table"] for details in registry["groups"].values()}
        registry["groups"][group] = {"table": next(t for t in range(FIRST_TABLE, FIRST_TABLE + len(used) + 1) if t not in used)}

    used = {details["index"] for details in registry["members"].values()}
    index = next(i for i in range(len(used) + 1) if i not in used)
    pairs = IPv4Network(pool).subnets(new_prefix=31)
    pair = next((p for i, p in enumerate(pairs) if i == index), None)
    if pair is None:
        raise ValueError(f"No free tunnel addresses left in {pool}")
    registry["members"][member] = {"group": group, "index": index, "transport": transport,
                                   "router_address": str(pair[0]), "member_address": str(pair[1]),
                                   "dns_name": dns_name, "dns_server": dns_server}
    return registry, entry_for(registry, member)


def entry_for(registry, member):
    details = registry["members"][member]
    return {"group": details["group"], "table": registry["groups"][details["group"]]["table"],
            "tunnel": f"xd{details['index']}", "transport": details.get("transport", DEFAULT_TRANSPORT),
            "router_address": details["router_address"], "dns_name": details.get("dns_name"),
            "member_address": details["member_address"]}


def leave(registry, member):
    registry = {"pool": registry.get("pool"), "groups": dict(registry.get("groups", {})),
                "members": dict(registry.get("members", {}))}
    details = registry["members"].pop(member, None)
    if details is None:
        return registry, {"removed": False, "group": None, "group_empty": False}
    group = details["group"]
    group_empty = not any(other["group"] == group for other in registry["members"].values())
    if group_empty:
        registry["groups"].pop(group, None)
    if not registry["members"]:
        registry["pool"] = None
    return registry, {"removed": True, "group": group, "group_empty": group_empty}


def run(argv):
    result = subprocess.run(argv, capture_output=True, text=True, check=True)
    return json.loads(result.stdout) if argv[:2] == ["ip", "-j"] else None


def links(ip):
    return {link["ifname"]: link.get("linkinfo", {}).get("info_kind", "") for link in ip(["ip", "-j", "-d", "link", "show"])}


def ensure_tunnel(ip, existing, transport, name, local, remote, address):
    builder = transport_for(transport)
    if name not in existing:
        builder["create"](ip, name, local, remote)
    elif existing[name] != builder["kind"]:
        raise ValueError(f"{name} exists and is not a {transport} tunnel")
    ip(["ip", "addr", "replace", f"{address}/31", "dev", name])


def apply_router(registry, router_address, ip=run):
    existing = links(ip)
    for group, details in registry.get("groups", {}).items():
        if group not in existing:
            ip(["ip", "link", "add", group, "type", "vrf", "table", str(details["table"])])
        elif existing[group] != "vrf":
            raise ValueError(f"Group name {group} is already an interface that is not a VRF")
        ip(["ip", "link", "set", group, "up"])
        # Without this, a destination missing from the group's table falls
        # through to the main table and leaves the VRF.
        ip(["ip", "route", "replace", "unreachable", "default", "metric", "4278198272", "vrf", group])
    wanted = set()
    for member in registry.get("members", {}):
        entry = entry_for(registry, member)
        wanted.add(entry["tunnel"])
        ensure_tunnel(ip, existing, entry["transport"], entry["tunnel"], router_address, member, entry["router_address"])
        ip(["ip", "link", "set", entry["tunnel"], "master", entry["group"]])
        ip(["ip", "link", "set", entry["tunnel"], "up"])
    kinds = {builder["kind"] for builder in TRANSPORTS.values()}
    for name, kind in existing.items():
        if kind in kinds and name.startswith("xd") and name[2:].isdigit() and name not in wanted:
            ip(["ip", "link", "del", name])


def group_corefile(registry, group):
    """CoreDNS config for one group: each member's names go to that member's DNS
    server, and any other .lab name gets NXDOMAIN, so groups never see each other."""
    blocks = []
    for details in sorted(registry.get("members", {}).values(), key=lambda m: m["index"]):
        if details["group"] == group and details.get("dns_name") and details.get("dns_server"):
            blocks.append(f"{details['dns_name']}.lab:53 {{\n    forward . {details['dns_server']}\n}}")
    if not blocks:
        return None
    blocks.append("lab:53 {\n    template ANY ANY {\n        rcode NXDOMAIN\n    }\n}")
    return "\n".join(blocks) + "\n"


def systemctl(argv):
    subprocess.run(argv, check=True)


def apply_dns(registry, directory=DNS_DIR, run_command=systemctl):
    # Each group with DNS gets cross-deployment-dns@<group>, which runs CoreDNS
    # inside the group's VRF, so it only answers that group's tunnels.
    os.makedirs(directory, mode=0o755, exist_ok=True)
    wanted = {}
    for group in registry.get("groups", {}):
        corefile = group_corefile(registry, group)
        if corefile:
            wanted[group] = corefile
    for group, corefile in wanted.items():
        path = os.path.join(directory, f"{group}.Corefile")
        changed = load_text(path) != corefile
        if changed:
            with open(path, "w") as file:
                file.write(corefile)
        run_command(["systemctl", "enable", "--now", f"cross-deployment-dns@{group}"])
        if changed:
            run_command(["systemctl", "restart", f"cross-deployment-dns@{group}"])
    for name in os.listdir(directory):
        group = name.removesuffix(".Corefile")
        if name.endswith(".Corefile") and group not in wanted:
            run_command(["systemctl", "disable", "--now", f"cross-deployment-dns@{group}"])
            os.remove(os.path.join(directory, name))


def refresh_dns(registry):
    if os.path.exists(COREDNS):
        apply_dns(registry)
    else:
        print(f"cross-deployment tunnels: {COREDNS} is not installed, so group DNS was not updated", file=sys.stderr)


def load_text(path):
    try:
        with open(path) as file:
            return file.read()
    except FileNotFoundError:
        return None


def commit(previous, registry, path, ip=run):
    # Build the links first and save only once every command has succeeded, so
    # the registry never lists a link that does not exist. On a failure, undo
    # what this attempt built: a VRF left behind would keep its table while the
    # registry hands that table to the next new group.
    try:
        apply_router(registry, registry["router_address"], ip)
    except Exception:
        apply_router(previous, registry["router_address"], ip)
        existing = links(ip)
        for group in set(registry["groups"]) - set(previous.get("groups", {})):
            if existing.get(group) == "vrf":
                ip(["ip", "link", "del", group])
        raise
    save(path, registry)


def apply_member(state, ip=run):
    existing = links(ip)
    ensure_tunnel(ip, existing, state.get("transport", DEFAULT_TRANSPORT), MEMBER_TUNNEL,
                  state["local"], state["remote"], state["address"])
    ip(["ip", "link", "set", MEMBER_TUNNEL, "up"])


def load(path):
    try:
        with open(path) as file:
            return json.load(file)
    except FileNotFoundError:
        return {}


def save(path, data):
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    with open(path + ".tmp", "w") as file:
        json.dump(data, file, indent=2, sort_keys=True)
    os.replace(path + ".tmp", path)


def locked(function):
    # Two deployments can join at the same time; serialise registry updates.
    os.makedirs(STATE_DIR, mode=0o700, exist_ok=True)
    with open(os.path.join(STATE_DIR, ".lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        return function()


def main():
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    join_args = commands.add_parser("join")
    join_args.add_argument("--group", required=True)
    join_args.add_argument("--member", required=True)
    join_args.add_argument("--pool", required=True)
    join_args.add_argument("--router-address", required=True)
    join_args.add_argument("--transport", default=DEFAULT_TRANSPORT)
    join_args.add_argument("--dns-name")
    join_args.add_argument("--dns-server")
    leave_args = commands.add_parser("leave")
    leave_args.add_argument("--member", required=True)
    member_args = commands.add_parser("set-member")
    for name in ("--local", "--remote", "--address"):
        member_args.add_argument(name, required=True)
    member_args.add_argument("--transport", default=DEFAULT_TRANSPORT)
    member_args.add_argument("--peer", help="router end of the tunnel, read by the DNS module")
    commands.add_parser("apply")
    commands.add_parser("version")
    args = parser.parse_args()

    if args.command == "version":
        print(VERSION)
        return

    if args.command == "join":
        def update():
            # The playbook passes empty strings for a deployment without a DNS lab
            current = load(REGISTRY)
            registry, entry = join(current, args.group, args.member, args.pool, args.transport,
                                   args.dns_name or None, args.dns_server or None)
            registry["router_address"] = args.router_address
            commit(current, registry, REGISTRY)
            refresh_dns(registry)
            return entry
        print(json.dumps(locked(update)))
    
    elif args.command == "leave":
        def update():
            current = load(REGISTRY)
            registry, result = leave(current, args.member)
            registry["router_address"] = current.get("router_address")
            apply_router(registry, registry["router_address"])
            refresh_dns(registry)
            if result["group_empty"]:
                run(["ip", "link", "del", result["group"]])
            save(REGISTRY, registry)
            return result
        print(json.dumps(locked(update)))
    
    elif args.command == "set-member":
        state = {"local": args.local, "remote": args.remote, "address": args.address, "transport": args.transport,
                 "peer": args.peer}
        apply_member(state)
        save(MEMBER, state)
    
    else:
        registry, member = load(REGISTRY), load(MEMBER)
        if registry.get("members"):
            apply_router(registry, registry["router_address"])
            refresh_dns(registry)
        if member:
            apply_member(member)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, subprocess.CalledProcessError) as error:
        print(f"cross-deployment tunnels: {error}", file=sys.stderr)
        sys.exit(1)
