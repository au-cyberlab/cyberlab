import pytest
from unittest.mock import patch, MagicMock
from battery_logic import Battery, BatteryState
import power_client


# helper to make a quick state
def make_state(status, charge_level, power_supplied):
    return BatteryState(
        status=status,
        charge_level=charge_level,
        power_supplied=power_supplied,
    )


def json_response(payload, status_code=200):
    response = MagicMock()
    response.status_code = status_code
    response.text = ""
    response.json.return_value = payload
    return response


# status mapping tests
def test_status_online_for_standby():
    state = make_state("standby", 80.0, 0.0)
    assert power_client._map_status(state) == "ONLINE"

def test_status_online_for_charging():
    state = make_state("charging", 50.0, 0.0)
    assert power_client._map_status(state) == "ONLINE"

def test_status_online_for_discharging():
    state = make_state("discharging", 40.0, 10.0)
    assert power_client._map_status(state) == "ONLINE"

def test_status_online_for_empty_but_not_supporting():
    state = make_state("empty", 0.0, 0.0)
    assert power_client._map_status(state) == "ONLINE"


# state of charge clamping tests
def test_charge_clamped_above_100():
    state = make_state("standby", 110.0, 0.0)
    payload = power_client.build_power_telemetry(state, {"charge_rate": 5, "discharge_rate": 10})
    assert payload["params"]["battery0/StateOfChargePct"] <= 100.0

def test_charge_clamped_below_0():
    state = make_state("empty", -5.0, 0.0)
    payload = power_client.build_power_telemetry(state, {"charge_rate": 5, "discharge_rate": 10})
    assert payload["params"]["battery0/StateOfChargePct"] >= 0.0


# available discharge tests
def test_available_discharge_when_discharging():
    state = make_state("discharging", 50.0, 10.0)
    result = power_client._get_available_discharge_kw(state, 10)
    assert result == 10.0

def test_available_discharge_when_standby():
    state = make_state("standby", 80.0, 0.0)
    result = power_client._get_available_discharge_kw(state, 10)
    assert result == 10.0

def test_available_discharge_when_charging():
    state = make_state("charging", 80.0, 0.0)
    result = power_client._get_available_discharge_kw(state, 10)
    assert result == 0.0

def test_available_discharge_when_empty():
    state = make_state("empty", 0.0, 0.0)
    result = power_client._get_available_discharge_kw(state, 10)
    assert result == 0.0


# available charge tests
def test_available_charge_when_not_full():
    state = make_state("charging", 50.0, 0.0)
    result = power_client._get_available_charge_kw(state, 5)
    assert result == 5.0

def test_available_charge_when_empty():
    state = make_state("empty", 0.0, 0.0)
    result = power_client._get_available_charge_kw(state, 5)
    assert result == 5.0

def test_available_charge_when_full():
    state = make_state("standby", 100.0, 0.0)
    result = power_client._get_available_charge_kw(state, 5)
    assert result == 0.0

def test_available_charge_when_discharging():
    state = make_state("discharging", 50.0, 10.0)
    result = power_client._get_available_charge_kw(state, 5)
    assert result == 0.0


# support available tests
def test_support_available_when_healthy():
    state = make_state("discharging", 80.0, 10.0)
    assert power_client._is_support_available(state, 10) is True

def test_support_available_when_standby_with_charge():
    state = make_state("standby", 80.0, 0.0)
    assert power_client._is_support_available(state, 10) is True

def test_support_not_available_when_empty():
    state = make_state("empty", 0.0, 0.0)
    assert power_client._is_support_available(state, 10) is False

def test_support_not_available_below_min_charge():
    state = make_state("discharging", 5.0, 10.0)
    assert power_client._is_support_available(state, 10) is False

def test_support_not_available_when_charging():
    state = make_state("charging", 80.0, 0.0)
    assert power_client._is_support_available(state, 10) is False


# telemetry interval tests
def test_telemetry_interval_defaults_to_protocol_heartbeat():
    assert power_client.get_telemetry_interval_seconds({}) == 10.0

def test_telemetry_interval_uses_power_integration_config():
    assert power_client.get_telemetry_interval_seconds({"heartbeat_interval_seconds": 15}) == 15.0

def test_telemetry_interval_rejects_invalid_values():
    assert power_client.get_telemetry_interval_seconds({"heartbeat_interval_seconds": 0}) == 10.0
    assert power_client.get_telemetry_interval_seconds({"heartbeat_interval_seconds": "bad"}) == 10.0


