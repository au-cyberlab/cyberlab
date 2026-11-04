"""Connection descriptions shared by networking consumers, independent of machine role.

The first adapter inspects existing native IPv4 attachments. It does not create
interfaces or own routing, NAT, OSPF, or shared-VM lifecycle.
"""

from ipaddress import IPv4Address, IPv4Network
import re

# The cross-deployment router's inventory name and address. GetVPCData creates its ENI and
# ParseConfig and the probe inventory refer to it, so both read these.
CROSS_DEPLOYMENT_ROUTER_HOST = "cross_deployment_router"
CROSS_DEPLOYMENT_ROUTER_ADDRESS = "10.0.0.5"

NAME_PATTERN = r"[a-zA-Z0-9_-]{1,64}"
# The group name becomes a Linux VRF device name on the cross-deployment router, which
# allows at most 15 characters.
GROUP_PATTERN = r"[a-zA-Z0-9_-]{1,15}"
DEFAULT_TUNNEL_POOL = "100.65.0.0/16"
# Tunnel types the cross-deployment router can build; files/cross_deployment_tunnels.py
# has a builder for each.
TUNNEL_TRANSPORTS = ("gre",)
# The VPC and the WireGuard client pool; tunnel addresses must not overlap them.
RESERVED_NETWORKS = [IPv4Network("10.0.0.0/16"), IPv4Network("100.64.0.0/16")]


def check_fields(item, required, optional, what):
    if not isinstance(item, dict):
        raise ValueError(f"{what} must be a mapping")

    missing = sorted(set(required) - item.keys())
    if missing:
        raise ValueError(f"{what} is missing {', '.join(missing)}")

    unknown = sorted(item.keys() - set(required) - set(optional))
    if unknown:
        raise ValueError(f"{what} has unknown fields: {', '.join(unknown)}")


def cross_deployment_settings(config):
    """Return None when the feature is off, else the validated settings.

    Turning it on takes both `enabled: true` and a named group, so leaving a
    field out never connects a deployment to anything.
    """
    networking = config.get("networking", {})
    if not isinstance(networking, dict):
        raise ValueError("networking must be a mapping")

    setting = networking.get("cross_deployment")
    if setting is None or setting is False:
        return None

    check_fields(setting, ["enabled"], ["group", "tunnel_pool", "transport"], "networking.cross_deployment")
    if not isinstance(setting["enabled"], bool):
        raise ValueError("networking.cross_deployment.enabled must be true or false")

    if not setting["enabled"]:
        return None

    group = setting.get("group", "default_1")
    if not isinstance(group, str) or not re.fullmatch(GROUP_PATTERN, group):
        raise ValueError("networking.cross_deployment.group must name a group using 1-15 letters, digits, underscores or hyphens")

    pool = setting.get("tunnel_pool", DEFAULT_TUNNEL_POOL)
    try:
        network = IPv4Network(pool)
    except (TypeError, ValueError):
        raise ValueError("networking.cross_deployment.tunnel_pool must be an IPv4 network such as 100.65.0.0/16")

    if network.prefixlen > 31 or any(network.overlaps(reserved) for reserved in RESERVED_NETWORKS):
        raise ValueError("networking.cross_deployment.tunnel_pool must hold at least one /31 and stay outside 10.0.0.0/16 and 100.64.0.0/16")

    transport = setting.get("transport", TUNNEL_TRANSPORTS[0])
    if transport not in TUNNEL_TRANSPORTS:
        raise ValueError(f"networking.cross_deployment.transport must be one of: {', '.join(TUNNEL_TRANSPORTS)}")
    return {"group": group, "tunnel_pool": str(network), "transport": transport}


# Third octets the deployer hands to deployments (ParseConfig.NextFreeOctet);
# 0-5 are the admin range.
FIRST_ENV_OCTET = 6
ENV_OCTET_LIMIT = 255


