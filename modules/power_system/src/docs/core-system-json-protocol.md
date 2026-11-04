# Core System JSON Protocol

## 1. Purpose

This document is the handoff protocol for teams integrating Water, Gas, and Battery systems
with the CyberLab Power System.

The Power System acts as the coordination layer. It does not own the internal simulation,
protection logic, or control logic of Water, Gas, or Battery. Those systems report their
telemetry to Power System, and Power System exposes read-only coordination outputs through
`power0`.

The current protocol version is:

```text
power-system/v1
```

This protocol follows the OpenEMS-style component/channel model and JSON-RPC envelope used in
the existing Power System prototype. It reproduces the parts that are useful for CyberLab
integration without adopting the full OpenEMS runtime.

## 2. Integration Summary

| Direction | Sender | Receiver | Purpose | Preferred method |
| --- | --- | --- | --- | --- |
| Telemetry input | Water | Power System | Report current Water generation availability | JSON-RPC `currentData` or `componentJsonApi.updateChannels` |
| Telemetry input | Gas | Power System | Report current Gas generation availability | JSON-RPC `currentData` or `componentJsonApi.updateChannels` |
| Telemetry input | Battery | Power System | Report current battery capacity and support availability | JSON-RPC `currentData` or `componentJsonApi.updateChannels` |
| Coordination output | Power System | Water/Gas/Battery/operators | Publish requested contribution and load-shed decision | JSON-RPC `componentJsonApi.getChannels` for `power0` |

REST endpoints under `/api/v1/inputs/<component_id>` remain available for smoke tests and
manual demos, but cross-team service integration should use JSON-RPC.

## 3. Endpoint

All participating core systems should send JSON-RPC requests to:

```text
POST http://<power-system-host>:9003/jsonrpc
Content-Type: application/json
```

Each request must include:

- `jsonrpc`: exactly `"2.0"`
- `id`: a unique request id chosen by the sender
- `method`: one of the supported protocol methods
- `params`: a JSON object

Recommended request id format:

```text
<system>-<purpose>-<utc timestamp or sequence>
```

Examples:

- `water-telemetry-20260510T040000Z`
- `gas-update-00042`
- `battery-heartbeat-20260510T040001Z`

Supported top-level JSON-RPC methods:

| Method | Current role |
| --- | --- |
| `currentData` | Bulk channel update; preferred telemetry write path for subsystem teams |
| `componentJsonApi` | OpenEMS-style wrapper for component methods |
| `getContract` | Return the full contract catalog |
| `subscribeChannels` | Validate a channel list, return a snapshot, and create an SSE stream URL |

Supported `componentJsonApi` methods:

| Component method | Allowed component ids | Current role |
| --- | --- | --- |
| `updateChannels` | `water0`, `gas0`, `battery0` | Write telemetry for one subsystem component |
| `ackDispatch` | `water0`, `gas0`, `battery0` | Acknowledge the active `power0` dispatch request |
| `getChannels` | `water0`, `gas0`, `battery0`, `power0` | Read current component channels |
| `getChannelCatalog` | `water0`, `gas0`, `battery0`, `power0` | Read one component's contract metadata |
| `tick` | `power0` | Trigger one coordinator cycle for tests and demos |

Validation behavior:

- unknown components and unknown write channels are rejected
- invalid enum values are rejected by the receiver input model
- telemetry may include `LastUpdateTs`; otherwise the receiver stamps the update with its own time
- `power0` is read-only for integration clients
- dispatch order and battery reserve behavior come from runtime `dispatch_policy` config

## 4. Component IDs

The following component ids are fixed for `power-system/v1`:

| Component id | Owner | Role | Writable by |
| --- | --- | --- | --- |
| `water0` | Water team | Water generation telemetry boundary | Water system |
| `gas0` | Gas team | Gas generation telemetry boundary | Gas system |
| `battery0` | Battery team | Battery telemetry/support boundary | Battery system |
| `power0` | Power System team | Coordination output component | Read-only |