# payload shape test
def test_payload_shape():
    state = make_state("discharging", 78.0, 10.0)
    payload = power_client.build_power_telemetry(state, {"charge_rate": 5, "discharge_rate": 10})
    assert payload["jsonrpc"] == "2.0"
    assert payload["method"] == "currentData"
    params = payload["params"]
    assert "battery0/Status" in params
    assert "battery0/OperatingState" in params
    assert "battery0/StateOfChargePct" in params
    assert "battery0/AvailableDischargeKw" in params
    assert "battery0/AvailableChargeKw" in params
    assert "battery0/SupportAvailable" in params
    assert "battery0/ChargeProtectionActive" in params
    assert "battery0/ChargeProtectionMinPct" in params
    assert "battery0/ChargeRecoveryPct" in params
    assert "battery0/Reason" in params
    assert "battery0/Faulted" in params
    assert "battery0/LastUpdateTs" in params

def test_payload_reports_standby_battery_as_available_support():
    state = make_state("standby", 78.0, 0.0)
    payload = power_client.build_power_telemetry(state, {"charge_rate": 5, "discharge_rate": 10})
    params = payload["params"]
    assert params["battery0/AvailableDischargeKw"] == 10.0
    assert params["battery0/SupportAvailable"] is True

def test_payload_reports_support_power_separately_from_discharge_rate():
    state = make_state("standby", 78.0, 0.0)
    payload = power_client.build_power_telemetry(
        state,
        {
            "max_charge": 100,
            "charge_rate": 20,
            "discharge_rate": 20,
            "support_power_kw": 80,
            "charge_protection_min_pct": 20,
        },
    )
    params = payload["params"]
    assert params["battery0/AvailableDischargeKw"] == 80.0
    assert params["battery0/SupportAvailable"] is True

def test_payload_reports_charging_battery_as_unavailable_support():
    state = make_state("charging", 78.0, 0.0)
    payload = power_client.build_power_telemetry(state, {"charge_rate": 5, "discharge_rate": 10})
    params = payload["params"]
    assert params["battery0/AvailableDischargeKw"] == 0.0
    assert params["battery0/SupportAvailable"] is False

def test_payload_reports_empty_battery_as_chargeable_but_not_supporting():
    state = make_state("empty", 0.0, 0.0)
    payload = power_client.build_power_telemetry(state, {"charge_rate": 5, "discharge_rate": 10})
    params = payload["params"]
    assert params["battery0/Status"] == "ONLINE"
    assert params["battery0/AvailableChargeKw"] == 5.0
    assert params["battery0/AvailableDischargeKw"] == 0.0
    assert params["battery0/SupportAvailable"] is False
    assert params["battery0/ChargeProtectionActive"] is True

def test_payload_uses_runtime_charge_protection_hysteresis():
    state = make_state("standby", 40.0, 0.0)
    payload = power_client.build_power_telemetry(
        state,
        {
            "charge_rate": 5,
            "discharge_rate": 10,
            "charge_protection_min_pct": 20,
            "charge_recovery_pct": 60,
            "charge_protection_active": True,
        },
    )
    params = payload["params"]
    assert params["battery0/ChargeProtectionActive"] is True
    assert params["battery0/ChargeProtectionMinPct"] == 20.0
    assert params["battery0/ChargeRecoveryPct"] == 60.0
    assert params["battery0/SupportAvailable"] is False


# mocked HTTP POST tests
def test_send_telemetry_success():
    state = make_state("discharging", 78.0, 10.0)
    mock_response = json_response({"result": {"status": "ok"}})

    with patch("power_client.requests.post", return_value=mock_response) as mock_post:
        power_client.send_telemetry(state, {"charge_rate": 5, "discharge_rate": 10})
        mock_post.assert_called_once()

def test_send_telemetry_connection_error():
    state = make_state("discharging", 78.0, 10.0)

    with patch("power_client.requests.post", side_effect=power_client.requests.exceptions.ConnectionError):
        power_client.send_telemetry(state, {"charge_rate": 5, "discharge_rate": 10})

def test_send_telemetry_timeout():
    state = make_state("discharging", 78.0, 10.0)

    with patch("power_client.requests.post", side_effect=power_client.requests.exceptions.Timeout):
        power_client.send_telemetry(state, {"charge_rate": 5, "discharge_rate": 10})


def test_build_power_read_request_shape():
    payload = power_client.build_power_read_request()
    assert payload["jsonrpc"] == "2.0"
    assert payload["method"] == "componentJsonApi"
    assert payload["params"]["componentId"] == "power0"
    assert payload["params"]["payload"]["method"] == "getChannels"


