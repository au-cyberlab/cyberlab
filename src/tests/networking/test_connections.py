from copy import deepcopy
import importlib.util
from pathlib import Path

import pytest

from src.shared.network_connections import cross_deployment_settings, connection_probes, default_dns_name


def pair():
    return {"id": "link-1", "transport": "native", "endpoints": [
        {"host": "web_router", "interface": "ens5", "address": "10.0.6.244"},
        {"host": "other_router", "interface": "ens6", "address": "10.0.6.245"},
    ]}


@pytest.mark.parametrize("config", [{}, {"networking": {"cross_deployment": False}},
    {"networking": {"cross_deployment": {"enabled": False}}},
    {"networking": {"cross_deployment": {"enabled": False, "group": "joel"}}}])
def test_feature_is_opt_in(config):
    assert cross_deployment_settings(config) is None


def test_enabled_deployment_joins_its_named_group():
    settings = cross_deployment_settings({"networking": {"cross_deployment": {"enabled": True, "group": "joel"}}})
    assert settings == {"group": "joel", "tunnel_pool": "100.65.0.0/16", "transport": "gre"}


def test_transport_must_be_one_we_can_build():
    with pytest.raises(ValueError, match="transport"):
        cross_deployment_settings({"networking": {"cross_deployment": {
            "enabled": True, "group": "joel", "transport": "wireguard"}}})


def test_tunnel_pool_can_be_set_but_not_into_reserved_ranges():
    settings = cross_deployment_settings({"networking": {"cross_deployment": {
        "enabled": True, "group": "joel", "tunnel_pool": "100.66.0.0/20"}}})
    assert settings["tunnel_pool"] == "100.66.0.0/20"
    for pool in ["10.0.200.0/24", "100.64.128.0/17", "not-a-network", "100.66.0.1/20"]:
        with pytest.raises(ValueError, match="tunnel_pool"):
            cross_deployment_settings({"networking": {"cross_deployment": {
                "enabled": True, "group": "joel", "tunnel_pool": pool}}})


def test_group_defaults_to_default_1():
    settings = cross_deployment_settings({"networking": {"cross_deployment": {"enabled": True}}})
    assert settings["group"] == "default_1"


@pytest.mark.parametrize("setting", [
    True, "true", {"enabled": "false"}, {"connections": ["all"]}, {"group": "joel"},
    {"enabled": True, "group": ""}, {"enabled": True, "group": "a b"},
    {"enabled": True, "group": "sixteen-chars-xx"},
    {"enabled": True, "group": "joel", "transprot": "wireguard"},
])
def test_enable_needs_explicit_flag_and_group(setting):
    with pytest.raises(ValueError, match="networking.cross_deployment"):
        cross_deployment_settings({"networking": {"cross_deployment": setting}})


def test_edge_router_pair_needs_no_jumpbox_or_group():
    connection = pair()
    original = deepcopy(connection)
    probes = connection_probes([connection])
    assert probes["web_router"][0]["peer_host"] == "other_router"
    assert probes["other_router"][0]["local_address"] == "10.0.6.245"
    assert probes["other_router"][0]["peer_address"] == "10.0.6.244"
    assert connection == original


def test_multiple_connections_on_one_host_are_retained():
    second = pair()
    second["id"] = "link-2"
    second["endpoints"][1].update(host="cross_deployment_router", address="10.0.6.246")
    probes = connection_probes([pair(), second])
    assert len(probes["web_router"]) == 2
    assert len(probes["cross_deployment_router"]) == 1


@pytest.mark.parametrize("change", [
    {"interface": "ens5; reboot"}, {"address": "0.0.0.0"},
    {"namespace": "team-a"}, {"routing_table": 100}, {"address": "::1"},
])
def test_unsupported_or_invalid_attachment_fails(change):
    connection = pair()
    connection["endpoints"][0].update(change)
    with pytest.raises(ValueError):
        connection_probes([connection])


@pytest.mark.parametrize("change", [
    {"transport": "wireguard"}, {"transprot": "native"}, {"endpoints": []},
])
def test_connection_shape_is_strict(change):
    connection = pair()
    connection.update(change)
    with pytest.raises(ValueError):
        connection_probes([connection])


@pytest.mark.parametrize("field", ["id", "transport", "endpoints"])
def test_missing_connection_field_is_named(field):
    connection = pair()
    del connection[field]
    with pytest.raises(ValueError, match=field):
        connection_probes([connection])


def test_missing_endpoint_field_is_named():
    connection = pair()
    del connection["endpoints"][0]["interface"]
    with pytest.raises(ValueError, match="interface"):
        connection_probes([connection])


def test_duplicate_connection_is_rejected():
    with pytest.raises(ValueError, match="Duplicate"):
        connection_probes([pair(), pair()])


@pytest.fixture
def probe():
    path = Path(__file__).parents[2] / "ansible/playbooks/networking/files/inspect_native_connection.py"
    spec = importlib.util.spec_from_file_location("native_probe", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def interface_data():
    return [{"ifname": "ens5", "mtu": 9001, "addr_info": [{"local": "10.0.0.6"}]}]


def test_probe_distinguishes_direct_peer_from_aws_gateway(probe):
    direct = probe.route_facts(interface_data(), [{"dev": "ens5"}], "ens5", "10.0.0.6", "10.0.0.5")
    via_aws = probe.route_facts(interface_data(), [{"dev": "ens5", "gateway": "10.0.0.1"}],
                                "ens5", "10.0.0.6", "10.0.0.5")
    assert direct["next_hop"] == "10.0.0.5"
    assert direct["directly_connected"]
    assert via_aws["next_hop"] == "10.0.0.1"
    assert not via_aws["directly_connected"]


@pytest.mark.parametrize("routes,address", [
    ([{"dev": "ens6"}], "10.0.0.6"),
    ([{"dev": "ens5"}], "10.0.0.99"),
    ([{"dev": "ens5", "table": 100}], "10.0.0.6"),
])
def test_probe_rejects_wrong_attachment_or_context(probe, routes, address):
    with pytest.raises(ValueError):
        probe.route_facts(interface_data(), routes, "ens5", address, "10.0.0.5")


def test_missing_diagnostics_fail_without_mutating_network(probe, monkeypatch):
    calls = []
    def fail(argv):
        calls.append(argv)
        return {"rc": 1, "stderr": "permission denied", "stdout": ""}
    monkeypatch.setattr(probe, "run", fail)
    report = probe.inspect("ens5", "10.0.0.6", "10.0.0.5")
    assert not report["success"]
    assert "Unable to collect" in report["error"]
    assert not any(argument in {"add", "replace", "delete", "flush", "-A", "-I", "-D"}
                   for call in calls for argument in call)


def test_default_dns_name_comes_from_the_env_octet():
    assert default_dns_name(9) == "d9"
    assert default_dns_name("254") == "d254"