Water, Gas, and Battery systems must only write their own component channels. They must not
write `power0`.

## 5. Channel Address Format

Channel addresses follow the OpenEMS-style pattern:

```text
componentId/ChannelName
```

Examples:

- `water0/Status`
- `gas0/AvailablePowerKw`
- `battery0/StateOfChargePct`
- `power0/DispatchMode`

Channel names are case-sensitive.

## 6. Telemetry Input Channels

### 6.1 `water0`

| Channel | Type | Required | Unit | Meaning |
| --- | --- | --- | --- | --- |
| `Status` | enum: `ONLINE`, `DEGRADED`, `OFFLINE` | Yes | none | Current Water subsystem availability |
| `AvailablePowerKw` | number | Recommended | kW | Usable Water power currently available to Power System |
| `Faulted` | boolean | Recommended | none | Whether Water reports an active fault |
| `LastUpdateTs` | ISO-8601 UTC timestamp | Recommended | none | Timestamp of this telemetry update |

### 6.2 `gas0`

| Channel | Type | Required | Unit | Meaning |
| --- | --- | --- | --- | --- |
| `Status` | enum: `ONLINE`, `DEGRADED`, `OFFLINE` | Yes | none | Current Gas subsystem availability |
| `AvailablePowerKw` | number | Recommended | kW | Usable Gas power currently available to Power System |
| `Faulted` | boolean | Recommended | none | Whether Gas reports an active fault |
| `LastUpdateTs` | ISO-8601 UTC timestamp | Recommended | none | Timestamp of this telemetry update |

### 6.3 `battery0`

| Channel | Type | Required | Unit | Meaning |
| --- | --- | --- | --- | --- |
| `Status` | enum: `ONLINE`, `DEGRADED`, `OFFLINE` | Yes | none | Current Battery subsystem availability |
| `OperatingState` | string | Recommended | none | Battery internal state, for example `standby`, `charging`, `discharging`, or `empty` |
| `StateOfChargePct` | number | Recommended | % | Battery state of charge |
| `AvailableDischargeKw` | number | Recommended | kW | Discharge power available for support |
| `AvailableChargeKw` | number | Recommended | kW | Charge power available |
| `SupportAvailable` | boolean | Recommended | none | Whether Battery can be requested for support |
| `ChargeProtectionActive` | boolean | Recommended | none | Whether low-charge protection is blocking discharge support |
| `ChargeProtectionMinPct` | number | Recommended | % | State-of-charge threshold where charge protection starts |
| `ChargeRecoveryPct` | number | Recommended | % | State-of-charge threshold where charge protection clears |
| `Reason` | string | Recommended | none | Human-readable Battery reason for the latest state |
| `Faulted` | boolean | Recommended | none | Whether Battery reports an active fault |
| `LastUpdateTs` | ISO-8601 UTC timestamp | Recommended | none | Timestamp of this telemetry update |

If `LastUpdateTs` is omitted, the current Power System implementation stamps the update with
receiver time. Real subsystem integrations should send their own UTC timestamp so stale data can
be diagnosed correctly.

All power values must be non-negative numbers. Negative values are clamped to `0` by the current
Power System implementation, but senders should not rely on that behavior.

### 6.4 Telemetry Validation and Error Rules

Power System validates telemetry before committing an update. For `currentData`, all grouped
component updates are validated first; if one component update is invalid, none of the grouped
updates are committed.

Required and optional fields:

- `Status` is required for a complete `water0`, `gas0`, or `battery0` telemetry state. Subsystems
  should include it in every regular heartbeat or full telemetry update.
- `currentData` may be used for partial updates because Power System merges supplied channels with
  the component's previous snapshot before validation. Partial updates should still be used
  cautiously; omitting `Status` can leave an old availability state in place.
