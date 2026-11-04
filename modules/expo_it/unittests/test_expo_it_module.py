import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

import jinja2
import pytest
import yaml

from src.shared.lab import Lab
from src.shared.modules import Module
from src.shared.utility import CheckYAMLExists


ROOT = Path(__file__).resolve().parents[3]
TESTS = Path(__file__).resolve().parent
VALID = {
    "expo_s3_bucket": "example-expo-artifacts",
    "expo_s3_region": "ap-southeast-2",
    "expo_s3_key": "expo-it/0123456789abcdef0123456789abcdef01234567/image.tar.gz",
    "expo_s3_sha256": "a" * 64,
    "expo_s3_image": "expo-it:cyberlab-0123456789abcdef0123456789abcdef01234567",
    "expo_s3_access_key_id": "test-read-key",
    "expo_s3_secret_access_key": "test-read-secret",
    "expo_teams": [{"id": "bt01", "name": "Blue Team 01", "variables": {"subnet": "10.1.0"}}],
    "expo_example_users": [],
    "expo_session_secret": "test-session-secret",
    "expo_admin_email": "admin@example.com",
    "expo_admin_password": "test-password-123",
    "expo_api_key": "test-configuration-api-key",
}


def run_ansible(playbook, variables, extra_env=None):
    ansible = shutil.which("ansible-playbook")
    if ansible is None:
        pytest.skip("ansible-playbook is required for deployment tests")
    with tempfile.TemporaryDirectory(prefix="expo-ansible-") as ansible_home:
        env = os.environ.copy()
        env.update({"ANSIBLE_LOCAL_TEMP": f"{ansible_home}/local",
                    "ANSIBLE_REMOTE_TEMP": f"{ansible_home}/remote",
                    "ANSIBLE_HOME": f"{ansible_home}/home",
                    "ANSIBLE_NOCOLOR": "1"})
        env.update(extra_env or {})
        return subprocess.run(
            [ansible, "-i", "localhost,", str(TESTS / "ansible" / playbook),
             "-e", json.dumps(variables)],
            cwd=ROOT, env=env, capture_output=True, text=True,
        )


def test_expo_it_is_a_single_docker_system_with_internal_http():
    module = Module("expo_it")

    assert module.kind == "system"
    assert module.dependencies["installer"] == ["docker", "github"]
    assert list(module.machines) == ["server"]
    assert module.machines["server"]["uri"] == [{
        "name": "web", "port": 8080, "service": "http", "protocol": "tcp", "machine": "server"
    }]


def test_default_deployment_does_not_select_expo_it_or_disable_dns():
    deployment = yaml.safe_load((ROOT / "configs/deployment_config.yml").read_text())
    assert deployment["dns"]["deploy"] is True
    assert deployment["dns"]["dnssec"] is True
    assert deployment["environments"]["systems"] == ["wazuh"]


def test_catalogue_preserves_team_order_names_and_string_variables():
    template = jinja2.Environment(loader=jinja2.FileSystemLoader(
        ROOT / "modules" / "expo_it" / "playbooks" / "templates"
    )).get_template("variables.yaml.j2")
    rendered = template.render(expo_teams=[
        {"id": "bt02", "name": "Blue Team #2", "variables": {"subnet": "10.2.0", "host_octet": "02"}},
        {"id": "bt01", "name": "Blue Team 01", "variables": {}},
    ])

    assert yaml.safe_load(rendered) == {
        "apiVersion": "expo-it/v1",
        "kind": "VariableCatalogue",
        "teams": [
            {"id": "bt02", "name": "Blue Team #2", "variables": {"subnet": "10.2.0", "host_octet": "02"}},
            {"id": "bt01", "name": "Blue Team 01", "variables": {}},
        ],
    }


def test_deployment_lab_file_passes_operator_settings_to_module():
    lab_path = CheckYAMLExists(ROOT / "configs" / "infrastructure", "expo_it")
    assert lab_path is not None
    lab_config = yaml.safe_load(Path(lab_path).read_text())["labs"]["expo_it"]
    assert [entry["system"] for entry in lab_config["systems"]] == ["expo_it"]
    system = lab_config["systems"][0]
    assert system["system"] == "expo_it"
    settings = {**system["config"]["environment_vars"],
                "expo_s3_bucket": "example-expo-artifacts",
                "expo_teams": [{"id": "bt01", "name": "Blue Team 01"}]}
    lab = Lab("expo_it")
    lab.add_module("expo_it", Module("expo_it"), {"environment_vars": settings})
    assert lab.modules["expo_it"].vars["environment"]["expo_s3_bucket"] == settings["expo_s3_bucket"]
    assert lab.modules["expo_it"].vars["environment"]["expo_teams"] == settings["expo_teams"]


