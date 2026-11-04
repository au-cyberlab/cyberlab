# Battery System

A standalone battery container service for the CyberLab Power System. It tracks charge level and power supply, publishes local battery messages, sends `battery0` telemetry to the Power System JSON-RPC contract, and can switch between realistic dispatch-driven behaviour and fixed feeder modes for demos.

## What it does

- Maintains battery state: `charging`, `discharging`, `standby`, `empty`
- Publishes `battery.update` messages for local logs at regular intervals
- Builds local `heartbeat` messages for the Battery event log
- Sends Power System `currentData` updates for `battery0` on the configured telemetry interval when integration is enabled
- Reads `power0` mode and dispatch output in realistic mode, continuously supplies active Battery-targeted dispatch requests, and acknowledges the request lifecycle
- Stops supplying Power while charging, enters charge protection at low state of charge, and resumes support only after the recovery threshold
- Starts in `realistic` input mode by default, with optional feeder modes for manual simulation
- All messages include a unique `event_id`, `timestamp`, and `correlation_id` following the v1 message standard

## Project Structure

```
containers/battery/
├── src/
│   ├── battery_logic.py   # Battery state and behaviour logic
│   ├── main.py            # Entry point, simulation loop
│   ├── messages.py        # Message builders for battery.update and heartbeat
│   ├── power_client.py    # Power System JSON-RPC telemetry client
│   └── wsgi.py
├── ui/
│   └── index.html         # Battery dashboard backed by the Battery state API
├── tests/
├── config.yaml            # Configurable battery parameters
├── Dockerfile
├── requirements.txt
└── README.md
```

## Configuration

All parameters are set in `config.yaml`:

| Parameter | Default | Description |
|---|---|---|
| `initial_charge` | 0 | Starting charge level (kWh) |
| `max_charge` | 100 | Maximum battery capacity (kWh) |
| `charge_rate` | 20 | Amount charged per interval (kWh) |
| `discharge_rate` | 20 | Amount discharged per interval (kWh) |
| `support_power_kw` | 80 | Maximum discharge power advertised to Power System (kW) |
| `charge_protection_min_pct` | 20 | Charge level where realistic mode stops supplying Power and starts charging |
| `charge_recovery_pct` | 60 | Charge level where realistic mode leaves charge protection and can supply Power again |
| `input_mode` | realistic | Default Battery input mode: `realistic`, `standby`, `charging`, `discharging`, `low_charge`, or `empty` |
| `heartbeat_interval_seconds` | 2 | How often local Battery messages and simulation updates are published (seconds) |
| `source` | battery | Message source identifier |
| `power_integration.enabled` | true | Enable Power System JSON-RPC telemetry |
| `power_integration.url` | http://localhost:9003 | Base Power System URL; Ansible deployments render this from the Power System host and port |
| `power_integration.request_timeout_seconds` | 5 | HTTP timeout for telemetry sends |
| `power_integration.heartbeat_interval_seconds` | 2 | How often Battery sends `currentData` telemetry to Power System (seconds) |
| `power_integration.component_id` | battery0 | Power System component id to update |
| `power_integration.support_min_charge_pct` | 20 | Minimum charge required before support is advertised |

## How to Run

### Locally

1. Install dependencies:
```bash
pip install -r requirements.txt
```

2. Run the service:
```bash
cd containers/battery
python src/main.py
```

### Simulation UI

When running the compose stack or deployed service, verify the dashboard endpoint:
```bash
curl http://localhost:5000/
```

The dashboard reads Battery backend state through the same-origin `/api/v1/state` path. The nginx
UI container proxies `/api/` to the Battery backend on port `5001`, so browsers do not need direct
access to the backend port. Its input mode buttons call `POST /api/v1/input-mode`, so displayed
charge, status, mode, dispatch information, and history all come from the Battery service rather
than browser-side simulation.

### Power System currentData

When `power_integration.enabled` is true, the service sends JSON-RPC `currentData` updates on the configured Power telemetry interval. The Battery service loop can update more frequently than the Power telemetry heartbeat, and telemetry is still sent in feeder modes or when a `power0` channel read fails. Example payload:

```json
{
  "jsonrpc": "2.0",
  "id": "battery-telemetry-2026-05-10T04:00:01Z",
  "method": "currentData",
  "params": {
    "battery0/Status": "ONLINE",
    "battery0/OperatingState": "standby",
    "battery0/StateOfChargePct": 78.0,
    "battery0/AvailableDischargeKw": 80.0,
    "battery0/AvailableChargeKw": 5.0,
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

In `realistic` mode, Battery also reads `power0` channels with
`componentJsonApi.getChannels`. It consumes the protocol-defined `Mode`,
`DispatchRequestId`, `BatterySupportRequested`, `BatteryRequestedChargeKw`,
`BatteryRequestedDischargeKw`, and `BatteryDispatchAckState` outputs. When Power System reports
surplus primary power through `BatteryRequestedChargeKw`, Battery charges at `charge_rate` once per
configured heartbeat.

If Power System has a new dispatch request that targets `battery0`, Battery sends
`componentJsonApi.ackDispatch` with `ACCEPTED` when the current charge and discharge rate can
satisfy the requested discharge, sends updated telemetry, then acknowledges the request as
`APPLIED`. A dispatch in `PENDING`, `ACCEPTED`, or `APPLIED` state is treated as continuous supply,
so Battery keeps discharging on each Power telemetry interval until the request stops or charge
protection starts. Unsupported requests are acknowledged as `REJECTED`.

Because no dedicated charging component is modeled yet, realistic mode uses the Power System charge
request as its recharge command. At or below `charge_protection_min_pct`, Battery stops supplying Power, reports
`battery0/SupportAvailable` as `false`, reports `battery0/AvailableDischargeKw` as `0`, and waits
for `BatteryRequestedChargeKw` from surplus primary power. It does not supply Power again until
charge reaches `charge_recovery_pct`.
Power System connection failures are logged and skipped so the Battery container can keep running.

The UI displays live backend Battery state, charge history, event log, timestamp, event ID, heartbeat
sequence, and the latest Power dispatch status.

## Message Format

### battery.update
```json
{
  "schema_version": "1.0",
  "message_type": "battery.update",
  "source": "battery",
  "target": "power",
  "timestamp": "2026-04-29T09:59:52.855950+00:00",
  "event_id": "64c611dd-0c72-48f2-9234-ec9fd1a1bb8c",
  "correlation_id": null,
  "payload": {
    "status": "discharging",
    "charge_level": 70.0,
    "charge_unit": "%",
    "power_supplied": 10.0,
    "power_unit": "kW",
    "mode": "normal",
    "reason": "generation shortfall"
  }
}
```

### heartbeat
```json
{
  "schema_version": "1.0",
  "message_type": "heartbeat",
  "source": "battery",
  "target": "all",
  "timestamp": "2026-04-29T09:59:52.856247+00:00",
  "event_id": "9f5ca507-5988-44c6-8838-95db96b7e8e5",
  "correlation_id": null,
  "payload": {
    "status": "online",
    "sequence": 1
  }
}
```
