from __future__ import annotations

import json
from datetime import timedelta

from flask import Flask
from flask.testing import FlaskClient

from src.main import create_app
from src.models import BatteryInput, SourceInput, SystemSnapshot, utc_now


def _post_jsonrpc(client: FlaskClient, body: dict[str, object]) -> dict[str, object]:
    response = client.post("/jsonrpc", json=body)
    assert response.status_code == 200
    payload = response.get_json()
    assert isinstance(payload, dict)
    return payload


def _post_input(client: FlaskClient, component_id: str, channels: dict[str, object]) -> None:
    response = client.post(
        f"/api/v1/inputs/{component_id}",
        json={"channels": channels},
    )
    assert response.status_code == 200


def _snapshot_at(captured_at):
    return SystemSnapshot(
        water=SourceInput(),
        gas=SourceInput(),
        battery=BatteryInput(),
        captured_at=captured_at,
    )


def test_health_endpoint(client: FlaskClient) -> None:
    response = client.get("/api/v1/health")

    assert response.status_code == 200
    assert response.get_json()["status"] == "ok"
    assert response.get_json()["input_timeout_s"] == 5.0
    assert response.get_json()["dispatch_policy"]["id"] == "default-water-gas-battery"
    assert response.get_json()["integration_contract_version"] == "power-system/v1"
    assert response.get_json()["input_mode"] == "realistic"
    assert response.get_json()["feeder"]["running"] is False
    assert response.get_json()["observability"]["activeAlertCount"] == 1


def test_contract_endpoint_exposes_versioned_channel_catalog(client: FlaskClient) -> None:
    response = client.get("/api/v1/contract")

    assert response.status_code == 200
    payload = response.get_json()
    assert payload["contractVersion"] == "power-system/v1"
    assert payload["preferredIntegration"] == "jsonrpc-component-channel"
    assert payload["components"]["water0"]["channels"]["AvailablePowerKw"]["unit"] == "kW"
    assert payload["components"]["water0"]["channels"]["Status"]["access"] == "readWrite"
    assert payload["components"]["power0"]["role"] == "coordinator"
    assert payload["components"]["power0"]["channels"]["WaterRequestedPowerKw"]["access"] == "readOnly"
    assert payload["components"]["power0"]["channels"]["SurplusPrimaryPowerKw"]["unit"] == "kW"
    assert payload["components"]["power0"]["channels"]["BatteryRequestedChargeKw"]["unit"] == "kW"
    assert payload["components"]["power0"]["channels"]["DispatchMode"]["direction"] == "coordinationOutput"
    assert payload["components"]["power0"]["channels"]["DispatchPolicyId"]["access"] == "readOnly"
    assert payload["components"]["power0"]["channels"]["WaterTelemetryQuality"]["enum"] == [
        "GOOD",
        "DEGRADED",
        "STALE",
        "FAULTED",
        "OFFLINE",
    ]
    assert payload["components"]["power0"]["channels"]["WaterSourceAgeMs"]["unit"] == "ms"
    assert payload["components"]["power0"]["channels"]["DispatchRequestId"]["access"] == "readOnly"
    assert payload["components"]["power0"]["channels"]["DispatchAckState"]["enum"] == [
        "NONE",
        "PENDING",
        "PARTIAL",
        "ACCEPTED",
        "APPLIED",
        "REJECTED",
    ]


def test_component_contract_endpoint_exposes_single_component(client: FlaskClient) -> None:
    response = client.get("/api/v1/components/battery0/contract")

    assert response.status_code == 200
    payload = response.get_json()
    assert payload["contractVersion"] == "power-system/v1"
    assert payload["component"]["componentId"] == "battery0"
    assert payload["component"]["channels"]["AvailableDischargeKw"]["direction"] == "telemetryInput"


def test_dashboard_endpoint(client: FlaskClient) -> None:
    response = client.get("/dashboard")

    assert response.status_code == 200
    page = response.get_data(as_text=True)
    assert "OpenEMS UI" in page
    assert "Live View" in page
    assert "Classic Console" not in page
    assert "Energy Flow" in page
    assert "Last hour" in page
    assert "Power Bus total" in page
    assert "Water" in page
    assert "Battery" in page
    assert "Events" in page
    assert "Input Mode" in page
    assert 'data-input-mode="realistic"' in page
    assert "Runtime" in page
    assert "Unacknowledged" in page
    assert "All levels" in page
    assert "All sources" in page
    assert "Search events" in page
    assert "Acknowledge" in page
    assert "Alert lifecycle" in page
    assert "Data source" in page
    assert "No active alerts" in page
    assert "View events" in page
    assert "Telemetry quality" in page
    assert "Dispatch policy" in page
    assert "subscribeChannels" in page
    assert "EventSource" in page
    assert 'data-event-filter="json"' not in page
    assert "Show message" in page
    assert "Sent JSON" in page
    assert "Alert JSON" in page


def test_openems_dashboard_endpoint_redirects_to_dashboard(client: FlaskClient) -> None:
    response = client.get("/dashboard/openems")

    assert response.status_code == 302
    assert response.headers["Location"] == "/dashboard"


