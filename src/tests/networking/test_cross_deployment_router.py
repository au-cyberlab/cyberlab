from types import SimpleNamespace, ModuleType
from pathlib import Path
from unittest.mock import Mock

import pytest
from pulumi.automation import CommandResult, StackNotFoundError

from src.backends.aws import GetVPCData as deploy
from src.shared.logger import Logger


@pytest.fixture(autouse=True)
def no_log_artifacts(monkeypatch):
    monkeypatch.setattr(Logger, "_write", False)
    monkeypatch.setattr(Logger, "_notifs", False)


def output(value):
    return SimpleNamespace(value=value)


def test_legacy_networking_stack_gets_required_probe_outputs(monkeypatch):
    stack = Mock()
    stack.outputs.return_value = {"stack_up": output(True)}
    monkeypatch.setattr(deploy.auto, "select_stack", Mock(return_value=stack))
    assert deploy.CheckStack(networking_stack=True) is stack
    stack.up.assert_called_once()
    stack.destroy.assert_not_called()
    stack.cancel.assert_not_called()


def test_existing_main_stack_is_not_reprovisioned(monkeypatch):
    stack = Mock()
    stack.outputs.return_value = {"public_ip": output("192.0.2.1")}
    monkeypatch.setattr(deploy.auto, "select_stack", Mock(return_value=stack))
    deploy.CheckStack()
    stack.up.assert_not_called()
    stack.destroy.assert_not_called()
    stack.set_config.assert_not_called()


def test_router_bootstrap_uses_base64_field_and_existing_admin_key(monkeypatch):
    outputs = {"sg_id": output("sg-test"), "main_subnet_id": output("subnet-test"),
               "jumpbox_internal_iface_id": output("eni-main")}
    monkeypatch.setattr(deploy, "MainStackOutputs", outputs, raising=False)
    monkeypatch.setattr(deploy, "GetTAGS", lambda *args: {})
    monkeypatch.setattr(deploy, "Machine", Mock(return_value=SimpleNamespace(
        name="Cross_Deployment_Router", ami="ami-test", AWSInstanceType="t3.large", size=20,
        user="ubuntu", GetInstanceScripts=lambda: "IyEvYmluL2Jhc2gK")))
    interface = Mock(return_value=SimpleNamespace(id="eni-router", private_ip="10.0.0.83"))
    monkeypatch.setattr(deploy.aws.ec2, "NetworkInterface", interface)
    instance = Mock(return_value=SimpleNamespace(id="i-router"))
    monkeypatch.setattr(deploy.aws.ec2, "Instance", instance)
    lookup = Mock(return_value=SimpleNamespace(key_name="existing-admin-key"))
    monkeypatch.setattr(deploy.aws.ec2, "get_instance", lookup)
    export = Mock()
    monkeypatch.setattr(deploy.pulumi, "export", export)
    deploy.CreateNetworkingStack()
    properties = instance.call_args.kwargs
    assert properties["user_data_base64"] == "IyEvYmluL2Jhc2gK"
    assert "user_data" not in properties
    assert properties["key_name"] == "existing-admin-key"
    assert lookup.call_args.kwargs["filters"][0]["values"] == ["eni-main"]
    assert interface.call_args.kwargs["private_ips"] == ["10.0.0.5"]
    assert "private_ip" not in interface.call_args.kwargs
    assert ("cross_deployment_router_private_ip", "10.0.0.83") in [call.args for call in export.call_args_list]


@pytest.mark.parametrize("router_address", ["10.0.0.23", "10.0.0.94"])
def test_probe_inventory_preserves_jumpbox_ssh_and_uses_management_attachment(router_address):
    ansible = SimpleNamespace(role="Ansible", user="ubuntu", ansible_env={"inv.yml": {
        "jumpboxes": {"hosts": {"local_jumpbox": {"ansible_host": "10.0.6.244", "os_user": "ubuntu"}}},
        "ansible": {"hosts": {"ansible_machine": {"cross_deployment": True}}},
    }})
    jumpbox = SimpleNamespace(role="Jumpbox", ansible_name="local_jumpbox",
        GetInterfaceAndIPv4IndexFromSubnet=lambda _: ("ens5", 0),
        interfaces={"ens5": {"ipv4": [{"address": "10.0.0.6"}]}})
    graph = SimpleNamespace(nodes=lambda: [ansible, jumpbox])
    outputs = {"cross_deployment_router_interface": output("ens5"), "cross_deployment_router_private_ip": output(router_address),
               "cross_deployment_router_user": output("ubuntu")}
    deploy.ConfigureCrossDeploymentProbe(graph, outputs)
    inventory = ansible.ansible_env["inv.yml"]
    assert inventory["jumpboxes"]["hosts"]["local_jumpbox"]["ansible_host"] == "10.0.6.244"
    hosts = inventory["connection_endpoints"]["hosts"]
    assert hosts["local_jumpbox"]["connection_probes"][0]["local_address"] == "10.0.0.6"
    assert hosts["local_jumpbox"]["connection_probes"][0]["peer_address"] == router_address
    # The shared router must never be an inventory host of a deployment.
    assert set(hosts) == {"local_jumpbox"}
    router = inventory["ansible"]["hosts"]["ansible_machine"]["cross_deployment_router"]
    assert router["ansible_host"] == router_address
    assert router["connection_probes"][0]["peer_address"] == "10.0.0.6"


