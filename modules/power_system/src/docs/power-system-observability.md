# Power System Observability

## 1. Purpose

This document describes the current observability model for the standalone `power_system`
prototype.

The goal is to stay lightweight while still making the controller easy to inspect during:

- subsystem integration
- operator demo flows
- scenario playback
- failure analysis and debugging

## 2. Current Observability Layers

The prototype currently keeps five small observability layers separate, including an optional
SQLite historian for process-restart persistence.

### 2.1 Communication Event Log

The communication event log captures operator-facing request and response activity.

It is used for:

- REST input submissions
- JSON-RPC requests and responses
- input mode changes, including fixed feeder start/stop actions
- scenario application
- manual cycle triggers
- controller mode transition events

Each event carries a small structured envelope that can include:

- `timestamp`
- `origin`
- `action`
- `componentId`
- `level`
- `category`
- `result`
- `correlationId`
- `repeatCount`
- `request`
- `response`

This is the closest layer to the old "exchange log", but it is now treated as a proper
communication event stream rather than a catch-all log.

### 2.2 System Runtime Log

The system runtime log is intentionally thinner than the communication event log.

It records simple runtime messages in the shape:

- `time`
- `level`
- `source`
- `message`

This is useful for scheduler errors, service startup, and controller/runtime notices that do
not belong in a request/response audit trail.

### 2.3 Active Alerts

The prototype now exposes a lightweight active-alert layer derived from the latest controller
cycle.

This layer is intentionally small and currently focuses on:

- `INPUT_TIMEOUT`
- `SUBSYSTEM_FAULT`
- `OUTAGE`
- `BATTERY_SUPPORT_ACTIVE`

Alerts are synchronized on each controller cycle and represent the current active state.
Each active alert also carries lifecycle fields:

- `ackState`
- `acknowledged`
- `acknowledgedBy`
- `acknowledgedTs`
- `acknowledgementNote`
- `clearedTs`

When alerts are raised, acknowledged, or cleared, concise transition messages are also written
into the system runtime log. If SQLite history is enabled, the lifecycle event is persisted.

### 2.4 Timedata

Timedata stores a rolling in-memory buffer of controller-cycle samples. The prototype keeps
enough samples for roughly one day at the default one-second controller interval.

Each sample records:

- sample `timestamp`
- `source`
- `trigger`
- `power0` channels
- the latest subsystem component channels

The dashboard trend cards now read from this backend timedata buffer rather than from
browser-only temporary arrays.

### 2.5 SQLite Historian

When `history_storage_path` is configured, the service writes a persistent SQLite audit trail for:

- communication events
- system runtime log entries
- timedata samples
- dispatch acknowledgement events
- alert lifecycle events

This is intentionally lighter than a full SCADA historian. It gives integration teams a durable
record of what messages arrived, what the coordinator calculated, and which subsystems
acknowledged dispatch requests. It also gives operators a durable record of alert raised,
acknowledged, and cleared transitions.

The historian now has a simple operating policy:

- `history_retention_max_rows` can cap each table to the most recent rows
- `GET /api/v1/history/timedata/aggregate` groups numeric timedata channels into `bucketMs`
  windows and returns `avg`, `min`, `max`, and `last`
- aggregation accepts repeated `channel=<component>/<channel>` parameters or a comma-separated
  `channels=` list

## 3. Current Observability Endpoints

The current prototype exposes the following observability surfaces:

- `GET /dashboard`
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

`/api/v1/health` also returns lightweight observability counters so tests and operators can
quickly confirm whether communication events, runtime messages, and timedata samples are being
recorded. When history storage is enabled, it also returns persistent historian counters.

## 4. Dashboard Pattern Mapping

The dashboard follows the same separation as the backend observability model: live values,
alerts, event logs, system messages, and history are visible as related but distinct surfaces.

| CyberLab UI area | OpenEMS reference pattern | Current status |
| --- | --- | --- |
| `Active Alerts` | status banner and operator status cards | live severity banner and alert acknowledgement controls |
| `System Runtime Log` | System Log page | search, level filter, and source filter |
| `Communication Event Log` | structured log filtering pattern | expandable request and response payloads |
| `Realtime Trends` | History chart and timedata pattern | live buffer plus SQLite aggregate history for long windows |
| `Live Channel Values` | `subscribeChannels` currentData stream | dashboard values update through SSE with REST fallback |
| Subsystem cards | Flat widget summary cards | compact Water, Gas, Battery, Power, and input mode cards |

The Battery subsystem card derives a `RECHARGING` display badge when Battery telemetry is
`ONLINE` but `SupportAvailable` is `false` and `AvailableDischargeKw` is zero. This is a dashboard
presentation state only; the protocol-level `battery0/Status` enum remains `ONLINE`, `DEGRADED`,
or `OFFLINE`.

