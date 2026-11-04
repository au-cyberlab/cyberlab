from __future__ import annotations

import logging
import yaml
from datetime import datetime, timezone
from pathlib import Path

try:
    import requests
except ModuleNotFoundError:
    class _RequestsShim:
        class exceptions:
            class ConnectionError(Exception):
                pass

            class Timeout(Exception):
                pass

        @staticmethod
        def post(*args, **kwargs):
            raise RuntimeError("requests package is not installed")

    requests = _RequestsShim()

logger = logging.getLogger(__name__)
CONFIG_PATH = Path(__file__).resolve().parents[1] / "config.yaml"


def _load_power_integration_config(config_path: Path = CONFIG_PATH) -> dict:
    """Load Power integration config without depending on the process cwd."""
    try:
        with config_path.open("r", encoding="utf-8") as f:
            full_config = yaml.safe_load(f) or {}
    except FileNotFoundError:
        logger.warning("Battery config not found; Power integration disabled.")
        return {}
    return full_config.get("power_integration", {}) or {}


def _jsonrpc_url(base_url: str) -> str:
    url = base_url.rstrip("/")
    if not url:
        return ""
    if url.endswith("/jsonrpc"):
        return url
    return f"{url}/jsonrpc"


_config = _load_power_integration_config()

ENABLED = _config.get("enabled", False)
URL = _jsonrpc_url(_config.get("url", ""))
TIMEOUT = _config.get("request_timeout_seconds", 5)
COMPONENT_ID = _config.get("component_id", "battery0")
SUPPORT_MIN_CHARGE_PCT = _config.get("support_min_charge_pct", 10)


def _utc_timestamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _request_id(purpose: str) -> str:
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    return f"battery-{purpose}-{timestamp}"


def _post_jsonrpc(payload: dict, action: str) -> dict | None:
    """Post a JSON-RPC payload to Power System and return the decoded response."""
    if not ENABLED:
        return None

    try:
        response = requests.post(
            URL,
            json=payload,
            timeout=TIMEOUT,
            headers={"Content-Type": "application/json"},
        )
        if response.status_code != 200:
            logger.warning(
                f"{action} unexpected response: {response.status_code} {response.text}"
            )
            return None

        response_payload = response.json()
        if not isinstance(response_payload, dict):
            logger.warning(f"{action} returned a non-object JSON response")
            return None
        if "error" in response_payload:
            logger.warning(f"{action} returned JSON-RPC error: {response_payload['error']}")
            return None
        return response_payload
    except requests.exceptions.ConnectionError:
        logger.warning("Power System unreachable - skipping JSON-RPC request")
    except requests.exceptions.Timeout:
        logger.warning("Power System request timed out - skipping JSON-RPC request")
    except ValueError:
        logger.warning(f"{action} returned invalid JSON")
    except Exception as e:
        logger.warning(f"{action} failed: {e}")
    return None


def get_telemetry_interval_seconds(power_config=None) -> float:
    config = _config if power_config is None else power_config
    try:
        interval = float(config.get("heartbeat_interval_seconds", 10))
    except (TypeError, ValueError):
        return 10.0
    if interval <= 0:
        return 10.0
    return interval


def _map_status(state) -> str:
    """Map internal battery state to Power System expected status."""
    return "ONLINE"


def _get_support_min_charge_pct(battery_config=None) -> float:
    raw_value = SUPPORT_MIN_CHARGE_PCT
    if isinstance(battery_config, dict):
        raw_value = battery_config.get(
            "charge_protection_min_pct",
            battery_config.get("support_min_charge_pct", SUPPORT_MIN_CHARGE_PCT),
        )
    try:
        return max(0.0, min(100.0, float(raw_value)))
    except (TypeError, ValueError):
        return 10.0


def _get_charge_recovery_pct(battery_config=None) -> float:
    raw_value = 60.0
    if isinstance(battery_config, dict):
        raw_value = battery_config.get("charge_recovery_pct", raw_value)
    try:
        return max(0.0, min(100.0, float(raw_value)))
    except (TypeError, ValueError):
        return 60.0


def _get_support_power_kw(discharge_config) -> float:
    if isinstance(discharge_config, dict):
        raw_value = discharge_config.get(
            "support_power_kw",
            discharge_config.get("discharge_rate", 0),
        )
    else:
        raw_value = discharge_config
    try:
        return max(float(raw_value), 0.0)
    except (TypeError, ValueError):
        return 0.0


def _is_charge_protection_active(state, battery_config=None) -> bool:
    if isinstance(battery_config, dict) and "charge_protection_active" in battery_config:
        return bool(battery_config["charge_protection_active"])
    return state.charge_level <= _get_support_min_charge_pct(battery_config)


