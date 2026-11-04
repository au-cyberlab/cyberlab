from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Lock
from typing import Any

_TABLE_TIMESTAMP_COLUMNS = {
    "communication_events": "timestamp",
    "system_log_entries": "time",
    "timedata_samples": "timestamp",
    "dispatch_ack_events": "timestamp",
    "alert_lifecycle_events": "timestamp",
}
_SELECT_LATEST_SQL = {
    "communication_events": """
        SELECT * FROM communication_events
        ORDER BY timestamp DESC, id DESC
        LIMIT ?
    """,
    "system_log_entries": """
        SELECT * FROM system_log_entries
        ORDER BY time DESC, id DESC
        LIMIT ?
    """,
    "timedata_samples": """
        SELECT * FROM timedata_samples
        ORDER BY timestamp DESC, id DESC
        LIMIT ?
    """,
    "dispatch_ack_events": """
        SELECT * FROM dispatch_ack_events
        ORDER BY timestamp DESC, id DESC
        LIMIT ?
    """,
    "alert_lifecycle_events": """
        SELECT * FROM alert_lifecycle_events
        ORDER BY timestamp DESC, id DESC
        LIMIT ?
    """,
}
_COUNT_SQL = {
    "communication_events": "SELECT COUNT(*) FROM communication_events",
    "system_log_entries": "SELECT COUNT(*) FROM system_log_entries",
    "timedata_samples": "SELECT COUNT(*) FROM timedata_samples",
    "dispatch_ack_events": "SELECT COUNT(*) FROM dispatch_ack_events",
    "alert_lifecycle_events": "SELECT COUNT(*) FROM alert_lifecycle_events",
}
_PRUNE_SQL = {
    "communication_events": """
        DELETE FROM communication_events
        WHERE id NOT IN (
            SELECT id FROM communication_events
            ORDER BY timestamp DESC, id DESC
            LIMIT ?
        )
    """,
    "system_log_entries": """
        DELETE FROM system_log_entries
        WHERE id NOT IN (
            SELECT id FROM system_log_entries
            ORDER BY time DESC, id DESC
            LIMIT ?
        )
    """,
    "timedata_samples": """
        DELETE FROM timedata_samples
        WHERE id NOT IN (
            SELECT id FROM timedata_samples
            ORDER BY timestamp DESC, id DESC
            LIMIT ?
        )
    """,
    "dispatch_ack_events": """
        DELETE FROM dispatch_ack_events
        WHERE id NOT IN (
            SELECT id FROM dispatch_ack_events
            ORDER BY timestamp DESC, id DESC
            LIMIT ?
        )
    """,
    "alert_lifecycle_events": """
        DELETE FROM alert_lifecycle_events
        WHERE id NOT IN (
            SELECT id FROM alert_lifecycle_events
            ORDER BY timestamp DESC, id DESC
            LIMIT ?
        )
    """,
}


def _json_dumps(payload: Any) -> str:
    return json.dumps(payload, separators=(",", ":"), sort_keys=True, default=str)


def _json_loads(payload: str | None) -> Any:
    if payload in {None, ""}:
        return None
    return json.loads(payload)


def _parse_iso8601(timestamp: str) -> datetime:
    parsed = datetime.fromisoformat(timestamp)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _to_iso8601(timestamp: datetime) -> str:
    return timestamp.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _round_metric(value: float) -> float:
    return round(value, 6)


def _timedata_channel_value(sample: dict[str, Any], channel_address: str) -> Any:
    component_id, channel_name = channel_address.split("/", maxsplit=1)
    if component_id == "power0":
        return sample["power"].get(channel_name)

    component_channels = sample["components"].get(component_id, {})
    return component_channels.get(channel_name)


