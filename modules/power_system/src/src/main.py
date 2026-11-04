from __future__ import annotations

import json
import time
from datetime import timedelta
from threading import Event, Thread
from typing import TYPE_CHECKING, Any, cast

from flask import (
    Flask,
    Response,
    current_app,
    jsonify,
    redirect,
    render_template,
    request,
    stream_with_context,
    url_for,
)

from . import CONFIG, LOGGER
from .channel_catalog import (
    CONTRACT_VERSION,
    component_payload,
    contract_payload,
    input_component_ids,
    readable_channel_address,
    writable_channel_names,
)
from .controller import PowerSystemController, SnapshotStore
from .feeder import MockSubsystemFeeder
from .models import (
    BatteryInput,
    PowerState,
    SourceInput,
    SystemSnapshot,
    to_iso8601,
    utc_now,
)
from .observability import (
    ActiveAlertStore,
    CommunicationEventStore,
    SystemLogStore,
    TimedataStore,
)
from .presets import FEEDER_PROFILE_DETAILS, FEEDER_PROFILES, SCENARIO_PRESETS
from .storage import SQLiteHistorian

if TYPE_CHECKING:
    from collections.abc import Callable

DEFAULT_HISTORY_AGGREGATE_CHANNELS = (
    "power0/RequiredLoadKw",
    "power0/PrimaryAvailablePowerKw",
    "power0/TotalAvailablePowerKw",
    "battery0/StateOfChargePct",
)
REALISTIC_INPUT_MODE = "realistic"
FEEDER_INPUT_MODES = tuple(FEEDER_PROFILES)
INPUT_MODES = (REALISTIC_INPUT_MODE, *FEEDER_INPUT_MODES)


def _json_response(payload: dict[str, Any], status: int = 200) -> tuple[Any, int]:
    return jsonify(payload), status


def _jsonrpc_response(payload: dict[str, Any], status: int = 200) -> tuple[Any, int]:
    return jsonify(payload), status


def _jsonrpc_result_payload(request_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "result": result,
    }


def _jsonrpc_error_payload(request_id: Any, code: int, message: str) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "error": {
            "code": code,
            "message": message,
        },
    }


def _jsonrpc_result(request_id: Any, result: dict[str, Any], status: int = 200) -> tuple[Any, int]:
    return _jsonrpc_response(_jsonrpc_result_payload(request_id, result), status)


def _jsonrpc_error(
    request_id: Any,
    code: int,
    message: str,
    status: int = 400,
) -> tuple[Any, int]:
    return _jsonrpc_response(_jsonrpc_error_payload(request_id, code, message), status)


def _store() -> SnapshotStore:
    return cast(SnapshotStore, current_app.extensions["power_store"])


def _controller() -> PowerSystemController:
    return cast(PowerSystemController, current_app.extensions["power_controller"])


def _feeder() -> MockSubsystemFeeder:
    return cast(MockSubsystemFeeder, current_app.extensions["power_feeder"])


def _input_mode() -> str:
    return cast(str, current_app.extensions.get("power_input_mode", REALISTIC_INPUT_MODE))


def _set_input_mode(mode: str) -> None:
    current_app.extensions["power_input_mode"] = mode


def _subscriptions() -> dict[str, dict[str, Any]]:
    return cast(dict[str, dict[str, Any]], current_app.extensions["power_subscriptions"])


def _exchange_log() -> CommunicationEventStore:
    return cast(CommunicationEventStore, current_app.extensions["power_exchange_log"])


def _system_log() -> SystemLogStore:
    return cast(SystemLogStore, current_app.extensions["power_system_log"])


def _timedata() -> TimedataStore:
    return cast(TimedataStore, current_app.extensions["power_timedata"])


def _alerts() -> ActiveAlertStore:
    return cast(ActiveAlertStore, current_app.extensions["power_alerts"])


def _historian() -> SQLiteHistorian | None:
    return cast(SQLiteHistorian | None, current_app.extensions.get("power_historian"))


def _history_limit() -> int:
    raw_limit = request.args.get("limit", current_app.config["history_query_limit"])
    try:
        limit = int(raw_limit)
    except (TypeError, ValueError) as exc:
        msg = "limit must be a positive integer."
        raise ValueError(msg) from exc

    if limit <= 0:
        msg = "limit must be a positive integer."
        raise ValueError(msg)
    return limit


def _history_aggregate_bucket_ms() -> int:
    raw_bucket_ms = request.args.get(
        "bucketMs",
        current_app.config.get("history_aggregate_default_bucket_ms", 60000),
    )
    try:
        bucket_ms = int(raw_bucket_ms)
    except (TypeError, ValueError) as exc:
        msg = "bucketMs must be a positive integer."
        raise ValueError(msg) from exc

    if bucket_ms <= 0:
        msg = "bucketMs must be a positive integer."
        raise ValueError(msg)
    return bucket_ms


def _history_aggregate_channels() -> list[str]:
    requested_channels = [
        channel.strip()
        for channel in request.args.getlist("channel")
        if channel.strip()
    ]
    for channel_group in request.args.getlist("channels"):
        requested_channels.extend(
            channel.strip()
            for channel in channel_group.split(",")
            if channel.strip()
        )

    if not requested_channels:
        requested_channels = list(DEFAULT_HISTORY_AGGREGATE_CHANNELS)

    deduplicated_channels = list(dict.fromkeys(requested_channels))
    for channel_address in deduplicated_channels:
        _split_channel_address(channel_address)
        if not readable_channel_address(channel_address):
            msg = f"Unsupported channel: {channel_address}"
            raise ValueError(msg)

    return deduplicated_channels


def _record_exchange(
    *,
    origin: str,
    action: str,
    request_payload: Any,
    response_payload: Any,
    component_id: str | None = None,
    summary: str = "",
    merge_key: str | None = None,
    category: str | None = None,
    level: str | None = None,
    result: str | None = None,
    correlation_id: str | None = None,
) -> None:
    _exchange_log().record(
        origin=origin,
        action=action,
        request_payload=request_payload,
        response_payload=response_payload,
        component_id=component_id,
        summary=summary,
        merge_key=merge_key,
        category=category,
        level=level,
        result=result,
        correlation_id=correlation_id,
    )


def _component_channels(component: SourceInput | BatteryInput | PowerState) -> dict[str, Any]:
    return component.to_channels()


def _normalise_input_mode(raw_mode: Any) -> str:
    mode = str(raw_mode or REALISTIC_INPUT_MODE).strip().lower()
    if mode not in INPUT_MODES:
        msg = f"Unsupported input mode: {mode}"
        raise ValueError(msg)
    return mode


def _input_mode_payload(power_state: PowerState | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "mode": _input_mode(),
        "available_modes": list(INPUT_MODES),
        "feeder": _feeder().status(),
    }
    if power_state is not None:
        payload.update(
            {
                "component": "power0",
                "channels": power_state.to_channels(),
            }
        )
    return payload