def _is_support_available(state, discharge_config, min_charge_pct: float | None = None) -> bool:
    """Battery can support Power if it is not empty, not faulted,
    and charge is above the minimum support threshold."""
    if state.status in {"empty", "charging"}:
        return False
    if isinstance(discharge_config, dict) and _is_charge_protection_active(state, discharge_config):
        return False
    reserve_pct = _get_support_min_charge_pct() if min_charge_pct is None else min_charge_pct
    if state.charge_level <= reserve_pct:
        return False
    if isinstance(discharge_config, dict):
        return _get_dispatch_capacity_kw(state, discharge_config) > 0.0
    if _get_available_discharge_kw(state, discharge_config, reserve_pct) <= 0:
        return False
    return True


def _get_available_discharge_kw(state, discharge_rate, min_charge_pct: float | None = None) -> float:
    """How much discharge power is available for Power System to request."""
    if state.status in {"empty", "charging"}:
        return 0.0
    reserve_pct = _get_support_min_charge_pct() if min_charge_pct is None else min_charge_pct
    if state.charge_level <= reserve_pct:
        return 0.0
    return _get_support_power_kw(discharge_rate)


def _get_available_charge_kw(state, charge_rate) -> float:
    """How much charge power is currently available."""
    if state.charge_level >= 100:
        return 0.0
    if state.status == "discharging":
        return 0.0
    try:
        return max(float(charge_rate), 0.0)
    except (TypeError, ValueError):
        return 0.0


def _get_dispatch_capacity_kw(state, battery_config, requested_kw: float | None = None) -> float:
    try:
        max_charge = max(float(battery_config.get("max_charge", 100)), 0.0)
        discharge_rate = max(float(battery_config.get("discharge_rate", 0)), 0.0)
        current_charge = (max(float(state.charge_level), 0.0) / 100.0) * max_charge
    except (TypeError, ValueError):
        return 0.0

    reserve_pct = _get_support_min_charge_pct(battery_config)
    reserve_charge = (reserve_pct / 100.0) * max_charge
    dispatchable_charge = max(current_charge - reserve_charge, 0.0)
    support_power_kw = _get_support_power_kw(battery_config)
    requested_power_kw = support_power_kw if requested_kw is None else max(float(requested_kw), 0.0)
    required_energy = min(discharge_rate, requested_power_kw)
    if dispatchable_charge < required_energy:
        return 0.0
    return support_power_kw


def build_power_telemetry(state, battery_config) -> dict:
    """Build the JSON-RPC currentData payload for Power System."""
    timestamp = _utc_timestamp()
    telemetry_id = f"battery-telemetry-{timestamp}"
    component_id = COMPONENT_ID
    min_charge_pct = _get_support_min_charge_pct(battery_config)

    return {
        "jsonrpc": "2.0",
        "id": telemetry_id,
        "method": "currentData",
        "params": {
            f"{component_id}/Status": _map_status(state),
            f"{component_id}/OperatingState": state.status,
            f"{component_id}/StateOfChargePct": max(0.0, min(100.0, state.charge_level)),
            f"{component_id}/AvailableDischargeKw": _get_available_discharge_kw(
                state, battery_config, min_charge_pct
            ),
            f"{component_id}/AvailableChargeKw": _get_available_charge_kw(
                state, battery_config.get("charge_rate", 0)
            ),
            f"{component_id}/SupportAvailable": _is_support_available(
                state, battery_config, min_charge_pct
            ),
            f"{component_id}/ChargeProtectionActive": _is_charge_protection_active(
                state,
                battery_config,
            ),
            f"{component_id}/ChargeProtectionMinPct": min_charge_pct,
            f"{component_id}/ChargeRecoveryPct": _get_charge_recovery_pct(battery_config),
            f"{component_id}/Reason": state.reason or "",
            f"{component_id}/Faulted": False,
            f"{component_id}/LastUpdateTs": timestamp,
        },
    }


def send_telemetry(state, battery_config) -> None:
    """Send battery telemetry to Power System via JSON-RPC.
    Logs failures but never crashes the battery container."""
    payload = build_power_telemetry(state, battery_config)
    response_payload = _post_jsonrpc(payload, "Power telemetry")
    if response_payload is not None:
        logger.info("Power telemetry sent successfully")


def build_power_read_request() -> dict:
    """Build a JSON-RPC request for the read-only power0 coordination channels."""
    return {
        "jsonrpc": "2.0",
        "id": _request_id("power-read"),
        "method": "componentJsonApi",
        "params": {
            "componentId": "power0",
            "payload": {
                "method": "getChannels",
                "params": {},
            },
        },
    }