def default_dns_name(env_octet):
    """A deployment's DNS label for other members, e.g. d9 for 10.0.9.0/24.

    Two live deployments in one VPC never share an octet, so it is unique
    without a registry. It can change if the deployment is redeployed onto a
    different octet. A manually chosen name would replace this.
    """
    return f"d{int(env_octet)}"


def deployment_dns_names():
    """Every name default_dns_name can produce. Each member's DNS forwards all of
    them except its own to the cross-deployment router, so nothing changes when
    deployments join or leave."""
    return [default_dns_name(octet) for octet in range(FIRST_ENV_OCTET, ENV_OCTET_LIMIT)]


def cross_deployment_enabled(config):
    return cross_deployment_settings(config) is not None


def native_endpoint(endpoint):
    check_fields(endpoint, ["host", "interface", "address"], ["routing_table"], "Native endpoint")
    if not isinstance(endpoint["interface"], str) or not re.fullmatch(r"[a-zA-Z0-9_.-]{1,15}", endpoint["interface"]):
        raise ValueError("Endpoint interface must be an explicit Linux interface name")

    address = IPv4Address(endpoint["address"])
    if address.is_unspecified or address.is_multicast or address.is_loopback:
        raise ValueError("Native endpoint requires a unicast attachment address")

    if endpoint.get("routing_table", "main") != "main":
        raise ValueError("Native inspection currently supports only the host main routing context")

    return {"interface": endpoint["interface"], "address": str(address)}


def native_probes(endpoints):
    local, peer = (native_endpoint(endpoint) for endpoint in endpoints)
    if local["address"] == peer["address"]:
        raise ValueError("Native inspection requires two distinct addresses")

    def probe(source, target):
        return {"interface": source["interface"], "local_address": source["address"],
                "peer_address": target["address"], "routing_table": "main"}
    return probe(local, peer), probe(peer, local)


# Each probe transport validates its own endpoint fields and returns the probe
# fields for both directions. inspect_connections.yml has a matching task file
# per key. Tunnels between members are a separate list, TUNNEL_TRANSPORTS.
PROBE_TRANSPORTS = {"native": native_probes}


def connection_probes(connections):
    """Validate endpoint pairs and produce both directions for Ansible inventory.

    Endpoints reference inventory hosts. This accepts jumpboxes, edge routers,
    and other supported Linux hosts equally.
    """
    probes = {}
    ids = set()
    for connection in connections:
        check_fields(connection, ["id", "transport", "endpoints"], [], "Connection")
        connection_id = connection["id"]
        if not isinstance(connection_id, str) or not re.fullmatch(NAME_PATTERN, connection_id):
            raise ValueError("Connection IDs must contain 1-64 letters, digits, underscores or hyphens")

        if connection_id in ids:
            raise ValueError(f"Duplicate connection ID: {connection_id}")

        ids.add(connection_id)
        transport = connection["transport"]
        if transport not in PROBE_TRANSPORTS:
            raise ValueError(f"Unsupported transport {transport!r}; supported: {', '.join(PROBE_TRANSPORTS)}")

        endpoints = connection["endpoints"]
        if not isinstance(endpoints, list) or len(endpoints) != 2:
            raise ValueError("A connection requires exactly two endpoints")

        for endpoint in endpoints:
            host = endpoint.get("host") if isinstance(endpoint, dict) else None
            if not isinstance(host, str) or not re.fullmatch(r"[a-zA-Z0-9_-]+", host):
                raise ValueError("Endpoint host must be an inventory host reference")

        if endpoints[0]["host"] == endpoints[1]["host"]:
            raise ValueError("A connection requires two distinct hosts")

        forward, backward = PROBE_TRANSPORTS[transport](endpoints)
        for local, peer, fields in ((endpoints[0], endpoints[1], forward), (endpoints[1], endpoints[0], backward)):
            probes.setdefault(local["host"], []).append(
                {"id": connection_id, "transport": transport, "peer_host": peer["host"], **fields})

    return probes