def _switch_input_mode(mode: str, interval_s: float | None = None) -> dict[str, Any]:
    if mode == REALISTIC_INPUT_MODE:
        _feeder().stop()
        _store().reset_inputs()
        _set_input_mode(REALISTIC_INPUT_MODE)
        power_state = _run_controller_cycle_with_logging(
            origin="operator",
            trigger="inputMode.realistic",
        )
        response_payload = {
            "message": "Input mode changed.",
            **_input_mode_payload(power_state),
        }
        _record_exchange(
            origin="operator",
            action="inputMode.change",
            component_id="multiple",
            request_payload={"mode": mode},
            response_payload=response_payload,
            summary="Input mode changed to realistic; feeder stopped and subsystem inputs reset.",
        )
        _record_system_message(
            level="INFO",
            source="power.input-mode",
            message="Input mode changed to realistic; subsystem inputs reset.",
        )
        return response_payload

    active_interval_s = (
        float(current_app.config["feeder_default_interval_s"])
        if interval_s is None
        else interval_s
    )
    last_scenario = _feeder().start(profile_id=mode, interval_s=active_interval_s)
    _set_input_mode(mode)
    power_state = _run_controller_cycle_with_logging(
        origin="operator",
        trigger=f"inputMode.{mode}",
    )
    response_payload = {
        "message": "Input mode changed.",
        "last_scenario": last_scenario,
        **_input_mode_payload(power_state),
    }
    _record_exchange(
        origin="operator",
        action="inputMode.change",
        component_id="multiple",
        request_payload={"mode": mode, "interval_s": active_interval_s},
        response_payload=response_payload,
        summary=f"Input mode changed to {mode}; feeder started.",
    )
    _record_system_message(
        level="INFO",
        source="power.input-mode",
        message=f"Input mode changed to {mode}; feeder started at {active_interval_s}s intervals.",
    )
    return response_payload


def _emit_system_message(
    *,
    level: str,
    source: str,
    message: str,
    system_log: SystemLogStore | None = None,
) -> None:
    normalized_level = level.upper()
    if normalized_level == "ERROR":
        LOGGER.error("%s | %s", source, message)
    elif normalized_level == "WARN":
        LOGGER.warning("%s | %s", source, message)
    else:
        LOGGER.info("%s | %s", source, message)
    if system_log is not None:
        system_log.record(level=normalized_level, source=source, message=message)


def _record_system_message(*, level: str, source: str, message: str) -> None:
    _emit_system_message(
        level=level,
        source=source,
        message=message,
        system_log=_system_log(),
    )


def _record_timedata_sample(
    *,
    source: str,
    trigger: str,
    snapshot: SystemSnapshot,
    power_state: PowerState,
) -> None:
    _timedata().record(
        source=source,
        trigger=trigger,
        snapshot=snapshot,
        power_state=power_state,
    )


def _timedata_window_ms() -> int | None:
    raw_window = request.args.get("windowMs")
    if raw_window in {None, "", "all"}:
        return None

    try:
        window_ms = int(raw_window)
    except (TypeError, ValueError) as exc:
        msg = "windowMs must be a positive integer."
        raise ValueError(msg) from exc

    if window_ms <= 0:
        msg = "windowMs must be a positive integer."
        raise ValueError(msg)
    return window_ms


def _is_input_stale(
    *,
    last_update_ts: Any,
    captured_at: Any,
    input_timeout_s: float,
) -> bool:
    age = captured_at - last_update_ts
    return age.total_seconds() > input_timeout_s


def _current_active_alerts(
    *,
    snapshot: SystemSnapshot,
    power_state: PowerState,
    input_timeout_s: float,
) -> list[dict[str, Any]]:
    observed_at = to_iso8601(snapshot.captured_at)
    alerts: list[dict[str, Any]] = []
    input_components = {
        "water0": snapshot.water,
        "gas0": snapshot.gas,
        "battery0": snapshot.battery,
    }

    for component_id, component in input_components.items():
        component_channels = component.to_channels()
        stale = _is_input_stale(
            last_update_ts=component.last_update_ts,
            captured_at=snapshot.captured_at,
            input_timeout_s=input_timeout_s,
        )
        if stale:
            alerts.append(
                {
                    "code": "INPUT_TIMEOUT",
                    "level": "WARN",
                    "componentId": component_id,
                    "message": f"{component_id} input heartbeat exceeded the timeout window.",
                    "details": {
                        "capturedAt": observed_at,
                        "lastUpdateTs": component_channels["LastUpdateTs"],
                        "timeoutS": input_timeout_s,
                        "status": component_channels["Status"],
                    },
                }
            )

        if component.faulted:
            alerts.append(
                {
                    "code": "SUBSYSTEM_FAULT",
                    "level": "ERROR",
                    "componentId": component_id,
                    "message": f"{component_id} reported a subsystem fault.",
                    "details": {
                        "capturedAt": observed_at,
                        "status": component_channels["Status"],
                        "channels": component_channels,
                    },
                }
            )

    if power_state.outage:
        alerts.append(
            {
                "code": "OUTAGE",
                "level": "ERROR",
                "componentId": "power0",
                "message": f"Power system is in outage mode. Reason: {power_state.reason}.",
                "details": {
                    "capturedAt": observed_at,
                    "mode": power_state.mode.value,
                    "reason": power_state.reason,
                    "requiredLoadKw": power_state.required_load_kw,
                    "totalAvailablePowerKw": power_state.total_available_power_kw,
                },
            }
        )

    if power_state.mode.value == "BATTERY_SUPPORTED":
        alerts.append(
            {
                "code": "BATTERY_SUPPORT_ACTIVE",
                "level": "WARN",
                "componentId": "battery0",
                "message": "Battery support is actively covering the generation shortfall.",
                "details": {
                    "capturedAt": observed_at,
                    "requiredLoadKw": power_state.required_load_kw,
                    "primaryAvailablePowerKw": power_state.primary_available_power_kw,
                    "totalAvailablePowerKw": power_state.total_available_power_kw,
                },
            }
        )

    return alerts


def _sync_active_alerts(
    *,
    alert_store: ActiveAlertStore,
    system_log: SystemLogStore | None,
    snapshot: SystemSnapshot,
    power_state: PowerState,
    input_timeout_s: float,
) -> None:
    observed_at = to_iso8601(snapshot.captured_at)
    alert_changes = alert_store.sync(
        observed_at=observed_at,
        alerts=_current_active_alerts(
            snapshot=snapshot,
            power_state=power_state,
            input_timeout_s=input_timeout_s,
        ),
    )

    for alert in alert_changes["raised"]:
        _emit_system_message(
            level=str(alert["level"]),
            source="power.alerts",
            message=(
                f"Alert raised [{alert['code']}] "
                f"{alert.get('componentId') or 'system'}: {alert['message']}"
            ),
            system_log=system_log,
        )

    for alert in alert_changes["cleared"]:
        _emit_system_message(
            level="INFO",
            source="power.alerts",
            message=(
                f"Alert cleared [{alert['code']}] "
                f"{alert.get('componentId') or 'system'}: {alert['message']}"
            ),
            system_log=system_log,
        )


def _input_component_ids() -> set[str]:
    return input_component_ids()


def _split_channel_address(channel_address: Any) -> tuple[str, str]:
    if not isinstance(channel_address, str) or "/" not in channel_address:
        msg = f"Invalid channel address: {channel_address}"
        raise ValueError(msg)

    component_id, channel_name = channel_address.split("/", maxsplit=1)
    if not component_id or not channel_name:
        msg = f"Invalid channel address: {channel_address}"
        raise ValueError(msg)

    return component_id, channel_name