- `LastUpdateTs` is optional. If omitted, Power System stamps the update with receiver time.
- For `currentData`, omitted optional fields keep the component's previous value after the receiver
  merges the update.
- For `componentJsonApi.updateChannels`, senders should provide a complete component snapshot.
  Omitted optional fields fall back to the receiver model defaults rather than preserving previous
  values.

Validation rules:

- Channel names are case-sensitive. For example, `AvailablePowerKw` is valid and
  `available_power_kw` is invalid.
- Unknown channels are rejected with JSON-RPC error code `-32602`.
- Unknown components are rejected with JSON-RPC error code `-32602`.
- `power0` is read-only. Attempts to write `power0/*` channels are rejected with JSON-RPC error code
  `-32602`.
- Invalid enum values, invalid timestamps, and values of the wrong JSON type are rejected with
  JSON-RPC error code `-32602`.
- Power values should be non-negative numbers. The current implementation clamps negative numeric
  power values to `0`, but subsystem clients should treat negative values as invalid for
  compatibility with stricter future receivers.

## 7. Coordination Output Channels

Power System publishes coordination output through `power0`. These channels are read-only.

| Channel | Type | Unit | Meaning |
| --- | --- | --- | --- |
| `Mode` | enum: `NORMAL`, `DEGRADED`, `BATTERY_SUPPORTED`, `OUTAGE` | none | Current power-system operating mode |
| `RequiredLoadKw` | number | kW | Configured load target |
| `PrimaryAvailablePowerKw` | number | kW | Usable Water + Gas power |
| `SurplusPrimaryPowerKw` | number | kW | Usable Water + Gas power remaining after required load is met |
| `BatterySupportRequested` | boolean | none | Whether primary power falls short |
| `BatterySupportGranted` | boolean | none | Whether usable battery support is available |
| `TotalAvailablePowerKw` | number | kW | Primary + battery usable power |
| `WaterRequestedPowerKw` | number | kW | Requested Water contribution for the current cycle |
| `GasRequestedPowerKw` | number | kW | Requested Gas contribution for the current cycle |
| `BatteryRequestedChargeKw` | number | kW | Requested Battery charging from surplus primary power |
| `BatteryRequestedDischargeKw` | number | kW | Requested Battery discharge support |
| `LoadShedRequestedKw` | number | kW | Unserved load that downstream systems should shed |
| `DispatchMode` | enum: `PRIMARY_ONLY`, `BATTERY_FALLBACK`, `LOAD_SHED`, `OUTAGE` | none | Dispatch decision category |
| `DispatchPolicyId` | string | none | Configured dispatch policy used for this decision |
| `DispatchRequestId` | string | none | Stable id for the active dispatch request |
| `DispatchIssuedTs` | ISO-8601 UTC timestamp | none | Timestamp when the active dispatch request was issued |
| `DispatchAckState` | enum: `NONE`, `PENDING`, `PARTIAL`, `ACCEPTED`, `APPLIED`, `REJECTED` | none | Aggregate acknowledgement state |
| `WaterDispatchAckState` | enum: `NONE`, `PENDING`, `PARTIAL`, `ACCEPTED`, `APPLIED`, `REJECTED` | none | Water acknowledgement state |
| `GasDispatchAckState` | enum: `NONE`, `PENDING`, `PARTIAL`, `ACCEPTED`, `APPLIED`, `REJECTED` | none | Gas acknowledgement state |
| `BatteryDispatchAckState` | enum: `NONE`, `PENDING`, `PARTIAL`, `ACCEPTED`, `APPLIED`, `REJECTED` | none | Battery acknowledgement state |
| `LastDispatchAckTs` | ISO-8601 UTC timestamp or `null` | none | Latest dispatch acknowledgement timestamp |
| `WaterTelemetryQuality` | enum: `GOOD`, `DEGRADED`, `STALE`, `FAULTED`, `OFFLINE` | none | Coordinator-derived Water telemetry quality |
| `GasTelemetryQuality` | enum: `GOOD`, `DEGRADED`, `STALE`, `FAULTED`, `OFFLINE` | none | Coordinator-derived Gas telemetry quality |
| `BatteryTelemetryQuality` | enum: `GOOD`, `DEGRADED`, `STALE`, `FAULTED`, `OFFLINE` | none | Coordinator-derived Battery telemetry quality |
| `WaterSourceAgeMs` | number | ms | Age of the latest Water telemetry sample during the cycle |
| `GasSourceAgeMs` | number | ms | Age of the latest Gas telemetry sample during the cycle |
| `BatterySourceAgeMs` | number | ms | Age of the latest Battery telemetry sample during the cycle |
| `Degraded` | boolean | none | Whether the coordinator is in degraded service |
| `Outage` | boolean | none | Whether the coordinator is in outage |
| `Reason` | string | none | Machine-readable decision reason |
| `LastTransitionTs` | ISO-8601 UTC timestamp | none | Last mode transition timestamp |
| `LastDispatchTs` | ISO-8601 UTC timestamp | none | Last dispatch calculation timestamp |

