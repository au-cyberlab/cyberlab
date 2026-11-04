from battery_logic import Battery


def make_battery() -> Battery:
    return Battery(
        initial_charge=100,
        max_charge=100,
        charge_rate=5,
        discharge_rate=10,
    )


def test_realistic_idle_keeps_charge_and_waits_for_dispatch():
    battery = make_battery()

    state = battery.realistic_idle()

    assert state.status == "standby"
    assert state.charge_level == 100.0
    assert state.power_supplied == 0.0
    assert state.mode == "realistic"


def test_apply_power_charge_uses_power_request_and_caps_to_rate():
    battery = make_battery()
    battery.set_charge_percent(0)

    state = battery.apply_power_charge(
        20,
        "NORMAL",
        reason="power system requested charge from surplus primary power",
    )

    assert state.status == "charging"
    assert state.charge_level == 5.0
    assert state.power_supplied == 0.0
    assert state.mode == "realistic"
    assert state.reason == "power system requested charge from surplus primary power"


def test_apply_power_dispatch_supplies_request_and_caps_energy_draw_to_rate():
    battery = make_battery()

    state = battery.apply_power_dispatch(12, reserve_pct=10)

    assert state.status == "discharging"
    assert state.charge_level == 90.0
    assert state.power_supplied == 12.0
    assert state.mode == "realistic"
    assert state.reason == "power system requested discharge"


def test_apply_power_dispatch_respects_reserve():
    battery = make_battery()
    battery.set_charge_percent(15)

    state = battery.apply_power_dispatch(10, reserve_pct=10)

    assert state.charge_level == 10.0
    assert state.power_supplied == 5.0


def test_can_apply_power_dispatch_rejects_when_below_reserve():
    battery = make_battery()
    battery.set_charge_percent(15)

    assert battery.can_apply_power_dispatch(10, reserve_pct=10) is False
    assert battery.can_apply_power_dispatch(5, reserve_pct=10) is True


def test_feeder_modes_update_backend_state():
    battery = make_battery()

    assert battery.apply_feeder_mode("standby").status == "standby"
    assert battery.apply_feeder_mode("charging").mode == "charging"
    assert battery.apply_feeder_mode("discharging").status == "discharging"
    assert battery.apply_feeder_mode("low_charge").charge_level == 20.0
    assert battery.apply_feeder_mode("empty").status == "empty"
