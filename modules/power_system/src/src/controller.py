from __future__ import annotations

from dataclasses import dataclass, replace
from threading import Lock
from typing import TYPE_CHECKING

from .models import (
    BatteryInput,
    DispatchAckState,
    DispatchMode,
    PowerMode,
    PowerState,
    SourceInput,
    SubsystemStatus,
    SystemSnapshot,
    TelemetryQuality,
    utc_now,
)

if TYPE_CHECKING:
    from datetime import datetime

DISPATCH_COMPONENT_IDS = ("water0", "gas0", "battery0")
FINAL_ACK_STATES = {DispatchAckState.ACCEPTED, DispatchAckState.APPLIED}
VALID_ACK_STATES = {
    DispatchAckState.ACCEPTED,
    DispatchAckState.APPLIED,
    DispatchAckState.REJECTED,
}
DEFAULT_DISPATCH_PRIORITY = ("water0", "gas0", "battery0")


@dataclass(frozen=True, slots=True)
class DispatchPolicy:
    policy_id: str = "default"
    source_priority: tuple[str, ...] = DEFAULT_DISPATCH_PRIORITY
    battery_min_soc_pct: float = 0.0
    load_shed_enabled: bool = True

    @classmethod
    def from_config(cls, config: dict[str, object] | None) -> DispatchPolicy:
        if config is None:
            return cls()
        if not isinstance(config, dict):
            msg = "dispatch_policy must be a mapping."
            raise TypeError(msg)

        policy_id = str(config.get("id") or "default")
        source_priority = _normalise_dispatch_priority(
            config.get("source_priority", DEFAULT_DISPATCH_PRIORITY)
        )
        battery_min_soc_pct = max(float(config.get("battery_min_soc_pct", 0.0)), 0.0)
        load_shed_enabled = bool(config.get("load_shed_enabled", True))
        return cls(
            policy_id=policy_id,
            source_priority=source_priority,
            battery_min_soc_pct=battery_min_soc_pct,
            load_shed_enabled=load_shed_enabled,
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "id": self.policy_id,
            "source_priority": list(self.source_priority),
            "battery_min_soc_pct": self.battery_min_soc_pct,
            "load_shed_enabled": self.load_shed_enabled,
        }


@dataclass(frozen=True, slots=True)
class TelemetryAssessment:
    available_power_kw: float
    stale: bool
    quality: TelemetryQuality
    source_age_ms: int


def _normalise_dispatch_priority(raw_priority: object) -> tuple[str, ...]:
    if not isinstance(raw_priority, list | tuple):
        msg = "dispatch_policy.source_priority must be a list."
        raise TypeError(msg)

    priority = tuple(str(component_id) for component_id in raw_priority)
    if set(priority) != set(DEFAULT_DISPATCH_PRIORITY) or len(priority) != len(
        DEFAULT_DISPATCH_PRIORITY
    ):
        msg = (
            "dispatch_policy.source_priority must contain water0, gas0, and "
            "battery0 exactly once."
        )
        raise ValueError(msg)
    return priority


class SnapshotStore:
    def __init__(self) -> None:
        baseline = utc_now()
        self._lock = Lock()
        self._water = SourceInput(last_update_ts=baseline)
        self._gas = SourceInput(last_update_ts=baseline)
        self._battery = BatteryInput(last_update_ts=baseline)

    def update_component(
        self,
        component_id: str,
        payload: dict[str, object],
    ) -> SourceInput | BatteryInput:
        with self._lock:
            if component_id == "water0":
                self._water = SourceInput.from_payload(payload)
                return replace(self._water)
            if component_id == "gas0":
                self._gas = SourceInput.from_payload(payload)
                return replace(self._gas)
            if component_id == "battery0":
                self._battery = BatteryInput.from_payload(payload)
                return replace(self._battery)

        msg = f"Unsupported component id: {component_id}"
        raise ValueError(msg)

    def snapshot(self) -> SystemSnapshot:
        with self._lock:
            return SystemSnapshot(
                water=replace(self._water),
                gas=replace(self._gas),
                battery=replace(self._battery),
                captured_at=utc_now(),
            )

    def reset_inputs(self) -> None:
        baseline = utc_now()
        with self._lock:
            self._water = SourceInput(last_update_ts=baseline)
            self._gas = SourceInput(last_update_ts=baseline)
            self._battery = BatteryInput(last_update_ts=baseline)

    def get_component(self, component_id: str) -> SourceInput | BatteryInput:
        with self._lock:
            if component_id == "water0":
                return replace(self._water)
            if component_id == "gas0":
                return replace(self._gas)
            if component_id == "battery0":
                return replace(self._battery)

        msg = f"Unsupported component id: {component_id}"
        raise ValueError(msg)