For `power-system/v1`, Water/Gas/Battery systems should read these outputs if they need to react
to Power System coordination. Dispatch order and battery reserve behavior are controlled by
Power System `dispatch_policy` config. Dispatch remains advisory, but subsystems can acknowledge
the active discharge or generation request through `componentJsonApi.ackDispatch`.
`BatteryRequestedChargeKw` is a coordination output rather than an ACK-tracked dispatch target:
Battery should charge from surplus primary power when this value is greater than `0`, and should
publish fresh telemetry after applying the charge.

Telemetry quality is derived inside Power System from each subsystem's `Status`, `Faulted`, and
`LastUpdateTs` values. Water, Gas, and Battery systems do not need to publish extra quality
channels for `power-system/v1`.

## 8. Preferred Telemetry Update: `currentData`

`currentData` is the preferred way to send one or more channel updates in a single JSON-RPC
request.

Example Water update:

```json
{
  "jsonrpc": "2.0",
  "id": "water-telemetry-20260510T040000Z",
  "method": "currentData",
  "params": {
    "water0/Status": "ONLINE",
    "water0/AvailablePowerKw": 64.5,
    "water0/Faulted": false,
    "water0/LastUpdateTs": "2026-05-10T04:00:00Z"
  }
}
```

Expected success shape:

```json
{
  "jsonrpc": "2.0",
  "id": "water-telemetry-20260510T040000Z",
  "result": {
    "status": "ok",
    "contractVersion": "power-system/v1",
    "preferredIntegration": "jsonrpc-component-channel",
    "updatedComponents": ["water0"]
  }
}
```

Example Battery update:

```json
{
  "jsonrpc": "2.0",
  "id": "battery-telemetry-20260510T040001Z",
  "method": "currentData",
  "params": {
    "battery0/Status": "ONLINE",
    "battery0/OperatingState": "standby",
    "battery0/StateOfChargePct": 78.0,
    "battery0/AvailableDischargeKw": 45.0,
    "battery0/AvailableChargeKw": 10.0,
    "battery0/SupportAvailable": true,
    "battery0/ChargeProtectionActive": false,
    "battery0/ChargeProtectionMinPct": 20.0,
    "battery0/ChargeRecoveryPct": 60.0,
    "battery0/Reason": "awaiting power dispatch",
    "battery0/Faulted": false,
    "battery0/LastUpdateTs": "2026-05-10T04:00:01Z"
  }
}
```

## 9. Single-Component Update: `componentJsonApi.updateChannels`

Teams may also send updates using `componentJsonApi`.

Example Gas update:

