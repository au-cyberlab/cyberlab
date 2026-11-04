from __future__ import annotations

from dataclasses import dataclass
from typing import Any

CONTRACT_VERSION = "power-system/v1"
PREFERRED_INTEGRATION = "jsonrpc-component-channel"


@dataclass(frozen=True, slots=True)
class ChannelDefinition:
    name: str
    value_type: str
    access: str
    direction: str
    unit: str | None = None
    required: bool = False
    enum: tuple[str, ...] = ()
    description: str = ""

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "name": self.name,
            "type": self.value_type,
            "access": self.access,
            "direction": self.direction,
            "required": self.required,
            "description": self.description,
        }
        if self.unit is not None:
            payload["unit"] = self.unit
        if self.enum:
            payload["enum"] = list(self.enum)
        return payload


@dataclass(frozen=True, slots=True)
class ComponentDefinition:
    component_id: str
    role: str
    description: str
    channels: tuple[ChannelDefinition, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "componentId": self.component_id,
            "role": self.role,
            "description": self.description,
            "channels": {
                channel.name: channel.to_dict()
                for channel in self.channels
            },
        }


STATUS_ENUM = ("ONLINE", "DEGRADED", "OFFLINE")
MODE_ENUM = ("NORMAL", "DEGRADED", "BATTERY_SUPPORTED", "OUTAGE")
DISPATCH_MODE_ENUM = ("PRIMARY_ONLY", "BATTERY_FALLBACK", "LOAD_SHED", "OUTAGE")
DISPATCH_ACK_STATE_ENUM = ("NONE", "PENDING", "PARTIAL", "ACCEPTED", "APPLIED", "REJECTED")
TELEMETRY_QUALITY_ENUM = ("GOOD", "DEGRADED", "STALE", "FAULTED", "OFFLINE")

SOURCE_CHANNELS = (
    ChannelDefinition(
        name="Status",
        value_type="enum",
        access="readWrite",
        direction="telemetryInput",
        required=True,
        enum=STATUS_ENUM,
        description="Current subsystem availability state.",
    ),
    ChannelDefinition(
        name="AvailablePowerKw",
        value_type="number",
        access="readWrite",
        direction="telemetryInput",
        unit="kW",
        description="Power capacity currently available to the coordinator.",
    ),
    ChannelDefinition(
        name="Faulted",
        value_type="boolean",
        access="readWrite",
        direction="telemetryInput",
        description="True when the subsystem reports an active fault.",
    ),
    ChannelDefinition(
        name="LastUpdateTs",
        value_type="timestamp",
        access="readWrite",
        direction="telemetryInput",
        description="UTC timestamp for the latest telemetry update.",
    ),
)

