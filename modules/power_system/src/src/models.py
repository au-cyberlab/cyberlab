from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
from typing import Any


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def to_iso8601(timestamp: datetime) -> str:
    return timestamp.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


SOURCE_CHANNELS = {
    "Status",
    "AvailablePowerKw",
    "Faulted",
    "LastUpdateTs",
}
BATTERY_CHANNELS = {
    "Status",
    "OperatingState",
    "StateOfChargePct",
    "AvailableDischargeKw",
    "AvailableChargeKw",
    "SupportAvailable",
    "ChargeProtectionActive",
    "ChargeProtectionMinPct",
    "ChargeRecoveryPct",
    "Reason",
    "Faulted",
    "LastUpdateTs",
}


def parse_timestamp(timestamp: Any | None) -> datetime:
    if timestamp is None:
        return utc_now()

    if not isinstance(timestamp, str):
        msg = "LastUpdateTs must be an ISO-8601 string."
        raise TypeError(msg)

    parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _extract_channels(payload: dict[str, Any]) -> dict[str, Any]:
    channels = payload.get("channels", payload)
    if not isinstance(channels, dict):
        msg = "Payload must be a JSON object or contain a 'channels' object."
        raise ValueError(msg)
    return channels


def _reject_unknown_channels(channels: dict[str, Any], allowed_channels: set[str]) -> None:
    unknown_channels = sorted(set(channels) - allowed_channels)
    if unknown_channels:
        msg = f"Unsupported channel(s): {', '.join(unknown_channels)}"
        raise ValueError(msg)


class SubsystemStatus(StrEnum):
    ONLINE = "ONLINE"
    DEGRADED = "DEGRADED"
    OFFLINE = "OFFLINE"


class PowerMode(StrEnum):
    NORMAL = "NORMAL"
    DEGRADED = "DEGRADED"
    BATTERY_SUPPORTED = "BATTERY_SUPPORTED"
    OUTAGE = "OUTAGE"


class DispatchMode(StrEnum):
    PRIMARY_ONLY = "PRIMARY_ONLY"
    BATTERY_FALLBACK = "BATTERY_FALLBACK"
    LOAD_SHED = "LOAD_SHED"
    OUTAGE = "OUTAGE"


class DispatchAckState(StrEnum):
    NONE = "NONE"
    PENDING = "PENDING"
    PARTIAL = "PARTIAL"
    ACCEPTED = "ACCEPTED"
    APPLIED = "APPLIED"
    REJECTED = "REJECTED"


class TelemetryQuality(StrEnum):
    GOOD = "GOOD"
    DEGRADED = "DEGRADED"
    STALE = "STALE"
    FAULTED = "FAULTED"
    OFFLINE = "OFFLINE"


@dataclass(slots=True)
class SourceInput:
    status: SubsystemStatus = SubsystemStatus.OFFLINE
    available_power_kw: float = 0.0
    faulted: bool = False
    last_update_ts: datetime = field(default_factory=utc_now)

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> SourceInput:
        channels = _extract_channels(payload)
        _reject_unknown_channels(channels, SOURCE_CHANNELS)

        try:
            return cls(
                status=SubsystemStatus(str(channels["Status"]).upper()),
                available_power_kw=max(float(channels.get("AvailablePowerKw", 0.0)), 0.0),
                faulted=bool(channels.get("Faulted", False)),
                last_update_ts=parse_timestamp(channels.get("LastUpdateTs")),
            )
        except KeyError as exc:
            msg = f"Missing required channel: {exc.args[0]}"
            raise ValueError(msg) from exc
        except (TypeError, ValueError) as exc:
            msg = "Invalid source input payload."
            raise ValueError(msg) from exc

    def to_channels(self) -> dict[str, Any]:
        return {
            "Status": self.status.value,
            "AvailablePowerKw": self.available_power_kw,
            "Faulted": self.faulted,
            "LastUpdateTs": to_iso8601(self.last_update_ts),
        }


