import importlib.util
from pathlib import Path

import pytest


@pytest.fixture
def tunnels():
    path = Path(__file__).parents[2] / "ansible/playbooks/networking/files/cross_deployment_tunnels.py"
    spec = importlib.util.spec_from_file_location("cross_deployment_tunnels", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


POOL = "100.65.0.0/16"


def test_first_member_gets_first_pair_and_table(tunnels):
    registry, entry = tunnels.join({}, "joel", "10.0.0.6", POOL)
    assert entry == {"group": "joel", "table": 1001, "tunnel": "xd0", "transport": "gre",
                     "router_address": "100.65.0.0", "member_address": "100.65.0.1", "dns_name": None}
    assert registry["pool"] == POOL


def test_rejoining_returns_the_same_allocation(tunnels):
    registry, first = tunnels.join({}, "joel", "10.0.0.6", POOL)
    registry, again = tunnels.join(registry, "joel", "10.0.0.6", POOL)
    assert again == first
    assert len(registry["members"]) == 1


def test_groups_get_their_own_table_and_members_their_own_pair(tunnels):
    registry, a = tunnels.join({}, "joel", "10.0.0.6", POOL)
    registry, b = tunnels.join(registry, "bob", "10.0.0.7", POOL)
    registry, c = tunnels.join(registry, "joel", "10.0.0.8", POOL)
    assert (a["table"], b["table"], c["table"]) == (1001, 1002, 1001)
    assert len({a["tunnel"], b["tunnel"], c["tunnel"]}) == 3
    assert c["router_address"] == "100.65.0.4" and c["member_address"] == "100.65.0.5"


def test_leave_frees_the_pair_and_the_last_member_frees_the_group(tunnels):
    registry, _ = tunnels.join({}, "joel", "10.0.0.6", POOL)
    registry, _ = tunnels.join(registry, "joel", "10.0.0.7", POOL)
    registry, result = tunnels.leave(registry, "10.0.0.6")
    assert result == {"removed": True, "group": "joel", "group_empty": False}
    registry, result = tunnels.leave(registry, "10.0.0.7")
    assert result == {"removed": True, "group": "joel", "group_empty": True}
    assert registry["groups"] == {} and registry["members"] == {}
    registry, entry = tunnels.join(registry, "bob", "10.0.0.9", POOL)
    assert entry["tunnel"] == "xd0" and entry["table"] == 1001


def test_leaving_twice_is_harmless(tunnels):
    registry, result = tunnels.leave({}, "10.0.0.6")
    assert result == {"removed": False, "group": None, "group_empty": False}


def test_changing_group_moves_the_member(tunnels):
    registry, _ = tunnels.join({}, "joel", "10.0.0.6", POOL)
    registry, entry = tunnels.join(registry, "bob", "10.0.0.6", POOL)
    assert entry["group"] == "bob"
    assert set(registry["groups"]) == {"bob"}


def test_unknown_transport_is_refused(tunnels):
    with pytest.raises(ValueError, match="transport"):
        tunnels.join({}, "joel", "10.0.0.6", POOL, transport="carrier-pigeon")


def test_changing_transport_rebuilds_the_member(tunnels, monkeypatch):
    monkeypatch.setitem(tunnels.TRANSPORTS, "fake", {"kind": "fake", "create": lambda *args: None})
    registry, _ = tunnels.join({}, "joel", "10.0.0.6", POOL)
    registry, entry = tunnels.join(registry, "joel", "10.0.0.6", POOL, transport="fake")
    assert entry["transport"] == "fake"
    assert len(registry["members"]) == 1


def test_registry_entries_from_before_transports_default_to_gre(tunnels):
    registry = {"pool": POOL, "groups": {"joel": {"table": 1001}}, "members": {"10.0.0.6": {
        "group": "joel", "index": 0, "router_address": "100.65.0.0", "member_address": "100.65.0.1"}}}
    assert tunnels.entry_for(registry, "10.0.0.6")["transport"] == "gre"


def test_pool_cannot_change_under_existing_members(tunnels):
    registry, _ = tunnels.join({}, "joel", "10.0.0.6", POOL)
    with pytest.raises(ValueError, match="pool"):
        tunnels.join(registry, "joel", "10.0.0.7", "100.66.0.0/16")


def test_exhausted_pool_fails_loudly(tunnels):
    registry, _ = tunnels.join({}, "joel", "10.0.0.6", "100.65.0.0/31")
    with pytest.raises(ValueError, match="No free tunnel addresses"):
        tunnels.join(registry, "joel", "10.0.0.7", "100.65.0.0/31")


class FakeIp:
    def __init__(self, links):
        self.links = links
        self.calls = []

    def __call__(self, argv):
        self.calls.append(argv)
        if argv[:3] == ["ip", "-j", "-d"]:
            return self.links
        return None


def test_router_apply_creates_missing_vrf_and_tunnel(tunnels):
    registry, _ = tunnels.join({}, "joel", "10.0.0.6", POOL)
    ip = FakeIp([{"ifname": "ens5", "linkinfo": {"info_kind": ""}}])
    tunnels.apply_router(registry, "10.0.0.5", ip)
    commands = [" ".join(call) for call in ip.calls[1:]]
    assert "ip link add joel type vrf table 1001" in commands
    assert "ip link add xd0 type gre local 10.0.0.5 remote 10.0.0.6 ttl 255" in commands
    assert "ip link set xd0 master joel" in commands
    assert "ip addr replace 100.65.0.0/31 dev xd0" in commands


def test_router_apply_stops_group_traffic_falling_through_to_the_main_table(tunnels):
    registry, _ = tunnels.join({}, "joel", "10.0.0.6", POOL)
    ip = FakeIp([{"ifname": "joel", "linkinfo": {"info_kind": "vrf"}}])
    tunnels.apply_router(registry, "10.0.0.5", ip)
    commands = [" ".join(call) for call in ip.calls[1:]]
    assert "ip route replace unreachable default metric 4278198272 vrf joel" in commands


def test_router_apply_leaves_existing_links_and_removes_stale_tunnels(tunnels):
    registry, _ = tunnels.join({}, "joel", "10.0.0.6", POOL)
    ip = FakeIp([
        {"ifname": "joel", "linkinfo": {"info_kind": "vrf"}},
        {"ifname": "xd0", "linkinfo": {"info_kind": "gre"}},
        {"ifname": "xd7", "linkinfo": {"info_kind": "gre"}},
    ])
    tunnels.apply_router(registry, "10.0.0.5", ip)
    commands = [" ".join(call) for call in ip.calls[1:]]
    assert not any(command.startswith("ip link add") for command in commands)
    assert "ip link del xd7" in commands


def test_group_name_clashing_with_another_interface_fails(tunnels):
    registry, _ = tunnels.join({}, "ens5", "10.0.0.6", POOL)
    ip = FakeIp([{"ifname": "ens5", "linkinfo": {"info_kind": ""}}])
    with pytest.raises(ValueError, match="not a VRF"):
        tunnels.apply_router(registry, "10.0.0.5", ip)


def test_member_apply_creates_tunnel_to_the_router(tunnels):
    ip = FakeIp([{"ifname": "ens5", "linkinfo": {"info_kind": ""}}])
    state = {"local": "10.0.0.6", "remote": "10.0.0.5", "address": "100.65.0.1"}
    tunnels.apply_member(state, ip)
    commands = [" ".join(call) for call in ip.calls[1:]]
    assert "ip link add xd-router type gre local 10.0.0.6 remote 10.0.0.5 ttl 255" in commands
    assert "ip addr replace 100.65.0.1/31 dev xd-router" in commands


def test_a_new_transport_only_needs_a_builder(tunnels, monkeypatch):
    built = []
    monkeypatch.setitem(tunnels.TRANSPORTS, "fake", {
        "kind": "fake", "create": lambda ip, name, local, remote: built.append((name, local, remote))})
    registry, _ = tunnels.join({}, "joel", "10.0.0.6", POOL, transport="fake")
    ip = FakeIp([{"ifname": "xd9", "linkinfo": {"info_kind": "fake"}}])
    tunnels.apply_router(registry, "10.0.0.5", ip)
    commands = [" ".join(call) for call in ip.calls[1:]]
    assert built == [("xd0", "10.0.0.5", "10.0.0.6")]
    assert "ip link set xd0 master joel" in commands
    assert "ip link del xd9" in commands
    tunnels.apply_member({"local": "10.0.0.6", "remote": "10.0.0.5", "address": "100.65.0.1",
                          "transport": "fake"}, FakeIp([]))
    assert built[-1] == ("xd-router", "10.0.0.6", "10.0.0.5")


def test_an_existing_link_of_the_wrong_kind_is_not_reused(tunnels):
    registry, _ = tunnels.join({}, "joel", "10.0.0.6", POOL)
    ip = FakeIp([{"ifname": "joel", "linkinfo": {"info_kind": "vrf"}},
                 {"ifname": "xd0", "linkinfo": {"info_kind": "wireguard"}}])
    with pytest.raises(ValueError, match="not a gre"):
        tunnels.apply_router(registry, "10.0.0.5", ip)


class StatefulIp:
    """Keeps the links it adds and deletes, and fails the first command containing `fail_on`."""

    def __init__(self, links, fail_on=None):
        self.links = dict(links)
        self.fail_on = fail_on

    def __call__(self, argv):
        command = " ".join(argv)
        if self.fail_on and self.fail_on in command:
            self.fail_on = None
            raise ValueError(f"failed: {command}")
        if argv[:3] == ["ip", "-j", "-d"]:
            return [{"ifname": name, "linkinfo": {"info_kind": kind}} for name, kind in self.links.items()]
        if argv[:3] == ["ip", "link", "add"]:
            self.links[argv[3]] = argv[5]
        if argv[:3] == ["ip", "link", "del"]:
            self.links.pop(argv[3], None)
        return None


def test_commit_saves_the_registry_once_the_links_exist(tunnels, tmp_path):
    path = str(tmp_path / "registry.json")
    registry, _ = tunnels.join({}, "joel", "10.0.0.6", POOL)
    registry["router_address"] = "10.0.0.5"
    ip = StatefulIp({"ens5": ""})
    tunnels.commit({}, registry, path, ip)
    assert tunnels.load(path) == registry
    assert ip.links == {"ens5": "", "joel": "vrf", "xd0": "gre"}


def test_failed_commit_keeps_the_old_registry_and_removes_what_it_built(tunnels, tmp_path):
    path = str(tmp_path / "registry.json")
    previous, _ = tunnels.join({}, "joel", "10.0.0.6", POOL)
    previous["router_address"] = "10.0.0.5"
    tunnels.save(path, previous)
    registry, _ = tunnels.join(previous, "bob", "10.0.0.7", POOL)
    registry["router_address"] = "10.0.0.5"
    ip = StatefulIp({"joel": "vrf", "xd0": "gre"}, fail_on="ip link set xd1 up")
    with pytest.raises(ValueError, match="xd1"):
        tunnels.commit(previous, registry, path, ip)
    assert tunnels.load(path) == previous
    # bob's VRF would otherwise keep table 1002 while the registry gives it to the next group.
    assert ip.links == {"joel": "vrf", "xd0": "gre"}


def test_failed_commit_never_deletes_an_interface_it_did_not_create(tunnels, tmp_path):
    path = str(tmp_path / "registry.json")
    registry, _ = tunnels.join({}, "ens5", "10.0.0.6", POOL)
    registry["router_address"] = "10.0.0.5"
    ip = StatefulIp({"ens5": ""})
    with pytest.raises(ValueError, match="not a VRF"):
        tunnels.commit({}, registry, path, ip)
    assert ip.links == {"ens5": ""}
    assert tunnels.load(path) == {}


def test_helper_reports_its_version(tunnels):
    import subprocess, sys
    path = Path(__file__).parents[2] / "ansible/playbooks/networking/files/cross_deployment_tunnels.py"
    result = subprocess.run([sys.executable, str(path), "version"], capture_output=True, text=True)
    assert result.returncode == 0
    assert result.stdout.strip() == str(tunnels.VERSION)
    assert tunnels.VERSION >= 2


def test_playbook_reads_the_version_the_helper_declares(tunnels):
    import re
    path = Path(__file__).parents[2] / "ansible/playbooks/networking/files/cross_deployment_tunnels.py"
    declared = re.search(r"^VERSION = (\d+)$", path.read_text(), re.M)
    assert declared and int(declared.group(1)) == tunnels.VERSION


def test_members_can_register_their_dns(tunnels):
    registry, entry = tunnels.join({}, "joel", "10.0.0.6", POOL, dns_name="d6", dns_server="10.0.6.5")
    assert registry["members"]["10.0.0.6"]["dns_name"] == "d6"
    assert registry["members"]["10.0.0.6"]["dns_server"] == "10.0.6.5"
    assert entry["dns_name"] == "d6"


def test_group_corefile_forwards_only_its_own_members(tunnels):
    registry, _ = tunnels.join({}, "joel", "10.0.0.6", POOL, dns_name="d6", dns_server="10.0.6.5")
    registry, _ = tunnels.join(registry, "joel", "10.0.0.7", POOL, dns_name="d7", dns_server="10.0.7.5")
    registry, _ = tunnels.join(registry, "plswork", "10.0.0.8", POOL, dns_name="d8", dns_server="10.0.8.5")
    joel = tunnels.group_corefile(registry, "joel")
    assert "d6.lab:53 {\n    forward . 10.0.6.5\n}" in joel
    assert "d7.lab:53 {\n    forward . 10.0.7.5\n}" in joel
    assert "d8" not in joel and "10.0.8.5" not in joel
    # anything else under .lab gets a clean NXDOMAIN instead of a refusal
    assert "lab:53 {\n    template ANY ANY {\n        rcode NXDOMAIN\n    }\n}" in joel


def test_members_without_dns_are_left_out_of_the_corefile(tunnels):
    registry, _ = tunnels.join({}, "joel", "10.0.0.6", POOL)
    assert tunnels.group_corefile(registry, "joel") is None


def test_dns_follows_joins_and_leaves(tunnels, tmp_path):
    calls = []
    registry, _ = tunnels.join({}, "joel", "10.0.0.6", POOL, dns_name="d6", dns_server="10.0.6.5")
    tunnels.apply_dns(registry, tmp_path, calls.append)
    assert (tmp_path / "joel.Corefile").exists()
    assert ["systemctl", "enable", "--now", "cross-deployment-dns@joel"] in calls
    assert ["systemctl", "restart", "cross-deployment-dns@joel"] in calls

    calls.clear()
    tunnels.apply_dns(registry, tmp_path, calls.append)
    assert not any("restart" in call for call in calls), "an unchanged Corefile should not restart DNS"

    registry, _ = tunnels.leave(registry, "10.0.0.6")
    tunnels.apply_dns(registry, tmp_path, calls.append)
    assert not (tmp_path / "joel.Corefile").exists()
    assert ["systemctl", "disable", "--now", "cross-deployment-dns@joel"] in calls


def test_join_from_the_command_line_stores_missing_dns_as_none(tunnels, tmp_path, monkeypatch, capsys):
    # The playbook passes empty strings when a deployment has no DNS lab.
    monkeypatch.setattr(tunnels, "STATE_DIR", str(tmp_path))
    monkeypatch.setattr(tunnels, "REGISTRY", str(tmp_path / "registry.json"))
    monkeypatch.setattr(tunnels, "apply_router", lambda *args: None)
    monkeypatch.setattr(tunnels, "refresh_dns", lambda *args: None)
    monkeypatch.setattr("sys.argv", ["helper", "join", "--group", "joel", "--member", "10.0.0.6",
                                     "--pool", POOL, "--router-address", "10.0.0.5",
                                     "--dns-name", "", "--dns-server", ""])
    tunnels.main()
    import json
    member = json.loads((tmp_path / "registry.json").read_text())["members"]["10.0.0.6"]
    assert member["dns_name"] is None and member["dns_server"] is None


def render_jumpbox_ospf():
    jinja2 = pytest.importorskip("jinja2")
    path = Path(__file__).parents[2] / "ansible/playbooks/networking/templates"
    environment = jinja2.Environment(loader=jinja2.FileSystemLoader(str(path)))
    return environment.get_template("cross_deployment_jumpbox_ospf.conf.j2").render(
        env_subnet=["10.0.6.0/24"], other_ip="10.0.0.70", ansible_host="10.0.6.10",
        BGP_IDs={"10.0.6.10": 65010})


def test_jumpbox_gives_its_bgp_only_the_routes_learned_over_the_tunnel(tunnels):
    config = render_jumpbox_ospf()
    assert "route-map CROSS-DEPLOYMENT-LEARNED permit 10\n match interface xd-router\n" in config
    bgp = config[config.index("router bgp 65010"):]
    assert "redistribute ospf route-map CROSS-DEPLOYMENT-LEARNED" in bgp


def test_jumpbox_still_advertises_only_its_own_ranges_into_ospf(tunnels):
    config = render_jumpbox_ospf()
    ospf = config[config.index("router ospf"):config.index("router bgp")]
    assert "summary-address 10.0.6.0/24" in ospf
    assert "redistribute bgp route-map CROSS-DEPLOYMENT" in ospf
    assert "ip prefix-list CROSS-DEPLOYMENT seq 5 permit 10.0.6.0/24 le 32" in config