BATTERY_CHANNELS = (
    ChannelDefinition(
        name="Status",
        value_type="enum",
        access="readWrite",
        direction="telemetryInput",
        required=True,
        enum=STATUS_ENUM,
        description="Current battery subsystem availability state.",
    ),
    ChannelDefinition(
        name="OperatingState",
        value_type="string",
        access="readWrite",
        direction="telemetryInput",
        description="Battery internal operating state such as standby, charging, or discharging.",
    ),
    ChannelDefinition(
        name="StateOfChargePct",
        value_type="number",
        access="readWrite",
        direction="telemetryInput",
        unit="%",
        description="Current battery state of charge.",
    ),
    ChannelDefinition(
        name="AvailableDischargeKw",
        value_type="number",
        access="readWrite",
        direction="telemetryInput",
        unit="kW",
        description="Discharge capacity currently available to the coordinator.",
    ),
    ChannelDefinition(
        name="AvailableChargeKw",
        value_type="number",
        access="readWrite",
        direction="telemetryInput",
        unit="kW",
        description="Charge capacity currently available to the coordinator.",
    ),
    ChannelDefinition(
        name="SupportAvailable",
        value_type="boolean",
        access="readWrite",
        direction="telemetryInput",
        description="True when the battery can be requested for support.",
    ),
    ChannelDefinition(
        name="ChargeProtectionActive",
        value_type="boolean",
        access="readWrite",
        direction="telemetryInput",
        description="True when low-charge protection is blocking discharge support.",
    ),
    ChannelDefinition(
        name="ChargeProtectionMinPct",
        value_type="number",
        access="readWrite",
        direction="telemetryInput",
        unit="%",
        description="State-of-charge threshold where charge protection starts.",
    ),
    ChannelDefinition(
        name="ChargeRecoveryPct",
        value_type="number",
        access="readWrite",
        direction="telemetryInput",
        unit="%",
        description="State-of-charge threshold where charge protection clears.",
    ),
    ChannelDefinition(
        name="Reason",
        value_type="string",
        access="readWrite",
        direction="telemetryInput",
        description="Human-readable Battery reason for the latest state.",
    ),
    ChannelDefinition(
        name="Faulted",
        value_type="boolean",
        access="readWrite",
        direction="telemetryInput",
        description="True when the battery subsystem reports an active fault.",
    ),
    ChannelDefinition(
        name="LastUpdateTs",
        value_type="timestamp",
        access="readWrite",
        direction="telemetryInput",
        description="UTC timestamp for the latest telemetry update.",
    ),
)

