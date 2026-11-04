import json
import os
import threading
import time
import urllib.request
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Optional


def env_float(name, default):
    try:
        value = float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


POWER_INTEGRATION_ENABLED = os.environ.get("POWER_INTEGRATION_ENABLED", "false").lower() == "true"
POWER_JSONRPC_URL = os.environ.get(
    "POWER_JSONRPC_URL",
    "http://power_system-server.power_system.lab:9003/jsonrpc",
)
POWER_REQUEST_TIMEOUT = env_float("POWER_REQUEST_TIMEOUT", 3)
POWER_TELEMETRY_INTERVAL_SECONDS = env_float("POWER_TELEMETRY_INTERVAL_SECONDS", 2)
POWER_CONTRACT_VERSION = "power-system/v1"
GAS_COMPONENT_ID = "gas0"

GasPowerStatusProvider = Callable[[], tuple[str, float, bool]]
PlcRefreshCallback = Callable[[], object]

gas_power_status_provider: Optional[GasPowerStatusProvider] = None
plc_refresh_callback: Optional[PlcRefreshCallback] = None

power_telemetry_state = {
    "enabled": POWER_INTEGRATION_ENABLED,
    "running": False,
    "interval_seconds": POWER_TELEMETRY_INTERVAL_SECONDS,
    "last_result": None,
    "last_sent_at": None,
    "last_power_read": None,
    "last_dispatch_ack": None,
}
power_telemetry_lock = threading.Lock()
power_telemetry_thread = None


def configure_power_integration(
    *,
    status_provider: GasPowerStatusProvider,
    plc_refresh: Optional[PlcRefreshCallback] = None,
):
    global gas_power_status_provider, plc_refresh_callback
    gas_power_status_provider = status_provider
    plc_refresh_callback = plc_refresh


def current_time():
    return datetime.now(timezone.utc).isoformat()


def request_id(purpose):
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    return "gas-" + purpose + "-" + timestamp


def record_power_telemetry_result(result):
    with power_telemetry_lock:
        power_telemetry_state["last_result"] = result
        if result is not None and not result.get("skipped", False):
            power_telemetry_state["last_sent_at"] = current_time()


def record_power_read_result(result):
    with power_telemetry_lock:
        power_telemetry_state["last_power_read"] = result


def record_power_dispatch_ack_result(result):
    with power_telemetry_lock:
        power_telemetry_state["last_dispatch_ack"] = result


def get_power_telemetry_status():
    with power_telemetry_lock:
        return dict(power_telemetry_state)


def get_gas_power_status():
    if gas_power_status_provider is None:
        return "OFFLINE", 0, True
    return gas_power_status_provider()


def refresh_plc_outputs():
    if plc_refresh_callback is not None:
        plc_refresh_callback()


def build_power_telemetry_payload():
    power_status, available_power_kw, faulted = get_gas_power_status()

    now_utc = datetime.now(timezone.utc)
    timestamp = now_utc.isoformat().replace("+00:00", "Z")

    payload = {
        "jsonrpc": "2.0",
        "id": "gas-telemetry-" + now_utc.strftime("%Y%m%dT%H%M%SZ"),
        "method": "currentData",
        "params": {
            GAS_COMPONENT_ID + "/Status": power_status,
            GAS_COMPONENT_ID + "/AvailablePowerKw": available_power_kw,
            GAS_COMPONENT_ID + "/Faulted": faulted,
            GAS_COMPONENT_ID + "/LastUpdateTs": timestamp,
        },
    }
    return payload


def build_power_read_request():
    return {
        "jsonrpc": "2.0",
        "id": request_id("power-read"),
        "method": "componentJsonApi",
        "params": {
            "componentId": "power0",
            "payload": {
                "method": "getChannels",
                "params": {},
            },
        },
    }


def build_dispatch_ack_request(dispatch_request_id, status):
    return {
        "jsonrpc": "2.0",
        "id": request_id("ack"),
        "method": "componentJsonApi",
        "params": {
            "componentId": GAS_COMPONENT_ID,
            "payload": {
                "method": "ackDispatch",
                "params": {
                    "dispatchRequestId": dispatch_request_id,
                    "status": status.upper(),
                },
            },
        },
    }