def test_read_power_channels_success():
    channels = {
        "DispatchRequestId": "dispatch-1",
        "BatteryDispatchAckState": "PENDING",
    }
    mock_response = json_response({"result": {"channels": channels}})

    with patch("power_client.requests.post", return_value=mock_response):
        assert power_client.read_power_channels() == channels


def test_send_dispatch_ack_payload_shape():
    mock_response = json_response({"result": {"acknowledged": True}})

    with patch("power_client.requests.post", return_value=mock_response) as mock_post:
        assert power_client.send_dispatch_ack("dispatch-1", "accepted") is True

    payload = mock_post.call_args.kwargs["json"]
    assert payload["jsonrpc"] == "2.0"
    assert payload["method"] == "componentJsonApi"
    assert payload["params"]["componentId"] == "battery0"
    assert payload["params"]["payload"]["method"] == "ackDispatch"
    assert payload["params"]["payload"]["params"] == {
        "dispatchRequestId": "dispatch-1",
        "status": "ACCEPTED",
    }


def test_dispatch_ack_status_accepts_supported_request():
    state = make_state("standby", 80.0, 0.0)
    status = power_client.select_dispatch_ack_status(
        state,
        {"charge_rate": 5, "discharge_rate": 10},
        {"BatteryRequestedDischargeKw": 10},
    )
    assert status == "ACCEPTED"


def test_dispatch_ack_status_rejects_unsupported_request():
    state = make_state("standby", 80.0, 0.0)
    status = power_client.select_dispatch_ack_status(
        state,
        {"charge_rate": 5, "discharge_rate": 10},
        {"BatteryRequestedDischargeKw": 20},
    )
    assert status == "REJECTED"


def test_dispatch_ack_status_rejects_low_charge():
    state = make_state("standby", 5.0, 0.0)
    status = power_client.select_dispatch_ack_status(
        state,
        {"charge_rate": 5, "discharge_rate": 10},
        {"BatteryRequestedDischargeKw": 10},
    )
    assert status == "REJECTED"


def test_dispatch_ack_status_rejects_request_that_would_cross_reserve():
    state = make_state("standby", 15.0, 0.0)
    status = power_client.select_dispatch_ack_status(
        state,
        {"max_charge": 100, "charge_rate": 5, "discharge_rate": 10},
        {"BatteryRequestedDischargeKw": 10},
    )
    assert status == "REJECTED"

def test_dispatch_ack_status_uses_charge_protection_reserve():
    state = make_state("standby", 20.0, 0.0)
    status = power_client.select_dispatch_ack_status(
        state,
        {
            "max_charge": 100,
            "charge_rate": 5,
            "discharge_rate": 10,
            "charge_protection_min_pct": 20,
        },
        {"BatteryRequestedDischargeKw": 10},
    )
    assert status == "REJECTED"

def test_dispatch_ack_accepts_support_power_when_energy_can_cover_heartbeat():
    state = make_state("standby", 100.0, 0.0)
    status = power_client.select_dispatch_ack_status(
        state,
        {
            "max_charge": 100,
            "charge_rate": 20,
            "discharge_rate": 20,
            "support_power_kw": 80,
            "charge_protection_min_pct": 20,
        },
        {"BatteryRequestedDischargeKw": 80},
    )
    assert status == "ACCEPTED"


def test_dispatch_ack_rejects_support_power_near_reserve():
    state = make_state("standby", 30.0, 0.0)
    status = power_client.select_dispatch_ack_status(
        state,
        {
            "max_charge": 100,
            "charge_rate": 20,
            "discharge_rate": 20,
            "support_power_kw": 80,
            "charge_protection_min_pct": 20,
        },
        {"BatteryRequestedDischargeKw": 80},
    )
    assert status == "REJECTED"


def test_requested_battery_discharge_kw_parses_invalid_values_as_zero():
    assert power_client.get_requested_battery_discharge_kw({"BatteryRequestedDischargeKw": "bad"}) == 0.0
    assert power_client.get_requested_battery_discharge_kw({"BatteryRequestedDischargeKw": -10}) == 0.0


def test_requested_battery_charge_kw_parses_values_and_invalid_values():
    assert power_client.get_requested_battery_charge_kw({"BatteryRequestedChargeKw": 20}) == 20.0
    assert power_client.get_requested_battery_charge_kw({"BatteryRequestedChargeKw": "bad"}) == 0.0
    assert power_client.get_requested_battery_charge_kw({"BatteryRequestedChargeKw": -10}) == 0.0
    assert power_client.get_requested_battery_charge_kw(None) == 0.0