POWER_CHANNELS = (
    ChannelDefinition(
        name="Mode",
        value_type="enum",
        access="readOnly",
        direction="coordinationOutput",
        enum=MODE_ENUM,
        description="Current power-system operating mode.",
    ),
    ChannelDefinition(
        name="RequiredLoadKw",
        value_type="number",
        access="readOnly",
        direction="coordinationOutput",
        unit="kW",
        description="Configured target load for the current deployment or scenario.",
    ),
    ChannelDefinition(
        name="PrimaryAvailablePowerKw",
        value_type="number",
        access="readOnly",
        direction="coordinationOutput",
        unit="kW",
        description="Usable Water and Gas power in the current cycle.",
    ),
    ChannelDefinition(
        name="SurplusPrimaryPowerKw",
        value_type="number",
        access="readOnly",
        direction="coordinationOutput",
        unit="kW",
        description="Usable Water and Gas power remaining after the required load is met.",
    ),
    ChannelDefinition(
        name="BatterySupportRequested",
        value_type="boolean",
        access="readOnly",
        direction="coordinationOutput",
        description="True when primary power cannot meet the required load.",
    ),
    ChannelDefinition(
        name="BatterySupportGranted",
        value_type="boolean",
        access="readOnly",
        direction="coordinationOutput",
        description="True when battery support is usable in the current cycle.",
    ),
    ChannelDefinition(
        name="TotalAvailablePowerKw",
        value_type="number",
        access="readOnly",
        direction="coordinationOutput",
        unit="kW",
        description="Usable primary plus battery power in the current cycle.",
    ),
    ChannelDefinition(
        name="WaterRequestedPowerKw",
        value_type="number",
        access="readOnly",
        direction="coordinationOutput",
        unit="kW",
        description="Coordinator request for Water contribution.",
    ),
    ChannelDefinition(
        name="GasRequestedPowerKw",
        value_type="number",
        access="readOnly",
        direction="coordinationOutput",
        unit="kW",
        description="Coordinator request for Gas contribution.",
    ),
    ChannelDefinition(
        name="BatteryRequestedChargeKw",
        value_type="number",
        access="readOnly",
        direction="coordinationOutput",
        unit="kW",
        description="Coordinator request for Battery charging from surplus primary power.",
    ),
    ChannelDefinition(
        name="BatteryRequestedDischargeKw",
        value_type="number",
        access="readOnly",
        direction="coordinationOutput",
        unit="kW",
        description="Coordinator request for Battery discharge support.",
    ),
    ChannelDefinition(
        name="LoadShedRequestedKw",
        value_type="number",
        access="readOnly",
        direction="coordinationOutput",
        unit="kW",
        description="Unserved load that should be shed by downstream systems.",
    ),
    ChannelDefinition(
        name="DispatchMode",
        value_type="enum",
        access="readOnly",
        direction="coordinationOutput",
        enum=DISPATCH_MODE_ENUM,
        description="Coordinator dispatch decision category for the current cycle.",
    ),
    ChannelDefinition(
        name="DispatchPolicyId",
        value_type="string",
        access="readOnly",
        direction="coordinationOutput",
        description="Configured dispatch policy currently used by the coordinator.",
    ),
    ChannelDefinition(
        name="DispatchRequestId",
        value_type="string",
        access="readOnly",
        direction="coordinationOutput",
        description="Stable id for the active dispatch request.",
    ),
    ChannelDefinition(
        name="DispatchIssuedTs",
        value_type="timestamp",
        access="readOnly",
        direction="coordinationOutput",
        description="UTC timestamp when the active dispatch request was issued.",
    ),
    ChannelDefinition(
        name="DispatchAckState",
        value_type="enum",
        access="readOnly",
        direction="coordinationOutput",
        enum=DISPATCH_ACK_STATE_ENUM,
        description="Aggregate acknowledgement state for the active dispatch request.",
    ),
    ChannelDefinition(
        name="WaterDispatchAckState",
        value_type="enum",
        access="readOnly",
        direction="coordinationOutput",
        enum=DISPATCH_ACK_STATE_ENUM,
        description="Water acknowledgement state for the active dispatch request.",
    ),
    ChannelDefinition(
        name="GasDispatchAckState",
        value_type="enum",
        access="readOnly",
        direction="coordinationOutput",
        enum=DISPATCH_ACK_STATE_ENUM,
        description="Gas acknowledgement state for the active dispatch request.",
    ),
    ChannelDefinition(
        name="BatteryDispatchAckState",
        value_type="enum",
        access="readOnly",
        direction="coordinationOutput",
        enum=DISPATCH_ACK_STATE_ENUM,
        description="Battery acknowledgement state for the active dispatch request.",
    ),
    ChannelDefinition(
        name="LastDispatchAckTs",
        value_type="timestamp",
        access="readOnly",
        direction="coordinationOutput",
        description="UTC timestamp for the latest dispatch acknowledgement.",
    ),
    ChannelDefinition(
        name="WaterTelemetryQuality",
        value_type="enum",
        access="readOnly",
        direction="coordinationOutput",
        enum=TELEMETRY_QUALITY_ENUM,
        description="Coordinator-derived quality state for Water telemetry.",
    ),
    ChannelDefinition(
        name="GasTelemetryQuality",
        value_type="enum",
        access="readOnly",
        direction="coordinationOutput",
        enum=TELEMETRY_QUALITY_ENUM,
        description="Coordinator-derived quality state for Gas telemetry.",
    ),
    ChannelDefinition(
        name="BatteryTelemetryQuality",
        value_type="enum",
        access="readOnly",
        direction="coordinationOutput",
        enum=TELEMETRY_QUALITY_ENUM,
        description="Coordinator-derived quality state for Battery telemetry.",
    ),
    ChannelDefinition(
        name="WaterSourceAgeMs",
        value_type="number",
        access="readOnly",
        direction="coordinationOutput",
        unit="ms",
        description="Age of the latest Water telemetry sample at the coordinator cycle.",
    ),
    ChannelDefinition(
        name="GasSourceAgeMs",
        value_type="number",
        access="readOnly",
        direction="coordinationOutput",
        unit="ms",
        description="Age of the latest Gas telemetry sample at the coordinator cycle.",
    ),
    ChannelDefinition(
        name="BatterySourceAgeMs",
        value_type="number",
        access="readOnly",
        direction="coordinationOutput",
        unit="ms",
        description="Age of the latest Battery telemetry sample at the coordinator cycle.",
    ),
    ChannelDefinition(
        name="Degraded",
        value_type="boolean",
        access="readOnly",
        direction="coordinationOutput",
        description="True when the coordinator is in degraded service.",
    ),
    ChannelDefinition(
        name="Outage",
        value_type="boolean",
        access="readOnly",
        direction="coordinationOutput",
        description="True when no usable power can serve the required load.",
    ),
    ChannelDefinition(
        name="Reason",
        value_type="string",
        access="readOnly",
        direction="coordinationOutput",
        description="Machine-readable reason for the latest coordinator decision.",
    ),
    ChannelDefinition(
        name="LastTransitionTs",
        value_type="timestamp",
        access="readOnly",
        direction="coordinationOutput",
        description="UTC timestamp for the latest mode transition.",
    ),
    ChannelDefinition(
        name="LastDispatchTs",
        value_type="timestamp",
        access="readOnly",
        direction="coordinationOutput",
        description="UTC timestamp for the latest dispatch calculation.",
    ),
)

