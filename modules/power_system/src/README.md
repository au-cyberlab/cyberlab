# Power System Prototype

Standalone Power System prototype for the CyberLab critical infrastructure project.

This prototype is intentionally small. It focuses on:

- receiving direct Water, Gas, and Battery subsystem inputs
- running a deterministic control cycle
- computing `NORMAL`, `DEGRADED`, `BATTERY_SUPPORTED`, and `OUTAGE` modes
- publishing Power System coordination requests such as Water/Gas/Battery dispatch and
  load-shed requests
- exposing the current `power0` state through simple REST and JSON-RPC APIs
- providing a lightweight dashboard and observability surface for local testing

## Docs

- [Prototype design](docs/power-system-prototype-design.md)
- [Core system JSON protocol](docs/core-system-json-protocol.md)
- [Dashboard and observability model](docs/power-system-observability.md)
- [Deployment workflow](docs/power-system-ansible-workflow.md)

## API

- `GET /dashboard`
- `GET /dashboard/openems`
- `GET /`
- `GET /api/v1/contract`
- `GET /api/v1/components/<component_id>/contract`
- `POST /jsonrpc`
- `POST /api/v1/inputs/water0`
- `POST /api/v1/inputs/gas0`
- `POST /api/v1/inputs/battery0`
- `POST /api/v1/cycle/tick`
- `POST /api/v1/scenarios/<scenario_id>`
- `GET /api/v1/input-mode`
- `POST /api/v1/input-mode`
- `GET /api/v1/feeder`
- `POST /api/v1/feeder/start`
- `POST /api/v1/feeder/stop`
- `GET /api/v1/components/<component_id>`
- `GET /api/v1/components/power0`
- `GET /api/v1/components/power0/channels`
- `GET /api/v1/stream/channels/<subscription_id>`
- `GET /api/v1/exchange-log`
- `POST /api/v1/exchange-log/clear`
- `GET /api/v1/alerts`
- `POST /api/v1/alerts/<alert_id>/ack`
- `GET /api/v1/system-log`
- `POST /api/v1/system-log/clear`
- `GET /api/v1/timedata` with optional `windowMs` for recent history windows
- `GET /api/v1/history`
- `GET /api/v1/history/exchange-log`
- `GET /api/v1/history/system-log`
- `GET /api/v1/history/timedata`
- `GET /api/v1/history/timedata/aggregate`
- `GET /api/v1/history/dispatch-acks`
- `GET /api/v1/history/alerts`
- `GET /api/v1/alert-history`
- `GET /api/v1/health`

Input payloads can be sent either as a flat JSON object or under a `channels` object.

The default input mode is `realistic`, which means the coordinator only reads the current Water,
Gas, and Battery input endpoints. Operators can switch `/api/v1/input-mode` to `normal`,
`battery_supported`, `degraded`, or `outage` to start a fixed mock feeder for testing, then switch
back to `realistic` to stop the feeder and return to endpoint-driven state.

The preferred cross-team integration path is the OpenEMS-style JSON-RPC component/channel
contract exposed as `power-system/v1`. The REST input endpoints remain useful for local smoke
tests and manual demos.

Example Water input:

```json
{
  "channels": {
    "Status": "ONLINE",
    "AvailablePowerKw": 60,
    "Faulted": false
  }
}
```

Example Battery input:

```json
{
  "channels": {
    "Status": "ONLINE",
    "StateOfChargePct": 80,
    "AvailableDischargeKw": 30,
    "AvailableChargeKw": 10,
    "SupportAvailable": true
  }
}
```

## Observability

The current prototype intentionally keeps five lightweight observability layers separate:

- `Communication event log`: request/response style audit entries for subsystem, operator, feeder, and observer actions
- `Active alerts`: current derived alarms such as `OUTAGE`, `INPUT_TIMEOUT`, and `SUBSYSTEM_FAULT`, including acknowledgement state
- `System runtime log`: compact `level/source/message` entries for scheduler and service runtime messages
- `Timedata`: recent controller-cycle samples used by the dashboard trend views
- `SQLite historian`: persistent audit trail for communication events, system logs, timedata,
  dispatch acknowledgements, and alert lifecycle events when `history_storage_path` is configured.
  The historian supports per-table row retention and timedata aggregation windows.

## Coordination Output

`power0` now exposes both operating state and coordination decisions. The full read-only output
channel set is:

- `Mode`
- `RequiredLoadKw`
- `PrimaryAvailablePowerKw`
- `BatterySupportRequested`
- `BatterySupportGranted`
- `TotalAvailablePowerKw`
- `WaterRequestedPowerKw`
- `GasRequestedPowerKw`
- `BatteryRequestedDischargeKw`
- `LoadShedRequestedKw`
- `DispatchMode`
- `DispatchPolicyId`
- `DispatchRequestId`
- `DispatchIssuedTs`
- `DispatchAckState`
- `WaterDispatchAckState`
- `GasDispatchAckState`
- `BatteryDispatchAckState`
- `LastDispatchAckTs`
- `WaterTelemetryQuality`
- `GasTelemetryQuality`
- `BatteryTelemetryQuality`
- `WaterSourceAgeMs`
- `GasSourceAgeMs`
- `BatterySourceAgeMs`
- `Degraded`
- `Outage`
- `Reason`
- `LastTransitionTs`
- `LastDispatchTs`

These channels are read-only coordination outputs. Water, Gas, and Battery teams remain
responsible for their own subsystem internals; the Power System only coordinates requested
contribution based on the telemetry contract. The coordinator derives telemetry quality and
source-age outputs from each subsystem's status, fault flag, and latest update timestamp.

Subsystems can acknowledge active dispatch requests through JSON-RPC
`componentJsonApi.ackDispatch`. A small stdlib smoke-test client is available at
`examples/core_system_jsonrpc_client.py`.

## Development

From this directory:

```bash
source .venv/bin/activate
python -m pip install -e ".[dev]"
python -m pytest tests
gunicorn -w 1 --threads 4 --timeout 120 --bind 0.0.0.0:9003 src.wsgi:APP
```

The dashboard uses an SSE stream for live channel values. Do not run the dashboard with a
single synchronous Gunicorn worker and no threads, because the long-lived stream can occupy the
only worker and trigger worker timeouts. For a local Flask dev server instead of Gunicorn:

```bash
source .venv/bin/activate
flask --app src.wsgi:APP run --debug --with-threads --port 9003
```
