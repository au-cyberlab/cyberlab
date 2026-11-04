from __future__ import annotations

from datetime import timedelta

from src.controller import PowerSystemController
from src.models import (
    BatteryInput,
    DispatchMode,
    PowerMode,
    SourceInput,
    SubsystemStatus,
    SystemSnapshot,
    utc_now,
)


def _source(power: float, status: SubsystemStatus = SubsystemStatus.ONLINE) -> SourceInput:
    return SourceInput(
        status=status,
        available_power_kw=power,
        faulted=False,
        last_update_ts=utc_now(),
    )


def _battery(
    discharge_kw: float,
    *,
    charge_kw: float = 0.0,
    status: SubsystemStatus = SubsystemStatus.ONLINE,
    support_available: bool = True,
    state_of_charge_pct: float = 80.0,
) -> BatteryInput:
    return BatteryInput(
        status=status,
        state_of_charge_pct=state_of_charge_pct,
        available_discharge_kw=discharge_kw,
        available_charge_kw=charge_kw,
        support_available=support_available,
        faulted=False,
        last_update_ts=utc_now(),
    )


def test_controller_returns_normal_when_primary_meets_required_load() -> None:
    controller = PowerSystemController(required_load_kw=100.0, input_timeout_s=5.0)
    snapshot = SystemSnapshot(
        water=_source(60.0),
        gas=_source(50.0),
        battery=_battery(30.0),
        captured_at=utc_now(),
    )

    state = controller.tick(snapshot)

    assert state.mode == PowerMode.NORMAL
    assert state.primary_available_power_kw == 110.0
    assert state.surplus_primary_power_kw == 10.0
    assert state.battery_support_requested is False
    assert state.dispatch_mode == DispatchMode.PRIMARY_ONLY
    assert state.water_requested_power_kw == 60.0
    assert state.gas_requested_power_kw == 40.0
    assert state.battery_requested_charge_kw == 0.0
    assert state.battery_requested_discharge_kw == 0.0
    assert state.load_shed_requested_kw == 0.0


def test_controller_requests_battery_charge_from_primary_surplus() -> None:
    controller = PowerSystemController(required_load_kw=80.0, input_timeout_s=5.0)
    snapshot = SystemSnapshot(
        water=_source(0.0, status=SubsystemStatus.OFFLINE),
        gas=_source(100.0),
        battery=_battery(
            0.0,
            charge_kw=20.0,
            support_available=False,
            state_of_charge_pct=0.0,
        ),
        captured_at=utc_now(),
    )

    state = controller.tick(snapshot)

    assert state.mode == PowerMode.NORMAL
    assert state.primary_available_power_kw == 100.0
    assert state.surplus_primary_power_kw == 20.0
    assert state.gas_requested_power_kw == 80.0
    assert state.battery_requested_charge_kw == 20.0
    assert state.battery_requested_discharge_kw == 0.0
    assert state.battery_support_requested is False


def test_controller_uses_configured_dispatch_priority() -> None:
    controller = PowerSystemController(
        required_load_kw=100.0,
        input_timeout_s=5.0,
        dispatch_policy={
            "id": "gas-first",
            "source_priority": ["gas0", "water0", "battery0"],
        },
    )
    snapshot = SystemSnapshot(
        water=_source(60.0),
        gas=_source(50.0),
        battery=_battery(30.0),
        captured_at=utc_now(),
    )

    state = controller.tick(snapshot)

    assert state.dispatch_policy_id == "gas-first"
    assert state.gas_requested_power_kw == 50.0
    assert state.water_requested_power_kw == 50.0
    assert state.battery_requested_discharge_kw == 0.0


def test_controller_returns_battery_supported_when_battery_covers_gap() -> None:
    controller = PowerSystemController(required_load_kw=100.0, input_timeout_s=5.0)
    snapshot = SystemSnapshot(
        water=_source(40.0),
        gas=_source(20.0),
        battery=_battery(50.0),
        captured_at=utc_now(),
    )

    state = controller.tick(snapshot)

    assert state.mode == PowerMode.BATTERY_SUPPORTED
    assert state.battery_support_requested is True
    assert state.battery_support_granted is True
    assert state.dispatch_mode == DispatchMode.BATTERY_FALLBACK
    assert state.water_requested_power_kw == 40.0
    assert state.gas_requested_power_kw == 20.0
    assert state.battery_requested_discharge_kw == 40.0
    assert state.load_shed_requested_kw == 0.0