def test_exercise_overrides_replace_default_lists_and_maps():
    module = Module("expo_it")
    assert "expo_teams" not in module.vars["environment"]
    assert "expo_pages" not in module.vars["environment"]
    module.update_config({"environment_vars": {
        "expo_teams": [{"id": "red", "name": "Red Team"}],
        "expo_example_users": [],
        "expo_phases": [{"number": 0, "time_range": "Preparation", "current": True}],
        "expo_pages": {"home": {"enabled": False, "show_in_menu": False}},
        "expo_scoring_penalties": {1: 10},
    }})

    settings = module.vars["environment"]
    assert settings["expo_teams"] == [{"id": "red", "name": "Red Team"}]
    assert settings["expo_example_users"] == []
    assert settings["expo_phases"] == [{"number": 0, "time_range": "Preparation", "current": True}]
    assert settings["expo_pages"] == {"home": {"enabled": False, "show_in_menu": False}}
    assert settings["expo_scoring_penalties"] == {1: 10}


def test_power_system_example_uses_the_deployed_address():
    template = jinja2.Environment(loader=jinja2.FileSystemLoader(
        ROOT / "modules" / "expo_it" / "examples"
    )).get_template("power_system.yaml.j2.example")
    manifest = yaml.safe_load(template.render(
        expo_power_system_host="10.17.2.8",
        expo_power_system_port=9003,
        expo_teams=[{"id": "bt01", "name": "Blue Team 01"}],
    ))
    assert manifest["source_id"] == "cyberlab-power-system"
    assert manifest["systems"][0]["hostname"] == "10.17.2.8"
    assert manifest["services"][0]["url"] == "http://10.17.2.8:9003/dashboard"
    assert manifest["services"][0]["scoring"]["components"][0]["check"]["url"] == "http://10.17.2.8:9003/api/v1/health"


def test_web_check_examples_use_nonstandard_http_and_https_ports():
    example = ROOT / "modules/expo_it/examples/web_checks.yml.example"
    manifest = yaml.safe_load(example.read_text())
    assert manifest["apiVersion"] == "expo-it/v1"
    assert manifest["source_id"] == "cyberlab-web-checks"

    checks = [service["scoring"]["check"] for service in manifest["services"]]
    assert [check["type"] for check in checks] == ["http", "http"]
    assert [(urlsplit(check["url"]).scheme, urlsplit(check["url"]).port) for check in checks] == [
        ("http", 8081), ("https", 8443)
    ]
    assert checks[1]["verify_tls"] is True


def test_runtime_api_key_is_optional_and_no_scoring_key_is_mounted():
    templates = jinja2.Environment(loader=jinja2.FileSystemLoader(
        ROOT / "modules" / "expo_it" / "playbooks" / "templates"
    ))
    compose = yaml.safe_load(templates.get_template("compose.yaml.j2").render(**VALID))
    web = compose["services"]["web"]
    assert "group_add" not in web
    assert all("scoring-ssh-key" not in volume for volume in web["volumes"])
    runtime = templates.get_template("runtime.env.j2").render(**VALID)
    assert "EXPO_API_KEY=test-configuration-api-key\n" in runtime

    without_api_key = templates.get_template("runtime.env.j2").render(**{
        key: value for key, value in VALID.items() if key != "expo_api_key"
    })
    assert "EXPO_API_KEY=" not in without_api_key


def test_valid_expo_configuration_passes_preflight():
    result = run_ansible("expo_it_validate.yml", VALID)
    assert result.returncode == 0, result.stdout + result.stderr


def test_checked_in_s3_artifact_settings_pass_preflight():
    config = yaml.safe_load((ROOT / "configs/infrastructure/expo_it.yml").read_text())
    settings = config["labs"]["expo_it"]["systems"][0]["config"]["environment_vars"]
    result = run_ansible("expo_it_validate.yml", settings)
    assert result.returncode == 0, result.stdout + result.stderr


def test_example_exercise_loads_three_teams_and_hides_credentials_page():
    example = yaml.safe_load((ROOT / "modules/expo_it/values.yml").read_text())["exercise_defaults"]
    assert [team["id"] for team in example["expo_teams"]] == ["bt01", "bt02", "bt03"]
    assert [user["team"] for user in example["expo_example_users"]] == ["bt01", "bt02", "bt03"]
    assert [user["password"] for user in example["expo_example_users"]] == [
        "BlueTeam01-Expo2026!", "BlueTeam02-Expo2026!", "BlueTeam03-Expo2026!"
    ]
    assert example["expo_pages"]["credentials"] == {"enabled": False, "show_in_menu": False}
    templates = jinja2.Environment(loader=jinja2.FileSystemLoader(
        ROOT / "modules/expo_it/playbooks/templates"
    ))
    catalogue = yaml.safe_load(templates.get_template("variables.yaml.j2").render(**example))
    operator = yaml.safe_load(templates.get_template("operator.yaml.j2").render(**example))
    assert [team["id"] for team in catalogue["teams"]] == ["bt01", "bt02", "bt03"]
    assert operator["pages"]["credentials"] == {"enabled": False, "show_in_menu": False}
    assert "EXPO_TEAMS=bt01,bt02,bt03\n" in templates.get_template("runtime.env.j2").render(**{**VALID, **example})
    variables = {key: value for key, value in VALID.items() if key not in {"expo_teams", "expo_example_users"}}
    result = run_ansible("expo_it_example.yml", variables)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("change", [
    {"expo_s3_bucket": ""},
    {"expo_s3_key": "image:latest"},
    {"expo_s3_sha256": "wrong"},
    {"expo_s3_image": "expo-it:latest"},
    {"expo_s3_access_key_id": ""},
    {"expo_s3_secret_access_key": ""},
])
def test_s3_preflight_rejects_unpinned_or_missing_credentials(change):
    result = run_ansible("expo_it_validate.yml", {**VALID, **change})
    assert result.returncode != 0
    assert "failed=1" in result.stdout