class PowerSystemCoordinator:
    def __init__(
        self,
        required_load_kw: float,
        input_timeout_s: float,
        dispatch_policy: DispatchPolicy | dict[str, object] | None = None,
    ) -> None:
        self.required_load_kw = required_load_kw
        self.input_timeout_s = input_timeout_s
        self.dispatch_policy = (
            dispatch_policy
            if isinstance(dispatch_policy, DispatchPolicy)
            else DispatchPolicy.from_config(dispatch_policy)
        )
        self._lock = Lock()
        self._state = replace(
            PowerState.initial(required_load_kw=required_load_kw),
            dispatch_policy_id=self.dispatch_policy.policy_id,
        )
        self._dispatch_sequence = 0
        self._dispatch_signature: tuple[object, ...] | None = None
        self._target_ack_states: dict[str, DispatchAckState] = {}

    def current_state(self) -> PowerState:
        with self._lock:
            return replace(self._state)

    def tick(self, snapshot: SystemSnapshot) -> PowerState:
        water_assessment = self._source_telemetry(snapshot.water, snapshot.captured_at)
        gas_assessment = self._source_telemetry(snapshot.gas, snapshot.captured_at)
        battery_assessment = self._battery_telemetry(
            snapshot.battery,
            snapshot.captured_at,
        )

        primary_available = (
            water_assessment.available_power_kw
            + gas_assessment.available_power_kw
        )
        surplus_primary_power_kw = max(primary_available - self.required_load_kw, 0.0)
        total_available = primary_available + battery_assessment.available_power_kw
        battery_requested_charge_kw = min(
            surplus_primary_power_kw,
            self._battery_charge_capacity(snapshot.battery, battery_assessment),
        )

        battery_requested = self.required_load_kw > primary_available
        battery_granted = (
            battery_requested
            and battery_assessment.available_power_kw > 0.0
        )

        all_inputs_stale = (
            water_assessment.stale
            and gas_assessment.stale
            and battery_assessment.stale
        )

        if primary_available >= self.required_load_kw:
            mode = PowerMode.NORMAL
            reason = "PRIMARY_SUFFICIENT"
        elif battery_granted and total_available >= self.required_load_kw:
            mode = PowerMode.BATTERY_SUPPORTED
            reason = "BATTERY_FALLBACK"
        elif total_available > 0.0:
            mode = PowerMode.DEGRADED
            reason = "INSUFFICIENT_TOTAL_POWER"
        else:
            mode = PowerMode.OUTAGE
            reason = "INPUT_TIMEOUT" if all_inputs_stale else "NO_POWER_AVAILABLE"

        (
            water_requested_kw,
            gas_requested_kw,
            battery_requested_discharge_kw,
            load_shed_requested_kw,
        ) = self._dispatch_requests(
            available_power_kw={
                "water0": water_assessment.available_power_kw,
                "gas0": gas_assessment.available_power_kw,
                "battery0": battery_assessment.available_power_kw,
            },
        )
        dispatch_mode = self._dispatch_mode(mode)
        dispatch_targets = self._dispatch_targets(
            water_requested_kw=water_requested_kw,
            gas_requested_kw=gas_requested_kw,
            battery_requested_discharge_kw=battery_requested_discharge_kw,
        )
        dispatch_signature = self._dispatch_signature_for(
            mode=mode,
            dispatch_mode=dispatch_mode,
            dispatch_requests=(
                water_requested_kw,
                gas_requested_kw,
                battery_requested_discharge_kw,
                load_shed_requested_kw,
            ),
        )

        with self._lock:
            last_transition_ts = self._state.last_transition_ts
            if mode != self._state.mode:
                last_transition_ts = snapshot.captured_at
            dispatch_request_id = self._state.dispatch_request_id
            dispatch_issued_ts = self._state.dispatch_issued_ts
            last_dispatch_ack_ts = self._state.last_dispatch_ack_ts
            if dispatch_signature != self._dispatch_signature:
                self._dispatch_sequence += 1
                dispatch_request_id = self._new_dispatch_request_id(snapshot.captured_at)
                dispatch_issued_ts = snapshot.captured_at
                last_dispatch_ack_ts = None
                self._dispatch_signature = dispatch_signature
                self._target_ack_states = dict.fromkeys(
                    dispatch_targets,
                    DispatchAckState.PENDING,
                )

            self._state = PowerState(
                mode=mode,
                required_load_kw=self.required_load_kw,
                primary_available_power_kw=primary_available,
                surplus_primary_power_kw=surplus_primary_power_kw,
                battery_support_requested=battery_requested,
                battery_support_granted=battery_granted,
                total_available_power_kw=total_available,
                water_requested_power_kw=water_requested_kw,
                gas_requested_power_kw=gas_requested_kw,
                battery_requested_charge_kw=battery_requested_charge_kw,
                battery_requested_discharge_kw=battery_requested_discharge_kw,
                load_shed_requested_kw=load_shed_requested_kw,
                dispatch_mode=dispatch_mode,
                dispatch_policy_id=self.dispatch_policy.policy_id,
                dispatch_request_id=dispatch_request_id,
                dispatch_issued_ts=dispatch_issued_ts,
                dispatch_ack_state=self._aggregate_ack_state(),
                water_dispatch_ack_state=self._component_ack_state("water0"),
                gas_dispatch_ack_state=self._component_ack_state("gas0"),
                battery_dispatch_ack_state=self._component_ack_state("battery0"),
                last_dispatch_ack_ts=last_dispatch_ack_ts,
                water_telemetry_quality=water_assessment.quality,
                gas_telemetry_quality=gas_assessment.quality,
                battery_telemetry_quality=battery_assessment.quality,
                water_source_age_ms=water_assessment.source_age_ms,
                gas_source_age_ms=gas_assessment.source_age_ms,
                battery_source_age_ms=battery_assessment.source_age_ms,
                degraded=mode == PowerMode.DEGRADED,
                outage=mode == PowerMode.OUTAGE,
                reason=reason,
                last_transition_ts=last_transition_ts,
                last_dispatch_ts=snapshot.captured_at,
            )
            return replace(self._state)

    def acknowledge_dispatch(
        self,
        *,
        component_id: str,
        dispatch_request_id: str,
        status: str,
    ) -> PowerState:
        try:
            ack_state = DispatchAckState(status.upper())
        except ValueError as exc:
            msg = f"Unsupported dispatch acknowledgement status: {status}"
            raise ValueError(msg) from exc

        if ack_state not in VALID_ACK_STATES:
            msg = f"Unsupported dispatch acknowledgement status: {status}"
            raise ValueError(msg)

        with self._lock:
            if component_id not in DISPATCH_COMPONENT_IDS:
                msg = f"Unsupported dispatch acknowledgement component: {component_id}"
                raise ValueError(msg)
            if dispatch_request_id != self._state.dispatch_request_id:
                msg = (
                    "Dispatch acknowledgement request id does not match the active dispatch "
                    f"request: {dispatch_request_id}"
                )
                raise ValueError(msg)
            if self._target_ack_states.get(component_id, DispatchAckState.NONE) == DispatchAckState.NONE:
                msg = f"Active dispatch request does not target component: {component_id}"
                raise ValueError(msg)

            acknowledged_at = utc_now()
            self._target_ack_states[component_id] = ack_state
            self._state = replace(
                self._state,
                dispatch_ack_state=self._aggregate_ack_state(),
                water_dispatch_ack_state=self._component_ack_state("water0"),
                gas_dispatch_ack_state=self._component_ack_state("gas0"),
                battery_dispatch_ack_state=self._component_ack_state("battery0"),
                last_dispatch_ack_ts=acknowledged_at,
            )
            return replace(self._state)

    def _source_telemetry(self, source: SourceInput, now: datetime) -> TelemetryAssessment:
        stale = self._is_stale(source.last_update_ts, now)
        source_age_ms = self._source_age_ms(source.last_update_ts, now)
        quality = self._source_quality(
            status=source.status,
            faulted=source.faulted,
            stale=stale,
        )
        if quality in {
            TelemetryQuality.STALE,
            TelemetryQuality.FAULTED,
            TelemetryQuality.OFFLINE,
        }:
            return TelemetryAssessment(
                available_power_kw=0.0,
                stale=stale,
                quality=quality,
                source_age_ms=source_age_ms,
            )
        return TelemetryAssessment(
            available_power_kw=max(source.available_power_kw, 0.0),
            stale=stale,
            quality=quality,
            source_age_ms=source_age_ms,
        )

    def _battery_telemetry(
        self,
        battery: BatteryInput,
        now: datetime,
    ) -> TelemetryAssessment:
        stale = self._is_stale(battery.last_update_ts, now)
        source_age_ms = self._source_age_ms(battery.last_update_ts, now)
        quality = self._source_quality(
            status=battery.status,
            faulted=battery.faulted,
            stale=stale,
        )
        if quality in {
            TelemetryQuality.STALE,
            TelemetryQuality.FAULTED,
            TelemetryQuality.OFFLINE,
        }:
            return TelemetryAssessment(
                available_power_kw=0.0,
                stale=stale,
                quality=quality,
                source_age_ms=source_age_ms,
            )

        unavailable_by_policy = (
            not battery.support_available
            or battery.state_of_charge_pct < self.dispatch_policy.battery_min_soc_pct
        )
        if unavailable_by_policy:
            return TelemetryAssessment(
                available_power_kw=0.0,
                stale=stale,
                quality=quality,
                source_age_ms=source_age_ms,
            )

        return TelemetryAssessment(
            available_power_kw=max(battery.available_discharge_kw, 0.0),
            stale=stale,
            quality=quality,
            source_age_ms=source_age_ms,
        )

    def _battery_charge_capacity(
        self,
        battery: BatteryInput,
        battery_assessment: TelemetryAssessment,
    ) -> float:
        if battery_assessment.quality in {
            TelemetryQuality.STALE,
            TelemetryQuality.FAULTED,
            TelemetryQuality.OFFLINE,
        }:
            return 0.0
        if battery.state_of_charge_pct >= 100.0:
            return 0.0
        return max(battery.available_charge_kw, 0.0)

    def _is_stale(self, last_update_ts: datetime, now: datetime) -> bool:
        age = now - last_update_ts
        return age.total_seconds() > self.input_timeout_s

    def _source_age_ms(self, last_update_ts: datetime, now: datetime) -> int:
        age = now - last_update_ts
        return max(int(age.total_seconds() * 1000), 0)

    def _source_quality(
        self,
        *,
        status: SubsystemStatus,
        faulted: bool,
        stale: bool,
    ) -> TelemetryQuality:
        if stale:
            return TelemetryQuality.STALE
        if faulted:
            return TelemetryQuality.FAULTED
        if status == SubsystemStatus.OFFLINE:
            return TelemetryQuality.OFFLINE
        if status == SubsystemStatus.DEGRADED:
            return TelemetryQuality.DEGRADED
        return TelemetryQuality.GOOD

    def _dispatch_requests(
        self,
        *,
        available_power_kw: dict[str, float],
    ) -> tuple[float, float, float, float]:
        remaining_load_kw = max(self.required_load_kw, 0.0)
        requested = dict.fromkeys(DISPATCH_COMPONENT_IDS, 0.0)

        for component_id in self.dispatch_policy.source_priority:
            component_request_kw = min(
                max(available_power_kw.get(component_id, 0.0), 0.0),
                remaining_load_kw,
            )
            requested[component_id] = component_request_kw
            remaining_load_kw -= component_request_kw

        load_shed_requested_kw = (
            max(remaining_load_kw, 0.0)
            if self.dispatch_policy.load_shed_enabled
            else 0.0
        )
        return (
            requested["water0"],
            requested["gas0"],
            requested["battery0"],
            load_shed_requested_kw,
        )

    def _dispatch_mode(self, mode: PowerMode) -> DispatchMode:
        if mode == PowerMode.NORMAL:
            return DispatchMode.PRIMARY_ONLY
        if mode == PowerMode.BATTERY_SUPPORTED:
            return DispatchMode.BATTERY_FALLBACK
        if mode == PowerMode.DEGRADED:
            return DispatchMode.LOAD_SHED
        return DispatchMode.OUTAGE

    def _dispatch_targets(
        self,
        *,
        water_requested_kw: float,
        gas_requested_kw: float,
        battery_requested_discharge_kw: float,
    ) -> dict[str, float]:
        requested = {
            "water0": water_requested_kw,
            "gas0": gas_requested_kw,
            "battery0": battery_requested_discharge_kw,
        }
        return {
            component_id: requested_kw
            for component_id, requested_kw in requested.items()
            if requested_kw > 0.0
        }

    def _dispatch_signature_for(
        self,
        *,
        mode: PowerMode,
        dispatch_mode: DispatchMode,
        dispatch_requests: tuple[float, float, float, float],
    ) -> tuple[object, ...]:
        return (
            mode.value,
            dispatch_mode.value,
            *(round(requested_kw, 6) for requested_kw in dispatch_requests),
        )

    def _new_dispatch_request_id(self, issued_at: datetime) -> str:
        issued = issued_at.strftime("%Y%m%dT%H%M%SZ")
        return f"dispatch-{issued}-{self._dispatch_sequence:04d}"

    def _component_ack_state(self, component_id: str) -> DispatchAckState:
        return self._target_ack_states.get(component_id, DispatchAckState.NONE)

    def _aggregate_ack_state(self) -> DispatchAckState:
        if not self._target_ack_states:
            return DispatchAckState.NONE

        ack_states = list(self._target_ack_states.values())
        if any(state == DispatchAckState.REJECTED for state in ack_states):
            return DispatchAckState.REJECTED
        if all(state == DispatchAckState.APPLIED for state in ack_states):
            return DispatchAckState.APPLIED
        if all(state in FINAL_ACK_STATES for state in ack_states):
            return DispatchAckState.ACCEPTED
        if any(state in FINAL_ACK_STATES for state in ack_states):
            return DispatchAckState.PARTIAL
        return DispatchAckState.PENDING


PowerSystemController = PowerSystemCoordinator