The next useful dashboard refinements are channel selectors for history charts, incident-window
export, and a small live-stream status indicator if SSE visibility becomes important.

## 5. Reference Alignment

### 5.1 OpenEMS

OpenEMS remains the primary observability reference.

The current prototype follows OpenEMS most closely in one design choice: splitting runtime
visibility into different concerns rather than collapsing everything into one UI log.

The main ideas we borrow are:

- communication contracts should stay structured
- current values and historical samples are different things
- operator logs and backend runtime messages should not be the same stream

In the current prototype this becomes:

- communication event log
- active alerts
- system runtime log
- timedata
- SQLite historian

This is not a full OpenEMS historian or alerting stack, but it keeps the same shape and now
persists the most important integration audit trails beyond process restarts.

### 5.2 OpenPLC v4

Reference note: this section reflects the official OpenPLC project state checked on
`2026-04-23`.

OpenPLC v4 is useful mainly as a runtime-shape reference, not as a direct observability model.

The most important current signals are:

- the v4 runtime is being positioned as a background runtime rather than a browser-first
  runtime
- the v4 runtime intentionally does not expose the old v3-style web interface
- Modbus server enablement is now an explicit runtime capability rather than something hidden
  inside a built-in web dashboard
- the project direction is toward a cleaner industrial foundation rather than v3's older
  "hacky" conveniences such as special registers

For `power_system`, the useful takeaways are:

- keep the controller runtime separate from the operator UI
- make protocol surfaces explicit
- avoid tying observability to one monolithic runtime webserver

The less useful takeaway for us is removing browser visibility entirely. For CyberLab, a local
dashboard is still valuable because operator review and replay are part of the point.

## 6. Current Limits

The current observability stack is still intentionally lightweight:

- the live dashboard buffers are still in-memory
- SQLite storage is still a local embedded historian, not a clustered backend historian
- active alert lifecycle is persisted only when SQLite history is enabled
- dashboard live channel values use SSE, while events and history still poll REST surfaces

## 7. Next Improvements

The most valuable next steps are:

1. Add optional channel selectors to the history chart.
2. Add export/report endpoints for incident windows.
3. Add configurable alert severity rules if scenario needs diverge.
4. Add a dashboard transport status indicator if SSE visibility becomes useful.

## 8. External References

- OpenEMS Docs: https://github.com/OpenEMS/openems/blob/696dd0903f9e103adb4b280ab93a22442763fb73/doc/modules/ROOT/pages/component-communication/index.adoc
- OpenEMS Timedata: https://github.com/OpenEMS/openems/blob/696dd0903f9e103adb4b280ab93a22442763fb73/doc/modules/ROOT/pages/backend/timedata.adoc
- OpenEMS System Log UI: https://github.com/OpenEMS/openems/blob/696dd0903f9e103adb4b280ab93a22442763fb73/ui/src/app/edge/settings/systemlog/systemlog.component.ts
- OpenEMS Live View layout: https://github.com/OpenEMS/openems/blob/696dd0903f9e103adb4b280ab93a22442763fb73/ui/src/app/edge/live/live.component.html
- OpenEMS History View layout: https://github.com/OpenEMS/openems/blob/696dd0903f9e103adb4b280ab93a22442763fb73/ui/src/app/edge/history/history.component.html
- OpenEMS FlatWidget docs: https://github.com/OpenEMS/openems/blob/696dd0903f9e103adb4b280ab93a22442763fb73/doc/modules/ROOT/pages/ui/implementing-a-widget/components/flat.adoc
- OpenEMS Modal docs: https://github.com/OpenEMS/openems/blob/696dd0903f9e103adb4b280ab93a22442763fb73/doc/modules/ROOT/pages/ui/implementing-a-widget/components/modal.adoc
- OpenEMS Chart docs: https://github.com/OpenEMS/openems/blob/696dd0903f9e103adb4b280ab93a22442763fb73/doc/modules/ROOT/pages/ui/implementing-a-widget/components/chart.adoc
- OpenEMS SoH Status Banner: https://github.com/OpenEMS/openems/blob/696dd0903f9e103adb4b280ab93a22442763fb73/ui/src/app/edge/live/common/soh/components/soh-status-banner/soh-status-banner.html
- OpenPLC current docs landing page: https://autonomylogic.com/docs
- OpenPLC Editor v4 beta announcement: https://openplc.discussion.community/post/openplc-editor-v4-0-0-beta-released-13545710
- OpenPLC Runtime v4 forum thread: https://openplc.discussion.community/post/openplc-runtime-v4-13764158
- OpenPLC Runtime v4 for Windows announcement: https://openplc.discussion.community/post/runtime-v4-for-windows-13767645
