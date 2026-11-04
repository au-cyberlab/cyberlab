import json
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import power_client
import yaml
from battery_logic import Battery, BatteryState
from flask import Flask, jsonify, request
from messages import build_battery_update, build_heartbeat

CONFIG_PATH = Path(__file__).resolve().parents[1] / "config.yaml"
REALISTIC_INPUT_MODE = "realistic"
FEEDER_INPUT_MODES = ("standby", "charging", "discharging", "low_charge", "empty")
INPUT_MODES = (REALISTIC_INPUT_MODE, *FEEDER_INPUT_MODES)
POWER_CHANNELS_NOT_READ = object()


def utc_timestamp() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def load_config() -> tuple[dict, dict]:
    with CONFIG_PATH.open("r", encoding="utf-8") as f:
        full_config = yaml.safe_load(f)
    return full_config["battery"], full_config.get("power_integration", {}) or {}


def normalise_input_mode(raw_mode) -> str:
    mode = str(raw_mode or REALISTIC_INPUT_MODE).strip().lower()
    if mode not in INPUT_MODES:
        raise ValueError(f"Unsupported battery input mode: {mode}")
    return mode


def bounded_pct(raw_value, default: float) -> float:
    try:
        return max(0.0, min(100.0, float(raw_value)))
    except (TypeError, ValueError):
        return default


def refresh_charge_protection_state(charge_pct: float | None = None) -> bool:
    global charge_protection_active

    pct = battery.get_charge_percent() if charge_pct is None else bounded_pct(charge_pct, 0.0)
    if pct <= charge_protection_min_pct:
        charge_protection_active = True
    elif charge_protection_active and pct >= charge_recovery_pct:
        charge_protection_active = False
    return charge_protection_active


def has_active_supply_request() -> bool:
    if not isinstance(last_power_channels, dict):
        return False
    if last_dispatch_status not in {"ACCEPTED", "APPLIED"}:
        return False
    if last_dispatch_requested_kw <= 0:
        return False
    return power_client.is_battery_dispatch_active(last_power_channels)


def apply_realistic_idle(power_system_mode: str, requested_charge_kw: float = 0.0) -> BatteryState:
    protection_was_active = refresh_charge_protection_state()
    if requested_charge_kw > 0:
        charged_state = battery.apply_power_charge(
            requested_charge_kw,
            power_system_mode,
            reason="power system requested charge from surplus primary power",
        )
        refresh_charge_protection_state(charged_state.charge_level)
        return charged_state

    if has_active_supply_request():
        return battery.set_charge_percent(
            battery.get_charge_percent(),
            status="discharging",
            power_supplied=last_dispatch_applied_kw or last_dispatch_requested_kw,
            mode=REALISTIC_INPUT_MODE,
            reason="power system requested discharge",
        )

    if protection_was_active:
        return battery.set_charge_percent(
            battery.get_charge_percent(),
            mode=REALISTIC_INPUT_MODE,
            reason="charge protection active - awaiting power charge request",
        )

    return battery.realistic_idle(
        available_kw=0.0,
        power_system_mode=power_system_mode,
    )


def state_payload() -> dict:
    with state_lock:
        return {
            "status": "ok",
            "service": "battery",
            "input_mode": current_input_mode,
            "available_modes": list(INPUT_MODES),
            "battery": {
                "status": latest_state.status,
                "charge_level": latest_state.charge_level,
                "charge_unit": "%",
                "power_supplied": latest_state.power_supplied,
                "power_unit": "kW",
                "mode": latest_state.mode,
                "reason": latest_state.reason,
            },
            "charge_level": latest_state.charge_level,
            "mode": current_input_mode,
            "state_mode": latest_state.mode,
            "power_supplied_kw": latest_state.power_supplied,
            "sequence": sequence,
            "timestamp": latest_timestamp,
            "last_dispatch": {
                "dispatch_request_id": last_dispatch_request_id,
                "status": last_dispatch_status,
                "requested_kw": last_dispatch_requested_kw,
                "applied_kw": last_dispatch_applied_kw,
                "last_applied_dispatch_request_id": last_applied_dispatch_request_id,
            },
            "charge_protection": {
                "active": charge_protection_active,
                "min_pct": charge_protection_min_pct,
                "recovery_pct": charge_recovery_pct,
            },
            "last_power_channels": last_power_channels,
            "last_battery_message": latest_battery_message,
            "last_heartbeat_message": latest_heartbeat_message,
        }