def read_power_channels() -> dict | None:
    """Read current power0 channels from Power System."""
    response_payload = _post_jsonrpc(build_power_read_request(), "Power channel read")
    if response_payload is None:
        return None

    result = response_payload.get("result")
    if not isinstance(result, dict):
        logger.warning("Power channel read response missing result object")
        return None

    channels = result.get("channels")
    if not isinstance(channels, dict):
        logger.warning("Power channel read response missing channels object")
        return None
    return channels


def build_dispatch_ack_request(dispatch_request_id: str, status: str) -> dict:
    """Build a JSON-RPC acknowledgement for the active power0 dispatch request."""
    return {
        "jsonrpc": "2.0",
        "id": _request_id("ack"),
        "method": "componentJsonApi",
        "params": {
            "componentId": COMPONENT_ID,
            "payload": {
                "method": "ackDispatch",
                "params": {
                    "dispatchRequestId": dispatch_request_id,
                    "status": status.upper(),
                },
            },
        },
    }


def send_dispatch_ack(dispatch_request_id: str, status: str) -> bool:
    """Acknowledge a Power System dispatch request."""
    if not dispatch_request_id:
        return False

    response_payload = _post_jsonrpc(
        build_dispatch_ack_request(dispatch_request_id, status),
        "Power dispatch acknowledgement",
    )
    if response_payload is None:
        return False

    result = response_payload.get("result")
    return isinstance(result, dict) and result.get("acknowledged") is True


def get_requested_battery_discharge_kw(power_channels: dict) -> float:
    try:
        return max(float(power_channels.get("BatteryRequestedDischargeKw", 0.0)), 0.0)
    except (TypeError, ValueError):
        return 0.0


def get_requested_battery_charge_kw(power_channels: dict | None) -> float:
    if not isinstance(power_channels, dict):
        return 0.0
    try:
        return max(float(power_channels.get("BatteryRequestedChargeKw", 0.0)), 0.0)
    except (TypeError, ValueError):
        return 0.0


def is_battery_dispatch_pending(power_channels: dict) -> bool:
    dispatch_request_id = power_channels.get("DispatchRequestId")
    if not isinstance(dispatch_request_id, str) or not dispatch_request_id:
        return False

    battery_ack_state = str(power_channels.get("BatteryDispatchAckState", "")).upper()
    if battery_ack_state != "PENDING":
        return False

    battery_requested = power_channels.get("BatterySupportRequested", True)
    if battery_requested is False:
        return False

    return get_requested_battery_discharge_kw(power_channels) > 0


def is_battery_dispatch_active(power_channels: dict) -> bool:
    dispatch_request_id = power_channels.get("DispatchRequestId")
    if not isinstance(dispatch_request_id, str) or not dispatch_request_id:
        return False

    battery_ack_state = str(power_channels.get("BatteryDispatchAckState", "")).upper()
    if battery_ack_state not in {"PENDING", "ACCEPTED", "APPLIED"}:
        return False

    battery_requested = power_channels.get("BatterySupportRequested", True)
    if battery_requested is False:
        return False

    return get_requested_battery_discharge_kw(power_channels) > 0


def select_dispatch_ack_status(state, battery_config, power_channels: dict) -> str:
    """Return ACCEPTED when the current battery state can satisfy the Power request."""
    requested_kw = get_requested_battery_discharge_kw(power_channels)

    if requested_kw <= 0:
        return "ACCEPTED"

    min_charge_pct = _get_support_min_charge_pct(battery_config)
    discharge_rate = battery_config
    available_kw = _get_dispatch_capacity_kw(state, battery_config, requested_kw)
    if _is_support_available(state, discharge_rate, min_charge_pct) and available_kw >= requested_kw:
        return "ACCEPTED"
    return "REJECTED"


def acknowledge_power_dispatch_if_needed(
    state,
    battery_config,
    last_ack_dispatch_request_id: str | None = None,
) -> str | None:
    """Read power0 and ack a new Battery-targeted dispatch request once."""
    if not ENABLED:
        return last_ack_dispatch_request_id

    power_channels = read_power_channels()
    if power_channels is None:
        return last_ack_dispatch_request_id

    dispatch_request_id = power_channels.get("DispatchRequestId")
    if not isinstance(dispatch_request_id, str) or not dispatch_request_id:
        return last_ack_dispatch_request_id
    if dispatch_request_id == last_ack_dispatch_request_id:
        return last_ack_dispatch_request_id

    battery_ack_state = str(power_channels.get("BatteryDispatchAckState", "")).upper()
    if battery_ack_state != "PENDING":
        return last_ack_dispatch_request_id

    ack_status = select_dispatch_ack_status(state, battery_config, power_channels)
    if send_dispatch_ack(dispatch_request_id, ack_status):
        logger.info(f"Power dispatch {dispatch_request_id} acknowledged as {ack_status}")
        return dispatch_request_id
    return last_ack_dispatch_request_id
