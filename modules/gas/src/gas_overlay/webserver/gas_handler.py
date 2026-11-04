# Gas system state rules:
# online   = normal gas supply, power_generated = GAS_ONLINE_POWER_KW
# degraded = reduced gas supply, power_generated = GAS_DEGRADED_POWER_KW
# offline  = gas supply too low, power_generated = GAS_OFFLINE_POWER_KW
# shutdown = manually or externally stopped, power_generated = 0kW
# fault    = gas system fault, power_generated = 0kW

import os
import time
from datetime import datetime, timezone
import random
import uuid
from pymodbus.client import ModbusTcpClient

from power_integration import (
    GAS_COMPONENT_ID,
    POWER_CONTRACT_VERSION,
    POWER_INTEGRATION_ENABLED,
    POWER_JSONRPC_URL,
    POWER_REQUEST_TIMEOUT,
    POWER_TELEMETRY_INTERVAL_SECONDS,
    configure_power_integration,
    get_power_telemetry_status,
    publish_state_change_to_power,
    send_current_state_to_power,
    start_power_telemetry_loop,
)


def env_float(name, default):
    try:
        value = float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


GAS_ONLINE_POWER_KW = env_float("GAS_ONLINE_POWER_KW", 100)
GAS_DEGRADED_POWER_KW = env_float("GAS_DEGRADED_POWER_KW", 50)
GAS_OFFLINE_POWER_KW = env_float("GAS_OFFLINE_POWER_KW", 0)

STATUS_POWER_KW = {
    "online": GAS_ONLINE_POWER_KW,
    "degraded": GAS_DEGRADED_POWER_KW,
    "offline": GAS_OFFLINE_POWER_KW,
    "shutdown": 0,
    "fault": 0
}

PLC_HOST = "127.0.0.1"
PLC_PORT = 1502
PLC_UNIT = 1

REG_GAS_VALUE = 1024
REG_GAS_STATUS = 1025
REG_POWER_GENERATED = 1026
REG_COMMAND_CODE = 1027


STATUS_MAP = {
    1: "online",
    2: "degraded",
    3: "offline",
    4: "shutdown",
    5: "fault"
}

STATUS_REASON = {
    "online": "gas supply normal",
    "degraded": "gas supply reduced",
    "offline": "gas supply too low",
    "shutdown": "external shutdown received",
    "fault": "gas system fault"
}

COMMAND_MAP = {
    "online": 0,
    "degraded": 0,
    "offline": 0,
    "shutdown": 1,
    "fault": 2
}


gas_state = {
    "status": "online",
    "power_generated": GAS_ONLINE_POWER_KW,
    "unit": "kW",
    "sequence": 0,
    "reason": "gas supply normal",
    "gas_value": 85,
    "plc_connected": False
}


outgoing_messages = []


def current_time():
    return datetime.now(timezone.utc).isoformat()


def make_message(message_type, payload, target="all", correlation_id=None):
    return {
        "schema_version": "1.0",
        "message_type": message_type,
        "source": "gas",
        "target": target,
        "timestamp": current_time(),
        "event_id": str(uuid.uuid4()),
        "correlation_id": correlation_id,
        "payload": payload
    }


def get_plc_client():
    return ModbusTcpClient(PLC_HOST, port=PLC_PORT)


def write_plc_inputs(gas_value=None, command_code=None):
    client = get_plc_client()

    try:
        if not client.connect():
            gas_state["plc_connected"] = False
            return False

        if gas_value is not None:
            client.write_register(REG_GAS_VALUE, int(gas_value), slave=PLC_UNIT)

        if command_code is not None:
            client.write_register(REG_COMMAND_CODE, int(command_code), slave=PLC_UNIT)

        gas_state["plc_connected"] = True
        return True

    except Exception:
        gas_state["plc_connected"] = False
        return False

    finally:
        client.close()


def read_plc_outputs():
    client = get_plc_client()

    try:
        if not client.connect():
            gas_state["plc_connected"] = False
            return False

        result = client.read_holding_registers(REG_GAS_VALUE, 4, slave=PLC_UNIT)

        if result.isError():
            gas_state["plc_connected"] = False
            return False

        values = result.registers

        gas_value = values[0]
        status_code = values[1]
        status = STATUS_MAP.get(status_code, "fault")
        power_generated = STATUS_POWER_KW.get(status, 0)

        gas_state["gas_value"] = gas_value
        gas_state["status"] = status
        gas_state["power_generated"] = power_generated
        gas_state["reason"] = STATUS_REASON.get(status, "PLC returned unknown state")
        gas_state["plc_connected"] = True

        return True

    except Exception:
        gas_state["plc_connected"] = False
        return False

    finally:
        client.close()


def sync_with_plc(gas_value=None, command_code=None):
    write_ok = write_plc_inputs(gas_value, command_code)

    # Give OpenPLC one scan cycle to process the new values.
    # The PLC task interval is 50ms, so this is enough.
    time.sleep(0.1)

    read_ok = read_plc_outputs()

    return write_ok and read_ok


def create_alert(target="power"):
    alert = make_message(
        "subsystem.alert",
        {
            "status": gas_state["status"],
            "power_generated": gas_state["power_generated"],
            "unit": gas_state["unit"],
            "gas_value": gas_state["gas_value"],
            "reason": gas_state["reason"],
            "plc_connected": gas_state["plc_connected"]
        },
        target
    )

    outgoing_messages.append(alert)

    if len(outgoing_messages) > 20:
        outgoing_messages.pop(0)


