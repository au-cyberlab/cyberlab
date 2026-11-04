import errno
import json
import os
import shutil
import subprocess
import tempfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import pytest


ROOT = Path(__file__).resolve().parents[3]
PLAYBOOK = Path(__file__).parent / "ansible" / "expo_it_apply_api.yml"


class ConfigHandler(BaseHTTPRequestHandler):
    requests = []
    source_exists = False

    def log_message(self, *_args):
        pass

    def respond(self, status, body=None):
        encoded = json.dumps(body or {}).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def do_GET(self):
        self.respond(200 if self.path == "/healthz" else 404)

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length)) if length else None
        self.requests.append((self.path, dict(self.headers), body))
        if self.path == "/api/v1/config/sources":
            if self.source_exists:
                self.respond(409, {"detail": "Source already exists"})
            else:
                self.source_exists = True
                self.respond(201, {"source_id": "power-system", "token": "issued-token"})
        elif self.path == "/api/v1/config/sources/power-system/rotate-token":
            self.respond(200, {"source_id": "power-system", "token": "rotated-token"})
        elif self.path == "/api/v1/config/sources/cyberlab-power-system/rotate-token":
            self.respond(200, {"source_id": "cyberlab-power-system", "token": "rotated-token"})
        elif self.path == "/api/v1/config/apply":
            self.respond(200, {"created": 1})
        else:
            self.respond(404)


@pytest.mark.parametrize("existing,expected_token", [(False, "issued-token"), (True, "rotated-token")])
def test_provisioner_submits_manifest_after_expo_starts(existing, expected_token):
    ansible = shutil.which("ansible-playbook")
    if ansible is None:
        pytest.skip("ansible-playbook is required")
    handler = type("Handler", (ConfigHandler,), {"requests": [], "source_exists": existing})
    try:
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    except OSError as exc:
        if exc.errno == errno.EPERM:
            pytest.skip("loopback sockets are unavailable in this sandbox")
        raise
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with tempfile.TemporaryDirectory(prefix="expo-api-ansible-") as temp:
            env = os.environ.copy()
            env.update({"ANSIBLE_LOCAL_TEMP": f"{temp}/local", "ANSIBLE_HOME": f"{temp}/home", "ANSIBLE_NOCOLOR": "1"})
            variables = {
                "expo_config_url": f"http://127.0.0.1:{server.server_port}",
                "expo_config_api_key": "operator-secret",
                "expo_config_source_id": "power-system",
                "expo_config_manifest": {
                    "apiVersion": "expo-it/v1", "source_id": "power-system",
                    "systems": [{"id": "server", "display_name": "Server", "hostname": "10.0.0.2"}],
                },
            }
            result = subprocess.run(
                [ansible, "-i", "localhost,", str(PLAYBOOK), "-e", json.dumps(variables)],
                cwd=ROOT, env=env, capture_output=True, text=True, timeout=90,
            )
        assert result.returncode == 0, result.stdout + result.stderr
        assert "operator-secret" not in result.stdout + result.stderr
        assert [request[0] for request in handler.requests][-1] == "/api/v1/config/apply"
        path, headers, body = handler.requests[-1]
        assert headers["Authorization"] == f"Bearer {expected_token}"
        assert body == variables["expo_config_manifest"]
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


@pytest.mark.parametrize("port", [9003, 19003])
@pytest.mark.parametrize("use_profile", [False, True])
def test_power_system_example_publishes_from_its_selected_host(tmp_path, use_profile, port):
    ansible = shutil.which("ansible-playbook")
    if ansible is None:
        pytest.skip("ansible-playbook is required")
    handler = type("Handler", (ConfigHandler,), {"requests": [], "source_exists": False})
    try:
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    except OSError as exc:
        if exc.errno == errno.EPERM:
            pytest.skip("loopback sockets are unavailable in this sandbox")
        raise
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        inventory = tmp_path / "inventory.yml"
        inventory.write_text(json.dumps({"all": {"children": {
            "power_system": {"hosts": {"power_test": {
                "ansible_connection": "local", "ansible_host": "10.17.2.8", "power_system_port": port,
                "expo_config_profile": "power_system",
            }}},
            "expo_it": {"hosts": {"expo_test": {
                "ansible_host": "127.0.0.1", "expo_http_port": server.server_port,
                "expo_api_key": "operator-secret",
            }}},
        }}}))
        env = os.environ.copy()
        env.update({
            "ANSIBLE_LOCAL_TEMP": str(tmp_path / "local"),
            "ANSIBLE_HOME": str(tmp_path / "home"),
            "ANSIBLE_NOCOLOR": "1",
        })
        playbook = ROOT / "modules/expo_it/examples/power_system_publish.yml.example"
        if use_profile:
            playbook = Path(__file__).parent / "ansible/expo_it_power_profile.yml"
        result = subprocess.run(
            [ansible, "-i", str(inventory), str(playbook)],
            cwd=ROOT, env=env, capture_output=True, text=True, timeout=90,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        assert "operator-secret" not in result.stdout + result.stderr
        manifest = handler.requests[-1][2]
        assert manifest["source_id"] == "cyberlab-power-system"
        assert manifest["systems"][0]["hostname"] == "10.17.2.8"
        assert manifest["services"][0]["url"] == f"http://10.17.2.8:{port}/dashboard"
        tcp_check = manifest["services"][0]["scoring"]["components"][1]["check"]
        assert type(tcp_check["port"]) is int
        assert tcp_check["port"] == port
    finally:
        server.shutdown()
        thread.join()
        server.server_close()
