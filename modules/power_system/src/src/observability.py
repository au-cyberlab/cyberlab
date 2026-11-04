from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime
from threading import Lock
from typing import TYPE_CHECKING, Any

from .models import PowerState, SystemSnapshot, parse_timestamp, to_iso8601, utc_now

if TYPE_CHECKING:
    from .storage import SQLiteHistorian


def _normalize_level(level: str) -> str:
    normalized = level.upper()
    if normalized not in {"INFO", "WARN", "ERROR"}:
        return "INFO"
    return normalized


def _infer_category(action: str, origin: str) -> str:
    if "." in action:
        return action.split(".", maxsplit=1)[0]
    if origin:
        return origin
    return action


def _infer_result(
    *,
    action: str,
    response_payload: Any,
    summary: str,
) -> str:
    if isinstance(response_payload, dict) and "error" in response_payload:
        return "error"

    lowered_summary = summary.lower()
    if "reject" in lowered_summary or "error" in lowered_summary:
        return "error"

    if action == "power.modeTransition":
        return "transition"

    return "ok"


def _infer_correlation_id(request_payload: Any) -> str | None:
    if not isinstance(request_payload, dict):
        return None

    request_id = request_payload.get("id")
    if request_id is None:
        return None

    return str(request_id)


@dataclass(slots=True)
class CommunicationEvent:
    id: int
    first_seen_ts: str
    last_seen_ts: str
    level: str
    category: str
    origin: str
    action: str
    component_id: str | None
    summary: str
    request_payload: Any
    response_payload: Any
    result: str
    repeat_count: int = 1
    correlation_id: str | None = None
    merge_key: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "timestamp": self.last_seen_ts,
            "firstSeenTs": self.first_seen_ts,
            "lastSeenTs": self.last_seen_ts,
            "level": self.level,
            "category": self.category,
            "origin": self.origin,
            "action": self.action,
            "componentId": self.component_id,
            "summary": self.summary,
            "request": deepcopy(self.request_payload),
            "response": deepcopy(self.response_payload),
            "result": self.result,
            "repeatCount": self.repeat_count,
            "correlationId": self.correlation_id,
        }


@dataclass(slots=True)
class SystemLogEntry:
    id: int
    time: str
    level: str
    source: str
    message: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "time": self.time,
            "level": self.level,
            "source": self.source,
            "message": self.message,
        }


@dataclass(slots=True)
class TimedataSample:
    timestamp: str
    source: str
    trigger: str
    power: dict[str, Any]
    components: dict[str, dict[str, Any]]

    def to_dict(self) -> dict[str, Any]:
        return {
            "timestamp": self.timestamp,
            "source": self.source,
            "trigger": self.trigger,
            "power": deepcopy(self.power),
            "components": deepcopy(self.components),
        }


@dataclass(slots=True)
class ActiveAlert:
    key: str
    code: str
    level: str
    component_id: str | None
    message: str
    details: dict[str, Any]
    first_seen_ts: str
    last_seen_ts: str
    repeat_count: int = 1
    ack_state: str = "UNACKNOWLEDGED"
    acknowledged_by: str | None = None
    acknowledged_ts: str | None = None
    acknowledgement_note: str | None = None

    def to_dict(
        self,
        *,
        status: str = "ACTIVE",
        cleared_ts: str | None = None,
    ) -> dict[str, Any]:
        return {
            "id": self.key,
            "code": self.code,
            "level": self.level,
            "componentId": self.component_id,
            "message": self.message,
            "details": deepcopy(self.details),
            "status": status,
            "ackState": self.ack_state,
            "acknowledged": self.ack_state == "ACKNOWLEDGED",
            "acknowledgedBy": self.acknowledged_by,
            "acknowledgedTs": self.acknowledged_ts,
            "acknowledgementNote": self.acknowledgement_note,
            "clearedTs": cleared_ts,
            "firstSeenTs": self.first_seen_ts,
            "lastSeenTs": self.last_seen_ts,
            "repeatCount": self.repeat_count,
        }