def power_telemetry_config() -> dict:
    telemetry_config = dict(config)
    telemetry_config["charge_protection_active"] = charge_protection_active
    return telemetry_config


def set_input_mode(mode: str) -> BatteryState:
    global current_input_mode, latest_state, latest_timestamp

    normalised_mode = normalise_input_mode(mode)
    with state_lock:
        current_input_mode = normalised_mode
        if normalised_mode == REALISTIC_INPUT_MODE:
            latest_state = apply_realistic_idle("UNKNOWN")
        else:
            latest_state = battery.apply_feeder_mode(normalised_mode)
            refresh_charge_protection_state(latest_state.charge_level)
        latest_timestamp = utc_timestamp()
        return latest_state


def apply_loop_mode(power_channels: dict | None = None) -> BatteryState:
    global latest_state, latest_timestamp

    with state_lock:
        if current_input_mode == REALISTIC_INPUT_MODE:
            power_system_mode = (
                str(power_channels.get("Mode", "UNKNOWN")).upper()
                if power_channels
                else "UNKNOWN"
            )
            requested_charge_kw = power_client.get_requested_battery_charge_kw(power_channels)
            latest_state = apply_realistic_idle(power_system_mode, requested_charge_kw)
        else:
            latest_state = battery.apply_feeder_mode(current_input_mode)
            refresh_charge_protection_state(latest_state.charge_level)
        latest_timestamp = utc_timestamp()
        return latest_state


def update_latest_messages(
    *,
    state: BatteryState,
    battery_message: dict,
    heartbeat_message: dict,
    next_sequence: int,
) -> None:
    global latest_state, latest_timestamp, latest_battery_message, latest_heartbeat_message, sequence

    with state_lock:
        latest_state = state
        latest_timestamp = battery_message["timestamp"]
        latest_battery_message = battery_message
        latest_heartbeat_message = heartbeat_message
        sequence = next_sequence


def update_dispatch_status(
    *,
    dispatch_request_id: str | None,
    status: str,
    requested_kw: float = 0.0,
    applied_kw: float = 0.0,
    power_channels: dict | None = None,
) -> None:
    global last_dispatch_request_id, last_dispatch_status
    global last_dispatch_requested_kw, last_dispatch_applied_kw, last_power_channels

    with state_lock:
        last_dispatch_request_id = dispatch_request_id
        last_dispatch_status = status
        last_dispatch_requested_kw = requested_kw
        last_dispatch_applied_kw = applied_kw
        last_power_channels = power_channels


