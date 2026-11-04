from __future__ import annotations

from typing import Any

SCENARIO_PRESETS: dict[str, dict[str, dict[str, Any]]] = {
    "normal": {
        "water0": {"Status": "ONLINE", "AvailablePowerKw": 65, "Faulted": False},
        "gas0": {"Status": "ONLINE", "AvailablePowerKw": 45, "Faulted": False},
        "battery0": {
            "Status": "ONLINE",
            "StateOfChargePct": 80,
            "AvailableDischargeKw": 30,
            "AvailableChargeKw": 10,
            "SupportAvailable": True,
            "Faulted": False,
        },
    },
    "battery_supported": {
        "water0": {"Status": "ONLINE", "AvailablePowerKw": 35, "Faulted": False},
        "gas0": {"Status": "ONLINE", "AvailablePowerKw": 25, "Faulted": False},
        "battery0": {
            "Status": "ONLINE",
            "StateOfChargePct": 72,
            "AvailableDischargeKw": 50,
            "AvailableChargeKw": 5,
            "SupportAvailable": True,
            "Faulted": False,
        },
    },
    "degraded": {
        "water0": {"Status": "DEGRADED", "AvailablePowerKw": 25, "Faulted": False},
        "gas0": {"Status": "ONLINE", "AvailablePowerKw": 15, "Faulted": False},
        "battery0": {
            "Status": "ONLINE",
            "StateOfChargePct": 40,
            "AvailableDischargeKw": 20,
            "AvailableChargeKw": 0,
            "SupportAvailable": True,
            "Faulted": False,
        },
    },
    "outage": {
        "water0": {"Status": "OFFLINE", "AvailablePowerKw": 0, "Faulted": True},
        "gas0": {"Status": "OFFLINE", "AvailablePowerKw": 0, "Faulted": True},
        "battery0": {
            "Status": "OFFLINE",
            "StateOfChargePct": 0,
            "AvailableDischargeKw": 0,
            "AvailableChargeKw": 0,
            "SupportAvailable": False,
            "Faulted": True,
        },
    },
}

SCENARIO_DETAILS: dict[str, str] = {
    "normal": "Primary Water and Gas generation meet the full required load.",
    "battery_supported": "Primary generation falls short, but the Battery system closes the gap.",
    "degraded": "Some power remains, but the combined supply still cannot meet the target load.",
    "outage": "All inputs drop out and the controller reports a full outage condition.",
}

FEEDER_PROFILES: dict[str, list[str]] = {
    "normal": ["normal"],
    "battery_supported": ["battery_supported"],
    "degraded": ["degraded"],
    "outage": ["outage"],
}

FEEDER_PROFILE_DETAILS: dict[str, dict[str, str]] = {
    "normal": {
        "label": "Normal",
        "description": "Hold the system in stable primary supply.",
    },
    "battery_supported": {
        "label": "Battery Supported",
        "description": "Keep the system in a battery-backed operating state.",
    },
    "degraded": {
        "label": "Degraded",
        "description": "Simulate persistent under-supply without full outage.",
    },
    "outage": {
        "label": "Outage",
        "description": "Keep all subsystems unavailable to show fault handling.",
    },
}