def _component_state(component_id: str) -> SourceInput | BatteryInput | PowerState:
    if component_id == "power0":
        return _controller().current_state()
    if component_id in _input_component_ids():
        return _store().get_component(component_id)

    msg = f"Unsupported component id: {component_id}"
    raise ValueError(msg)


def _channel_value(channel_address: str) -> Any:
    component_id, channel_name = _split_channel_address(channel_address)
    channels = _component_channels(_component_state(component_id))
    if channel_name not in channels:
        msg = f"Unsupported channel: {channel_address}"
        raise ValueError(msg)
    return channels[channel_name]


def _current_data_for_channels(channels: list[str]) -> dict[str, Any]:
    return {
        channel_address: _channel_value(channel_address)
        for channel_address in channels
    }


def _merge_input_channels(component_id: str, channel_updates: dict[str, Any]) -> dict[str, Any]:
    if component_id not in _input_component_ids():
        msg = f"Unsupported currentData target: {component_id}"
        raise ValueError(msg)

    component = _store().get_component(component_id)
    merged_channels = component.to_channels()
    merged_channels.update(channel_updates)
    if "LastUpdateTs" not in channel_updates:
        merged_channels["LastUpdateTs"] = to_iso8601(utc_now())
    return merged_channels


def _validate_input_channels(component_id: str, channels: dict[str, Any]) -> None:
    unsupported_channels = sorted(set(channels) - writable_channel_names(component_id))
    if unsupported_channels:
        msg = f"Unsupported channel(s): {', '.join(unsupported_channels)}"
        raise ValueError(msg)

    if component_id == "battery0":
        BatteryInput.from_payload({"channels": channels})
        return
    if component_id in {"water0", "gas0"}:
        SourceInput.from_payload({"channels": channels})
        return

    msg = f"Unsupported currentData target: {component_id}"
    raise ValueError(msg)


def _group_current_data_params(params: dict[str, Any]) -> dict[str, dict[str, Any]]:
    grouped_updates: dict[str, dict[str, Any]] = {}
    for channel_address, value in params.items():
        component_id, channel_name = _split_channel_address(channel_address)
        grouped_updates.setdefault(component_id, {})[channel_name] = value

    return grouped_updates


def _current_data_jsonrpc_result(grouped_updates: dict[str, dict[str, Any]]) -> dict[str, Any]:
    for component_id in grouped_updates:
        if component_id not in _input_component_ids():
            msg = f"Unsupported currentData target: {component_id}"
            raise ValueError(msg)

    validated_channels_by_component: dict[str, dict[str, Any]] = {}
    for component_id, channel_updates in grouped_updates.items():
        merged_channels = _merge_input_channels(component_id, channel_updates)
        _validate_input_channels(component_id, merged_channels)
        validated_channels_by_component[component_id] = merged_channels

    updated_components: list[str] = []
    for component_id, merged_channels in validated_channels_by_component.items():
        _store().update_component(component_id, {"channels": merged_channels})
        updated_components.append(component_id)

    return {
        "status": "ok",
        "contractVersion": CONTRACT_VERSION,
        "preferredIntegration": "jsonrpc-component-channel",
        "updatedComponents": sorted(updated_components),
    }


def _record_mode_transition_event(
    record_event: Callable[..., None],
    previous_state: PowerState,
    current_state: PowerState,
    *,
    origin: str,
    trigger: str,
    system_log: SystemLogStore | None = None,
) -> bool:
    if current_state.mode == previous_state.mode:
        return False

    summary = (
        "Power mode transitioned from "
        f"{previous_state.mode.value} to {current_state.mode.value}."
    )

    record_event(
        origin=origin,
        action="power.modeTransition",
        component_id="power0",
        request_payload={
            "trigger": trigger,
            "previousChannels": previous_state.to_channels(),
        },
        response_payload={
            "message": "Power mode transition recorded.",
            "component": "power0",
            "transition": {
                "from": previous_state.mode.value,
                "to": current_state.mode.value,
            },
            "channels": current_state.to_channels(),
            "previousChannels": previous_state.to_channels(),
        },
        summary=summary,
        level="WARN",
        result="transition",
    )
    if system_log is not None:
        system_log.record(
            level="WARN",
            source="power.controller",
            message=f"{summary} Trigger: {trigger}.",
        )
    return True


def _run_controller_cycle_with_logging(*, origin: str, trigger: str) -> PowerState:
    snapshot = _store().snapshot()
    previous_state = _controller().current_state()
    power_state = _controller().tick(snapshot)
    _record_timedata_sample(
        source=origin,
        trigger=trigger,
        snapshot=snapshot,
        power_state=power_state,
    )
    _record_mode_transition_event(
        _record_exchange,
        previous_state,
        power_state,
        origin=origin,
        trigger=trigger,
        system_log=_system_log(),
    )
    _sync_active_alerts(
        alert_store=_alerts(),
        system_log=_system_log(),
        snapshot=snapshot,
        power_state=power_state,
        input_timeout_s=float(current_app.config["input_timeout_s"]),
    )
    return power_state


def _subscribe_channels_jsonrpc_result(params: dict[str, Any]) -> dict[str, Any]:
    channels = params.get("channels")
    if not isinstance(channels, list) or not channels:
        msg = "Invalid params: 'channels' must be a non-empty array."
        raise ValueError(msg)

    count = params.get("count", 1)
    if isinstance(count, bool) or not isinstance(count, int) or count <= 0:
        msg = "Invalid params: 'count' must be a positive integer."
        raise ValueError(msg)

    normalized_channels: list[str] = []
    for channel_address in channels:
        if not isinstance(channel_address, str):
            msg = "Invalid params: every channel entry must be a string."
            raise ValueError(msg)

        normalized_channels.append(channel_address)
        _channel_value(channel_address)

    subscription_id = f"subscription-{len(_subscriptions()) + 1}"
    _subscriptions()[subscription_id] = {
        "channels": normalized_channels,
        "count": count,
    }
    stream_url = f"/api/v1/stream/channels/{subscription_id}"
    return {
        "status": "ok",
        "contractVersion": CONTRACT_VERSION,
        "subscriptionId": subscription_id,
        "transport": "sse",
        "streamUrl": stream_url,
        "channels": normalized_channels,
        "count": count,
        "currentData": _current_data_for_channels(normalized_channels),
    }