```json
{
  "jsonrpc": "2.0",
  "id": "gas-update-00042",
  "method": "componentJsonApi",
  "params": {
    "componentId": "gas0",
    "payload": {
      "method": "updateChannels",
      "params": {
        "channels": {
          "Status": "ONLINE",
          "AvailablePowerKw": 38.0,
          "Faulted": false,
          "LastUpdateTs": "2026-05-10T04:00:02Z"
        }
      }
    }
  }
}
```

Expected success shape:

```json
{
  "jsonrpc": "2.0",
  "id": "gas-update-00042",
  "result": {
    "componentId": "gas0",
    "updated": true,
    "contractVersion": "power-system/v1",
    "channels": {
      "Status": "ONLINE",
      "AvailablePowerKw": 38.0,
      "Faulted": false,
      "LastUpdateTs": "2026-05-10T04:00:02Z"
    }
  }
}
```

## 10. Reading Power Coordination Output

Use `componentJsonApi.getChannels` on `power0`.

```json
{
  "jsonrpc": "2.0",
  "id": "power-read-0001",
  "method": "componentJsonApi",
  "params": {
    "componentId": "power0",
    "payload": {
      "method": "getChannels",
      "params": {}
    }
  }
}
```

Example response:

```json
{
  "jsonrpc": "2.0",
  "id": "power-read-0001",
  "result": {
    "componentId": "power0",
    "contractVersion": "power-system/v1",
    "channels": {
      "Mode": "BATTERY_SUPPORTED",
      "RequiredLoadKw": 100.0,
      "PrimaryAvailablePowerKw": 60.0,
      "SurplusPrimaryPowerKw": 0.0,
      "BatterySupportRequested": true,
      "BatterySupportGranted": true,
      "TotalAvailablePowerKw": 105.0,
      "WaterRequestedPowerKw": 40.0,
      "GasRequestedPowerKw": 20.0,
      "BatteryRequestedChargeKw": 0.0,
      "BatteryRequestedDischargeKw": 40.0,
      "LoadShedRequestedKw": 0.0,
      "DispatchMode": "BATTERY_FALLBACK",
      "DispatchPolicyId": "default-water-gas-battery",
      "DispatchRequestId": "dispatch-20260510T040003Z-0001",
      "DispatchIssuedTs": "2026-05-10T04:00:03Z",
      "DispatchAckState": "PENDING",
      "WaterDispatchAckState": "PENDING",
      "GasDispatchAckState": "PENDING",
      "BatteryDispatchAckState": "PENDING",
      "LastDispatchAckTs": null,
      "WaterTelemetryQuality": "GOOD",
      "GasTelemetryQuality": "GOOD",
      "BatteryTelemetryQuality": "GOOD",
      "WaterSourceAgeMs": 420,
      "GasSourceAgeMs": 410,
      "BatterySourceAgeMs": 390,
      "Degraded": false,
      "Outage": false,
      "Reason": "BATTERY_FALLBACK",
      "LastTransitionTs": "2026-05-10T04:00:03Z",
      "LastDispatchTs": "2026-05-10T04:00:03Z"
    }
  }
}
```

## 11. Acknowledging Dispatch Requests

After reading `power0`, each targeted subsystem should acknowledge the active dispatch request.
Subsystem clients may send only these acknowledgement statuses:

- `ACCEPTED`: the subsystem has received the active request and its current operating state can
  satisfy the requested contribution. This confirms intent/capability, but does not necessarily
  prove that an actuator or state transition has completed.
- `APPLIED`: the subsystem has applied the requested behavior, or the subsystem's current physical
  state already satisfies the request and the applied state has been reflected in subsystem telemetry.
  This is the strongest positive acknowledgement.
- `REJECTED`: the subsystem cannot satisfy the active request. Typical reasons include insufficient
  available capacity, a fault, an offline state, charge protection, or an unsupported request.

`NONE`, `PENDING`, and `PARTIAL` are Power System-owned states. Subsystems must not send them through
`ackDispatch`. Power sets a targeted component to `PENDING` when a new dispatch request is issued,
uses `PARTIAL` only for aggregate acknowledgement, and reports `NONE` for components that are not
targeted by the active request.

