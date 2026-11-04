from __future__ import annotations

from dataclasses import dataclass


@dataclass
class BatteryState:
    status: str
    charge_level: float
    power_supplied: float
    mode: str | None = None
    reason: str | None = None


class Battery:
    def __init__(self, initial_charge: float, max_charge: float, charge_rate: float, discharge_rate: float):
        self.max_charge = max_charge
        self.charge = min(initial_charge, max_charge)
        self.charge_rate = charge_rate
        self.discharge_rate = discharge_rate
        self.status = "standby"
        self.power_supplied = 0.0
        self.mode = None
        self.reason = None

    def get_charge_percent(self) -> float:
        if self.max_charge <= 0:
            return 0.0
        return round((self.charge / self.max_charge) * 100, 2)

    def set_charge_percent(
        self,
        charge_pct: float,
        *,
        status: str = "standby",
        power_supplied: float = 0.0,
        mode: str = "realistic",
        reason: str = "state set by operator",
    ) -> BatteryState:
        bounded_pct = max(0.0, min(100.0, float(charge_pct)))
        self.charge = (bounded_pct / 100.0) * self.max_charge
        self.status = "empty" if self.charge <= 0 else status
        self.power_supplied = 0.0 if self.status == "empty" else max(float(power_supplied), 0.0)
        self.mode = mode
        self.reason = reason
        return self.snapshot()

    def apply_power_charge(
        self,
        available_kw: float,
        power_system_mode: str,
        *,
        reason: str = "grid healthy - opportunistic recharge",
    ) -> BatteryState:
        """Charge the battery when the grid is healthy and surplus power is available."""
        # Only charge on a healthy grid
        if power_system_mode != "NORMAL":
            self.status = "standby"
            self.power_supplied = 0.0
            self.mode = "realistic"
            self.reason = "grid not in NORMAL mode — charging suspended"
            return self.snapshot()

        # Already full
        if self.charge >= self.max_charge:
            self.status = "standby"
            self.power_supplied = 0.0
            self.mode = "realistic"
            self.reason = "battery full"
            return self.snapshot()

        # Cap to charge_rate and remaining headroom
        headroom = self.max_charge - self.charge
        applied = min(max(float(available_kw), 0.0), self.charge_rate, headroom)

        self.charge = min(self.max_charge, self.charge + applied)
        self.status = "charging" if self.charge < self.max_charge else "standby"
        self.power_supplied = 0.0
        self.mode = "realistic"
        self.reason = reason
        return self.snapshot()

    def realistic_idle(self, available_kw: float = 0.0, power_system_mode: str = "UNKNOWN") -> BatteryState:
        """Idle state — charge if grid is healthy and surplus is available, otherwise wait."""
        if available_kw > 0 and power_system_mode == "NORMAL":
            return self.apply_power_charge(available_kw, power_system_mode)

        self.status = "empty" if self.charge <= 0 else "standby"
        self.power_supplied = 0.0
        self.mode = "realistic"
        self.reason = "awaiting power dispatch"
        return self.snapshot()

    def available_dispatch_amount(self, reserve_pct: float = 0.0) -> float:
        reserve_charge = (max(float(reserve_pct), 0.0) / 100.0) * self.max_charge
        return max(self.charge - reserve_charge, 0.0)

    def can_apply_power_dispatch(self, requested_kw: float, reserve_pct: float = 0.0) -> bool:
        try:
            requested = max(float(requested_kw), 0.0)
        except (TypeError, ValueError):
            return False
        if requested <= 0:
            return True
        if self.status == "empty":
            return False
        required_energy = min(requested, self.discharge_rate)
        return self.available_dispatch_amount(reserve_pct) >= required_energy

    def apply_power_dispatch(self, requested_kw: float, reserve_pct: float = 0.0) -> BatteryState:
        requested = max(float(requested_kw), 0.0)
        available = self.available_dispatch_amount(reserve_pct)
        required_energy = min(requested, self.discharge_rate)
        energy_draw = min(requested, self.discharge_rate, available)

        if energy_draw <= 0:
            self.status = "empty" if self.charge <= 0 else "standby"
            self.power_supplied = 0.0
            self.mode = "realistic"
            self.reason = "power dispatch requested no discharge"
            return self.snapshot()

        self.charge = max(0.0, self.charge - energy_draw)
        supplied = requested if energy_draw >= required_energy else energy_draw
        self.power_supplied = round(supplied, 2)
        self.status = "discharging" if self.charge > 0 else "empty"
        self.mode = "realistic"
        self.reason = "power system requested discharge"
        return self.snapshot()

    def apply_feeder_mode(self, mode: str) -> BatteryState:
        if mode == "standby":
            return self.standby()
        if mode == "charging":
            return self.charge_up()
        if mode == "discharging":
            return self.discharge()
        if mode == "low_charge":
            return self.set_charge_percent(
                min(self.get_charge_percent(), 20.0),
                status="standby",
                mode="low_charge",
                reason="simulated low charge feeder",
            )
        if mode == "empty":
            return self.set_charge_percent(
                0.0,
                status="empty",
                mode="empty",
                reason="simulated empty battery feeder",
            )
        raise ValueError(f"Unsupported battery feeder mode: {mode}")

    def standby(self) -> BatteryState:
        self.status = "standby"
        self.power_supplied = 0.0
        self.mode = "standby"
        self.reason = "simulated standby feeder"
        return self.snapshot()

    def charge_up(
        self,
        amount: float | None = None,
        *,
        mode: str = "charging",
        reason: str = "simulated charging feeder",
    ) -> BatteryState:
        amount = self.charge_rate if amount is None else amount
        self.charge = min(self.max_charge, self.charge + amount)
        self.status = "charging" if self.charge < self.max_charge else "standby"
        self.power_supplied = 0.0
        self.mode = mode
        self.reason = reason
        return self.snapshot()

    def discharge(self, amount: float | None = None, emergency: bool = False) -> BatteryState:
        amount = self.discharge_rate if amount is None else amount
        applied = min(max(float(amount), 0.0), max(self.charge, 0.0))
        self.charge = max(0.0, self.charge - applied)
        self.power_supplied = round(applied, 2) if applied > 0 else 0.0
        self.status = "discharging" if self.charge > 0 else "empty"
        self.mode = "emergency" if emergency else "discharging"
        self.reason = "power heartbeat missing" if emergency else "simulated discharge feeder"
        return self.snapshot()

    def snapshot(self) -> BatteryState:
        return BatteryState(
            status=self.status,
            charge_level=self.get_charge_percent(),
            power_supplied=round(self.power_supplied, 2),
            mode=self.mode,
            reason=self.reason,
        )