COMPONENTS: dict[str, ComponentDefinition] = {
    "water0": ComponentDefinition(
        component_id="water0",
        role="telemetrySource",
        description="Water subsystem generation telemetry boundary.",
        channels=SOURCE_CHANNELS,
    ),
    "gas0": ComponentDefinition(
        component_id="gas0",
        role="telemetrySource",
        description="Gas subsystem generation telemetry boundary.",
        channels=SOURCE_CHANNELS,
    ),
    "battery0": ComponentDefinition(
        component_id="battery0",
        role="telemetrySource",
        description="Battery subsystem telemetry and support capability boundary.",
        channels=BATTERY_CHANNELS,
    ),
    "power0": ComponentDefinition(
        component_id="power0",
        role="coordinator",
        description="Power System coordination output component.",
        channels=POWER_CHANNELS,
    ),
}


def contract_payload() -> dict[str, Any]:
    return {
        "contractVersion": CONTRACT_VERSION,
        "preferredIntegration": PREFERRED_INTEGRATION,
        "writePath": {
            "method": "POST /jsonrpc",
            "jsonrpcMethods": [
                "currentData",
                "componentJsonApi.updateChannels",
                "componentJsonApi.ackDispatch",
            ],
            "compatibilityRestInputs": "/api/v1/inputs/<component_id>",
        },
        "readPath": {
            "method": "POST /jsonrpc",
            "jsonrpcMethods": ["componentJsonApi.getChannels", "subscribeChannels"],
            "streamEndpoint": "/api/v1/stream/channels/<subscription_id>",
        },
        "components": {
            component_id: component.to_dict()
            for component_id, component in COMPONENTS.items()
        },
    }


def component_payload(component_id: str) -> dict[str, Any]:
    component = COMPONENTS.get(component_id)
    if component is None:
        msg = f"Unsupported component id: {component_id}"
        raise ValueError(msg)

    return {
        "contractVersion": CONTRACT_VERSION,
        "preferredIntegration": PREFERRED_INTEGRATION,
        "component": component.to_dict(),
    }


def component_ids() -> set[str]:
    return set(COMPONENTS)


def input_component_ids() -> set[str]:
    return {
        component_id
        for component_id, component in COMPONENTS.items()
        if component.role == "telemetrySource"
    }


def channel_names(component_id: str) -> set[str]:
    component = COMPONENTS.get(component_id)
    if component is None:
        msg = f"Unsupported component id: {component_id}"
        raise ValueError(msg)
    return {channel.name for channel in component.channels}


def writable_channel_names(component_id: str) -> set[str]:
    component = COMPONENTS.get(component_id)
    if component is None:
        msg = f"Unsupported component id: {component_id}"
        raise ValueError(msg)
    return {
        channel.name
        for channel in component.channels
        if channel.access in {"readWrite", "writeOnly"}
    }


def readable_channel_address(channel_address: str) -> bool:
    component_id, channel_name = channel_address.split("/", maxsplit=1)
    return component_id in COMPONENTS and channel_name in channel_names(component_id)
