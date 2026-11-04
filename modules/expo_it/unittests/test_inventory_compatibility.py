"""EXPO-IT inventory must work with CyberLab's original staging behavior."""
from pathlib import Path
import subprocess
from types import MethodType, SimpleNamespace

import yaml

from src.shared.InstanceScripts import instanceScripts

ROOT = Path(__file__).resolve().parents[3]


def test_expo_inventory_inputs_have_no_template_expressions():
    filenames = ['configs/infrastructure/expo_it.yml', 'modules/expo_it/values.yml',
                 'modules/expo_it/manifest.yml', 'modules/expo_it/machines.yml',
                 'modules/expo_it_config/manifest.yml']
    for name in filenames:
        contents = (ROOT / name).read_text()
        assert not any(marker in contents for marker in ['{{', '{%', '{#']), name


def test_literal_inventory_survives_original_staging(tmp_path):
    files = {
        'group_vars/expo_it/vars.yml': {
            'expo_s3_image': 'expo-it:cyberlab-' + 'a' * 40,
            'expo_admin_email': 'admin@example.com',
            'expo_admin_password': 'test-password-123',
            'expo_api_key': 'test-api-key',
        },
        'host_vars/power_test/vars.yml': {'expo_config_profile': 'power_system'},
        'inv.yml': {'all': {'children': {'expo_it': {'hosts': {'expo_test': {'ansible_host': '10.0.8.5'}}}}}},
    }
    fake = SimpleNamespace(
        machine=SimpleNamespace(user='ubuntu', ansible_env=files),
        installer=SimpleNamespace(installAnsible=lambda: ''),
    )
    fake.encodeB64string = MethodType(instanceScripts.encodeB64string, fake)
    script = instanceScripts.addAnsible(fake, returnText=True)['text']
    # Execute the actual generated inventory-writing commands in a disposable directory.
    script = script.split('\nsudo chown')[0].replace('~/ansible/inventory', str(tmp_path / 'inventory'))
    result = subprocess.run(['bash', '-c', script], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    for name, expected in files.items():
        actual = yaml.safe_load((tmp_path / 'inventory' / name).read_text())
        assert actual == expected
        assert not any(marker in (tmp_path / 'inventory' / name).read_text() for marker in ['{{', '{%', '{#'])