def test_controller_respects_battery_min_soc_policy() -> None:
    controller = PowerSystemController(
        required_load_kw=100.0,
        input_timeout_s=5.0,
        dispatch_policy={
            "id": "battery-reserve",
            "source_priority": ["water0", "gas0", "battery0"],
            "battery_min_soc_pct": 50.0,
        },
    )
    snapshot = SystemSnapshot(
        water=_source(40.0),
        gas=_source(20.0),
        battery=_battery(50.0, state_of_charge_pct=25.0),
        captured_at=utc_now(),
    )

    state = controller.tick(snapshot)

    assert state.mode == PowerMode.DEGRADED
    assert state.battery_support_requested is True
    assert state.battery_support_granted is False
    assert state.battery_requested_discharge_kw == 0.0
    assert state.load_shed_requested_kw == 40.0


def test_controller_returns_degraded_when_total_power_is_insufficient() -> None:
    controller = PowerSystemController(required_load_kw=100.0, input_timeout_s=5.0)
    snapshot = SystemSnapshot(
        water=_source(25.0),
        gas=_source(15.0),
        battery=_battery(20.0),
        captured_at=utc_now(),
    )

    state = controller.tick(snapshot)

    assert state.mode == PowerMode.DEGRADED
    assert state.degraded is True
    assert state.total_available_power_kw == 60.0
    assert state.dispatch_mode == DispatchMode.LOAD_SHED
    assert state.water_requested_power_kw == 25.0
    assert state.gas_requested_power_kw == 15.0
    assert state.battery_requested_discharge_kw == 20.0
    assert state.load_shed_requested_kw == 40.0


def test_controller_returns_outage_when_no_power_remains() -> None:
    controller = PowerSystemController(required_load_kw=100.0, input_timeout_s=5.0)
    snapshot = SystemSnapshot(
        water=_source(0.0, status=SubsystemStatus.OFFLINE),
        gas=_source(0.0, status=SubsystemStatus.OFFLINE),
        battery=_battery(
            0.0,
            status=SubsystemStatus.OFFLINE,
            support_available=False,
            state_of_charge_pct=0.0,
        ),
        captured_at=utc_now(),
    )

    state = controller.tick(snapshot)

    assert state.mode == PowerMode.OUTAGE
    assert state.outage is True
    assert state.reason == "NO_POWER_AVAILABLE"
    assert state.dispatch_mode == DispatchMode.OUTAGE
    assert state.load_shed_requested_kw == 100.0


def test_controller_marks_stale_inputs_as_unavailable() -> None:
    controller = PowerSystemController(required_load_kw=100.0, input_timeout_s=5.0)
    captured_at = utc_now()
    stale_timestamp = captured_at - timedelta(seconds=10)
    snapshot = SystemSnapshot(
        water=SourceInput(
            status=SubsystemStatus.ONLINE,
            available_power_kw=70.0,
            faulted=False,
            last_update_ts=stale_timestamp,
        ),
        gas=SourceInput(
            status=SubsystemStatus.ONLINE,
            available_power_kw=40.0,
            faulted=False,
            last_update_ts=stale_timestamp,
        ),
        battery=BatteryInput(
            status=SubsystemStatus.ONLINE,
            state_of_charge_pct=80.0,
            available_discharge_kw=30.0,
            available_charge_kw=0.0,
            support_available=True,
            faulted=False,
            last_update_ts=stale_timestamp,
        ),
        captured_at=captured_at,
    )

    state = controller.tick(snapshot)

    assert state.mode == PowerMode.OUTAGE
    assert state.reason == "INPUT_TIMEOUT"
    assert state.dispatch_mode == DispatchMode.OUTAGE
    assert state.load_shed_requested_kw == 100.0
    assert state.water_telemetry_quality == "STALE"
    assert state.gas_telemetry_quality == "STALE"
    assert state.battery_telemetry_quality == "STALE"
    assert state.water_source_age_ms >= 10_000


def test_controller_reports_faulted_and_degraded_telemetry_quality() -> None:
    controller = PowerSystemController(required_load_kw=100.0, input_timeout_s=5.0)
    battery = _battery(30.0, status=SubsystemStatus.DEGRADED)
    water = _source(60.0)
    water.faulted = True
    snapshot = SystemSnapshot(
        water=water,
        gas=_source(50.0, status=SubsystemStatus.DEGRADED),
        battery=battery,
        captured_at=utc_now(),
    )

    state = controller.tick(snapshot)

    assert state.water_telemetry_quality == "FAULTED"
    assert state.gas_telemetry_quality == "DEGRADED"
    assert state.battery_telemetry_quality == "DEGRADED"
