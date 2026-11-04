from __future__ import annotations

import re
from pathlib import Path

import pytest
from flask.testing import FlaskClient

from src.models import to_iso8601, utc_now


PROTOCOL_DOC_PATH = Path(__file__).resolve().parents[1] / "docs" / "core-system-json-protocol.md"


def _jsonrpc(client: FlaskClient, body: dict[str, object]) -> dict[str, object]:
    response = client.post("/jsonrpc", json=body)
    assert response.status_code == 200
    payload = response.get_json()
    assert isinstance(payload, dict)
    return payload


def _component_jsonrpc(
    component_id: str,
    method: str,
    params: dict[str, object] | None = None,
    request_id: str | None = None,
) -> dict[str, object]:
    return {
        "jsonrpc": "2.0",
        "id": request_id or f"{component_id}-{method}-conformance",
        "method": "componentJsonApi",
        "params": {
            "componentId": component_id,
            "payload": {
                "method": method,
                "params": params or {},
            },
        },
    }


def _seed_dispatch(client: FlaskClient) -> dict[str, object]:
    telemetry_ts = to_iso8601(utc_now())
    telemetry_payload = {
        "jsonrpc": "2.0",
        "id": "conformance-telemetry-0001",
        "method": "currentData",
        "params": {
            "water0/Status": "ONLINE",
            "water0/AvailablePowerKw": 42.0,
            "water0/Faulted": False,
            "water0/LastUpdateTs": telemetry_ts,
            "gas0/Status": "ONLINE",
            "gas0/AvailablePowerKw": 28.0,
            "gas0/Faulted": False,
            "gas0/LastUpdateTs": telemetry_ts,
            "battery0/Status": "ONLINE",
            "battery0/StateOfChargePct": 80.0,
            "battery0/AvailableDischargeKw": 45.0,
            "battery0/AvailableChargeKw": 8.0,
            "battery0/SupportAvailable": True,
            "battery0/Faulted": False,
            "battery0/LastUpdateTs": telemetry_ts,
        },
    }

    telemetry_response = _jsonrpc(client, telemetry_payload)
    assert telemetry_response["result"]["contractVersion"] == "power-system/v1"
    assert telemetry_response["result"]["updatedComponents"] == [
        "battery0",
        "gas0",
        "water0",
    ]

    tick_response = _jsonrpc(
        client,
        _component_jsonrpc(
            "power0",
            "tick",
            request_id="power-tick-conformance-0001",
        ),
    )
    dispatch_channels = tick_response["result"]["channels"]
    assert dispatch_channels["Mode"] == "BATTERY_SUPPORTED"
    assert dispatch_channels["DispatchMode"] == "BATTERY_FALLBACK"
    assert dispatch_channels["DispatchAckState"] == "PENDING"
    return dispatch_channels


def _ack_dispatch(
    client: FlaskClient,
    *,
    component_id: str,
    dispatch_request_id: str,
    status: str,
    expected_status_code: int = 200,
) -> dict[str, object]:
    response = client.post(
        "/jsonrpc",
        json=_component_jsonrpc(
            component_id,
            "ackDispatch",
            {
                "dispatchRequestId": dispatch_request_id,
                "status": status,
            },
            request_id=f"{component_id}-{status.lower()}-ack-conformance",
        ),
    )
    assert response.status_code == expected_status_code
    payload = response.get_json()
    assert isinstance(payload, dict)
    return payload


def _extract_section(markdown: str, heading_pattern: str) -> str:
    match = re.search(
        rf"^{heading_pattern}\n(?P<section>.*?)(?=^## |\Z)",
        markdown,
        flags=re.MULTILINE | re.DOTALL,
    )
    assert match is not None, f"Missing protocol doc section: {heading_pattern}"
    return match.group("section")


def _extract_component_section(markdown: str, component_id: str) -> str:
    match = re.search(
        rf"^### \d+\.\d+ `{re.escape(component_id)}`\n(?P<section>.*?)(?=^### |^## |\Z)",
        markdown,
        flags=re.MULTILINE | re.DOTALL,
    )
    assert match is not None, f"Missing protocol doc component section: {component_id}"
    return match.group("section")


def _extract_backticked_table_names(section: str) -> set[str]:
    return {
        match.group(1)
        for match in re.finditer(r"^\|\s*`([^`]+)`\s*\|", section, flags=re.MULTILINE)
    }


def _documented_channels(markdown: str, component_id: str) -> set[str]:
    if component_id == "power0":
        section = _extract_section(markdown, r"## 7\. Coordination Output Channels")
    else:
        section = _extract_component_section(markdown, component_id)
    return _extract_backticked_table_names(section)