def handle_external_update(data):
    source = data.get("source")
    status = data.get("status")
    message = data.get("message")

    if source == "power" and status in ["offline", "shutdown"]:
        sync_with_plc(command_code=1)
        gas_state["reason"] = message or "power system unavailable"
        create_alert("power")
        publish_state_change_to_power()

    elif source == "water" and status in ["offline", "degraded"]:
        gas_state["reason"] = "water system issue received"
        create_alert("power")

    elif source == "battery" and status in ["low", "offline"]:
        gas_state["reason"] = "battery support reduced"
        create_alert("power")

    return {
        "ok": True,
        "message": "external update processed",
        "gas_state": gas_state
    }


def handle_get(command, data):
    if command in ["heartbeat", "gas_state", "gas_status"]:
        read_plc_outputs()

    if command == "heartbeat":
        gas_state["sequence"] += 1

        return make_message(
            "heartbeat",
            {
                "status": gas_state["status"],
                "sequence": gas_state["sequence"],
                "plc_connected": gas_state["plc_connected"]
            },
            "all"
        )

    if command == "gas_state":
        return make_message(
            "component.state",
            {
                "status": gas_state["status"],
                "reason": gas_state["reason"],
                "gas_value": gas_state["gas_value"],
                "plc_connected": gas_state["plc_connected"]
            },
            "power"
        )
    if command == "integration_status":
        return {
            "ok": True,
            "power_integration_enabled": POWER_INTEGRATION_ENABLED,
            "power_jsonrpc_url": POWER_JSONRPC_URL,
            "power_request_timeout": POWER_REQUEST_TIMEOUT,
            "power_telemetry_interval_seconds": POWER_TELEMETRY_INTERVAL_SECONDS,
            "power_telemetry": get_power_telemetry_status(),
            "contractVersion": POWER_CONTRACT_VERSION,
            "gas_component_id": GAS_COMPONENT_ID
        }

    if command == "gas_status":
        return make_message(
            "generation.update",
            {
                "status": gas_state["status"],
                "power_generated": gas_state["power_generated"],
                "unit": gas_state["unit"],
                "gas_value": gas_state["gas_value"],
                "reason": gas_state["reason"],
                "plc_connected": gas_state["plc_connected"]
            },
            "power"
        )

    if command == "outgoing_messages":
        return make_message(
            "outgoing.messages",
            {
                "messages": outgoing_messages
            },
            "all"
        )

    return {
        "ok": False,
        "error": f"Unknown GET command: {command}"
    }


def handle_post(command, data):

    if command == "simulate":
        gas_value = random.randint(0, 100)
        sync_with_plc(gas_value=gas_value, command_code=0)

        if gas_state["status"] in ["degraded", "offline", "shutdown", "fault"]:
            create_alert("power")

        return {
            "ok": True,
            "message": "gas input sent to OpenPLC",
            "gas_state": gas_state,
            "power_update": publish_state_change_to_power()
        }

    if command == "gas_set":
        status = data.get("status", gas_state["status"])
        allowed_status = ["online", "degraded", "offline", "shutdown", "fault"]

        if status not in allowed_status:
            return {
                "ok": False,
                "message": "invalid gas status",
                "gas_state": gas_state
            }

        # For manual test commands, write a matching gas input into OpenPLC.
        # The final status is still read back from PLC registers.
        if status == "online":
            sync_with_plc(gas_value=85, command_code=0)
        elif status == "degraded":
            sync_with_plc(gas_value=60, command_code=0)
        elif status == "offline":
            sync_with_plc(gas_value=20, command_code=0)
        elif status == "shutdown":
            sync_with_plc(command_code=1)
        elif status == "fault":
            sync_with_plc(command_code=2)

        gas_state["reason"] = "manual command processed by OpenPLC"

        if gas_state["status"] in ["degraded", "offline", "shutdown", "fault"]:
            create_alert("power")

        return {
            "ok": True,
            "message": "gas command processed through OpenPLC",
            "gas_state": gas_state,
            "power_update": publish_state_change_to_power()
        }

    if command == "power_down":
        sync_with_plc(command_code=1)
        gas_state["reason"] = "power down received"
        create_alert("power")

        return {
            "ok": True,
            "message": "power down received, gas shutdown through OpenPLC",
            "gas_state": gas_state,
            "power_update": publish_state_change_to_power()
        }

    if command == "recover":
        sync_with_plc(gas_value=85, command_code=0)
        gas_state["reason"] = "manual recovery processed by OpenPLC"

        return {
            "ok": True,
            "message": "gas recovered through OpenPLC",
            "gas_state": gas_state,
            "power_update": publish_state_change_to_power()
        }

    if command == "external_update":
        return handle_external_update(data)

    if command == "clear_messages":
        outgoing_messages.clear()

        return {
            "ok": True,
            "message": "outgoing messages cleared"
        }
    if command == "send_to_power":
        read_plc_outputs()

        force_send = data.get("force", False)
        power_result = send_current_state_to_power(force_send=force_send)

        return {
            "ok": power_result.get("ok", False),
            "gas_state": gas_state,
            "power_update": power_result
        }

    return {
        "ok": False,
        "error": f"Unknown POST command: {command}"
    }


def gas_power_status():
    status = gas_state.get("status", "offline")
    power_generated = gas_state.get("power_generated", 0)
    plc_connected = gas_state.get("plc_connected", False)

    try:
        available_power_kw = max(float(power_generated), 0)
    except (TypeError, ValueError):
        available_power_kw = 0

    if not plc_connected:
        return "OFFLINE", 0, True

    if status == "online":
        return "ONLINE", available_power_kw, False
    elif status == "degraded":
        return "DEGRADED", available_power_kw, False
    elif status == "fault" or status == "shutdown":
        return "OFFLINE", 0, True
    return "OFFLINE", 0, False


configure_power_integration(
    status_provider=gas_power_status,
    plc_refresh=read_plc_outputs,
)