@dataclass(slots=True)
class BatteryInput:
    status: SubsystemStatus = SubsystemStatus.OFFLINE
    operating_state: str = ""
    state_of_charge_pct: float = 0.0
    available_discharge_kw: float = 0.0
    available_charge_kw: float = 0.0
    support_available: bool = False
    charge_protection_active: bool = False
    charge_protection_min_pct: float = 0.0
    charge_recovery_pct: float = 0.0
    reason: str = ""
    faulted: bool = False
    last_update_ts: datetime = field(default_factory=utc_now)

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> BatteryInput:
        channels = _extract_channels(payload)
        _reject_unknown_channels(channels, BATTERY_CHANNELS)

        try:
            return cls(
                status=SubsystemStatus(str(channels["Status"]).upper()),
                operating_state=str(channels.get("OperatingState", "")),
                state_of_charge_pct=max(float(channels.get("StateOfChargePct", 0.0)), 0.0),
                available_discharge_kw=max(
                    float(channels.get("AvailableDischargeKw", 0.0)),
                    0.0,
                ),
                available_charge_kw=max(
                    float(channels.get("AvailableChargeKw", 0.0)),
                    0.0,
                ),
                support_available=bool(channels.get("SupportAvailable", False)),
                charge_protection_active=bool(channels.get("ChargeProtectionActive", False)),
                charge_protection_min_pct=max(
                    float(channels.get("ChargeProtectionMinPct", 0.0)),
                    0.0,
                ),
                charge_recovery_pct=max(float(channels.get("ChargeRecoveryPct", 0.0)), 0.0),
                reason=str(channels.get("Reason", "")),
                faulted=bool(channels.get("Faulted", False)),
                last_update_ts=parse_timestamp(channels.get("LastUpdateTs")),
            )
        except KeyError as exc:
            msg = f"Missing required channel: {exc.args[0]}"
            raise ValueError(msg) from exc
        except (TypeError, ValueError) as exc:
            msg = "Invalid battery input payload."
            raise ValueError(msg) from exc

    def to_channels(self) -> dict[str, Any]:
        return {
            "Status": self.status.value,
            "OperatingState": self.operating_state,
            "StateOfChargePct": self.state_of_charge_pct,
            "AvailableDischargeKw": self.available_discharge_kw,
            "AvailableChargeKw": self.available_charge_kw,
            "SupportAvailable": self.support_available,
            "ChargeProtectionActive": self.charge_protection_active,
            "ChargeProtectionMinPct": self.charge_protection_min_pct,
            "ChargeRecoveryPct": self.charge_recovery_pct,
            "Reason": self.reason,
            "Faulted": self.faulted,
            "LastUpdateTs": to_iso8601(self.last_update_ts),
        }


@dataclass(slots=True)
class SystemSnapshot:
    water: SourceInput
    gas: SourceInput
    battery: BatteryInput
    captured_at: datetime = field(default_factory=utc_now)


