# Power System Design Overview

## 1. Purpose

This document defines the architecture boundary for the standalone Power System prototype in
CyberLab.

The Power System is a coordination layer. It receives Water, Gas, and Battery telemetry,
calculates the current operating state, and publishes read-only dispatch guidance through
`power0`. It does not own Water, Gas, or Battery internals.

Detailed channel names and JSON payloads belong in:

- [Core System JSON Protocol](core-system-json-protocol.md)

## 2. Scope

In scope:

- standalone Python service for local development and scenario testing
- deterministic controller cycle
- OpenEMS-style component/channel contract
- read-only coordination outputs for Water, Gas, Battery, and load shedding
- lightweight dashboard and observability endpoints
- adapter boundary for later real subsystem integrations

Out of scope:

- full OpenEMS runtime adoption
- OpenPLC-based controller implementation
- Kafka ownership
- production SCADA historian or alarm stack
- direct ownership of Water, Gas, or Battery control logic

## 3. Reference Roles

| Reference | Role in this project | Used for |
| --- | --- | --- |
| OpenEMS | Main architecture and protocol reference | component/channel model, JSON-RPC shape, input/process/output cycle |
| OpenPLC | Secondary runtime-shape reference | explicit protocol enablement, PLC-like rule thinking, runtime/UI separation |
| FUXA / frangoteam | Dashboard/HMI reference | operator layout, status cards, alarms, trends, drill-downs |

OpenEMS is a reference model, not a required dependency. OpenPLC is not the preferred
implementation base for this standalone prototype.

## 4. Architecture

```mermaid
flowchart LR
    W["Water System"] --> A["Input Adapter Boundary"]
    G["Gas System"] --> A
    B["Battery System"] --> A
    A --> S["Snapshot Store"]
    S --> C["Power System Coordinator"]
    C --> P["power0 Channels"]
    P --> D["Dashboard / Integration Readers"]
    T["Scenario/Test Harness"] --> A
    T --> C
```

The current implementation keeps transport concerns outside the controller core. REST and
JSON-RPC handlers update component inputs, the coordinator evaluates a frozen snapshot, and
computed outputs are exposed as `power0` channels.

## 5. Runtime Model

The controller follows an OpenEMS-inspired cycle:

| Phase | Responsibility |
| --- | --- |
| Input | collect the latest `water0`, `gas0`, and `battery0` values; treat stale inputs as unavailable |
| Process | calculate available primary power, battery support, dispatch requests, and operating mode |
| Output | publish the latest `power0` channel snapshot and append observability samples |

Suggested defaults remain:

- `cycle_interval_s = 1`
- `input_timeout_s = 30`
- subsystem heartbeat interval around `10s` for liveness when state is unchanged
- `required_load_kw` configured per scenario or deployment

## 6. State And Dispatch Model

The coordinator uses `required_load_kw` as the target demand. Without a target load, it cannot
reliably distinguish normal, battery-supported, degraded, and outage states.

Derived values:

- `primary_available_kw = water0.AvailablePowerKw + gas0.AvailablePowerKw`
- `surplus_primary_kw = max(primary_available_kw - required_load_kw, 0)`
- `battery_requested_charge_kw = min(surplus_primary_kw, battery0.AvailableChargeKw)`
- `battery_support_kw = battery0.AvailableDischargeKw` when support is available
- `total_available_kw = primary_available_kw + battery_support_kw`

Operating modes:

| Mode | Meaning |
| --- | --- |
| `NORMAL` | Water and Gas primary supply can meet the required load |
| `BATTERY_SUPPORTED` | Primary supply is short, but Battery can cover the gap |
| `DEGRADED` | Some power remains, but total supply cannot meet required load |
| `OUTAGE` | No usable power remains, or all relevant inputs are unavailable |

Dispatch modes:

| Dispatch mode | Meaning |
| --- | --- |
| `PRIMARY_ONLY` | Water/Gas dispatch covers the load |
| `BATTERY_FALLBACK` | Battery discharge is requested to cover the primary shortfall |
| `LOAD_SHED` | Load shedding is requested because available supply is insufficient |
| `OUTAGE` | No useful dispatch can be produced |

The exact read-only dispatch channels are defined in
[Core System JSON Protocol](core-system-json-protocol.md).

## 7. Document Ownership

To avoid duplicate contracts, each document has one job:

| Document | Owns | Should not duplicate |
| --- | --- | --- |
| [Core System JSON Protocol](core-system-json-protocol.md) | cross-team payloads, channels, examples, timing, compatibility | architecture rationale or UI details |
| [Power System Observability](power-system-observability.md) | dashboard surfaces, logs, alerts, timedata, health surfaces | protocol payload examples |
| [Power System Deployment Workflow](power-system-ansible-workflow.md) | AWS/Ansible deployment workflow and smoke-test expectations | runtime protocol fields |

## 8. Current Limits

- Live dashboard buffers are still in-memory, while the SQLite historian persists audit trails.
- The SQLite historian now has row retention and timedata aggregation, but it remains an
  embedded local store rather than a clustered backend historian.
- `subscribeChannels` now exposes an SSE stream, but there is no WebSocket transport yet.
- Dispatch priority, battery reserve, and load-shed enablement are configurable, but still
  evaluated inside the single coordinator process.
- Dispatch acknowledgement is implemented for advisory requests, but not as a hard command
  execution contract.
- Authentication and transport security are not part of the prototype boundary yet.

## 9. Recommended Next Decisions

1. Decide whether advisory dispatch acknowledgements should become hard command execution
   contracts in a later protocol version.
2. Add optional channel selectors to the history chart.
3. Add a WebSocket transport if SSE is not enough for dashboard and subsystem readers.
4. Add API authentication and operator identity for write paths.
5. Decide whether telemetry quality should become a cross-team input field in a later protocol
   version, or remain coordinator-derived.