def post_jsonrpc_to_power(payload):
    try:
        req = urllib.request.Request(
            POWER_JSONRPC_URL,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )

        with urllib.request.urlopen(req, timeout=POWER_REQUEST_TIMEOUT) as response:
            body = response.read().decode("utf-8")
            response_payload = json.loads(body)

        result = {
            "ok": "error" not in response_payload,
            "skipped": False,
            "contractVersion": POWER_CONTRACT_VERSION,
            "power_url": POWER_JSONRPC_URL,
            "power_payload": payload,
            "power_response": response_payload,
        }
        if "error" in response_payload:
            result["error"] = response_payload["error"]
        return result

    except Exception as error:
        return {
            "ok": False,
            "skipped": False,
            "contractVersion": POWER_CONTRACT_VERSION,
            "power_url": POWER_JSONRPC_URL,
            "power_payload": payload,
            "error": str(error),
        }


def send_current_state_to_power(force_send=False):
    payload = build_power_telemetry_payload()

    if not POWER_INTEGRATION_ENABLED and not force_send:
        result = {
            "ok": True,
            "skipped": True,
            "reason": "Power integration is disabled",
            "contractVersion": POWER_CONTRACT_VERSION,
            "power_url": POWER_JSONRPC_URL,
            "power_payload": payload,
        }
        record_power_telemetry_result(result)
        return result

    result = post_jsonrpc_to_power(payload)
    record_power_telemetry_result(result)
    return result


def read_power_channels():
    if not POWER_INTEGRATION_ENABLED:
        result = {
            "ok": True,
            "skipped": True,
            "reason": "Power integration is disabled",
            "contractVersion": POWER_CONTRACT_VERSION,
            "power_url": POWER_JSONRPC_URL,
            "power_payload": build_power_read_request(),
        }
        record_power_read_result(result)
        return None

    result = post_jsonrpc_to_power(build_power_read_request())
    record_power_read_result(result)

    if not result.get("ok", False):
        return None

    response_payload = result.get("power_response", {})
    if not isinstance(response_payload, dict):
        return None

    response_result = response_payload.get("result", {})
    if not isinstance(response_result, dict):
        return None

    channels = response_result.get("channels")
    if not isinstance(channels, dict):
        return None
    return channels


def send_dispatch_ack(dispatch_request_id, status):
    if not dispatch_request_id:
        return {
            "ok": False,
            "skipped": False,
            "reason": "Missing dispatch request id",
        }

    if not POWER_INTEGRATION_ENABLED:
        result = {
            "ok": True,
            "skipped": True,
            "reason": "Power integration is disabled",
            "contractVersion": POWER_CONTRACT_VERSION,
            "power_url": POWER_JSONRPC_URL,
            "power_payload": build_dispatch_ack_request(dispatch_request_id, status),
        }
        record_power_dispatch_ack_result(result)
        return result

    result = post_jsonrpc_to_power(build_dispatch_ack_request(dispatch_request_id, status))
    response_payload = result.get("power_response", {})
    response_result = {}
    if isinstance(response_payload, dict):
        response_result = response_payload.get("result", {})
    acknowledged = isinstance(response_result, dict) and response_result.get("acknowledged") is True
    result["acknowledged"] = acknowledged
    result["ack_status"] = status.upper()
    record_power_dispatch_ack_result(result)
    return result


def requested_gas_power_kw(power_channels):
    try:
        return max(float(power_channels.get("GasRequestedPowerKw", 0.0)), 0)
    except (TypeError, ValueError):
        return 0


def select_gas_dispatch_ack_status(power_channels):
    requested_kw = requested_gas_power_kw(power_channels)
    if requested_kw <= 0:
        return "ACCEPTED"

    power_status, available_power_kw, faulted = get_gas_power_status()
    if power_status in ["ONLINE", "DEGRADED"] and not faulted and available_power_kw >= requested_kw:
        return "ACCEPTED"
    return "REJECTED"