def _normalise_table_retention(table: str, raw_max_rows: Any) -> int | None:
    if table not in _TABLE_TIMESTAMP_COLUMNS:
        msg = f"Unsupported history retention table: {table}"
        raise ValueError(msg)
    if raw_max_rows is None:
        return None
    if isinstance(raw_max_rows, bool):
        msg = f"Retention for {table} must be a positive integer."
        raise TypeError(msg)

    max_rows = int(raw_max_rows)
    if max_rows <= 0:
        msg = f"Retention for {table} must be a positive integer."
        raise ValueError(msg)
    return max_rows


class SQLiteHistorian:
    def __init__(
        self,
        path: str | Path,
        *,
        default_limit: int = 200,
        retention_max_rows: dict[str, Any] | int | None = None,
    ) -> None:
        self.path = Path(path)
        self.default_limit = max(default_limit, 1)
        self.retention_max_rows = self._normalise_retention(retention_max_rows)
        self._lock = Lock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialise()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path)
        connection.row_factory = sqlite3.Row
        return connection

    def _initialise(self) -> None:
        with self._lock, self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS communication_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_id INTEGER NOT NULL,
                    timestamp TEXT NOT NULL,
                    first_seen_ts TEXT NOT NULL,
                    last_seen_ts TEXT NOT NULL,
                    level TEXT NOT NULL,
                    category TEXT NOT NULL,
                    origin TEXT NOT NULL,
                    action TEXT NOT NULL,
                    component_id TEXT,
                    summary TEXT NOT NULL,
                    request_json TEXT,
                    response_json TEXT,
                    result TEXT NOT NULL,
                    repeat_count INTEGER NOT NULL,
                    correlation_id TEXT
                );

                CREATE INDEX IF NOT EXISTS idx_communication_events_timestamp
                    ON communication_events(timestamp);
                CREATE INDEX IF NOT EXISTS idx_communication_events_component
                    ON communication_events(component_id);

                CREATE TABLE IF NOT EXISTS system_log_entries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    entry_id INTEGER NOT NULL,
                    time TEXT NOT NULL,
                    level TEXT NOT NULL,
                    source TEXT NOT NULL,
                    message TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_system_log_entries_time
                    ON system_log_entries(time);

                CREATE TABLE IF NOT EXISTS timedata_samples (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    source TEXT NOT NULL,
                    trigger TEXT NOT NULL,
                    power_json TEXT NOT NULL,
                    components_json TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_timedata_samples_timestamp
                    ON timedata_samples(timestamp);

                CREATE TABLE IF NOT EXISTS dispatch_ack_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    component_id TEXT NOT NULL,
                    dispatch_request_id TEXT NOT NULL,
                    ack_status TEXT NOT NULL,
                    aggregate_ack_state TEXT NOT NULL,
                    channels_json TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_dispatch_ack_events_timestamp
                    ON dispatch_ack_events(timestamp);
                CREATE INDEX IF NOT EXISTS idx_dispatch_ack_events_request
                    ON dispatch_ack_events(dispatch_request_id);

                CREATE TABLE IF NOT EXISTS alert_lifecycle_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    alert_id TEXT NOT NULL,
                    code TEXT NOT NULL,
                    level TEXT NOT NULL,
                    component_id TEXT,
                    message TEXT NOT NULL,
                    status TEXT NOT NULL,
                    ack_state TEXT NOT NULL,
                    acknowledged_by TEXT,
                    acknowledged_ts TEXT,
                    cleared_ts TEXT,
                    details_json TEXT NOT NULL,
                    alert_json TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_alert_lifecycle_events_timestamp
                    ON alert_lifecycle_events(timestamp);
                CREATE INDEX IF NOT EXISTS idx_alert_lifecycle_events_alert_id
                    ON alert_lifecycle_events(alert_id);
                """
            )
            self._prune_all(connection)

    def record_communication_event(self, event: dict[str, Any]) -> None:
        with self._lock, self._connect() as connection:
            connection.execute(
                """
                INSERT INTO communication_events (
                    event_id, timestamp, first_seen_ts, last_seen_ts, level, category,
                    origin, action, component_id, summary, request_json, response_json,
                    result, repeat_count, correlation_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    int(event["id"]),
                    str(event["timestamp"]),
                    str(event["firstSeenTs"]),
                    str(event["lastSeenTs"]),
                    str(event["level"]),
                    str(event["category"]),
                    str(event["origin"]),
                    str(event["action"]),
                    event.get("componentId"),
                    str(event["summary"]),
                    _json_dumps(event.get("request")),
                    _json_dumps(event.get("response")),
                    str(event["result"]),
                    int(event["repeatCount"]),
                    event.get("correlationId"),
                ),
            )
            self._prune_table(connection, "communication_events")

    def record_system_log_entry(self, entry: dict[str, Any]) -> None:
        with self._lock, self._connect() as connection:
            connection.execute(
                """
                INSERT INTO system_log_entries (entry_id, time, level, source, message)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    int(entry["id"]),
                    str(entry["time"]),
                    str(entry["level"]),
                    str(entry["source"]),
                    str(entry["message"]),
                ),
            )
            self._prune_table(connection, "system_log_entries")

    def record_timedata_sample(self, sample: dict[str, Any]) -> None:
        with self._lock, self._connect() as connection:
            connection.execute(
                """
                INSERT INTO timedata_samples (
                    timestamp, source, trigger, power_json, components_json
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (
                    str(sample["timestamp"]),
                    str(sample["source"]),
                    str(sample["trigger"]),
                    _json_dumps(sample["power"]),
                    _json_dumps(sample["components"]),
                ),
            )
            self._prune_table(connection, "timedata_samples")

    def record_dispatch_ack_event(self, event: dict[str, Any]) -> None:
        with self._lock, self._connect() as connection:
            connection.execute(
                """
                INSERT INTO dispatch_ack_events (
                    timestamp, component_id, dispatch_request_id, ack_status,
                    aggregate_ack_state, channels_json
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    str(event["timestamp"]),
                    str(event["componentId"]),
                    str(event["dispatchRequestId"]),
                    str(event["ackStatus"]),
                    str(event["aggregateAckState"]),
                    _json_dumps(event["channels"]),
                ),
            )
            self._prune_table(connection, "dispatch_ack_events")

    def record_alert_lifecycle_event(self, event: dict[str, Any]) -> None:
        alert = event["alert"]
        with self._lock, self._connect() as connection:
            connection.execute(
                """
                INSERT INTO alert_lifecycle_events (
                    timestamp, event_type, alert_id, code, level, component_id,
                    message, status, ack_state, acknowledged_by, acknowledged_ts,
                    cleared_ts, details_json, alert_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(event["timestamp"]),
                    str(event["eventType"]),
                    str(alert["id"]),
                    str(alert["code"]),
                    str(alert["level"]),
                    alert.get("componentId"),
                    str(alert["message"]),
                    str(alert["status"]),
                    str(alert["ackState"]),
                    alert.get("acknowledgedBy"),
                    alert.get("acknowledgedTs"),
                    alert.get("clearedTs"),
                    _json_dumps(alert["details"]),
                    _json_dumps(alert),
                ),
            )
            self._prune_table(connection, "alert_lifecycle_events")

    def communication_events(self, *, limit: int | None = None) -> list[dict[str, Any]]:
        rows = self._select_latest("communication_events", limit=limit)
        return [
            {
                "id": row["event_id"],
                "timestamp": row["timestamp"],
                "firstSeenTs": row["first_seen_ts"],
                "lastSeenTs": row["last_seen_ts"],
                "level": row["level"],
                "category": row["category"],
                "origin": row["origin"],
                "action": row["action"],
                "componentId": row["component_id"],
                "summary": row["summary"],
                "request": _json_loads(row["request_json"]),
                "response": _json_loads(row["response_json"]),
                "result": row["result"],
                "repeatCount": row["repeat_count"],
                "correlationId": row["correlation_id"],
            }
            for row in rows
        ]

    def system_log_entries(self, *, limit: int | None = None) -> list[dict[str, Any]]:
        rows = self._select_latest("system_log_entries", timestamp_column="time", limit=limit)
        return [
            {
                "id": row["entry_id"],
                "time": row["time"],
                "level": row["level"],
                "source": row["source"],
                "message": row["message"],
            }
            for row in rows
        ]

    def timedata_samples(self, *, limit: int | None = None) -> list[dict[str, Any]]:
        rows = self._select_latest("timedata_samples", limit=limit)
        samples = [
            {
                "timestamp": row["timestamp"],
                "source": row["source"],
                "trigger": row["trigger"],
                "power": _json_loads(row["power_json"]),
                "components": _json_loads(row["components_json"]),
            }
            for row in rows
        ]
        return list(reversed(samples))

    def dispatch_ack_events(self, *, limit: int | None = None) -> list[dict[str, Any]]:
        rows = self._select_latest("dispatch_ack_events", limit=limit)
        return [
            {
                "id": row["id"],
                "timestamp": row["timestamp"],
                "componentId": row["component_id"],
                "dispatchRequestId": row["dispatch_request_id"],
                "ackStatus": row["ack_status"],
                "aggregateAckState": row["aggregate_ack_state"],
                "channels": _json_loads(row["channels_json"]),
            }
            for row in rows
        ]

    def alert_lifecycle_events(self, *, limit: int | None = None) -> list[dict[str, Any]]:
        rows = self._select_latest("alert_lifecycle_events", limit=limit)
        return [
            {
                "id": row["id"],
                "timestamp": row["timestamp"],
                "eventType": row["event_type"],
                "alertId": row["alert_id"],
                "code": row["code"],
                "level": row["level"],
                "componentId": row["component_id"],
                "message": row["message"],
                "status": row["status"],
                "ackState": row["ack_state"],
                "acknowledgedBy": row["acknowledged_by"],
                "acknowledgedTs": row["acknowledged_ts"],
                "clearedTs": row["cleared_ts"],
                "details": _json_loads(row["details_json"]),
                "alert": _json_loads(row["alert_json"]),
            }
            for row in rows
        ]

    def timedata_aggregates(
        self,
        *,
        channels: list[str],
        bucket_ms: int,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        if not channels:
            msg = "At least one channel is required."
            raise ValueError(msg)
        if bucket_ms <= 0:
            msg = "bucketMs must be a positive integer."
            raise ValueError(msg)

        buckets: dict[int, dict[str, Any]] = {}
        for sample in self.timedata_samples(limit=limit):
            timestamp = _parse_iso8601(str(sample["timestamp"]))
            timestamp_ms = int(timestamp.timestamp() * 1000)
            bucket_start_ms = timestamp_ms - (timestamp_ms % bucket_ms)
            bucket_start = datetime.fromtimestamp(bucket_start_ms / 1000, UTC)
            bucket = buckets.setdefault(
                bucket_start_ms,
                {
                    "bucketStart": _to_iso8601(bucket_start),
                    "bucketEnd": _to_iso8601(
                        bucket_start + timedelta(milliseconds=bucket_ms)
                    ),
                    "sampleCount": 0,
                    "channels": {},
                },
            )
            bucket["sampleCount"] += 1

            for channel_address in channels:
                value = _timedata_channel_value(sample, channel_address)
                if isinstance(value, bool) or not isinstance(value, int | float):
                    continue

                numeric_value = float(value)
                channel_stats = bucket["channels"].setdefault(
                    channel_address,
                    {
                        "sampleCount": 0,
                        "_sum": 0.0,
                        "min": numeric_value,
                        "max": numeric_value,
                        "last": numeric_value,
                    },
                )
                channel_stats["sampleCount"] += 1
                channel_stats["_sum"] += numeric_value
                channel_stats["min"] = min(channel_stats["min"], numeric_value)
                channel_stats["max"] = max(channel_stats["max"], numeric_value)
                channel_stats["last"] = numeric_value

        return [
            self._aggregate_bucket_payload(bucket)
            for _, bucket in sorted(buckets.items())
        ]

    def prune(self) -> dict[str, int]:
        with self._lock, self._connect() as connection:
            return self._prune_all(connection)

    def summary(self) -> dict[str, Any]:
        with self._lock, self._connect() as connection:
            return {
                "enabled": True,
                "path": str(self.path),
                "retentionMaxRows": dict(self.retention_max_rows),
                "communicationEventCount": self._count(connection, "communication_events"),
                "systemLogCount": self._count(connection, "system_log_entries"),
                "timedataSampleCount": self._count(connection, "timedata_samples"),
                "dispatchAckEventCount": self._count(connection, "dispatch_ack_events"),
                "alertLifecycleEventCount": self._count(connection, "alert_lifecycle_events"),
            }

    def _select_latest(
        self,
        table: str,
        *,
        timestamp_column: str = "timestamp",
        limit: int | None = None,
    ) -> list[sqlite3.Row]:
        if _TABLE_TIMESTAMP_COLUMNS.get(table) != timestamp_column:
            msg = f"Unsupported history table: {table}"
            raise ValueError(msg)

        query_limit = max(limit or self.default_limit, 1)
        with self._lock, self._connect() as connection:
            cursor = connection.execute(
                _SELECT_LATEST_SQL[table],
                (query_limit,),
            )
            return list(cursor.fetchall())

    def _count(self, connection: sqlite3.Connection, table: str) -> int:
        if table not in _TABLE_TIMESTAMP_COLUMNS:
            msg = f"Unsupported history table: {table}"
            raise ValueError(msg)
        cursor = connection.execute(_COUNT_SQL[table])
        return int(cursor.fetchone()[0])

    def _prune_all(self, connection: sqlite3.Connection) -> dict[str, int]:
        return {
            table: self._prune_table(connection, table)
            for table in sorted(self.retention_max_rows)
        }

    def _prune_table(self, connection: sqlite3.Connection, table: str) -> int:
        max_rows = self.retention_max_rows.get(table)
        if max_rows is None:
            return 0
        cursor = connection.execute(_PRUNE_SQL[table], (max_rows,))
        return max(cursor.rowcount, 0)

    @staticmethod
    def _aggregate_bucket_payload(bucket: dict[str, Any]) -> dict[str, Any]:
        channels: dict[str, Any] = {}
        for channel_address, stats in sorted(bucket["channels"].items()):
            sample_count = int(stats["sampleCount"])
            if sample_count == 0:
                continue

            channels[channel_address] = {
                "sampleCount": sample_count,
                "avg": _round_metric(stats["_sum"] / sample_count),
                "min": _round_metric(stats["min"]),
                "max": _round_metric(stats["max"]),
                "last": _round_metric(stats["last"]),
            }

        return {
            "bucketStart": bucket["bucketStart"],
            "bucketEnd": bucket["bucketEnd"],
            "sampleCount": bucket["sampleCount"],
            "channels": channels,
        }

    @staticmethod
    def _normalise_retention(
        retention_max_rows: dict[str, Any] | int | None,
    ) -> dict[str, int]:
        if retention_max_rows is None:
            return {}

        if isinstance(retention_max_rows, bool):
            msg = "History retention must be a positive integer or table map."
            raise TypeError(msg)

        if isinstance(retention_max_rows, int):
            if retention_max_rows <= 0:
                msg = "History retention must be a positive integer."
                raise ValueError(msg)
            return dict.fromkeys(_TABLE_TIMESTAMP_COLUMNS, retention_max_rows)

        if not isinstance(retention_max_rows, dict):
            msg = "History retention must be a positive integer or table map."
            raise TypeError(msg)

        retention: dict[str, int] = {}
        for table, raw_max_rows in retention_max_rows.items():
            max_rows = _normalise_table_retention(str(table), raw_max_rows)
            if max_rows is not None:
                retention[str(table)] = max_rows
        return retention