Recommended acknowledgement flow:

- On a new targeted request, read `power0/DispatchRequestId` and the component-specific request
  channel, then send `ACCEPTED` if the request is feasible or `REJECTED` if it is not.
- Send `APPLIED` after the requested behavior is active and visible in the subsystem's own telemetry.
- If the subsystem is already in the requested state, it may send `ACCEPTED` and then `APPLIED` in the
  same telemetry cycle.
- Gas currently treats dispatch as advisory availability coordination. If `GasRequestedPowerKw` is
  less than or equal to current `gas0/AvailablePowerKw`, Gas may acknowledge `ACCEPTED` and then
  `APPLIED` without changing its PLC output.
- Battery should apply `BatteryRequestedChargeKw` directly from the read-only `power0` coordination
  output when surplus primary power is available. This charge request is not ACK-tracked.
- Battery should send `ACCEPTED` only when state of charge and discharge capacity can satisfy
  `BatteryRequestedDischargeKw`, then send telemetry and `APPLIED` after applying discharge support.
- Do not acknowledge stale request ids. If `DispatchRequestId` changes, evaluate and acknowledge the
  new request independently.

Example Water acknowledgement:

```json
{
  "jsonrpc": "2.0",
  "id": "water-ack-0001",
  "method": "componentJsonApi",
  "params": {
    "componentId": "water0",
    "payload": {
      "method": "ackDispatch",
      "params": {
        "dispatchRequestId": "dispatch-20260510T040003Z-0001",
        "status": "ACCEPTED"
      }
    }
  }
}
```

Expected success shape:

```json
{
  "jsonrpc": "2.0",
  "id": "water-ack-0001",
  "result": {
    "componentId": "water0",
    "acknowledged": true,
    "contractVersion": "power-system/v1",
    "dispatchRequestId": "dispatch-20260510T040003Z-0001",
    "ackStatus": "ACCEPTED",
    "channels": {
      "DispatchAckState": "PARTIAL",
      "WaterDispatchAckState": "ACCEPTED"
    }
  }
}
```

Acknowledgements with stale `dispatchRequestId` values are rejected. A new dispatch request id
is issued only when the requested dispatch plan changes.

Example Gas applied acknowledgement:

```json
{
  "jsonrpc": "2.0",
  "id": "gas-applied-0001",
  "method": "componentJsonApi",
  "params": {
    "componentId": "gas0",
    "payload": {
      "method": "ackDispatch",
      "params": {
        "dispatchRequestId": "dispatch-20260510T040003Z-0001",
        "status": "APPLIED"
      }
    }
  }
}
```

Example rejected acknowledgement:

```json
{
  "jsonrpc": "2.0",
  "id": "battery-rejected-0001",
  "method": "componentJsonApi",
  "params": {
    "componentId": "battery0",
    "payload": {
      "method": "ackDispatch",
      "params": {
        "dispatchRequestId": "dispatch-20260510T040003Z-0001",
        "status": "REJECTED"
      }
    }
  }
}
```

Expected rejected response shape:

```json
{
  "jsonrpc": "2.0",
  "id": "battery-rejected-0001",
  "result": {
    "componentId": "battery0",
    "acknowledged": true,
    "contractVersion": "power-system/v1",
    "dispatchRequestId": "dispatch-20260510T040003Z-0001",
    "ackStatus": "REJECTED",
    "channels": {
      "DispatchAckState": "REJECTED",
      "BatteryDispatchAckState": "REJECTED"
    }
  }
}
```

Aggregate acknowledgement rules:

- `PENDING`: no targeted subsystem has sent a final acknowledgement yet.
- `PARTIAL`: at least one targeted subsystem has sent `ACCEPTED` or `APPLIED`, and at least one
  targeted subsystem is still pending.