def test_compose_uses_s3_loaded_image(tmp_path):
    templates = jinja2.Environment(loader=jinja2.FileSystemLoader(
        ROOT / "modules" / "expo_it" / "playbooks" / "templates"
    ))
    variables = VALID
    compose_text = templates.get_template("compose.yaml.j2").render(**variables)
    compose = yaml.safe_load(compose_text)
    assert compose["services"]["web"]["image"] == VALID["expo_s3_image"]
    if shutil.which("docker") is not None:
        (tmp_path / "compose.yaml").write_text(compose_text)
        (tmp_path / "runtime.env").write_text(
            templates.get_template("runtime.env.j2").render(**variables)
        )
        (tmp_path / "config").mkdir()
        result = subprocess.run(
            ["docker", "compose", "config", "--quiet"],
            cwd=tmp_path, capture_output=True, text=True,
        )
        assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("change", [
    {"expo_teams": []},
    {"expo_teams": [{"id": "bt01", "name": "One"}, {"id": "BT01", "name": "Two"}]},
    {"expo_teams": [{"id": "bad id", "name": "Bad"}]},
    {"expo_teams": [{"id": "bt01", "name": ""}]},
    {"expo_teams": [{"id": "bt01", "name": "One", "variables": {"subnet": 10}}]},
    {"expo_example_users": [{"email": "bad address", "team": "bt01", "password": "example-password-bt01"}]},
    {"expo_example_users": [{"email": "bt02@example.com", "team": "bt02", "password": "example-password-bt02"}]},
    {"expo_example_users": [{"email": "bt01@example.com", "team": "bt01"}]},
    {"expo_admin_password": ""},
    {"expo_api_key": "invalid\nkey"},
])
def test_preflight_rejects_invalid_configuration(change):
    result = run_ansible("expo_it_validate.yml", {**VALID, **change})
    assert result.returncode != 0
    assert "failed=1" in result.stdout


@pytest.mark.parametrize("field, expected", [
    ("expo_admin_password", "admin password"),
])
def test_missing_credential_explains_required_setting_without_leaking_values(field, expected):
    result = run_ansible("expo_it_validate.yml", {**VALID, field: ""})
    assert result.returncode != 0
    assert expected in result.stdout
    assert VALID["expo_s3_secret_access_key"] not in result.stdout
    assert VALID["expo_admin_password"] not in result.stdout


def test_compose_preserves_special_password_and_persistent_storage(tmp_path):
    if shutil.which("docker") is None:
        pytest.skip("Docker Compose is required for deployment tests")
    templates = jinja2.Environment(loader=jinja2.FileSystemLoader(
        ROOT / "modules" / "expo_it" / "playbooks" / "templates"
    ))
    variables = {**VALID, "expo_admin_password": "12 chars # and $ dollars"}
    (tmp_path / "compose.yaml").write_text(templates.get_template("compose.yaml.j2").render(**variables))
    (tmp_path / "runtime.env").write_text(templates.get_template("runtime.env.j2").render(**variables))
    assert "EXPO_ADMIN_PASSWORD=12 chars # and $ dollars\n" in (tmp_path / "runtime.env").read_text()
    (tmp_path / "config").mkdir()
    output = subprocess.run(["docker", "compose", "config", "--format", "json"],
                            cwd=tmp_path, capture_output=True, text=True)
    assert output.returncode == 0, output.stderr
    config = json.loads(output.stdout)
    web = config["services"]["web"]
    assert web["image"] == VALID["expo_s3_image"]
    # Compose escapes $ when serializing canonical JSON; its runtime env keeps one $.
    assert web["environment"]["EXPO_ADMIN_PASSWORD"] == "12 chars # and $$ dollars"
    assert web["environment"]["EXPO_TEAMS"] == "bt01"
    assert web["ports"][0]["published"] == "8080"
    assert any(v["target"] == "/data" and v["type"] == "volume" for v in web["volumes"])
    assert any(v["target"] == "/config/expo-it" and v["read_only"] for v in web["volumes"])
