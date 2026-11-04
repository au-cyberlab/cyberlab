from __future__ import annotations

from typing import TYPE_CHECKING, Any

from src.main import create_app

if TYPE_CHECKING:
    from pathlib import Path

    from flask.testing import FlaskClient


def _create_history_app(
    history_path: Path,
    config_override: dict[str, Any] | None = None,
) -> Any:
    config = {
        "TESTING": True,
        "required_load_kw": 100.0,
        "input_timeout_s": 5.0,
        "cycle_interval_s": 1.0,
        "auto_tick_enabled": False,
        "history_storage_path": str(history_path),
        "history_query_limit": 50,
    }
    if config_override is not None:
        config.update(config_override)
    return create_app(config)


def _post_input(client: FlaskClient, component_id: str, channels: dict[str, Any]) -> None:
    response = client.post(f"/api/v1/inputs/{component_id}", json={"channels": channels})
    assert response.status_code == 200


def _post_ack(
    client: FlaskClient,
    *,
    component_id: str,
    dispatch_request_id: str,
    status: str = "ACCEPTED",
) -> dict[str, Any]:
    response = client.post(
        "/jsonrpc",
        json={
            "jsonrpc": "2.0",
            "id": f"{component_id}-history-ack",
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
    assert response.status_code == 200
    payload = response.get_json()
    assert isinstance(payload, dict)
    return payload


def _seed_historian_flow(client: FlaskClient) -> tuple[str, str]:
    active_alerts = client.get("/api/v1/alerts").get_json()["entries"]
    outage_alert_id = active_alerts[0]["id"]
    ack_alert_response = client.post(
        f"/api/v1/alerts/{outage_alert_id}/ack",
        json={"operator": "operator-1", "note": "Startup outage acknowledged."},
    )
    assert ack_alert_response.status_code == 200
    assert ack_alert_response.get_json()["alert"]["ackState"] == "ACKNOWLEDGED"

    _post_input(
        client,
        "water0",
        {"Status": "ONLINE", "AvailablePowerKw": 40, "Faulted": False},
    )
    _post_input(
        client,
        "gas0",
        {"Status": "ONLINE", "AvailablePowerKw": 20, "Faulted": False},
    )
    _post_input(
        client,
        "battery0",
        {
            "Status": "ONLINE",
            "StateOfChargePct": 80,
            "AvailableDischargeKw": 45,
            "AvailableChargeKw": 0,
            "SupportAvailable": True,
            "Faulted": False,
        },
    )
    tick_response = client.post("/api/v1/cycle/tick")
    assert tick_response.status_code == 200
    dispatch_request_id = tick_response.get_json()["channels"]["DispatchRequestId"]

    ack_payload = _post_ack(
        client,
        component_id="water0",
        dispatch_request_id=dispatch_request_id,
    )
    assert ack_payload["result"]["channels"]["WaterDispatchAckState"] == "ACCEPTED"
    return outage_alert_id, dispatch_request_id


def _assert_historian_before_restart(
    client: FlaskClient,
    *,
    history_path: Path,
    outage_alert_id: str,
    dispatch_request_id: str,
) -> None:
    summary = client.get("/api/v1/history").get_json()
    assert summary["enabled"] is True
    assert summary["path"] == str(history_path)
    assert summary["communicationEventCount"] >= 5
    assert summary["systemLogCount"] >= 1
    assert summary["timedataSampleCount"] >= 2
    assert summary["dispatchAckEventCount"] == 1
    assert summary["alertLifecycleEventCount"] >= 4

    timedata = client.get("/api/v1/history/timedata?limit=2").get_json()
    assert timedata["count"] == 2
    assert timedata["latest"]["power"]["DispatchRequestId"] == dispatch_request_id

    exchange_log = client.get("/api/v1/history/exchange-log?limit=10").get_json()
    assert any(entry["action"] == "jsonrpc.ackDispatch" for entry in exchange_log["entries"])

    dispatch_acks = client.get("/api/v1/history/dispatch-acks").get_json()
    assert dispatch_acks["count"] == 1
    assert dispatch_acks["entries"][0]["dispatchRequestId"] == dispatch_request_id
    assert dispatch_acks["entries"][0]["componentId"] == "water0"
    assert dispatch_acks["entries"][0]["ackStatus"] == "ACCEPTED"

    alert_history = client.get("/api/v1/history/alerts?limit=10").get_json()
    event_types = {entry["eventType"] for entry in alert_history["entries"]}
    assert {"RAISED", "ACKNOWLEDGED", "CLEARED"} <= event_types
    assert any(
        entry["alertId"] == outage_alert_id
        and entry["eventType"] == "ACKNOWLEDGED"
        and entry["acknowledgedBy"] == "operator-1"
        for entry in alert_history["entries"]
    )


def _assert_historian_after_restart(
    client: FlaskClient,
    *,
    outage_alert_id: str,
    dispatch_request_id: str,
) -> None:
    dispatch_acks = client.get("/api/v1/history/dispatch-acks").get_json()
    assert dispatch_acks["count"] == 1
    assert dispatch_acks["entries"][0]["dispatchRequestId"] == dispatch_request_id
    alert_history = client.get("/api/v1/history/alerts?limit=10").get_json()
    assert any(
        entry["alertId"] == outage_alert_id
        and entry["eventType"] == "CLEARED"
        for entry in alert_history["entries"]
    )


def test_history_endpoint_reports_disabled_when_storage_is_off(client: FlaskClient) -> None:
    response = client.get("/api/v1/history")

    assert response.status_code == 200
    assert response.get_json() == {"enabled": False}

    timedata_response = client.get("/api/v1/history/timedata")
    assert timedata_response.status_code == 404
    assert timedata_response.get_json()["message"] == "History storage is disabled."

    alert_history_response = client.get("/api/v1/history/alerts")
    assert alert_history_response.status_code == 404
    assert alert_history_response.get_json()["message"] == "History storage is disabled."


def test_sqlite_historian_persists_audit_trails_across_app_restarts(tmp_path: Path) -> None:
    history_path = tmp_path / "power-history.sqlite3"
    app = _create_history_app(history_path)

    with app.test_client() as client:
        outage_alert_id, dispatch_request_id = _seed_historian_flow(client)
        _assert_historian_before_restart(
            client,
            history_path=history_path,
            outage_alert_id=outage_alert_id,
            dispatch_request_id=dispatch_request_id,
        )

    feeder = app.extensions.get("power_feeder")
    if feeder is not None:
        feeder.stop()

    restarted_app = _create_history_app(history_path)
    with restarted_app.test_client() as restarted_client:
        _assert_historian_after_restart(
            restarted_client,
            outage_alert_id=outage_alert_id,
            dispatch_request_id=dispatch_request_id,
        )

    restarted_feeder = restarted_app.extensions.get("power_feeder")
    if restarted_feeder is not None:
        restarted_feeder.stop()


def test_sqlite_historian_prunes_timedata_and_returns_aggregates(
    tmp_path: Path,
) -> None:
    history_path = tmp_path / "power-history.sqlite3"
    app = _create_history_app(
        history_path,
        {
            "history_retention_max_rows": {"timedata_samples": 3},
            "history_aggregate_default_bucket_ms": 1_000_000_000_000,
        },
    )

    with app.test_client() as client:
        for available_power_kw in [10, 20, 30, 40, 50]:
            _post_input(
                client,
                "water0",
                {
                    "Status": "ONLINE",
                    "AvailablePowerKw": available_power_kw,
                    "Faulted": False,
                },
            )
            _post_input(
                client,
                "gas0",
                {"Status": "ONLINE", "AvailablePowerKw": 0, "Faulted": False},
            )
            response = client.post("/api/v1/cycle/tick")
            assert response.status_code == 200

        summary = client.get("/api/v1/history").get_json()
        assert summary["retentionMaxRows"] == {"timedata_samples": 3}
        assert summary["timedataSampleCount"] == 3

        timedata = client.get("/api/v1/history/timedata?limit=10").get_json()
        totals = [
            entry["power"]["TotalAvailablePowerKw"]
            for entry in timedata["entries"]
        ]
        assert timedata["count"] == 3
        assert totals == [30.0, 40.0, 50.0]

        aggregate = client.get(
            "/api/v1/history/timedata/aggregate"
            "?channel=power0/TotalAvailablePowerKw&limit=10"
        ).get_json()
        assert aggregate["bucketMs"] == 1_000_000_000_000
        assert aggregate["channels"] == ["power0/TotalAvailablePowerKw"]
        assert aggregate["count"] == 1
        stats = aggregate["entries"][0]["channels"]["power0/TotalAvailablePowerKw"]
        assert stats == {
            "sampleCount": 3,
            "avg": 40.0,
            "min": 30.0,
            "max": 50.0,
            "last": 50.0,
        }

        invalid_channel_response = client.get(
            "/api/v1/history/timedata/aggregate?channel=power0/NotAChannel"
        )
        assert invalid_channel_response.status_code == 400
        assert invalid_channel_response.get_json()["message"] == (
            "Unsupported channel: power0/NotAChannel"
        )

    feeder = app.extensions.get("power_feeder")
    if feeder is not None:
        feeder.stop()