@dataclass(slots=True)
class PowerState:
    mode: PowerMode
    required_load_kw: float
    primary_available_power_kw: float
    surplus_primary_power_kw: float
    battery_support_requested: bool
    battery_support_granted: bool
    total_available_power_kw: float
    water_requested_power_kw: float
    gas_requested_power_kw: float
    battery_requested_charge_kw: float
    battery_requested_discharge_kw: float
    load_shed_requested_kw: float
    dispatch_mode: DispatchMode
    dispatch_policy_id: str
    dispatch_request_id: str
    dispatch_issued_ts: datetime
    dispatch_ack_state: DispatchAckState
    water_dispatch_ack_state: DispatchAckState
    gas_dispatch_ack_state: DispatchAckState
    battery_dispatch_ack_state: DispatchAckState
    last_dispatch_ack_ts: datetime | None
    water_telemetry_quality: TelemetryQuality
    gas_telemetry_quality: TelemetryQuality
    battery_telemetry_quality: TelemetryQuality
    water_source_age_ms: int
    gas_source_age_ms: int
    battery_source_age_ms: int
    degraded: bool
    outage: bool
    reason: str
    last_transition_ts: datetime
    last_dispatch_ts: datetime

    @classmethod
    def initial(cls, required_load_kw: float) -> PowerState:
        timestamp = utc_now()
        return cls(
            mode=PowerMode.OUTAGE,
            required_load_kw=required_load_kw,
            primary_available_power_kw=0.0,
            surplus_primary_power_kw=0.0,
            battery_support_requested=False,
            battery_support_granted=False,
            total_available_power_kw=0.0,
            water_requested_power_kw=0.0,
            gas_requested_power_kw=0.0,
            battery_requested_charge_kw=0.0,
            battery_requested_discharge_kw=0.0,
            load_shed_requested_kw=required_load_kw,
            dispatch_mode=DispatchMode.OUTAGE,
            dispatch_policy_id="default",
            dispatch_request_id="dispatch-initial",
            dispatch_issued_ts=timestamp,
            dispatch_ack_state=DispatchAckState.NONE,
            water_dispatch_ack_state=DispatchAckState.NONE,
            gas_dispatch_ack_state=DispatchAckState.NONE,
            battery_dispatch_ack_state=DispatchAckState.NONE,
            last_dispatch_ack_ts=None,
            water_telemetry_quality=TelemetryQuality.OFFLINE,
            gas_telemetry_quality=TelemetryQuality.OFFLINE,
            battery_telemetry_quality=TelemetryQuality.OFFLINE,
            water_source_age_ms=0,
            gas_source_age_ms=0,
            battery_source_age_ms=0,
            degraded=False,
            outage=True,
            reason="UNINITIALISED",
            last_transition_ts=timestamp,
            last_dispatch_ts=timestamp,
        )

    def to_channels(self) -> dict[str, Any]:
        return {
            "Mode": self.mode.value,
            "RequiredLoadKw": self.required_load_kw,
            "PrimaryAvailablePowerKw": self.primary_available_power_kw,
            "SurplusPrimaryPowerKw": self.surplus_primary_power_kw,
            "BatterySupportRequested": self.battery_support_requested,
            "BatterySupportGranted": self.battery_support_granted,
            "TotalAvailablePowerKw": self.total_available_power_kw,
            "WaterRequestedPowerKw": self.water_requested_power_kw,
            "GasRequestedPowerKw": self.gas_requested_power_kw,
            "BatteryRequestedChargeKw": self.battery_requested_charge_kw,
            "BatteryRequestedDischargeKw": self.battery_requested_discharge_kw,
            "LoadShedRequestedKw": self.load_shed_requested_kw,
            "DispatchMode": self.dispatch_mode.value,
            "DispatchPolicyId": self.dispatch_policy_id,
            "DispatchRequestId": self.dispatch_request_id,
            "DispatchIssuedTs": to_iso8601(self.dispatch_issued_ts),
            "DispatchAckState": self.dispatch_ack_state.value,
            "WaterDispatchAckState": self.water_dispatch_ack_state.value,
            "GasDispatchAckState": self.gas_dispatch_ack_state.value,
            "BatteryDispatchAckState": self.battery_dispatch_ack_state.value,
            "LastDispatchAckTs": (
                to_iso8601(self.last_dispatch_ack_ts)
                if self.last_dispatch_ack_ts is not None
                else None
            ),
            "WaterTelemetryQuality": self.water_telemetry_quality.value,
            "GasTelemetryQuality": self.gas_telemetry_quality.value,
            "BatteryTelemetryQuality": self.battery_telemetry_quality.value,
            "WaterSourceAgeMs": self.water_source_age_ms,
            "GasSourceAgeMs": self.gas_source_age_ms,
            "BatterySourceAgeMs": self.battery_source_age_ms,
            "Degraded": self.degraded,
            "Outage": self.outage,
            "Reason": self.reason,
            "LastTransitionTs": to_iso8601(self.last_transition_ts),
            "LastDispatchTs": to_iso8601(self.last_dispatch_ts),
        }