class CommunicationEventStore:
    def __init__(self, limit: int, historian: SQLiteHistorian | None = None) -> None:
        self._entries: list[CommunicationEvent] = []
        self._limit = max(limit, 1)
        self._lock = Lock()
        self._next_id = 1
        self._historian = historian

    def record(
        self,
        *,
        origin: str,
        action: str,
        request_payload: Any,
        response_payload: Any,
        component_id: str | None = None,
        summary: str = "",
        merge_key: str | None = None,
        category: str | None = None,
        level: str | None = None,
        result: str | None = None,
        correlation_id: str | None = None,
    ) -> None:
        timestamp = to_iso8601(utc_now())
        inferred_result = result or _infer_result(
            action=action,
            response_payload=response_payload,
            summary=summary,
        )
        inferred_level = level or {
            "error": "ERROR",
            "transition": "WARN",
        }.get(inferred_result, "INFO")

        with self._lock:
            entry = CommunicationEvent(
                id=self._next_id,
                first_seen_ts=timestamp,
                last_seen_ts=timestamp,
                level=_normalize_level(inferred_level),
                category=category or _infer_category(action, origin),
                origin=origin,
                action=action,
                component_id=component_id,
                summary=summary,
                request_payload=deepcopy(request_payload),
                response_payload=deepcopy(response_payload),
                result=inferred_result,
                correlation_id=correlation_id or _infer_correlation_id(request_payload),
                merge_key=merge_key,
            )
            if merge_key is not None:
                for index, existing_entry in enumerate(self._entries):
                    if existing_entry.merge_key != merge_key:
                        continue

                    latest = self._entries.pop(index)
                    latest.last_seen_ts = entry.last_seen_ts
                    latest.request_payload = entry.request_payload
                    latest.response_payload = entry.response_payload
                    latest.level = entry.level
                    latest.category = entry.category
                    latest.result = entry.result
                    latest.repeat_count += 1
                    if summary:
                        latest.summary = summary
                    if component_id is not None:
                        latest.component_id = component_id
                    if correlation_id is not None:
                        latest.correlation_id = correlation_id
                    self._entries.insert(0, latest)
                    del self._entries[self._limit :]
                    if self._historian is not None:
                        self._historian.record_communication_event(latest.to_dict())
                    return

            self._entries.insert(0, entry)
            self._next_id += 1
            del self._entries[self._limit :]
            if self._historian is not None:
                self._historian.record_communication_event(entry.to_dict())

    def entries(self) -> list[dict[str, Any]]:
        with self._lock:
            return [entry.to_dict() for entry in self._entries]

    def clear(self) -> int:
        with self._lock:
            cleared = len(self._entries)
            self._entries.clear()
            return cleared


class SystemLogStore:
    def __init__(self, limit: int, historian: SQLiteHistorian | None = None) -> None:
        self._entries: list[SystemLogEntry] = []
        self._limit = max(limit, 1)
        self._lock = Lock()
        self._next_id = 1
        self._historian = historian

    def record(
        self,
        *,
        level: str,
        source: str,
        message: str,
    ) -> None:
        with self._lock:
            entry = SystemLogEntry(
                id=self._next_id,
                time=to_iso8601(utc_now()),
                level=_normalize_level(level),
                source=source,
                message=message,
            )
            self._entries.insert(0, entry)
            self._next_id += 1
            del self._entries[self._limit :]
            if self._historian is not None:
                self._historian.record_system_log_entry(entry.to_dict())

    def entries(self) -> list[dict[str, Any]]:
        with self._lock:
            return [entry.to_dict() for entry in self._entries]

    def clear(self) -> int:
        with self._lock:
            cleared = len(self._entries)
            self._entries.clear()
            return cleared


class TimedataStore:
    def __init__(self, limit: int, historian: SQLiteHistorian | None = None) -> None:
        self._entries: list[TimedataSample] = []
        self._limit = max(limit, 1)
        self._lock = Lock()
        self._historian = historian

    def record(
        self,
        *,
        source: str,
        trigger: str,
        snapshot: SystemSnapshot,
        power_state: PowerState,
    ) -> None:
        entry = TimedataSample(
            timestamp=to_iso8601(snapshot.captured_at),
            source=source,
            trigger=trigger,
            power=power_state.to_channels(),
            components={
                "water0": snapshot.water.to_channels(),
                "gas0": snapshot.gas.to_channels(),
                "battery0": snapshot.battery.to_channels(),
            },
        )
        with self._lock:
            self._entries.append(entry)
            if len(self._entries) > self._limit:
                del self._entries[: len(self._entries) - self._limit]
            if self._historian is not None:
                self._historian.record_timedata_sample(entry.to_dict())

    def entries(self, *, since: datetime | None = None) -> list[dict[str, Any]]:
        with self._lock:
            entries = self._entries
            if since is not None:
                entries = [entry for entry in entries if parse_timestamp(entry.timestamp) >= since]
            return [entry.to_dict() for entry in entries]

    def latest(self) -> dict[str, Any] | None:
        with self._lock:
            if not self._entries:
                return None
            return self._entries[-1].to_dict()

    def count(self) -> int:
        with self._lock:
            return len(self._entries)

    def clear(self) -> int:
        with self._lock:
            cleared = len(self._entries)
            self._entries.clear()
            return cleared