def test_exchange_log_endpoint_starts_empty(client: FlaskClient) -> None:
    response = client.get("/api/v1/exchange-log")

    assert response.status_code == 200
    assert response.get_json()["count"] == 0
    assert response.get_json()["entries"] == []


def test_system_log_endpoint_starts_with_bootstrap_entry(client: FlaskClient) -> None:
    response = client.get("/api/v1/system-log")

    assert response.status_code == 200
    payload = response.get_json()
    assert payload["count"] >= 1
    assert any(entry["source"] == "power.system" for entry in payload["entries"])
    assert any(entry["message"] == "Power System app initialised." for entry in payload["entries"])


def test_timedata_endpoint_starts_with_bootstrap_sample(client: FlaskClient) -> None:
    response = client.get("/api/v1/timedata")

    assert response.status_code == 200
    payload = response.get_json()
    assert payload["count"] == 1
    assert payload["entries"][0]["trigger"] == "bootstrap"
    assert payload["entries"][0]["power"]["Mode"] == "OUTAGE"


def test_timedata_endpoint_filters_by_window(client: FlaskClient, app: Flask) -> None:
    timedata = app.extensions["power_timedata"]
    power_state = app.extensions["power_controller"].current_state()
    timedata.record(
        source="test",
        trigger="old-sample",
        snapshot=_snapshot_at(utc_now() - timedelta(hours=2)),
        power_state=power_state,
    )
    timedata.record(
        source="test",
        trigger="recent-sample",
        snapshot=_snapshot_at(utc_now()),
        power_state=power_state,
    )

    response = client.get("/api/v1/timedata?windowMs=3600000")

    assert response.status_code == 200
    payload = response.get_json()
    triggers = [entry["trigger"] for entry in payload["entries"]]
    assert payload["windowMs"] == 3600000
    assert payload["totalBufferedCount"] == 3
    assert "recent-sample" in triggers
    assert "old-sample" not in triggers


def test_timedata_endpoint_rejects_invalid_window(client: FlaskClient) -> None:
    response = client.get("/api/v1/timedata?windowMs=-1")

    assert response.status_code == 400
    assert response.get_json()["error"] == "windowMs must be a positive integer."


def test_alerts_endpoint_starts_with_bootstrap_outage(client: FlaskClient) -> None:
    response = client.get("/api/v1/alerts")

    assert response.status_code == 200
    payload = response.get_json()
    assert payload["count"] == 1
    assert payload["entries"][0]["code"] == "OUTAGE"
    assert payload["entries"][0]["componentId"] == "power0"
    assert payload["entries"][0]["ackState"] == "UNACKNOWLEDGED"
    assert payload["summary"]["byLevel"]["ERROR"] == 1
    assert payload["summary"]["byAckState"]["UNACKNOWLEDGED"] == 1


def test_alert_ack_endpoint_marks_active_alert(client: FlaskClient) -> None:
    alerts_response = client.get("/api/v1/alerts")
    alert_id = alerts_response.get_json()["entries"][0]["id"]

    response = client.post(
        f"/api/v1/alerts/{alert_id}/ack",
        json={
            "operator": "operator-1",
            "note": "Acknowledged during integration test.",
        },
    )

    assert response.status_code == 200
    payload = response.get_json()
    assert payload["message"] == "Alert acknowledged."
    assert payload["alert"]["id"] == alert_id
    assert payload["alert"]["ackState"] == "ACKNOWLEDGED"
    assert payload["alert"]["acknowledged"] is True
    assert payload["alert"]["acknowledgedBy"] == "operator-1"
    assert payload["alert"]["acknowledgementNote"] == "Acknowledged during integration test."

    refreshed_response = client.get("/api/v1/alerts")
    refreshed_payload = refreshed_response.get_json()
    assert refreshed_payload["entries"][0]["ackState"] == "ACKNOWLEDGED"
    assert refreshed_payload["summary"]["byAckState"]["ACKNOWLEDGED"] == 1

    exchange_response = client.get("/api/v1/exchange-log")
    assert exchange_response.get_json()["entries"][0]["action"] == "alert.acknowledge"

    system_log_response = client.get("/api/v1/system-log")
    assert any(
        "Alert acknowledged [OUTAGE] by operator-1" in entry["message"]
        for entry in system_log_response.get_json()["entries"]
    )


def test_alert_ack_endpoint_rejects_unknown_alert(client: FlaskClient) -> None:
    response = client.post(
        "/api/v1/alerts/UNKNOWN:power0/ack",
        json={"operator": "operator-1"},
    )

    assert response.status_code == 404
    assert response.get_json()["message"] == "Unknown active alert: UNKNOWN:power0"


def test_system_log_clear_endpoint_removes_entries(client: FlaskClient) -> None:
    response = client.post("/api/v1/system-log/clear")

    assert response.status_code == 200
    assert response.get_json()["message"] == "System log cleared."
    assert response.get_json()["cleared"] >= 1

    log_response = client.get("/api/v1/system-log")
    assert log_response.status_code == 200
    assert log_response.get_json()["count"] == 0
    assert log_response.get_json()["entries"] == []