def handle_power_dispatch_if_needed(
    state: BatteryState,
    power_channels: dict | None | object = POWER_CHANNELS_NOT_READ,
) -> BatteryState:
    global latest_state, last_applied_dispatch_request_id

    if not power_client.ENABLED:
        update_dispatch_status(
            dispatch_request_id=last_dispatch_request_id,
            status="DISABLED",
        )
        return state

    if power_channels is POWER_CHANNELS_NOT_READ:
        power_channels = power_client.read_power_channels()
    if power_channels is None:
        update_dispatch_status(
            dispatch_request_id=last_dispatch_request_id,
            status="UNAVAILABLE",
        )
        return state
    if not isinstance(power_channels, dict):
        update_dispatch_status(
            dispatch_request_id=last_dispatch_request_id,
            status="UNAVAILABLE",
        )
        return state

    dispatch_request_id = power_channels.get("DispatchRequestId")
    requested_kw = power_client.get_requested_battery_discharge_kw(power_channels)
    update_dispatch_status(
        dispatch_request_id=dispatch_request_id if isinstance(dispatch_request_id, str) else None,
        status=str(power_channels.get("BatteryDispatchAckState", "NONE")).upper(),
        requested_kw=requested_kw,
        power_channels=power_channels,
    )

    if not power_client.is_battery_dispatch_active(power_channels):
        return state

    battery_ack_state = str(power_channels.get("BatteryDispatchAckState", "")).upper()
    if state.status == "charging" or charge_protection_active:
        final_status = "CHARGING"
        if battery_ack_state == "PENDING":
            final_status = (
                "REJECTED"
                if power_client.send_dispatch_ack(dispatch_request_id, "REJECTED")
                else "ACK_FAILED"
            )
        update_dispatch_status(
            dispatch_request_id=dispatch_request_id,
            status=final_status,
            requested_kw=requested_kw,
            applied_kw=0.0,
            power_channels=power_channels,
        )
        return state

    ack_status = power_client.select_dispatch_ack_status(state, config, power_channels)
    if battery_ack_state == "PENDING":
        if not power_client.send_dispatch_ack(dispatch_request_id, ack_status):
            update_dispatch_status(
                dispatch_request_id=dispatch_request_id,
                status="ACK_FAILED",
                requested_kw=requested_kw,
                power_channels=power_channels,
            )
            return state

    if ack_status != "ACCEPTED":
        update_dispatch_status(
            dispatch_request_id=dispatch_request_id,
            status=ack_status,
            requested_kw=requested_kw,
            power_channels=power_channels,
        )
        return state

    with state_lock:
        applied_state = battery.apply_power_dispatch(
            requested_kw,
            reserve_pct=charge_protection_min_pct,
        )
        latest_state = applied_state
        last_applied_dispatch_request_id = dispatch_request_id
        refresh_charge_protection_state(applied_state.charge_level)

    power_client.send_telemetry(applied_state, power_telemetry_config())
    if battery_ack_state == "APPLIED":
        final_status = "APPLIED"
    else:
        final_status = (
            "APPLIED"
            if power_client.send_dispatch_ack(dispatch_request_id, "APPLIED")
            else "ACCEPTED"
        )
    update_dispatch_status(
        dispatch_request_id=dispatch_request_id,
        status=final_status,
        requested_kw=requested_kw,
        applied_kw=applied_state.power_supplied,
        power_channels=power_channels,
    )
    return applied_state


def listen_for_input() -> None:
    print("Controls: r=Realistic  1=Standby  2=Charging  3=Discharging  4=Low  5=Empty  q=Quit\n")
    while True:
        key = input()
        if key == "r":
            set_input_mode("realistic")
            print(">> Switched to Realistic mode")
        elif key == "1":
            set_input_mode("standby")
            print(">> Switched to Standby feeder")
        elif key == "2":
            set_input_mode("charging")
            print(">> Switched to Charging feeder")
        elif key == "3":
            set_input_mode("discharging")
            print(">> Switched to Discharging feeder")
        elif key == "4":
            set_input_mode("low_charge")
            print(">> Switched to Low charge feeder")
        elif key == "5":
            set_input_mode("empty")
            print(">> Switched to Empty feeder")
        elif key == "q":
            print(">> Shutting down...")
            raise SystemExit


def add_cors_headers(response):
    response.headers["Access-Control-Allow-Origin"] = "*"
    response.headers["Access-Control-Allow-Headers"] = "Content-Type"
    response.headers["Access-Control-Allow-Methods"] = "GET,POST,OPTIONS"
    return response


def health():
    payload = state_payload()
    return jsonify(
        {
            "status": payload["status"],
            "service": payload["service"],
            "charge_level": payload["charge_level"],
            "mode": payload["mode"],
            "input_mode": payload["input_mode"],
            "power_supplied_kw": payload["power_supplied_kw"],
            "last_dispatch": payload["last_dispatch"],
        }
    )


def api_state():
    if request.method == "OPTIONS":
        return ("", 204)
    return jsonify(state_payload())