class ActiveAlertStore:
    def __init__(self, historian: SQLiteHistorian | None = None) -> None:
        self._entries: dict[str, ActiveAlert] = {}
        self._lock = Lock()
        self._historian = historian

    def sync(
        self,
        *,
        observed_at: str,
        alerts: list[dict[str, Any]],
    ) -> dict[str, list[dict[str, Any]]]:
        raised: list[dict[str, Any]] = []
        cleared: list[dict[str, Any]] = []

        with self._lock:
            desired_keys = set()
            for alert_payload in alerts:
                code = str(alert_payload["code"])
                component_id = alert_payload.get("componentId")
                key = str(alert_payload.get("id") or f"{code}:{component_id or 'system'}")
                desired_keys.add(key)

                existing = self._entries.get(key)
                if existing is None:
                    entry = ActiveAlert(
                        key=key,
                        code=code,
                        level=_normalize_level(str(alert_payload["level"])),
                        component_id=component_id if isinstance(component_id, str) else None,
                        message=str(alert_payload["message"]),
                        details=deepcopy(alert_payload.get("details", {})),
                        first_seen_ts=observed_at,
                        last_seen_ts=observed_at,
                    )
                    self._entries[key] = entry
                    raised_alert = entry.to_dict()
                    raised.append(raised_alert)
                    self._record_lifecycle_event(
                        event_type="RAISED",
                        timestamp=observed_at,
                        alert=raised_alert,
                    )
                    continue

                existing.level = _normalize_level(str(alert_payload["level"]))
                existing.component_id = component_id if isinstance(component_id, str) else None
                existing.message = str(alert_payload["message"])
                existing.details = deepcopy(alert_payload.get("details", {}))
                existing.last_seen_ts = observed_at
                existing.repeat_count += 1

            cleared_keys = [key for key in self._entries if key not in desired_keys]
            for key in cleared_keys:
                cleared_alert = self._entries.pop(key).to_dict(
                    status="CLEARED",
                    cleared_ts=observed_at,
                )
                cleared.append(cleared_alert)
                self._record_lifecycle_event(
                    event_type="CLEARED",
                    timestamp=observed_at,
                    alert=cleared_alert,
                )

        return {
            "raised": raised,
            "cleared": cleared,
        }

    def acknowledge(
        self,
        *,
        alert_id: str,
        acknowledged_by: str,
        note: str | None = None,
    ) -> dict[str, Any]:
        acknowledged_ts = to_iso8601(utc_now())
        with self._lock:
            alert = self._entries.get(alert_id)
            if alert is None:
                msg = f"Unknown active alert: {alert_id}"
                raise ValueError(msg)

            alert.ack_state = "ACKNOWLEDGED"
            alert.acknowledged_by = acknowledged_by
            alert.acknowledged_ts = acknowledged_ts
            alert.acknowledgement_note = note
            acknowledged_alert = alert.to_dict()
            self._record_lifecycle_event(
                event_type="ACKNOWLEDGED",
                timestamp=acknowledged_ts,
                alert=acknowledged_alert,
            )
            return acknowledged_alert

    def entries(self) -> list[dict[str, Any]]:
        severity_order = {
            "ERROR": 0,
            "WARN": 1,
            "INFO": 2,
        }

        with self._lock:
            entries = [entry.to_dict() for entry in self._entries.values()]

        return sorted(
            entries,
            key=lambda entry: (
                severity_order.get(str(entry["level"]).upper(), 9),
                str(entry["firstSeenTs"]),
                str(entry["id"]),
            ),
        )

    def summary(self) -> dict[str, Any]:
        by_level: dict[str, int] = {}
        by_code: dict[str, int] = {}
        by_ack_state: dict[str, int] = {}
        for entry in self.entries():
            level = str(entry["level"]).upper()
            code = str(entry["code"])
            ack_state = str(entry["ackState"])
            by_level[level] = by_level.get(level, 0) + 1
            by_code[code] = by_code.get(code, 0) + 1
            by_ack_state[ack_state] = by_ack_state.get(ack_state, 0) + 1
        return {
            "count": sum(by_level.values()),
            "byLevel": by_level,
            "byCode": by_code,
            "byAckState": by_ack_state,
        }

    def _record_lifecycle_event(
        self,
        *,
        event_type: str,
        timestamp: str,
        alert: dict[str, Any],
    ) -> None:
        if self._historian is None:
            return
        self._historian.record_alert_lifecycle_event(
            {
                "timestamp": timestamp,
                "eventType": event_type,
                "alert": alert,
            }
        )