def test_exchange_log_clear_endpoint_removes_entries(client: FlaskClient) -> None:
    _post_input(
        client,
        "water0",
        {
            "Status": "ONLINE",
            "AvailablePowerKw": 60,
            "Faulted": False,
        },
    )

    clear_response = client.post("/api/v1/exchange-log/clear")

    assert clear_response.status_code == 200
    assert clear_response.get_json()["message"] == "Exchange log cleared."
    assert clear_response.get_json()["cleared"] == 1

    log_response = client.get("/api/v1/exchange-log")
    assert log_response.status_code == 200
    assert log_response.get_json()["count"] == 0
    assert log_response.get_json()["entries"] == []


def test_exchange_log_records_rest_input_round_trip(client: FlaskClient) -> None:
    response = client.post(
        "/api/v1/inputs/water0",
        json={
            "channels": {
                "Status": "ONLINE",
                "AvailablePowerKw": 60,
                "Faulted": False,
            }
        },
    )

    assert response.status_code == 200

    log_response = client.get("/api/v1/exchange-log")
    assert log_response.status_code == 200
    entries = log_response.get_json()["entries"]
    assert entries[0]["origin"] == "subsystem"
    assert entries[0]["action"] == "rest.input"
    assert entries[0]["componentId"] == "water0"
    assert entries[0]["request"]["channels"]["Status"] == "ONLINE"
    assert entries[0]["response"]["component"] == "water0"


def test_exchange_log_records_rest_input_rejection(client: FlaskClient) -> None:
    response = client.post("/api/v1/inputs/water0", json=["bad-payload"])

    assert response.status_code == 400

    log_response = client.get("/api/v1/exchange-log")
    entries = log_response.get_json()["entries"]
    assert entries[0]["origin"] == "subsystem"
    assert entries[0]["action"] == "rest.input"
    assert entries[0]["componentId"] == "water0"
    assert entries[0]["request"] == ["bad-payload"]
    assert entries[0]["response"]["message"] == "A JSON object payload is required."


def test_rest_input_rejects_non_string_timestamp(client: FlaskClient) -> None:
    response = client.post(
        "/api/v1/inputs/water0",
        json={
            "channels": {
                "Status": "ONLINE",
                "AvailablePowerKw": 60,
                "Faulted": False,
                "LastUpdateTs": 123,
            }
        },
    )

    assert response.status_code == 400
    assert response.get_json()["message"] == "Invalid source input payload."


def test_exchange_log_merges_repeated_feeder_heartbeats(app, client: FlaskClient) -> None:
    feeder = app.extensions["power_feeder"]
    feeder._apply_scenario("normal")
    feeder._apply_scenario("normal")

    log_response = client.get("/api/v1/exchange-log")

    assert log_response.status_code == 200
    entries = log_response.get_json()["entries"]
    assert len(entries) == 3
    assert {entry["componentId"] for entry in entries} == {"water0", "gas0", "battery0"}
    assert all(entry["origin"] == "feeder" for entry in entries)
    assert all(entry["action"] == "scenarioHeartbeat" for entry in entries)
    assert all(entry["repeatCount"] == 2 for entry in entries)
    assert all("Heartbeat feeder refreshed" in entry["summary"] for entry in entries)


def test_jsonrpc_update_channels_for_water_component(client: FlaskClient) -> None:
    payload = _post_jsonrpc(
        client,
        {
            "jsonrpc": "2.0",
            "id": "water-update-001",
            "method": "componentJsonApi",
            "params": {
                "componentId": "water0",
                "payload": {
                    "method": "updateChannels",
                    "params": {
                        "channels": {
                            "Status": "ONLINE",
                            "AvailablePowerKw": 60,
                            "Faulted": False,
                            "LastUpdateTs": "2026-04-16T12:01:00Z",
                        }
                    },
                },
            },
        },
    )

    assert payload["id"] == "water-update-001"
    assert payload["result"]["componentId"] == "water0"
    assert payload["result"]["updated"] is True
    assert payload["result"]["channels"]["Status"] == "ONLINE"