def _component_jsonrpc_result(component_id: str, method: str, params: dict[str, Any]) -> dict[str, Any]:
    if method == "getChannelCatalog":
        return component_payload(component_id)

    if method == "updateChannels":
        channels = params.get("channels")
        if not isinstance(channels, dict):
            msg = "Invalid params: 'channels' must be a JSON object."
            raise ValueError(msg)
        if component_id == "power0":
            msg = "Unsupported component method: updateChannels"
            raise ValueError(msg)

        component = _store().update_component(component_id, {"channels": channels})
        return {
            "componentId": component_id,
            "updated": True,
            "contractVersion": CONTRACT_VERSION,
            "channels": _component_channels(component),
        }

    if method == "getChannels":
        if component_id == "power0":
            component = _controller().current_state()
        else:
            component = _store().get_component(component_id)
        return {
            "componentId": component_id,
            "contractVersion": CONTRACT_VERSION,
            "channels": _component_channels(component),
        }

    if method == "ackDispatch":
        if component_id not in _input_component_ids():
            msg = "Unsupported component method: ackDispatch"
            raise ValueError(msg)

        dispatch_request_id = params.get("dispatchRequestId")
        if not isinstance(dispatch_request_id, str) or not dispatch_request_id:
            msg = "Invalid params: 'dispatchRequestId' must be a non-empty string."
            raise ValueError(msg)

        status = params.get("status")
        if not isinstance(status, str) or not status:
            msg = "Invalid params: 'status' must be a non-empty string."
            raise ValueError(msg)

        power_state = _controller().acknowledge_dispatch(
            component_id=component_id,
            dispatch_request_id=dispatch_request_id,
            status=status,
        )
        channels = power_state.to_channels()
        historian = _historian()
        if historian is not None:
            historian.record_dispatch_ack_event(
                {
                    "timestamp": channels["LastDispatchAckTs"] or to_iso8601(utc_now()),
                    "componentId": component_id,
                    "dispatchRequestId": dispatch_request_id,
                    "ackStatus": status.upper(),
                    "aggregateAckState": channels["DispatchAckState"],
                    "channels": channels,
                }
            )
        return {
            "componentId": component_id,
            "acknowledged": True,
            "contractVersion": CONTRACT_VERSION,
            "dispatchRequestId": dispatch_request_id,
            "ackStatus": status.upper(),
            "channels": channels,
        }

    if method == "tick":
        if component_id != "power0":
            msg = "Unsupported component method: tick"
            raise ValueError(msg)

        power_state = _run_controller_cycle_with_logging(
            origin="operator",
            trigger="componentJsonApi.tick",
        )
        return {
            "componentId": component_id,
            "contractVersion": CONTRACT_VERSION,
            "channels": power_state.to_channels(),
        }

    msg = f"Unsupported component method: {method}"
    raise ValueError(msg)


def _sse_event(*, event: str, payload: dict[str, Any]) -> str:
    data = json.dumps(payload, separators=(",", ":"), sort_keys=True)
    return f"event: {event}\ndata: {data}\n\n"


def _auto_tick_loop(
    stop_event: Event,
    store: SnapshotStore,
    controller: PowerSystemController,
    cycle_interval_s: float,
    transition_callback: Callable[[PowerState, PowerState], None] | None = None,
    timedata_callback: Callable[[SystemSnapshot, PowerState], None] | None = None,
    alert_callback: Callable[[SystemSnapshot, PowerState], None] | None = None,
    system_log: SystemLogStore | None = None,
) -> None:
    while not stop_event.is_set():
        try:
            snapshot = store.snapshot()
            previous_state = controller.current_state()
            power_state = controller.tick(snapshot)
            if timedata_callback is not None:
                timedata_callback(snapshot, power_state)
            if transition_callback is not None:
                transition_callback(previous_state, power_state)
            if alert_callback is not None:
                alert_callback(snapshot, power_state)
        except Exception as exc:
            LOGGER.exception("Auto tick loop failed.")
            if system_log is not None:
                system_log.record(
                    level="ERROR",
                    source="power.scheduler",
                    message=f"Auto tick loop failed: {exc}",
                )
        stop_event.wait(cycle_interval_s)


