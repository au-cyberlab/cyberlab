import uuid
from datetime import datetime, timezone


def build_battery_update(state) -> dict:
    return {
        "schema_version": "1.0",
        "message_type": "battery.update",
        "source": "battery",
        "target": "power",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "event_id": str(uuid.uuid4()),
        "correlation_id": None,
        "payload": {
            "status": state.status,
            "charge_level": state.charge_level,
            "charge_unit": "%",
            "power_supplied": state.power_supplied,
            "power_unit": "kW",
            "mode": state.mode,
            "reason": state.reason,
        },
    }


def build_heartbeat(sequence: int) -> dict:
    return {
        "schema_version": "1.0",
        "message_type": "heartbeat",
        "source": "battery",
        "target": "all",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "event_id": str(uuid.uuid4()),
        "correlation_id": None,
        "payload": {
            "status": "online",
            "sequence": sequence,
        },
    }