def test_jsonrpc_get_channels_for_power_component(client: FlaskClient) -> None:
    _post_input(
        client,
        "water0",
        {
            "Status": "ONLINE",
            "AvailablePowerKw": 40,
            "Faulted": False,
        },
    )
    _post_input(
        client,
        "gas0",
        {
            "Status": "ONLINE",
            "AvailablePowerKw": 20,
            "Faulted": False,
        },
    )
    _post_input(
        client,
        "battery0",
        {
            "Status": "ONLINE",
            "StateOfChargePct": 75,
            "AvailableDischargeKw": 45,
            "AvailableChargeKw": 0,
            "SupportAvailable": True,
            "Faulted": False,
        },
    )
    client.post("/api/v1/cycle/tick")

    payload = _post_jsonrpc(
        client,
        {
            "jsonrpc": "2.0",
            "id": "power-get-001",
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

    assert payload["id"] == "power-get-001"
    assert payload["result"]["componentId"] == "power0"
    assert payload["result"]["channels"]["Mode"] == "BATTERY_SUPPORTED"


def test_jsonrpc_tick_for_power_component(client: FlaskClient) -> None:
    _post_input(
        client,
        "water0",
        {
            "Status": "ONLINE",
            "AvailablePowerKw": 60,
            "Faulted": False,
        },
    )
    _post_input(
        client,
        "gas0",
        {
            "Status": "ONLINE",
            "AvailablePowerKw": 50,
            "Faulted": False,
        },
    )

    payload = _post_jsonrpc(
        client,
        {
            "jsonrpc": "2.0",
            "id": "tick-001",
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

    assert payload["id"] == "tick-001"
    assert payload["result"]["componentId"] == "power0"
    assert payload["result"]["channels"]["Mode"] == "NORMAL"


def test_jsonrpc_current_data_updates_multiple_input_components(client: FlaskClient) -> None:
    payload = _post_jsonrpc(
        client,
        {
            "jsonrpc": "2.0",
            "id": "current-data-001",
            "method": "currentData",
            "params": {
                "water0/Status": "ONLINE",
                "water0/AvailablePowerKw": 62,
                "water0/Faulted": False,
                "gas0/Status": "ONLINE",
                "gas0/AvailablePowerKw": 41,
                "gas0/Faulted": False,
                "battery0/Status": "ONLINE",
                "battery0/StateOfChargePct": 84,
                "battery0/AvailableDischargeKw": 35,
                "battery0/AvailableChargeKw": 8,
                "battery0/SupportAvailable": True,
                "battery0/Faulted": False,
            },
        },
    )

    assert payload["id"] == "current-data-001"
    assert payload["result"]["status"] == "ok"
    assert payload["result"]["contractVersion"] == "power-system/v1"
    assert payload["result"]["updatedComponents"] == ["battery0", "gas0", "water0"]

    water_response = client.get("/api/v1/components/water0")
    assert water_response.status_code == 200
    assert water_response.get_json()["channels"]["AvailablePowerKw"] == 62.0

    battery_response = client.get("/api/v1/components/battery0")
    assert battery_response.status_code == 200
    assert battery_response.get_json()["channels"]["StateOfChargePct"] == 84.0

    log_response = client.get("/api/v1/exchange-log")
    entries = log_response.get_json()["entries"]
    current_data_entries = [entry for entry in entries if entry["action"] == "jsonrpc.currentData"]
    assert len(current_data_entries) == 3
    assert {entry["componentId"] for entry in current_data_entries} == {"water0", "gas0", "battery0"}
    assert all(entry["origin"] == "subsystem" for entry in current_data_entries)
    assert all(entry["response"]["jsonrpc"] == "2.0" for entry in current_data_entries)
    assert all(entry["response"]["id"] == "current-data-001" for entry in current_data_entries)
    assert {tuple(entry["response"]["result"]["updatedComponents"]) for entry in current_data_entries} == {
        ("water0",),
        ("gas0",),
        ("battery0",),
    }


def test_jsonrpc_current_data_rejects_power_output_updates(client: FlaskClient) -> None:
    response = client.post(
        "/jsonrpc",
        json={
            "jsonrpc": "2.0",
            "id": "bad-current-data-001",
            "method": "currentData",
            "params": {
                "power0/Mode": "NORMAL",
            },
        },
    )

    assert response.status_code == 400
    payload = response.get_json()
    assert payload["id"] == "bad-current-data-001"
    assert payload["error"]["code"] == -32602
    assert payload["error"]["message"] == "Unsupported currentData target: power0"

    log_response = client.get("/api/v1/exchange-log")
    entries = log_response.get_json()["entries"]
    assert entries[0]["origin"] == "subsystem"
    assert entries[0]["action"] == "jsonrpc.currentData"
    assert entries[0]["response"]["jsonrpc"] == "2.0"
    assert entries[0]["response"]["id"] == "bad-current-data-001"
    assert entries[0]["response"]["error"]["message"] == "Unsupported currentData target: power0"


def test_jsonrpc_current_data_rejects_unknown_channels_without_updating(client: FlaskClient) -> None:
    _post_input(
        client,
        "water0",
        {
            "Status": "ONLINE",
            "AvailablePowerKw": 55,
            "Faulted": False,
        },
    )

    response = client.post(
        "/jsonrpc",
        json={
            "jsonrpc": "2.0",
            "id": "bad-current-data-channel-001",
            "method": "currentData",
            "params": {
                "water0/AvailablePowerKW": 99,
            },
        },
    )

    assert response.status_code == 400
    payload = response.get_json()
    assert isinstance(payload, dict)
    assert payload["id"] == "bad-current-data-channel-001"
    error = payload["error"]
    assert isinstance(error, dict)
    assert error["code"] == -32602
    assert error["message"] == "Unsupported channel(s): AvailablePowerKW"

    water_response = client.get("/api/v1/components/water0")
    assert water_response.status_code == 200
    assert water_response.get_json()["channels"]["AvailablePowerKw"] == 55.0


def test_jsonrpc_subscribe_channels_returns_initial_snapshot(client: FlaskClient) -> None:
    payload = _post_jsonrpc(
        client,
        {
            "jsonrpc": "2.0",
            "id": "subscribe-001",
            "method": "subscribeChannels",
            "params": {
                "count": 2,
                "channels": [
                    "water0/Status",
                    "power0/Mode",
                ],
            },
        },
    )

    assert payload["id"] == "subscribe-001"
    assert payload["result"]["status"] == "ok"
    assert payload["result"]["contractVersion"] == "power-system/v1"
    assert payload["result"]["subscriptionId"] == "subscription-1"
    assert payload["result"]["transport"] == "sse"
    assert payload["result"]["streamUrl"] == "/api/v1/stream/channels/subscription-1"
    assert payload["result"]["channels"] == ["water0/Status", "power0/Mode"]
    assert payload["result"]["count"] == 2
    assert payload["result"]["currentData"]["water0/Status"] == "OFFLINE"
    assert payload["result"]["currentData"]["power0/Mode"] == "OUTAGE"


def test_subscription_stream_emits_current_data_notification(client: FlaskClient) -> None:
    payload = _post_jsonrpc(
        client,
        {
            "jsonrpc": "2.0",
            "id": "subscribe-stream-001",
            "method": "subscribeChannels",
            "params": {
                "count": 1,
                "channels": [
                    "water0/Status",
                    "power0/DispatchAckState",
                ],
            },
        },
    )

    response = client.get(f"{payload['result']['streamUrl']}?once=true")

    assert response.status_code == 200
    assert response.mimetype == "text/event-stream"
    body = response.get_data(as_text=True)
    assert "event: currentData" in body
    data_line = next(line for line in body.splitlines() if line.startswith("data: "))
    stream_payload = json.loads(data_line.removeprefix("data: "))
    assert stream_payload["jsonrpc"] == "2.0"
    assert stream_payload["method"] == "currentData"
    assert stream_payload["contractVersion"] == "power-system/v1"
    assert stream_payload["subscriptionId"] == "subscription-1"
    assert stream_payload["params"]["water0/Status"] == "OFFLINE"
    assert stream_payload["params"]["power0/DispatchAckState"] == "NONE"


def test_jsonrpc_get_contract_returns_integration_catalog(client: FlaskClient) -> None:
    payload = _post_jsonrpc(
        client,
        {
            "jsonrpc": "2.0",
            "id": "contract-001",
            "method": "getContract",
            "params": {},
        },
    )

    assert payload["id"] == "contract-001"
    assert payload["result"]["contractVersion"] == "power-system/v1"
    assert payload["result"]["components"]["power0"]["role"] == "coordinator"


def test_jsonrpc_get_channel_catalog_for_component(client: FlaskClient) -> None:
    payload = _post_jsonrpc(
        client,
        {
            "jsonrpc": "2.0",
            "id": "catalog-001",
            "method": "componentJsonApi",
            "params": {
                "componentId": "power0",
                "payload": {
                    "method": "getChannelCatalog",
                    "params": {},
                },
            },
        },
    )

    assert payload["id"] == "catalog-001"
    assert payload["result"]["contractVersion"] == "power-system/v1"
    assert payload["result"]["component"]["componentId"] == "power0"
    assert "BatteryRequestedChargeKw" in payload["result"]["component"]["channels"]
    assert "BatteryRequestedDischargeKw" in payload["result"]["component"]["channels"]


def test_jsonrpc_subscribe_channels_rejects_unknown_channel(client: FlaskClient) -> None:
    response = client.post(
        "/jsonrpc",
        json={
            "jsonrpc": "2.0",
            "id": "bad-subscribe-001",
            "method": "subscribeChannels",
            "params": {
                "count": 1,
                "channels": ["water0/UnknownChannel"],
            },
        },
    )

    assert response.status_code == 400
    payload = response.get_json()
    assert payload["id"] == "bad-subscribe-001"
    assert payload["error"]["code"] == -32602
    assert payload["error"]["message"] == "Unsupported channel: water0/UnknownChannel"


def test_jsonrpc_rejects_unknown_top_level_method(client: FlaskClient) -> None:
    response = client.post(
        "/jsonrpc",
        json={
            "jsonrpc": "2.0",
            "id": "bad-001",
            "method": "unknownMethod",
            "params": {},
        },
    )

    assert response.status_code == 400
    payload = response.get_json()
    assert payload["id"] == "bad-001"
    assert payload["error"]["code"] == -32601
    assert payload["error"]["message"] == "Unsupported top-level method: unknownMethod"

    log_response = client.get("/api/v1/exchange-log")
    entries = log_response.get_json()["entries"]
    assert entries[0]["origin"] == "observer"
    assert entries[0]["action"] == "jsonrpc.unknownMethod"
    assert entries[0]["response"]["jsonrpc"] == "2.0"
    assert entries[0]["response"]["id"] == "bad-001"
    assert entries[0]["response"]["error"]["message"] == "Unsupported top-level method: unknownMethod"


def test_jsonrpc_rejects_invalid_version(client: FlaskClient) -> None:
    response = client.post(
        "/jsonrpc",
        json={
            "jsonrpc": "1.0",
            "id": "bad-version-001",
            "method": "componentJsonApi",
            "params": {},
        },
    )

    assert response.status_code == 400
    payload = response.get_json()
    assert payload["id"] == "bad-version-001"
    assert payload["error"]["code"] == -32600
    assert payload["error"]["message"] == "Invalid JSON-RPC version: expected '2.0'."

    log_response = client.get("/api/v1/exchange-log")
    entries = log_response.get_json()["entries"]
    assert entries[0]["origin"] == "observer"
    assert entries[0]["action"] == "jsonrpc.invalidVersion"
    assert entries[0]["response"]["jsonrpc"] == "2.0"
    assert entries[0]["response"]["id"] == "bad-version-001"


def test_tick_endpoint_returns_normal_mode(client: FlaskClient) -> None:
    _post_input(
        client,
        "water0",
        {
            "Status": "ONLINE",
            "AvailablePowerKw": 60,
            "Faulted": False,
        },
    )
    _post_input(
        client,
        "gas0",
        {
            "Status": "ONLINE",
            "AvailablePowerKw": 50,
            "Faulted": False,
        },
    )
    _post_input(
        client,
        "battery0",
        {
            "Status": "ONLINE",
            "StateOfChargePct": 80,
            "AvailableDischargeKw": 30,
            "AvailableChargeKw": 0,
            "SupportAvailable": True,
            "Faulted": False,
        },
    )

    response = client.post("/api/v1/cycle/tick")

    assert response.status_code == 200
    assert response.get_json()["channels"]["Mode"] == "NORMAL"
    assert response.get_json()["channels"]["DispatchMode"] == "PRIMARY_ONLY"
    assert response.get_json()["channels"]["DispatchAckState"] == "PENDING"
    assert response.get_json()["channels"]["WaterDispatchAckState"] == "PENDING"
    assert response.get_json()["channels"]["GasDispatchAckState"] == "PENDING"
    assert response.get_json()["channels"]["BatteryDispatchAckState"] == "NONE"
    assert response.get_json()["channels"]["WaterRequestedPowerKw"] == 60.0
    assert response.get_json()["channels"]["GasRequestedPowerKw"] == 40.0
    assert response.get_json()["channels"]["SurplusPrimaryPowerKw"] == 10.0
    assert response.get_json()["channels"]["BatteryRequestedChargeKw"] == 0.0
    assert response.get_json()["channels"]["BatteryRequestedDischargeKw"] == 0.0
    assert response.get_json()["channels"]["LoadShedRequestedKw"] == 0.0

    log_response = client.get("/api/v1/exchange-log")
    entries = log_response.get_json()["entries"]
    transition_entries = [entry for entry in entries if entry["action"] == "power.modeTransition"]
    assert len(transition_entries) == 1
    assert transition_entries[0]["componentId"] == "power0"
    assert transition_entries[0]["response"]["transition"]["from"] == "OUTAGE"
    assert transition_entries[0]["response"]["transition"]["to"] == "NORMAL"

    timedata_response = client.get("/api/v1/timedata")
    timedata_payload = timedata_response.get_json()
    assert timedata_payload["count"] == 2
    assert timedata_payload["latest"]["trigger"] == "rest.tick"
    assert timedata_payload["latest"]["power"]["Mode"] == "NORMAL"
    assert timedata_payload["latest"]["power"]["DispatchMode"] == "PRIMARY_ONLY"

    alerts_response = client.get("/api/v1/alerts")
    assert alerts_response.status_code == 200
    assert alerts_response.get_json()["count"] == 0


def test_dispatch_acknowledgement_lifecycle(client: FlaskClient) -> None:
    _post_input(
        client,
        "water0",
        {
            "Status": "ONLINE",
            "AvailablePowerKw": 40,
            "Faulted": False,
        },
    )
    _post_input(
        client,
        "gas0",
        {
            "Status": "ONLINE",
            "AvailablePowerKw": 20,
            "Faulted": False,
        },
    )
    _post_input(
        client,
        "battery0",
        {
            "Status": "ONLINE",
            "StateOfChargePct": 75,
            "AvailableDischargeKw": 45,
            "AvailableChargeKw": 0,
            "SupportAvailable": True,
            "Faulted": False,
        },
    )
    tick_response = client.post("/api/v1/cycle/tick")
    channels = tick_response.get_json()["channels"]
    dispatch_request_id = channels["DispatchRequestId"]

    assert channels["DispatchAckState"] == "PENDING"
    assert channels["WaterDispatchAckState"] == "PENDING"
    assert channels["GasDispatchAckState"] == "PENDING"
    assert channels["BatteryDispatchAckState"] == "PENDING"
    assert channels["LastDispatchAckTs"] is None

    water_ack = _post_jsonrpc(
        client,
        {
            "jsonrpc": "2.0",
            "id": "water-ack-001",
            "method": "componentJsonApi",
            "params": {
                "componentId": "water0",
                "payload": {
                    "method": "ackDispatch",
                    "params": {
                        "dispatchRequestId": dispatch_request_id,
                        "status": "ACCEPTED",
                    },
                },
            },
        },
    )

    assert water_ack["result"]["acknowledged"] is True
    assert water_ack["result"]["channels"]["WaterDispatchAckState"] == "ACCEPTED"
    assert water_ack["result"]["channels"]["DispatchAckState"] == "PARTIAL"

    for component_id, status in {
        "gas0": "APPLIED",
        "battery0": "ACCEPTED",
    }.items():
        _post_jsonrpc(
            client,
            {
                "jsonrpc": "2.0",
                "id": f"{component_id}-ack-001",
                "method": "componentJsonApi",
                "params": {
                    "componentId": component_id,
                    "payload": {
                        "method": "ackDispatch",
                        "params": {
                            "dispatchRequestId": dispatch_request_id,
                            "status": status,
                        },
                    },
                },
            },
        )

    power_response = client.get("/api/v1/components/power0/channels")
    power_channels = power_response.get_json()
    assert power_channels["DispatchRequestId"] == dispatch_request_id
    assert power_channels["DispatchAckState"] == "ACCEPTED"
    assert power_channels["GasDispatchAckState"] == "APPLIED"
    assert power_channels["LastDispatchAckTs"] is not None

    repeat_tick_response = client.post("/api/v1/cycle/tick")
    repeat_channels = repeat_tick_response.get_json()["channels"]
    assert repeat_channels["DispatchRequestId"] == dispatch_request_id
    assert repeat_channels["DispatchAckState"] == "ACCEPTED"


def test_dispatch_ack_rejects_stale_request_id(client: FlaskClient) -> None:
    response = client.post(
        "/jsonrpc",
        json={
            "jsonrpc": "2.0",
            "id": "stale-ack-001",
            "method": "componentJsonApi",
            "params": {
                "componentId": "water0",
                "payload": {
                    "method": "ackDispatch",
                    "params": {
                        "dispatchRequestId": "dispatch-stale",
                        "status": "ACCEPTED",
                    },
                },
            },
        },
    )

    assert response.status_code == 400
    payload = response.get_json()
    assert payload["error"]["code"] == -32602
    assert "does not match the active dispatch request" in payload["error"]["message"]


def test_battery_supported_cycle_raises_battery_support_alert(client: FlaskClient) -> None:
    _post_input(
        client,
        "water0",
        {
            "Status": "ONLINE",
            "AvailablePowerKw": 40,
            "Faulted": False,
        },
    )
    _post_input(
        client,
        "gas0",
        {
            "Status": "ONLINE",
            "AvailablePowerKw": 20,
            "Faulted": False,
        },
    )
    _post_input(
        client,
        "battery0",
        {
            "Status": "ONLINE",
            "StateOfChargePct": 75,
            "AvailableDischargeKw": 45,
            "AvailableChargeKw": 0,
            "SupportAvailable": True,
            "Faulted": False,
        },
    )

    response = client.post("/api/v1/cycle/tick")

    assert response.status_code == 200
    assert response.get_json()["channels"]["Mode"] == "BATTERY_SUPPORTED"
    assert response.get_json()["channels"]["DispatchMode"] == "BATTERY_FALLBACK"
    assert response.get_json()["channels"]["BatteryRequestedDischargeKw"] == 40.0

    alerts_response = client.get("/api/v1/alerts")
    alerts_payload = alerts_response.get_json()
    alert_codes = {entry["code"] for entry in alerts_payload["entries"]}
    assert "BATTERY_SUPPORT_ACTIVE" in alert_codes
    assert "OUTAGE" not in alert_codes


def test_faulted_input_raises_subsystem_fault_alert(client: FlaskClient) -> None:
    _post_input(
        client,
        "water0",
        {
            "Status": "ONLINE",
            "AvailablePowerKw": 60,
            "Faulted": True,
        },
    )
    _post_input(
        client,
        "gas0",
        {
            "Status": "ONLINE",
            "AvailablePowerKw": 50,
            "Faulted": False,
        },
    )
    _post_input(
        client,
        "battery0",
        {
            "Status": "ONLINE",
            "StateOfChargePct": 80,
            "AvailableDischargeKw": 60,
            "AvailableChargeKw": 0,
            "SupportAvailable": True,
            "Faulted": False,
        },
    )

    response = client.post("/api/v1/cycle/tick")

    assert response.status_code == 200

    alerts_response = client.get("/api/v1/alerts")
    alerts_payload = alerts_response.get_json()
    assert any(
        entry["code"] == "SUBSYSTEM_FAULT" and entry["componentId"] == "water0"
        for entry in alerts_payload["entries"]
    )


def test_stale_input_raises_input_timeout_alert(client: FlaskClient) -> None:
    _post_input(
        client,
        "water0",
        {
            "Status": "ONLINE",
            "AvailablePowerKw": 60,
            "Faulted": False,
            "LastUpdateTs": "2020-01-01T00:00:00Z",
        },
    )
    _post_input(
        client,
        "gas0",
        {
            "Status": "ONLINE",
            "AvailablePowerKw": 120,
            "Faulted": False,
        },
    )

    response = client.post("/api/v1/cycle/tick")

    assert response.status_code == 200
    assert response.get_json()["channels"]["Mode"] == "NORMAL"

    alerts_response = client.get("/api/v1/alerts")
    alerts_payload = alerts_response.get_json()
    assert any(
        entry["code"] == "INPUT_TIMEOUT" and entry["componentId"] == "water0"
        for entry in alerts_payload["entries"]
    )


def test_power_channels_endpoint_reflects_latest_state(client: FlaskClient) -> None:
    _post_input(
        client,
        "water0",
        {
            "Status": "ONLINE",
            "AvailablePowerKw": 40,
            "Faulted": False,
        },
    )
    _post_input(
        client,
        "gas0",
        {
            "Status": "ONLINE",
            "AvailablePowerKw": 20,
            "Faulted": False,
        },
    )
    _post_input(
        client,
        "battery0",
        {
            "Status": "ONLINE",
            "StateOfChargePct": 75,
            "AvailableDischargeKw": 45,
            "AvailableChargeKw": 0,
            "SupportAvailable": True,
            "Faulted": False,
        },
    )
    client.post("/api/v1/cycle/tick")

    response = client.get("/api/v1/components/power0/channels")

    assert response.status_code == 200
    assert response.get_json()["Mode"] == "BATTERY_SUPPORTED"
    assert response.get_json()["DispatchMode"] == "BATTERY_FALLBACK"
    assert response.get_json()["BatteryRequestedDischargeKw"] == 40.0


def test_component_endpoint_returns_source_channels(client: FlaskClient) -> None:
    _post_input(
        client,
        "water0",
        {
            "Status": "ONLINE",
            "AvailablePowerKw": 55,
            "Faulted": False,
        },
    )

    response = client.get("/api/v1/components/water0")

    assert response.status_code == 200
    assert response.get_json()["channels"]["Status"] == "ONLINE"
    assert response.get_json()["channels"]["AvailablePowerKw"] == 55.0


def test_scenario_endpoint_applies_fixed_state(client: FlaskClient) -> None:
    response = client.post("/api/v1/scenarios/battery_supported")

    assert response.status_code == 200
    assert response.get_json()["input_mode"] == "battery_supported"
    assert response.get_json()["channels"]["Mode"] == "BATTERY_SUPPORTED"


def test_input_mode_endpoint_defaults_to_realistic(client: FlaskClient) -> None:
    response = client.get("/api/v1/input-mode")

    assert response.status_code == 200
    payload = response.get_json()
    assert payload["mode"] == "realistic"
    assert "realistic" in payload["available_modes"]
    assert "demo_cycle" not in payload["available_modes"]
    assert payload["feeder"]["running"] is False


def test_input_mode_update_starts_fixed_feeder(client: FlaskClient) -> None:
    response = client.post(
        "/api/v1/input-mode",
        json={"mode": "normal", "interval_s": 10.0},
    )

    assert response.status_code == 200
    payload = response.get_json()
    assert payload["mode"] == "normal"
    assert payload["last_scenario"] == "normal"
    assert payload["feeder"]["running"] is True
    assert payload["feeder"]["profile"] == "normal"
    assert payload["channels"]["Mode"] == "NORMAL"


def test_input_mode_realistic_stops_feeder_and_resets_inputs(client: FlaskClient) -> None:
    client.post(
        "/api/v1/input-mode",
        json={"mode": "battery_supported", "interval_s": 10.0},
    )

    response = client.post("/api/v1/input-mode", json={"mode": "realistic"})

    assert response.status_code == 200
    payload = response.get_json()
    assert payload["mode"] == "realistic"
    assert payload["feeder"]["running"] is False
    assert payload["channels"]["Mode"] == "OUTAGE"

    water_response = client.get("/api/v1/components/water0")
    water_channels = water_response.get_json()["channels"]
    assert water_channels["Status"] == "OFFLINE"
    assert water_channels["AvailablePowerKw"] == 0.0


def test_input_mode_rejects_unknown_mode(client: FlaskClient) -> None:
    response = client.post("/api/v1/input-mode", json={"mode": "demo_cycle"})

    assert response.status_code == 400
    assert "demo_cycle" not in response.get_json()["available_modes"]


def test_configured_fixed_input_mode_starts_matching_feeder() -> None:
    flask_app = create_app(
        {
            "TESTING": True,
            "required_load_kw": 100.0,
            "input_timeout_s": 5.0,
            "cycle_interval_s": 1.0,
            "auto_tick_enabled": False,
            "history_storage_path": None,
            "input_mode": "normal",
            "feeder_default_interval_s": 10.0,
        }
    )
    try:
        with flask_app.test_client() as client:
            response = client.get("/api/v1/health")

        assert response.status_code == 200
        payload = response.get_json()
        assert payload["input_mode"] == "normal"
        assert payload["mode"] == "NORMAL"
        assert payload["feeder"]["running"] is True
        assert payload["feeder"]["profile"] == "normal"
    finally:
        flask_app.extensions["power_feeder"].stop()


def test_feeder_start_endpoint_reports_running_status(client: FlaskClient) -> None:
    response = client.post(
        "/api/v1/feeder/start",
        json={"profile": "normal", "interval_s": 10.0},
    )

    assert response.status_code == 200
    assert response.get_json()["mode"] == "normal"
    assert response.get_json()["feeder"]["running"] is True
    assert response.get_json()["feeder"]["profile"] == "normal"

    log_response = client.get("/api/v1/exchange-log")
    entries = log_response.get_json()["entries"]
    assert any(entry["origin"] == "feeder" and entry["action"] == "scenarioHeartbeat" for entry in entries)


def test_feeder_stop_endpoint_reports_stopped_status(client: FlaskClient) -> None:
    client.post(
        "/api/v1/feeder/start",
        json={"profile": "normal", "interval_s": 0.5},
    )

    response = client.post("/api/v1/feeder/stop")

    assert response.status_code == 200
    assert response.get_json()["mode"] == "realistic"
    assert response.get_json()["feeder"]["running"] is False
