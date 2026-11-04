from __future__ import annotations

import importlib.util
import sys
import types
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from flask.testing import FlaskClient

from src.main import create_app


def _utc_timestamp() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _jsonrpc(client: FlaskClient, body: dict[str, Any]) -> dict[str, Any]:
    response = client.post("/jsonrpc", json=body)
    assert response.status_code == 200
    payload = response.get_json()
    assert isinstance(payload, dict)
    assert "error" not in payload
    return payload


def _load_gas_handler(monkeypatch) -> Any:
    pymodbus_module = types.ModuleType("pymodbus")
    pymodbus_client_module = types.ModuleType("pymodbus.client")
    pymodbus_client_module.ModbusTcpClient = object
    monkeypatch.setitem(sys.modules, "pymodbus", pymodbus_module)
    monkeypatch.setitem(sys.modules, "pymodbus.client", pymodbus_client_module)

    repo_root = Path(__file__).resolve().parents[3]
    gas_handler_path = (
        repo_root
        / "containers"
        / "gas-system"
        / "gas_overlay"
        / "webserver"
        / "gas_handler.py"
    )
    spec = importlib.util.spec_from_file_location("gas_handler_smoke", gas_handler_path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _load_battery_class() -> Any:
    repo_root = Path(__file__).resolve().parents[3]
    battery_logic_path = repo_root / "containers" / "battery" / "src" / "battery_logic.py"
    spec = importlib.util.spec_from_file_location("battery_logic_smoke", battery_logic_path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module.Battery


def _gas_power_post(client: FlaskClient):
    def post_jsonrpc_to_power(payload: dict[str, Any]) -> dict[str, Any]:
        response = client.post("/jsonrpc", json=payload)
        response_payload = response.get_json()
        assert isinstance(response_payload, dict)
        return {
            "ok": response.status_code == 200 and "error" not in response_payload,
            "skipped": False,
            "contractVersion": "power-system/v1",
            "power_url": "test-client://power/jsonrpc",
            "power_payload": payload,
            "power_response": response_payload,
        }

    return post_jsonrpc_to_power


def _post_battery_telemetry(
    client: FlaskClient,
    state: Any,
    *,
    charge_rate_kw: float,
    discharge_rate_kw: float,
    support_power_kw: float | None = None,
    charge_protection_min_pct: float = 20.0,
    charge_recovery_pct: float = 60.0,
) -> None:
    advertised_support_kw = discharge_rate_kw if support_power_kw is None else support_power_kw
    protection_active = state.charge_level <= charge_protection_min_pct
    support_available = (
        state.status not in {"charging", "empty"}
        and state.charge_level > charge_protection_min_pct
    )
    available_discharge_kw = advertised_support_kw if support_available else 0.0
    available_charge_kw = 0.0 if state.charge_level >= 100 else charge_rate_kw

    _jsonrpc(
        client,
        {
            "jsonrpc": "2.0",
            "id": f"smoke-battery-telemetry-{state.charge_level}",
            "method": "currentData",
            "params": {
                "battery0/Status": "ONLINE",
                "battery0/OperatingState": state.status,
                "battery0/StateOfChargePct": state.charge_level,
                "battery0/AvailableDischargeKw": available_discharge_kw,
                "battery0/AvailableChargeKw": available_charge_kw,
                "battery0/SupportAvailable": support_available,
                "battery0/ChargeProtectionActive": protection_active,
                "battery0/ChargeProtectionMinPct": charge_protection_min_pct,
                "battery0/ChargeRecoveryPct": charge_recovery_pct,
                "battery0/Reason": state.reason or "",
                "battery0/Faulted": False,
                "battery0/LastUpdateTs": _utc_timestamp(),
            },
        },
    )


def test_gas_and_battery_dispatch_smoke(client: FlaskClient, monkeypatch) -> None:
    gas_handler = _load_gas_handler(monkeypatch)
    gas_handler.POWER_INTEGRATION_ENABLED = True
    gas_handler.post_jsonrpc_to_power = _gas_power_post(client)
    gas_handler.gas_state.update(
        {
            "status": "online",
            "power_generated": 10,
            "gas_value": 85,
            "plc_connected": True,
        }
    )

    gas_result = gas_handler.send_current_state_to_power(force_send=True)
    assert gas_result["ok"] is True

    timestamp = _utc_timestamp()
    _jsonrpc(
        client,
        {
            "jsonrpc": "2.0",
            "id": "smoke-battery-telemetry",
            "method": "currentData",
            "params": {
                "battery0/Status": "ONLINE",
                "battery0/StateOfChargePct": 80.0,
                "battery0/AvailableDischargeKw": 95.0,
                "battery0/AvailableChargeKw": 8.0,
                "battery0/SupportAvailable": True,
                "battery0/Faulted": False,
                "battery0/LastUpdateTs": timestamp,
            },
        },
    )

    tick = _jsonrpc(
        client,
        {
            "jsonrpc": "2.0",
            "id": "smoke-power-tick",
            "method": "componentJsonApi",
            "params": {
                "componentId": "power0",
                "payload": {
                    "method": "tick",
                    "params": {},
                },
            },
        },
    )
    channels = tick["result"]["channels"]
    assert channels["Mode"] == "BATTERY_SUPPORTED"
    assert channels["GasRequestedPowerKw"] == 10.0
    assert channels["BatteryRequestedDischargeKw"] == 90.0
    assert channels["GasDispatchAckState"] == "PENDING"
    assert channels["BatteryDispatchAckState"] == "PENDING"

    gas_dispatch = gas_handler.handle_power_dispatch_if_needed(channels)
    assert gas_dispatch["ok"] is True
    assert gas_dispatch["acceptedAck"]["acknowledged"] is True
    assert gas_dispatch["appliedAck"]["acknowledged"] is True

    after_gas = _jsonrpc(
        client,
        {
            "jsonrpc": "2.0",
            "id": "smoke-power-read-after-gas",
            "method": "componentJsonApi",
            "params": {
                "componentId": "power0",
                "payload": {
                    "method": "getChannels",
                    "params": {},
                },
            },
        },
    )
    after_gas_channels = after_gas["result"]["channels"]
    assert after_gas_channels["GasDispatchAckState"] == "APPLIED"
    assert after_gas_channels["BatteryDispatchAckState"] == "PENDING"

    battery_ack = _jsonrpc(
        client,
        {
            "jsonrpc": "2.0",
            "id": "smoke-battery-ack",
            "method": "componentJsonApi",
            "params": {
                "componentId": "battery0",
                "payload": {
                    "method": "ackDispatch",
                    "params": {
                        "dispatchRequestId": channels["DispatchRequestId"],
                        "status": "APPLIED",
                    },
                },
            },
        },
    )
    final_channels = battery_ack["result"]["channels"]
    assert final_channels["GasDispatchAckState"] == "APPLIED"
    assert final_channels["BatteryDispatchAckState"] == "APPLIED"
    assert final_channels["DispatchAckState"] == "APPLIED"
    assert final_channels["GasTelemetryQuality"] == "GOOD"
    assert final_channels["BatteryTelemetryQuality"] == "GOOD"


def test_gas_charges_empty_battery_then_battery_covers_gas_cut(monkeypatch) -> None:
    app = create_app(
        {
            "TESTING": True,
            "required_load_kw": 80.0,
            "input_timeout_s": 5.0,
            "cycle_interval_s": 1.0,
            "auto_tick_enabled": False,
            "history_storage_path": None,
        }
    )

    with app.test_client() as client:
        gas_handler = _load_gas_handler(monkeypatch)
        gas_handler.POWER_INTEGRATION_ENABLED = True
        gas_handler.post_jsonrpc_to_power = _gas_power_post(client)
        gas_handler.gas_state.update(
            {
                "status": "online",
                "power_generated": 100.0,
                "gas_value": 85,
                "plc_connected": True,
            }
        )
        gas_result = gas_handler.send_current_state_to_power(force_send=True)
        assert gas_result["ok"] is True

        Battery = _load_battery_class()
        battery = Battery(
            initial_charge=0.0,
            max_charge=100.0,
            charge_rate=20.0,
            discharge_rate=20.0,
        )
        battery_state = battery.snapshot()
        _post_battery_telemetry(
            client,
            battery_state,
            charge_rate_kw=20.0,
            discharge_rate_kw=20.0,
            support_power_kw=80.0,
        )

        charge_channels = None
        for _ in range(5):
            tick = _jsonrpc(
                client,
                {
                    "jsonrpc": "2.0",
                    "id": "smoke-power-charge-tick",
                    "method": "componentJsonApi",
                    "params": {
                        "componentId": "power0",
                        "payload": {
                            "method": "tick",
                            "params": {},
                        },
                    },
                },
            )
            charge_channels = tick["result"]["channels"]
            assert charge_channels["Mode"] == "NORMAL"
            assert charge_channels["GasRequestedPowerKw"] == 80.0
            assert charge_channels["SurplusPrimaryPowerKw"] == 20.0
            assert charge_channels["BatteryRequestedChargeKw"] == 20.0

            battery_state = battery.apply_power_charge(
                charge_channels["BatteryRequestedChargeKw"],
                charge_channels["Mode"],
                reason="power system requested charge from surplus primary power",
            )
            _post_battery_telemetry(
                client,
                battery_state,
                charge_rate_kw=20.0,
                discharge_rate_kw=20.0,
                support_power_kw=80.0,
            )

        assert charge_channels is not None
        assert battery_state.charge_level == 100.0
        assert battery_state.status == "standby"

        gas_handler.gas_state.update(
            {
                "status": "shutdown",
                "power_generated": 0.0,
                "plc_connected": True,
            }
        )
        gas_cut_result = gas_handler.send_current_state_to_power(force_send=True)
        assert gas_cut_result["ok"] is True

        fallback_tick = _jsonrpc(
            client,
            {
                "jsonrpc": "2.0",
                "id": "smoke-power-fallback-tick",
                "method": "componentJsonApi",
                "params": {
                    "componentId": "power0",
                    "payload": {
                        "method": "tick",
                        "params": {},
                    },
                },
            },
        )
        fallback_channels = fallback_tick["result"]["channels"]
        assert fallback_channels["Mode"] == "BATTERY_SUPPORTED"
        assert fallback_channels["DispatchMode"] == "BATTERY_FALLBACK"
        assert fallback_channels["GasRequestedPowerKw"] == 0.0
        assert fallback_channels["BatteryRequestedDischargeKw"] == 80.0

        battery_state = battery.apply_power_dispatch(
            fallback_channels["BatteryRequestedDischargeKw"],
            reserve_pct=20.0,
        )
        _post_battery_telemetry(
            client,
            battery_state,
            charge_rate_kw=20.0,
            discharge_rate_kw=20.0,
            support_power_kw=80.0,
        )
        battery_ack = _jsonrpc(
            client,
            {
                "jsonrpc": "2.0",
                "id": "smoke-battery-fallback-ack",
                "method": "componentJsonApi",
                "params": {
                    "componentId": "battery0",
                    "payload": {
                        "method": "ackDispatch",
                        "params": {
                            "dispatchRequestId": fallback_channels["DispatchRequestId"],
                            "status": "APPLIED",
                        },
                    },
                },
            },
        )
        final_channels = battery_ack["result"]["channels"]
        assert battery_state.status == "discharging"
        assert battery_state.charge_level == 80.0
        assert battery_state.power_supplied == 80.0
        assert final_channels["BatteryDispatchAckState"] == "APPLIED"
        assert final_channels["DispatchAckState"] == "APPLIED"