def test_battery_dispatch_pending_requires_battery_target():
    assert power_client.is_battery_dispatch_pending(
        {
            "DispatchRequestId": "dispatch-1",
            "BatteryDispatchAckState": "PENDING",
            "BatterySupportRequested": True,
            "BatteryRequestedDischargeKw": 10,
        }
    ) is True
    assert power_client.is_battery_dispatch_pending(
        {
            "DispatchRequestId": "dispatch-1",
            "BatteryDispatchAckState": "NONE",
            "BatteryRequestedDischargeKw": 10,
        }
    ) is False
    assert power_client.is_battery_dispatch_pending(
        {
            "DispatchRequestId": "dispatch-1",
            "BatteryDispatchAckState": "PENDING",
            "BatterySupportRequested": False,
            "BatteryRequestedDischargeKw": 10,
        }
    ) is False


def test_battery_dispatch_active_includes_applied_request():
    assert power_client.is_battery_dispatch_active(
        {
            "DispatchRequestId": "dispatch-1",
            "BatteryDispatchAckState": "APPLIED",
            "BatterySupportRequested": True,
            "BatteryRequestedDischargeKw": 10,
        }
    ) is True
    assert power_client.is_battery_dispatch_active(
        {
            "DispatchRequestId": "dispatch-1",
            "BatteryDispatchAckState": "ACCEPTED",
            "BatterySupportRequested": True,
            "BatteryRequestedDischargeKw": 10,
        }
    ) is True
    assert power_client.is_battery_dispatch_active(
        {
            "DispatchRequestId": "dispatch-1",
            "BatteryDispatchAckState": "REJECTED",
            "BatteryRequestedDischargeKw": 10,
        }
    ) is False


def test_acknowledge_power_dispatch_if_needed_sends_ack_once():
    state = make_state("standby", 80.0, 0.0)
    channels = {
        "DispatchRequestId": "dispatch-1",
        "BatteryDispatchAckState": "PENDING",
        "BatteryRequestedDischargeKw": 10,
    }

    with patch("power_client.read_power_channels", return_value=channels), patch(
        "power_client.send_dispatch_ack", return_value=True
    ) as mock_ack:
        result = power_client.acknowledge_power_dispatch_if_needed(
            state,
            {"charge_rate": 5, "discharge_rate": 10},
        )

    assert result == "dispatch-1"
    mock_ack.assert_called_once_with("dispatch-1", "ACCEPTED")


def test_acknowledge_power_dispatch_if_needed_rejects_when_unavailable():
    state = make_state("empty", 0.0, 0.0)
    channels = {
        "DispatchRequestId": "dispatch-1",
        "BatteryDispatchAckState": "PENDING",
        "BatteryRequestedDischargeKw": 10,
    }

    with patch("power_client.read_power_channels", return_value=channels), patch(
        "power_client.send_dispatch_ack", return_value=True
    ) as mock_ack:
        result = power_client.acknowledge_power_dispatch_if_needed(
            state,
            {"charge_rate": 5, "discharge_rate": 10},
        )

    assert result == "dispatch-1"
    mock_ack.assert_called_once_with("dispatch-1", "REJECTED")


def test_acknowledge_power_dispatch_if_needed_skips_duplicate_request():
    state = make_state("standby", 80.0, 0.0)
    channels = {
        "DispatchRequestId": "dispatch-1",
        "BatteryDispatchAckState": "PENDING",
        "BatteryRequestedDischargeKw": 10,
    }

    with patch("power_client.read_power_channels", return_value=channels), patch(
        "power_client.send_dispatch_ack"
    ) as mock_ack:
        result = power_client.acknowledge_power_dispatch_if_needed(
            state,
            {"charge_rate": 5, "discharge_rate": 10},
            "dispatch-1",
        )

    assert result == "dispatch-1"
    mock_ack.assert_not_called()


def test_acknowledge_power_dispatch_if_needed_skips_not_targeted_request():
    state = make_state("standby", 80.0, 0.0)
    channels = {
        "DispatchRequestId": "dispatch-1",
        "BatteryDispatchAckState": "NONE",
        "BatteryRequestedDischargeKw": 0,
    }

    with patch("power_client.read_power_channels", return_value=channels), patch(
        "power_client.send_dispatch_ack"
    ) as mock_ack:
        result = power_client.acknowledge_power_dispatch_if_needed(
            state,
            {"charge_rate": 5, "discharge_rate": 10},
        )

    assert result is None
    mock_ack.assert_not_called()