def create_app(config_override: dict[str, Any] | None = None) -> Flask:
    app = Flask(__name__, instance_relative_config=True)

    runtime_config = dict(CONFIG)
    if config_override is not None:
        runtime_config.update(config_override)

    app.config.update(runtime_config)
    initial_input_mode = _normalise_input_mode(app.config.get("input_mode"))
    store = SnapshotStore()
    controller = PowerSystemController(
        required_load_kw=float(app.config["required_load_kw"]),
        input_timeout_s=float(app.config["input_timeout_s"]),
        dispatch_policy=app.config.get("dispatch_policy"),
    )
    history_storage_path = app.config.get("history_storage_path")
    historian = (
        SQLiteHistorian(
            history_storage_path,
            default_limit=int(app.config.get("history_query_limit", 200)),
            retention_max_rows=app.config.get("history_retention_max_rows"),
        )
        if history_storage_path
        else None
    )
    exchange_log = CommunicationEventStore(
        limit=int(app.config.get("exchange_log_limit", 64)),
        historian=historian,
    )
    system_log = SystemLogStore(
        limit=int(app.config.get("system_log_limit", 128)),
        historian=historian,
    )
    timedata = TimedataStore(
        limit=int(app.config.get("timedata_limit", 120)),
        historian=historian,
    )
    alerts = ActiveAlertStore(historian=historian)
    feeder = MockSubsystemFeeder(
        store=store,
        presets=SCENARIO_PRESETS,
        profiles=FEEDER_PROFILES,
        event_callback=exchange_log.record,
    )
    app.extensions["power_store"] = store
    app.extensions["power_controller"] = controller
    app.extensions["power_feeder"] = feeder
    app.extensions["power_subscriptions"] = {}
    app.extensions["power_exchange_log"] = exchange_log
    app.extensions["power_system_log"] = system_log
    app.extensions["power_timedata"] = timedata
    app.extensions["power_alerts"] = alerts
    app.extensions["power_historian"] = historian
    app.extensions["power_input_mode"] = initial_input_mode

    if initial_input_mode != REALISTIC_INPUT_MODE:
        feeder_interval_s = float(app.config["feeder_default_interval_s"])
        feeder.start(profile_id=initial_input_mode, interval_s=feeder_interval_s)
        bootstrap_snapshot = store.snapshot()
        previous_state = controller.current_state()
        bootstrap_power_state = controller.tick(bootstrap_snapshot)
        _record_mode_transition_event(
            exchange_log.record,
            previous_state,
            bootstrap_power_state,
            origin="feeder",
            trigger=f"inputMode.bootstrap:{initial_input_mode}",
            system_log=system_log,
        )
        system_log.record(
            level="INFO",
            source="power.input-mode",
            message=(
                f"Input mode initialised to {initial_input_mode}; feeder started "
                f"at {feeder_interval_s}s intervals."
            ),
        )

    initial_snapshot = store.snapshot()
    initial_power_state = controller.current_state()
    timedata.record(
        source="observer",
        trigger="bootstrap",
        snapshot=initial_snapshot,
        power_state=initial_power_state,
    )
    system_log.record(
        level="INFO",
        source="power.system",
        message="Power System app initialised.",
    )
    _sync_active_alerts(
        alert_store=alerts,
        system_log=system_log,
        snapshot=initial_snapshot,
        power_state=initial_power_state,
        input_timeout_s=float(app.config["input_timeout_s"]),
    )

    auto_tick_enabled = bool(app.config.get("auto_tick_enabled", True)) and not app.testing
    if auto_tick_enabled:
        stop_event = Event()
        scheduler_thread = Thread(
            target=_auto_tick_loop,
            args=(
                stop_event,
                store,
                controller,
                float(app.config["cycle_interval_s"]),
                lambda previous_state, power_state: _record_mode_transition_event(
                    exchange_log.record,
                    previous_state,
                    power_state,
                    origin="observer",
                    trigger="autoTick",
                    system_log=system_log,
                ),
                lambda snapshot, power_state: timedata.record(
                    source="observer",
                    trigger="autoTick",
                    snapshot=snapshot,
                    power_state=power_state,
                ),
                lambda snapshot, power_state: _sync_active_alerts(
                    alert_store=alerts,
                    system_log=system_log,
                    snapshot=snapshot,
                    power_state=power_state,
                    input_timeout_s=float(app.config["input_timeout_s"]),
                ),
                system_log,
            ),
            daemon=True,
            name="power-system-cycle",
        )
        scheduler_thread.start()
        app.extensions["power_scheduler_stop_event"] = stop_event
        app.extensions["power_scheduler_thread"] = scheduler_thread

    @app.get("/")
    def index() -> Any:
        return redirect(url_for("dashboard"))

    @app.get("/dashboard")
    def dashboard() -> str:
        return render_template(
            "dashboard_openems.html",
            required_load_kw=float(app.config["required_load_kw"]),
            cycle_interval_s=float(app.config["cycle_interval_s"]),
            feeder_default_interval_s=float(app.config["feeder_default_interval_s"]),
            auto_tick_enabled=auto_tick_enabled,
            feeder_profile_details=FEEDER_PROFILE_DETAILS,
        )

    @app.get("/dashboard/openems")
    def dashboard_openems() -> Any:
        return redirect(url_for("dashboard"))

    @app.get("/api/v1/health")
    def health() -> tuple[Any, int]:
        power_state = _controller().current_state()
        return _json_response(
            {
                "status": "ok",
                "mode": power_state.mode.value,
                "required_load_kw": power_state.required_load_kw,
                "input_timeout_s": float(app.config["input_timeout_s"]),
                "auto_tick_enabled": auto_tick_enabled,
                "input_mode": _input_mode(),
                "cycle_interval_s": float(app.config["cycle_interval_s"]),
                "dispatch_policy": controller.dispatch_policy.to_dict(),
                "integration_contract_version": CONTRACT_VERSION,
                "feeder": feeder.status(),
                "observability": {
                    "exchangeLogCount": len(exchange_log.entries()),
                    "systemLogCount": len(system_log.entries()),
                    "timedataCount": len(timedata.entries()),
                    "activeAlertCount": alerts.summary()["count"],
                    "subscriptionCount": len(_subscriptions()),
                    "historian": (
                        historian.summary()
                        if historian is not None
                        else {"enabled": False}
                    ),
                },
            }
        )

    @app.get("/api/v1/history")
    def history_summary() -> tuple[Any, int]:
        historian = _historian()
        if historian is None:
            return _json_response({"enabled": False})
        return _json_response(historian.summary())

    @app.get("/api/v1/history/exchange-log")
    def history_exchange_log_entries() -> tuple[Any, int]:
        historian = _historian()
        if historian is None:
            return _json_response({"message": "History storage is disabled."}, 404)
        try:
            entries = historian.communication_events(limit=_history_limit())
        except ValueError as exc:
            return _json_response({"message": str(exc)}, 400)
        return _json_response({"count": len(entries), "entries": entries})

    @app.get("/api/v1/history/system-log")
    def history_system_log_entries() -> tuple[Any, int]:
        historian = _historian()
        if historian is None:
            return _json_response({"message": "History storage is disabled."}, 404)
        try:
            entries = historian.system_log_entries(limit=_history_limit())
        except ValueError as exc:
            return _json_response({"message": str(exc)}, 400)
        return _json_response({"count": len(entries), "entries": entries})

    @app.get("/api/v1/history/timedata")
    def history_timedata_entries() -> tuple[Any, int]:
        historian = _historian()
        if historian is None:
            return _json_response({"message": "History storage is disabled."}, 404)
        try:
            entries = historian.timedata_samples(limit=_history_limit())
        except ValueError as exc:
            return _json_response({"message": str(exc)}, 400)
        latest = entries[-1] if entries else None
        return _json_response({"count": len(entries), "entries": entries, "latest": latest})

    @app.get("/api/v1/history/timedata/aggregate")
    def history_timedata_aggregates() -> tuple[Any, int]:
        historian = _historian()
        if historian is None:
            return _json_response({"message": "History storage is disabled."}, 404)
        try:
            bucket_ms = _history_aggregate_bucket_ms()
            channels = _history_aggregate_channels()
            entries = historian.timedata_aggregates(
                channels=channels,
                bucket_ms=bucket_ms,
                limit=_history_limit(),
            )
        except ValueError as exc:
            return _json_response({"message": str(exc)}, 400)
        return _json_response(
            {
                "count": len(entries),
                "bucketMs": bucket_ms,
                "channels": channels,
                "entries": entries,
            }
        )

    @app.get("/api/v1/history/dispatch-acks")
    def history_dispatch_ack_entries() -> tuple[Any, int]:
        historian = _historian()
        if historian is None:
            return _json_response({"message": "History storage is disabled."}, 404)
        try:
            entries = historian.dispatch_ack_events(limit=_history_limit())
        except ValueError as exc:
            return _json_response({"message": str(exc)}, 400)
        return _json_response({"count": len(entries), "entries": entries})

    @app.get("/api/v1/history/alerts")
    @app.get("/api/v1/alert-history")
    def history_alert_lifecycle_entries() -> tuple[Any, int]:
        historian = _historian()
        if historian is None:
            return _json_response({"message": "History storage is disabled."}, 404)
        try:
            entries = historian.alert_lifecycle_events(limit=_history_limit())
        except ValueError as exc:
            return _json_response({"message": str(exc)}, 400)
        return _json_response({"count": len(entries), "entries": entries})

    @app.get("/api/v1/contract")
    def integration_contract() -> tuple[Any, int]:
        return _json_response(contract_payload())

    @app.get("/api/v1/components/<component_id>/contract")
    def component_integration_contract(component_id: str) -> tuple[Any, int]:
        try:
            return _json_response(component_payload(component_id))
        except ValueError as exc:
            return _json_response({"message": str(exc)}, 404)

    @app.get("/api/v1/exchange-log")
    def exchange_log_entries() -> tuple[Any, int]:
        entries = _exchange_log().entries()
        return _json_response(
            {
                "count": len(entries),
                "entries": entries,
            }
        )

    @app.post("/api/v1/exchange-log/clear")
    def clear_exchange_log_entries() -> tuple[Any, int]:
        cleared = _exchange_log().clear()
        return _json_response(
            {
                "message": "Exchange log cleared.",
                "cleared": cleared,
            }
        )

    @app.get("/api/v1/system-log")
    def system_log_entries() -> tuple[Any, int]:
        entries = _system_log().entries()
        return _json_response(
            {
                "count": len(entries),
                "entries": entries,
            }
        )

    @app.get("/api/v1/alerts")
    def active_alert_entries() -> tuple[Any, int]:
        entries = _alerts().entries()
        return _json_response(
            {
                "count": len(entries),
                "entries": entries,
                "summary": _alerts().summary(),
            }
        )

    @app.post("/api/v1/alerts/<path:alert_id>/ack")
    def acknowledge_alert(alert_id: str) -> tuple[Any, int]:
        payload = request.get_json(silent=True) or {}
        if not isinstance(payload, dict):
            return _json_response({"message": "A JSON object payload is required."}, 400)

        acknowledged_by = str(payload.get("operator") or payload.get("acknowledgedBy") or "operator")
        note = payload.get("note")
        if note is not None and not isinstance(note, str):
            return _json_response({"message": "Alert acknowledgement note must be a string."}, 400)

        try:
            alert = _alerts().acknowledge(
                alert_id=alert_id,
                acknowledged_by=acknowledged_by,
                note=note,
            )
        except ValueError as exc:
            response_payload = {"message": str(exc)}
            _record_exchange(
                origin="operator",
                action="alert.acknowledge",
                component_id=None,
                request_payload={"alertId": alert_id, **payload},
                response_payload=response_payload,
                summary=f"Alert acknowledgement rejected: {exc}",
            )
            return _json_response(response_payload, 404)

        response_payload = {
            "message": "Alert acknowledged.",
            "alert": alert,
        }
        _record_exchange(
            origin="operator",
            action="alert.acknowledge",
            component_id=alert.get("componentId"),
            request_payload={"alertId": alert_id, **payload},
            response_payload=response_payload,
            summary=(
                f"Alert {alert_id} acknowledged by {acknowledged_by}."
            ),
        )
        _record_system_message(
            level="INFO",
            source="power.alerts",
            message=f"Alert acknowledged [{alert['code']}] by {acknowledged_by}: {alert['message']}",
        )
        return _json_response(response_payload)

    @app.post("/api/v1/system-log/clear")
    def clear_system_log_entries() -> tuple[Any, int]:
        cleared = _system_log().clear()
        return _json_response(
            {
                "message": "System log cleared.",
                "cleared": cleared,
            }
        )

    @app.get("/api/v1/timedata")
    def timedata_entries() -> tuple[Any, int]:
        try:
            window_ms = _timedata_window_ms()
        except ValueError as exc:
            return _json_response({"error": str(exc)}, 400)

        since = None if window_ms is None else utc_now() - timedelta(milliseconds=window_ms)
        timedata_store = _timedata()
        entries = timedata_store.entries(since=since)
        latest = entries[-1] if entries else None
        oldest = entries[0]["timestamp"] if entries else None
        newest = entries[-1]["timestamp"] if entries else None
        return _json_response(
            {
                "count": len(entries),
                "entries": entries,
                "latest": latest,
                "oldestTimestamp": oldest,
                "newestTimestamp": newest,
                "windowMs": window_ms,
                "totalBufferedCount": timedata_store.count(),
            }
        )

    @app.post("/jsonrpc")
    def jsonrpc() -> tuple[Any, int]:
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            response_payload = _jsonrpc_error_payload(None, -32600, "A JSON object payload is required.")
            _record_exchange(
                origin="observer",
                action="jsonrpc.invalidPayload",
                request_payload=payload,
                response_payload=response_payload,
                summary="JSON-RPC request rejected because the payload was not a JSON object.",
            )
            _record_system_message(
                level="ERROR",
                source="power.jsonrpc",
                message="Rejected JSON-RPC request because the payload was not a JSON object.",
            )
            return _jsonrpc_response(response_payload, 400)

        request_id = payload.get("id")
        if payload.get("jsonrpc") != "2.0":
            response_payload = _jsonrpc_error_payload(
                request_id,
                -32600,
                "Invalid JSON-RPC version: expected '2.0'.",
            )
            _record_exchange(
                origin="observer",
                action="jsonrpc.invalidVersion",
                request_payload=payload,
                response_payload=response_payload,
                summary="JSON-RPC request rejected because the version was not '2.0'.",
            )
            _record_system_message(
                level="ERROR",
                source="power.jsonrpc",
                message="Rejected JSON-RPC request because the version was not '2.0'.",
            )
            return _jsonrpc_response(response_payload, 400)

        method = payload.get("method")
        if method == "currentData":
            params = payload.get("params")
            if not isinstance(params, dict):
                response_payload = _jsonrpc_error_payload(
                    request_id,
                    -32602,
                    "Invalid params: 'params' must be an object.",
                )
                _record_exchange(
                    origin="subsystem",
                    action="jsonrpc.currentData",
                    component_id=None,
                    request_payload=payload,
                    response_payload=response_payload,
                    summary="Bulk subsystem update rejected because params were not an object.",
                )
                return _jsonrpc_response(response_payload, 400)

            try:
                grouped_updates = _group_current_data_params(params)
                result = _current_data_jsonrpc_result(grouped_updates)
            except ValueError as exc:
                response_payload = _jsonrpc_error_payload(request_id, -32602, str(exc))
                request_component_id = None
                if str(exc).startswith("Unsupported currentData target: "):
                    request_component_id = str(exc).removeprefix("Unsupported currentData target: ")
                _record_exchange(
                    origin="subsystem",
                    action="jsonrpc.currentData",
                    component_id=request_component_id,
                    request_payload=payload,
                    response_payload=response_payload,
                    summary=f"Bulk subsystem update rejected: {exc}",
                )
                return _jsonrpc_response(response_payload, 400)

            response_payload = _jsonrpc_result_payload(request_id, result)
            for component_id, component_channels in grouped_updates.items():
                component_request_payload = {
                    "jsonrpc": payload.get("jsonrpc", "2.0"),
                    "id": request_id,
                    "method": "currentData",
                    "params": {
                        f"{component_id}/{channel_name}": value
                        for channel_name, value in component_channels.items()
                    },
                }
                component_response_payload = _jsonrpc_result_payload(
                    request_id,
                    {
                        "status": "ok",
                        "updatedComponents": [component_id],
                    },
                )
                _record_exchange(
                    origin="subsystem",
                    action="jsonrpc.currentData",
                    component_id=component_id,
                    request_payload=component_request_payload,
                    response_payload=component_response_payload,
                    summary=f"{component_id} update accepted through currentData.",
                )
            return _jsonrpc_response(response_payload)

        if method == "getContract":
            response_payload = _jsonrpc_result_payload(request_id, contract_payload())
            _record_exchange(
                origin="observer",
                action="jsonrpc.getContract",
                request_payload=payload,
                response_payload=response_payload,
                summary="Integration contract requested through JSON-RPC.",
            )
            return _jsonrpc_response(response_payload)

        if method == "subscribeChannels":
            params = payload.get("params")
            if not isinstance(params, dict):
                response_payload = _jsonrpc_error_payload(
                    request_id,
                    -32602,
                    "Invalid params: 'params' must be an object.",
                )
                _record_exchange(
                    origin="observer",
                    action="jsonrpc.subscribeChannels",
                    request_payload=payload,
                    response_payload=response_payload,
                    summary="Channel subscription rejected because params were not an object.",
                )
                return _jsonrpc_response(response_payload, 400)

            try:
                result = _subscribe_channels_jsonrpc_result(params)
            except ValueError as exc:
                response_payload = _jsonrpc_error_payload(request_id, -32602, str(exc))
                _record_exchange(
                    origin="observer",
                    action="jsonrpc.subscribeChannels",
                    request_payload=payload,
                    response_payload=response_payload,
                    summary=f"Channel subscription rejected: {exc}",
                )
                return _jsonrpc_response(response_payload, 400)

            response_payload = _jsonrpc_result_payload(request_id, result)
            _record_exchange(
                origin="observer",
                action="jsonrpc.subscribeChannels",
                request_payload=payload,
                response_payload=response_payload,
                summary=f"Subscription created for {len(result['channels'])} channels.",
            )
            return _jsonrpc_response(response_payload)

        if method != "componentJsonApi":
            response_payload = _jsonrpc_error_payload(
                request_id,
                -32601,
                f"Unsupported top-level method: {method}",
            )
            _record_exchange(
                origin="observer",
                action="jsonrpc.unknownMethod",
                request_payload=payload,
                response_payload=response_payload,
                summary=f"JSON-RPC request rejected because top-level method '{method}' is unsupported.",
            )
            return _jsonrpc_response(response_payload, 400)

        params = payload.get("params")
        if not isinstance(params, dict):
            response_payload = _jsonrpc_error_payload(
                request_id,
                -32602,
                "Invalid params: 'params' must be an object.",
            )
            _record_exchange(
                origin="observer",
                action="jsonrpc.componentJsonApi",
                request_payload=payload,
                response_payload=response_payload,
                summary="componentJsonApi request rejected because params were not an object.",
            )
            return _jsonrpc_response(response_payload, 400)

        component_id = params.get("componentId")
        if not isinstance(component_id, str):
            response_payload = _jsonrpc_error_payload(
                request_id,
                -32602,
                "Invalid params: 'componentId' must be a string.",
            )
            _record_exchange(
                origin="observer",
                action="jsonrpc.componentJsonApi",
                request_payload=payload,
                response_payload=response_payload,
                summary="componentJsonApi request rejected because componentId was invalid.",
            )
            return _jsonrpc_response(response_payload, 400)

        component_payload = params.get("payload")
        if not isinstance(component_payload, dict):
            response_payload = _jsonrpc_error_payload(
                request_id,
                -32602,
                "Invalid params: 'payload' must be an object.",
            )
            _record_exchange(
                origin="observer",
                action="jsonrpc.componentJsonApi",
                component_id=component_id,
                request_payload=payload,
                response_payload=response_payload,
                summary=f"componentJsonApi request for {component_id} was rejected because payload was invalid.",
            )
            return _jsonrpc_response(response_payload, 400)

        component_method = component_payload.get("method")
        if not isinstance(component_method, str):
            response_payload = _jsonrpc_error_payload(
                request_id,
                -32602,
                "Invalid params: component payload 'method' must be a string.",
            )
            _record_exchange(
                origin="observer",
                action="jsonrpc.componentJsonApi",
                component_id=component_id,
                request_payload=payload,
                response_payload=response_payload,
                summary=f"componentJsonApi request for {component_id} was rejected because the component method was invalid.",
            )
            return _jsonrpc_response(response_payload, 400)

        component_params = component_payload.get("params", {})
        if not isinstance(component_params, dict):
            response_payload = _jsonrpc_error_payload(
                request_id,
                -32602,
                "Invalid params: component payload 'params' must be an object.",
            )
            _record_exchange(
                origin="observer",
                action=f"jsonrpc.{component_method}",
                component_id=component_id,
                request_payload=payload,
                response_payload=response_payload,
                summary=f"{component_method} request for {component_id} was rejected because component params were invalid.",
            )
            return _jsonrpc_response(response_payload, 400)

        try:
            result = _component_jsonrpc_result(
                component_id=component_id,
                method=component_method,
                params=component_params,
            )
        except ValueError as exc:
            response_payload = _jsonrpc_error_payload(request_id, -32602, str(exc))
            origin = "subsystem" if component_method == "updateChannels" else "observer"
            if component_method == "tick":
                origin = "operator"
            _record_exchange(
                origin=origin,
                action=f"jsonrpc.{component_method}",
                component_id=component_id,
                request_payload=payload,
                response_payload=response_payload,
                summary=f"{component_method} request for {component_id} was rejected: {exc}",
            )
            return _jsonrpc_response(response_payload, 400)

        origin = (
            "subsystem"
            if component_method in {"updateChannels", "ackDispatch"}
            else "observer"
        )
        if component_method == "tick":
            origin = "operator"
        summary = {
            "getChannelCatalog": f"{component_id} channel catalog requested through componentJsonApi.",
            "updateChannels": f"{component_id} channels updated through componentJsonApi.",
            "getChannels": f"{component_id} channels requested through componentJsonApi.",
            "ackDispatch": f"{component_id} acknowledged the active dispatch request.",
            "tick": "Controller cycle triggered through componentJsonApi.",
        }[component_method]
        response_payload = _jsonrpc_result_payload(request_id, result)
        _record_exchange(
            origin=origin,
            action=f"jsonrpc.{component_method}",
            component_id=component_id,
            request_payload=payload,
            response_payload=response_payload,
            summary=summary,
        )
        return _jsonrpc_response(response_payload)

    @app.get("/api/v1/components/<component_id>")
    def component(component_id: str) -> tuple[Any, int]:
        if component_id == "power0":
            return _json_response(
                {
                    "component": "power0",
                    "channels": _controller().current_state().to_channels(),
                }
            )

        try:
            source = _store().get_component(component_id)
        except ValueError as exc:
            return _json_response({"message": str(exc)}, 404)

        return _json_response(
            {
                "component": component_id,
                "channels": source.to_channels(),
            }
        )

    @app.post("/api/v1/inputs/<component_id>")
    def update_input(component_id: str) -> tuple[Any, int]:
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            response_payload = {"message": "A JSON object payload is required."}
            _record_exchange(
                origin="subsystem",
                action="rest.input",
                component_id=component_id,
                request_payload=payload,
                response_payload=response_payload,
                summary=f"{component_id} input rejected because the payload was not a JSON object.",
            )
            _record_system_message(
                level="ERROR",
                source="power.input",
                message=f"{component_id} input rejected because the payload was not a JSON object.",
            )
            return _json_response(response_payload, 400)

        try:
            component = _store().update_component(component_id, payload)
        except ValueError as exc:
            status_code = 404 if "Unsupported component id" in str(exc) else 400
            response_payload = {"message": str(exc)}
            _record_exchange(
                origin="subsystem",
                action="rest.input",
                component_id=component_id,
                request_payload=payload,
                response_payload=response_payload,
                summary=f"{component_id} input rejected: {exc}",
            )
            _record_system_message(
                level="ERROR",
                source="power.input",
                message=f"{component_id} input rejected: {exc}",
            )
            return _json_response(response_payload, status_code)

        response_payload = {
            "message": "Input updated.",
            "component": component_id,
            "channels": _component_channels(component),
        }
        _record_exchange(
            origin="subsystem",
            action="rest.input",
            component_id=component_id,
            request_payload=payload,
            response_payload=response_payload,
            summary=f"{component_id} input updated through the REST endpoint.",
        )
        _record_system_message(
            level="INFO",
            source="power.input",
            message=f"{component_id} input updated through the REST endpoint.",
        )
        return _json_response(response_payload)

    @app.post("/api/v1/scenarios/<scenario_id>")
    def scenario(scenario_id: str) -> tuple[Any, int]:
        preset = SCENARIO_PRESETS.get(scenario_id)
        if preset is None:
            return _json_response({"message": f"Unknown scenario: {scenario_id}"}, 404)

        _feeder().stop()
        _set_input_mode(_normalise_input_mode(scenario_id))
        store = _store()
        for component_id, channels in preset.items():
            store.update_component(component_id, {"channels": channels})

        power_state = _run_controller_cycle_with_logging(
            origin="operator",
            trigger=f"scenario.apply:{scenario_id}",
        )
        response_payload = {
            "message": "Scenario applied.",
            "scenario": scenario_id,
            "input_mode": _input_mode(),
            "component": "power0",
            "channels": power_state.to_channels(),
        }
        _record_exchange(
            origin="operator",
            action="scenario.apply",
            component_id="multiple",
            request_payload={"scenario": scenario_id, "components": preset},
            response_payload=response_payload,
            summary=f"Scenario '{scenario_id}' applied to the subsystem inputs.",
        )
        _record_system_message(
            level="INFO",
            source="power.operator",
            message=f"Scenario '{scenario_id}' applied to the subsystem inputs.",
        )
        return _json_response(response_payload)

    @app.get("/api/v1/input-mode")
    def input_mode_status() -> tuple[Any, int]:
        return _json_response(_input_mode_payload())

    @app.post("/api/v1/input-mode")
    def input_mode_update() -> tuple[Any, int]:
        payload = request.get_json(silent=True) or {}
        if not isinstance(payload, dict):
            _record_system_message(
                level="ERROR",
                source="power.input-mode",
                message="Input mode change rejected because the payload was not a JSON object.",
            )
            return _json_response({"message": "A JSON object payload is required."}, 400)

        try:
            mode = _normalise_input_mode(payload.get("mode"))
        except ValueError as exc:
            _record_system_message(
                level="ERROR",
                source="power.input-mode",
                message=f"Input mode change rejected: {exc}",
            )
            return _json_response({"message": str(exc), "available_modes": list(INPUT_MODES)}, 400)

        interval_s = None
        if mode != REALISTIC_INPUT_MODE and "interval_s" in payload:
            try:
                interval_s = float(payload["interval_s"])
            except (TypeError, ValueError):
                _record_system_message(
                    level="ERROR",
                    source="power.input-mode",
                    message="Input mode change rejected because the feeder interval was not numeric.",
                )
                return _json_response({"message": "Feeder interval must be numeric."}, 400)

        try:
            response_payload = _switch_input_mode(mode, interval_s=interval_s)
        except ValueError as exc:
            _record_system_message(
                level="ERROR",
                source="power.input-mode",
                message=f"Input mode change rejected: {exc}",
            )
            return _json_response({"message": str(exc), "available_modes": list(INPUT_MODES)}, 400)
        return _json_response(response_payload)

    @app.get("/api/v1/feeder")
    def feeder_status() -> tuple[Any, int]:
        return _json_response(_input_mode_payload())

    @app.post("/api/v1/feeder/start")
    def feeder_start() -> tuple[Any, int]:
        payload = request.get_json(silent=True) or {}
        if not isinstance(payload, dict):
            _record_system_message(
                level="ERROR",
                source="power.feeder",
                message="Feeder start rejected because the payload was not a JSON object.",
            )
            return _json_response({"message": "A JSON object payload is required."}, 400)

        profile_id = str(payload.get("profile", "normal"))
        try:
            profile_id = _normalise_input_mode(profile_id)
        except ValueError as exc:
            _record_system_message(
                level="ERROR",
                source="power.feeder",
                message=f"Feeder start rejected: {exc}",
            )
            return _json_response({"message": str(exc), "available_modes": list(INPUT_MODES)}, 400)
        if profile_id == REALISTIC_INPUT_MODE:
            return _json_response(_switch_input_mode(REALISTIC_INPUT_MODE))

        try:
            interval_s = float(payload.get("interval_s", app.config["feeder_default_interval_s"]))
        except (TypeError, ValueError):
            _record_system_message(
                level="ERROR",
                source="power.feeder",
                message="Feeder start rejected because the interval was not numeric.",
            )
            return _json_response({"message": "Feeder interval must be numeric."}, 400)

        try:
            response_payload = _switch_input_mode(profile_id, interval_s=interval_s)
        except ValueError as exc:
            _record_system_message(
                level="ERROR",
                source="power.feeder",
                message=f"Feeder start rejected: {exc}",
            )
            return _json_response({"message": str(exc)}, 400)
        return _json_response(response_payload)

    @app.post("/api/v1/feeder/stop")
    def feeder_stop() -> tuple[Any, int]:
        return _json_response(_switch_input_mode(REALISTIC_INPUT_MODE))

    @app.get("/api/v1/stream/channels/<subscription_id>")
    def channel_stream(subscription_id: str) -> Response | tuple[Any, int]:
        subscription = _subscriptions().get(subscription_id)
        if subscription is None:
            return _json_response({"message": f"Unknown subscription: {subscription_id}"}, 404)

        try:
            interval_ms = int(
                request.args.get(
                    "intervalMs",
                    int(float(app.config["subscription_stream_interval_s"]) * 1000),
                )
            )
        except (TypeError, ValueError):
            return _json_response({"message": "intervalMs must be a positive integer."}, 400)
        if interval_ms <= 0:
            return _json_response({"message": "intervalMs must be a positive integer."}, 400)

        once = request.args.get("once", "").lower() in {"1", "true", "yes"}
        channels = list(subscription["channels"])
        count = int(subscription["count"])

        @stream_with_context
        def generate() -> Any:
            previous_data: dict[str, Any] | None = None
            while True:
                current_data = _current_data_for_channels(channels)
                if current_data != previous_data:
                    yield _sse_event(
                        event="currentData",
                        payload={
                            "jsonrpc": "2.0",
                            "method": "currentData",
                            "contractVersion": CONTRACT_VERSION,
                            "subscriptionId": subscription_id,
                            "count": count,
                            "params": current_data,
                        },
                    )
                    previous_data = current_data
                if once:
                    break
                time.sleep(interval_ms / 1000)

        return Response(
            generate(),
            mimetype="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )

    @app.post("/api/v1/cycle/tick")
    def tick() -> tuple[Any, int]:
        power_state = _run_controller_cycle_with_logging(
            origin="operator",
            trigger="rest.tick",
        )
        response_payload = {
            "message": "Cycle completed.",
            "component": "power0",
            "channels": power_state.to_channels(),
        }
        _record_exchange(
            origin="operator",
            action="rest.tick",
            component_id="power0",
            request_payload={"message": "Manual cycle requested."},
            response_payload=response_payload,
            summary="Controller cycle triggered through the REST endpoint.",
        )
        _record_system_message(
            level="INFO",
            source="power.operator",
            message="Controller cycle triggered through the REST endpoint.",
        )
        return _json_response(response_payload)

    @app.get("/api/v1/components/power0")
    def power_component() -> tuple[Any, int]:
        power_state = _controller().current_state()
        return _json_response(
            {
                "component": "power0",
                "channels": power_state.to_channels(),
            }
        )

    @app.get("/api/v1/components/power0/channels")
    def power_channels() -> tuple[Any, int]:
        return _json_response(_controller().current_state().to_channels())

    return app