def test_core_system_json_protocol_conformance_happy_path(client: FlaskClient) -> None:
    dispatch_channels = _seed_dispatch(client)
    dispatch_request_id = dispatch_channels["DispatchRequestId"]
    for component_id in ("water0", "gas0", "battery0"):
        ack_response = _ack_dispatch(
            client,
            component_id=component_id,
            dispatch_request_id=dispatch_request_id,
            status="ACCEPTED",
        )
        assert ack_response["result"]["contractVersion"] == "power-system/v1"
        assert ack_response["result"]["acknowledged"] is True

    power_read = _jsonrpc(
        client,
        {
            "jsonrpc": "2.0",
            "id": "power-read-conformance-0001",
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

    assert power_read["result"]["channels"]["DispatchRequestId"] == dispatch_request_id
    assert power_read["result"]["channels"]["DispatchAckState"] == "ACCEPTED"


@pytest.mark.parametrize(
    ("ack_status", "expected_aggregate"),
    [
        ("ACCEPTED", "PARTIAL"),
        ("APPLIED", "PARTIAL"),
        ("REJECTED", "REJECTED"),
    ],
)
def test_core_system_json_protocol_accepts_subsystem_ack_statuses(
    client: FlaskClient,
    ack_status: str,
    expected_aggregate: str,
) -> None:
    dispatch_channels = _seed_dispatch(client)
    dispatch_request_id = str(dispatch_channels["DispatchRequestId"])

    ack_response = _ack_dispatch(
        client,
        component_id="water0",
        dispatch_request_id=dispatch_request_id,
        status=ack_status,
    )

    channels = ack_response["result"]["channels"]
    assert ack_response["result"]["acknowledged"] is True
    assert ack_response["result"]["ackStatus"] == ack_status
    assert channels["WaterDispatchAckState"] == ack_status
    assert channels["DispatchAckState"] == expected_aggregate


@pytest.mark.parametrize("ack_status", ["NONE", "PENDING", "PARTIAL"])
def test_core_system_json_protocol_rejects_power_owned_ack_statuses(
    client: FlaskClient,
    ack_status: str,
) -> None:
    dispatch_channels = _seed_dispatch(client)

    ack_response = _ack_dispatch(
        client,
        component_id="water0",
        dispatch_request_id=str(dispatch_channels["DispatchRequestId"]),
        status=ack_status,
        expected_status_code=400,
    )

    assert ack_response["error"]["code"] == -32602
    assert ack_response["error"]["message"] == (
        f"Unsupported dispatch acknowledgement status: {ack_status}"
    )


def test_core_system_json_protocol_rejects_unknown_write_channel(client: FlaskClient) -> None:
    response = client.post(
        "/jsonrpc",
        json={
            "jsonrpc": "2.0",
            "id": "bad-channel-conformance-0001",
            "method": "currentData",
            "params": {
                "water0/available_power_kw": 50.0,
            },
        },
    )

    assert response.status_code == 400
    payload = response.get_json()
    assert payload["error"]["code"] == -32602
    assert payload["error"]["message"] == "Unsupported channel(s): available_power_kw"


def test_core_system_json_protocol_rejects_power0_writes(client: FlaskClient) -> None:
    response = client.post(
        "/jsonrpc",
        json={
            "jsonrpc": "2.0",
            "id": "power0-write-conformance-0001",
            "method": "currentData",
            "params": {
                "power0/DispatchMode": "PRIMARY_ONLY",
            },
        },
    )

    assert response.status_code == 400
    payload = response.get_json()
    assert payload["error"]["code"] == -32602
    assert payload["error"]["message"] == "Unsupported currentData target: power0"


def test_core_system_json_protocol_doc_matches_runtime_contract(client: FlaskClient) -> None:
    markdown = PROTOCOL_DOC_PATH.read_text(encoding="utf-8")
    response = client.get("/api/v1/contract")
    assert response.status_code == 200
    contract = response.get_json()
    assert isinstance(contract, dict)

    assert contract["contractVersion"] == "power-system/v1"
    assert "power-system/v1" in markdown

    for component_id in ("water0", "gas0", "battery0", "power0"):
        runtime_channels = set(contract["components"][component_id]["channels"])
        assert _documented_channels(markdown, component_id) == runtime_channels

    documented_top_level_methods = _extract_backticked_table_names(
        _extract_section(markdown, r"Supported top-level JSON-RPC methods:")
    )
    documented_component_methods = _extract_backticked_table_names(
        _extract_section(markdown, r"Supported `componentJsonApi` methods:")
    )
    runtime_methods = {
        *contract["writePath"]["jsonrpcMethods"],
        *contract["readPath"]["jsonrpcMethods"],
    }

    assert {"currentData", "componentJsonApi", "getContract", "subscribeChannels"} <= (
        documented_top_level_methods
    )
    assert {
        "updateChannels",
        "ackDispatch",
        "getChannels",
        "getChannelCatalog",
        "tick",
    } <= documented_component_methods
    for runtime_method in runtime_methods:
        if runtime_method.startswith("componentJsonApi."):
            assert runtime_method.removeprefix("componentJsonApi.") in documented_component_methods
        else:
            assert runtime_method in documented_top_level_methods

    jsonrpc_contract = _jsonrpc(
        client,
        {
            "jsonrpc": "2.0",
            "id": "contract-conformance-0001",
            "method": "getContract",
            "params": {},
        },
    )
    assert jsonrpc_contract["result"]["contractVersion"] == contract["contractVersion"]