@pytest.fixture
def destroy():
    # DestroyEnv is an executable script with an unconditional deployment teardown
    # entrypoint. Load only its definitions; never execute that entrypoint in tests.
    path = Path(__file__).parents[2] / "src/backends/aws/DestroyEnv.py"
    definitions = path.read_text().split("\nDeploymentUser =", 1)[0]
    module = ModuleType("destroy_definitions")
    exec(compile(definitions, str(path), "exec"), module.__dict__)
    return module


def setup_cleanup(monkeypatch, destroy, subnets):
    events = []
    main = Mock()
    main.outputs.return_value = {"vpc_id": output("vpc-test")}
    main.destroy.side_effect = lambda: events.append("main")
    network = Mock()
    network.outputs.return_value = {"stack_up": output(True)}
    network.destroy.side_effect = lambda: events.append("network")
    def select(**kwargs):
        return network if "Networking" in kwargs["stack_name"] else main
    monkeypatch.setattr(destroy.auto, "select_stack", select)
    ec2 = Mock()
    ec2.describe_subnets.return_value = {"Subnets": [{"CidrBlock": cidr} for cidr in subnets]}
    monkeypatch.setattr(destroy.boto3, "client", Mock(return_value=ec2))
    return main, network, events


def test_542_cleanup_order_is_preserved(monkeypatch, destroy):
    main, network, events = setup_cleanup(monkeypatch, destroy, ["10.0.0.0/25", "10.0.0.240/28"])
    destroy.CheckAndDestroyMainStack()
    assert events == ["network", "main"]


def test_542_retains_shared_stacks_when_deployment_subnets_exist(monkeypatch, destroy):
    _, _, events = setup_cleanup(monkeypatch, destroy, ["10.0.0.0/25", "10.0.0.240/28", "10.0.6.0/28"])
    destroy.CheckAndDestroyMainStack()
    assert events == []


def test_disabled_feature_does_not_break_existing_cleanup(monkeypatch, destroy):
    main, _, events = setup_cleanup(monkeypatch, destroy, ["10.0.0.0/25", "10.0.0.240/28"])
    def select(**kwargs):
        if "Networking" in kwargs["stack_name"]:
            raise StackNotFoundError(CommandResult("", "not found", 1))
        return main
    monkeypatch.setattr(destroy.auto, "select_stack", select)
    destroy.CheckAndDestroyMainStack()
    assert events == ["main"]


def test_a_locked_main_stack_stops_the_destroy_as_on_main(monkeypatch, destroy):
    # Another run may be using the main stack; cancelling its lock would
    # destroy shared infrastructure under it, so stop instead.
    main, _, events = setup_cleanup(monkeypatch, destroy, ["10.0.0.0/25", "10.0.0.240/28"])
    main.destroy.side_effect = destroy.auto.errors.ConcurrentUpdateError(CommandResult("", "locked", 1))
    fatal = Mock(side_effect=SystemExit(1))
    monkeypatch.setattr(destroy.Logger, "fatal", fatal)
    with pytest.raises(SystemExit):
        destroy.CheckAndDestroyMainStack()
    main.cancel.assert_not_called()
    assert fatal.call_args.kwargs["title"] == "Main-Stack-Locked"


def test_existing_networking_stack_is_not_updated_on_every_deployment(monkeypatch):
    stack = Mock()
    stack.outputs.return_value = {key: output(True) for key in (
        "stack_up", "cross_deployment_router_private_ip", "cross_deployment_router_interface", "cross_deployment_router_user")}
    monkeypatch.setattr(deploy.auto, "select_stack", Mock(return_value=stack))
    deploy.CheckStack(networking_stack=True)
    stack.up.assert_not_called()
    stack.set_config.assert_not_called()