- `ACCEPTED`: every targeted subsystem has sent `ACCEPTED` or `APPLIED`, but not every targeted
  subsystem is `APPLIED`.
- `APPLIED`: every targeted subsystem has sent `APPLIED`.
- `REJECTED`: any targeted subsystem has sent `REJECTED`.
- `NONE`: there is no active targeted dispatch request.

## 12. Contract Discovery

Services can fetch the active contract over REST:

```text
GET /api/v1/contract
GET /api/v1/components/<component_id>/contract
```

They can also use JSON-RPC:

```json
{
  "jsonrpc": "2.0",
  "id": "contract-read-0001",
  "method": "getContract",
  "params": {}
}
```

Single component catalog:

```json
{
  "jsonrpc": "2.0",
  "id": "battery-catalog-0001",
  "method": "componentJsonApi",
  "params": {
    "componentId": "battery0",
    "payload": {
      "method": "getChannelCatalog",
      "params": {}
    }
  }
}
```

## 13. Channel Subscription Stream

`subscribeChannels` validates a channel list, returns a current snapshot, and provides an SSE
stream URL for OpenEMS-style `currentData` notifications.

```json
{
  "jsonrpc": "2.0",
  "id": "subscribe-0001",
  "method": "subscribeChannels",
  "params": {
    "count": 3,
    "channels": [
      "water0/Status",
      "battery0/StateOfChargePct",
      "power0/DispatchMode"
    ]
  }
}
```

Expected result fields include:

```json
{
  "status": "ok",
  "contractVersion": "power-system/v1",
  "subscriptionId": "subscription-1",
  "transport": "sse",
  "streamUrl": "/api/v1/stream/channels/subscription-1",
  "currentData": {
    "water0/Status": "ONLINE",
    "power0/DispatchMode": "BATTERY_FALLBACK"
  }
}
```

Stream endpoint:

```text
GET /api/v1/stream/channels/<subscription_id>
```

The stream emits Server-Sent Events named `currentData`. Each event payload is a JSON-RPC-style
notification with `method: "currentData"` and channel values under `params`.

## 14. Error Format

Errors use standard JSON-RPC error envelopes.

```json
{
  "jsonrpc": "2.0",
  "id": "bad-update-0001",
  "error": {
    "code": -32602,
    "message": "Unsupported channel(s): UnknownChannel"
  }
}
```

Common error codes:

| Code | Meaning |
| --- | --- |
| `-32600` | Invalid JSON-RPC request or invalid JSON-RPC version |
| `-32601` | Unsupported top-level method |
| `-32602` | Invalid params, unsupported component, unsupported channel, or invalid channel value |

## 15. Timing And Staleness

Power System uses an input timeout to decide whether telemetry is stale. The current default is
`30s`, which leaves room for a subsystem to miss one or two liveness heartbeats before it is
treated as unavailable.

Recommended heartbeat behavior:

- Send important state changes immediately, especially `Status`, `Faulted`, available power,
  battery support, and material capacity changes.
- Send a liveness heartbeat about every `10s` while the subsystem is running and state is
  unchanged. The heartbeat may repeat the latest channel values with a fresh `LastUpdateTs`.
- Send an explicit `OFFLINE` or `Faulted: true` update immediately during planned shutdown or
  fault states.
- Use UTC ISO-8601 timestamps with a trailing `Z`.

If a subsystem does not update within the timeout window, Power System treats that subsystem as
unavailable for the current control cycle.

## 16. Compatibility Notes

- `power-system/v1` is intentionally small and stable for cross-team integration.
- Unknown write channels are rejected.
- Consumers should ignore unknown read-only channels in `power0` responses so future additions
  do not break them.
- Authentication and transport security are not part of this prototype protocol yet.
- Future protocol versions may add subsystem-provided telemetry quality input fields and stronger
  outbound command semantics beyond advisory dispatch requests.
