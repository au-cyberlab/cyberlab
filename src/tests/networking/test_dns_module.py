from pathlib import Path

import jinja2
import yaml

from src.shared.network_connections import deployment_dns_names, FIRST_ENV_OCTET, ENV_OCTET_LIMIT

PLAYBOOKS = Path(__file__).parents[2] / "modules/dns/playbooks"


def cross_deployment_block(own_name, router_peer):
    tasks = yaml.safe_load((PLAYBOOKS / "cross_deployment.yml").read_text())
    block = next(task["ansible.builtin.copy"]["content"] for task in tasks if "ansible.builtin.copy" in task)
    return jinja2.Environment().from_string(block).render(
        own_name=own_name, all_names=deployment_dns_names(), router_peer=router_peer)


def test_own_names_are_answered_from_the_local_zones():
    block = cross_deployment_block("d7", "100.65.0.2")
    assert "d7.lab:53 {\n  rewrite name suffix .d7.lab. .lab. answer auto\n  forward . 127.0.0.1\n" in block


def test_every_other_deployment_name_goes_to_the_router():
    block = cross_deployment_block("d7", "100.65.0.2")
    forwarded = next(line for line in block.splitlines() if line.startswith("d6.lab:53"))
    zones = forwarded.rstrip("{").split()
    assert zones == [f"{name}.lab:53" for name in deployment_dns_names() if name != "d7"]
    assert "  forward . 100.65.0.2\n" in block


def test_the_dns_module_only_adds_this_when_cross_deployment_is_on():
    tasks = yaml.safe_load((PLAYBOOKS / "aws_setup.yml").read_text())
    include = next(task for task in tasks if task.get("ansible.builtin.include_tasks", {}).get("file") == "cross_deployment.yml")
    assert include["when"] == "hostvars['ansible_machine']['cross_deployment'] | default(false)"


def test_dns_names_cover_exactly_the_octets_the_deployer_hands_out():
    from src.graph.ParseConfig import NextFreeOctet
    assert NextFreeOctet(set()) == FIRST_ENV_OCTET
    assert NextFreeOctet(set(range(FIRST_ENV_OCTET, ENV_OCTET_LIMIT - 1))) == ENV_OCTET_LIMIT - 1
    assert deployment_dns_names()[0] == f"d{FIRST_ENV_OCTET}"
    assert deployment_dns_names()[-1] == f"d{ENV_OCTET_LIMIT - 1}"


def test_the_dnssec_rebuild_adds_the_cross_deployment_names_back():
    # dnssec_setup.yml deletes and rewrites the whole Corefile after the dns module.
    tasks = yaml.safe_load((Path(__file__).parents[2] / "modules/dnssec/playbooks/dnssec_setup.yml").read_text())
    names = [task.get("name") for task in tasks]
    include = tasks[names.index("Add cross-deployment names")]
    assert include["ansible.builtin.include_tasks"]["file"].endswith("modules/dns/playbooks/cross_deployment.yml")
    assert include["when"] == "hostvars['ansible_machine']['cross_deployment'] | default(false)"
    assert names.index("Remove Corefile") < names.index("Add cross-deployment names") < names.index("Reload coredns")


def test_the_corefile_only_carries_an_import_of_the_blocks():
    tasks = yaml.safe_load((PLAYBOOKS / "cross_deployment.yml").read_text())
    write = next(task for task in tasks if "ansible.builtin.copy" in task)["ansible.builtin.copy"]
    load = next(task for task in tasks if "ansible.builtin.lineinfile" in task)["ansible.builtin.lineinfile"]
    assert write["dest"] == "/etc/coredns/cross-deployment.conf"
    assert load == {"path": "/etc/coredns/Corefile", "line": "import /etc/coredns/cross-deployment.conf"}