def api_input_mode():
    if request.method == "OPTIONS":
        return ("", 204)
    if request.method == "GET":
        return jsonify(
            {
                "mode": current_input_mode,
                "available_modes": list(INPUT_MODES),
                "state": state_payload(),
            }
        )

    payload = request.get_json(silent=True) or {}
    if not isinstance(payload, dict):
        return jsonify({"message": "A JSON object payload is required."}), 400

    try:
        state = set_input_mode(payload.get("mode"))
    except ValueError as exc:
        return jsonify({"message": str(exc), "available_modes": list(INPUT_MODES)}), 400

    return jsonify(
        {
            "message": "Input mode changed.",
            "mode": current_input_mode,
            "available_modes": list(INPUT_MODES),
            "battery": {
                "status": state.status,
                "charge_level": state.charge_level,
                "power_supplied": state.power_supplied,
                "mode": state.mode,
                "reason": state.reason,
            },
        }
    )


def register_routes(flask_app: Flask) -> None:
    flask_app.after_request(add_cors_headers)
    flask_app.add_url_rule("/health", view_func=health)
    flask_app.add_url_rule("/api/v1/state", view_func=api_state, methods=["GET", "OPTIONS"])
    flask_app.add_url_rule(
        "/api/v1/input-mode",
        view_func=api_input_mode,
        methods=["GET", "POST", "OPTIONS"],
    )


def run_flask():
    app.run(host="0.0.0.0", port=5001)


def run_loop() -> None:
    loop_sequence = 0
    power_telemetry_interval = power_client.get_telemetry_interval_seconds(power_integration_config)
    next_power_telemetry_at = 0.0

    while True:
        loop_sequence += 1

        power_channels = None
        now = time.monotonic()
        telemetry_due = now >= next_power_telemetry_at
        if telemetry_due:
            if current_input_mode == REALISTIC_INPUT_MODE:
                power_channels = power_client.read_power_channels()
            next_power_telemetry_at = now + power_telemetry_interval

        state = apply_loop_mode(power_channels)

        if telemetry_due:
            power_client.send_telemetry(state, power_telemetry_config())
            if current_input_mode == REALISTIC_INPUT_MODE:
                state = handle_power_dispatch_if_needed(state, power_channels)

        battery_message = build_battery_update(state)
        heartbeat_message = build_heartbeat(loop_sequence)
        update_latest_messages(
            state=state,
            battery_message=battery_message,
            heartbeat_message=heartbeat_message,
            next_sequence=loop_sequence,
        )

        print(json.dumps(battery_message, indent=2))
        print("-" * 40)
        print(json.dumps(heartbeat_message, indent=2))
        print("-" * 40)

        time.sleep(config["heartbeat_interval_seconds"])


config, power_integration_config = load_config()
battery = Battery(
    initial_charge=config["initial_charge"],
    max_charge=config["max_charge"],
    charge_rate=config["charge_rate"],
    discharge_rate=config["discharge_rate"],
)
charge_protection_min_pct = bounded_pct(config.get("charge_protection_min_pct"), 20.0)
charge_recovery_pct = max(
    charge_protection_min_pct,
    bounded_pct(config.get("charge_recovery_pct"), 60.0),
)

state_lock = threading.Lock()
current_input_mode = normalise_input_mode(config.get("input_mode"))
sequence = 0
latest_state = battery.realistic_idle()
latest_timestamp = utc_timestamp()
latest_battery_message: dict | None = None
latest_heartbeat_message: dict | None = None
last_dispatch_request_id: str | None = None
last_dispatch_status = "NONE"
last_dispatch_requested_kw = 0.0
last_dispatch_applied_kw = 0.0
last_applied_dispatch_request_id: str | None = None
last_power_channels: dict | None = None
charge_protection_active = battery.get_charge_percent() <= charge_protection_min_pct
app = Flask(__name__)
register_routes(app)


def start_service() -> None:
    flask_thread = threading.Thread(target=run_flask, daemon=True)
    flask_thread.start()

    if os.environ.get("INTERACTIVE", "false").lower() == "true":
        input_thread = threading.Thread(target=listen_for_input, daemon=True)
        input_thread.start()

    print("Battery system started...\n")
    run_loop()


if __name__ == "__main__":
    start_service()