def handle_power_dispatch_if_needed(power_channels=None):
    if not POWER_INTEGRATION_ENABLED:
        return None

    if power_channels is None:
        power_channels = read_power_channels()
    if not isinstance(power_channels, dict):
        return None

    dispatch_request_id = power_channels.get("DispatchRequestId")
    if not isinstance(dispatch_request_id, str) or not dispatch_request_id:
        return None

    requested_kw = requested_gas_power_kw(power_channels)
    gas_ack_state = str(power_channels.get("GasDispatchAckState", "")).upper()
    if requested_kw <= 0 or gas_ack_state in ["NONE", "APPLIED", "REJECTED"]:
        return None

    selected_status = select_gas_dispatch_ack_status(power_channels)
    dispatch_result = {
        "ok": True,
        "dispatchRequestId": dispatch_request_id,
        "requestedKw": requested_kw,
        "gasAckState": gas_ack_state,
        "selectedStatus": selected_status,
        "acceptedAck": None,
        "appliedAck": None,
        "rejectedAck": None,
    }

    if gas_ack_state == "PENDING":
        if selected_status != "ACCEPTED":
            rejected_ack = send_dispatch_ack(dispatch_request_id, "REJECTED")
            dispatch_result["ok"] = rejected_ack.get("acknowledged", False)
            dispatch_result["rejectedAck"] = rejected_ack
            record_power_dispatch_ack_result(dispatch_result)
            return dispatch_result

        accepted_ack = send_dispatch_ack(dispatch_request_id, "ACCEPTED")
        dispatch_result["acceptedAck"] = accepted_ack
        if not accepted_ack.get("acknowledged", False):
            dispatch_result["ok"] = False
            record_power_dispatch_ack_result(dispatch_result)
            return dispatch_result

    elif gas_ack_state != "ACCEPTED":
        return None

    if selected_status != "ACCEPTED":
        rejected_ack = send_dispatch_ack(dispatch_request_id, "REJECTED")
        dispatch_result["ok"] = rejected_ack.get("acknowledged", False)
        dispatch_result["rejectedAck"] = rejected_ack
        record_power_dispatch_ack_result(dispatch_result)
        return dispatch_result

    applied_ack = send_dispatch_ack(dispatch_request_id, "APPLIED")
    dispatch_result["appliedAck"] = applied_ack
    dispatch_result["ok"] = applied_ack.get("acknowledged", False)
    record_power_dispatch_ack_result(dispatch_result)
    return dispatch_result


def publish_state_change_to_power():
    if not POWER_INTEGRATION_ENABLED:
        return None
    telemetry_result = send_current_state_to_power()
    dispatch_result = handle_power_dispatch_if_needed()
    return {
        "ok": telemetry_result.get("ok", False) if isinstance(telemetry_result, dict) else False,
        "telemetry": telemetry_result,
        "dispatch": dispatch_result,
    }


def run_power_telemetry_loop():
    while True:
        try:
            refresh_plc_outputs()
            send_current_state_to_power()
            power_channels = read_power_channels()
            handle_power_dispatch_if_needed(power_channels)
        except Exception as error:
            record_power_telemetry_result(
                {
                    "ok": False,
                    "skipped": False,
                    "contractVersion": POWER_CONTRACT_VERSION,
                    "power_url": POWER_JSONRPC_URL,
                    "error": str(error),
                }
            )

        time.sleep(POWER_TELEMETRY_INTERVAL_SECONDS)


def start_power_telemetry_loop():
    global power_telemetry_thread

    if not POWER_INTEGRATION_ENABLED:
        return False

    with power_telemetry_lock:
        if power_telemetry_thread is not None and power_telemetry_thread.is_alive():
            return True

        power_telemetry_state["running"] = True
        power_telemetry_thread = threading.Thread(
            target=run_power_telemetry_loop,
            name="gas-power-telemetry",
            daemon=True,
        )
        power_telemetry_thread.start()
        return True
