from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timezone
from threading import Event, Lock, Thread
from typing import Any

from .controller import SnapshotStore


def _utc_timestamp() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


class MockSubsystemFeeder:
    def __init__(
        self,
        store: SnapshotStore,
        presets: dict[str, dict[str, dict[str, Any]]],
        profiles: dict[str, list[str]],
        event_callback: Callable[..., None] | None = None,
    ) -> None:
        self._store = store
        self._presets = presets
        self._profiles = profiles
        self._event_callback = event_callback
        self._lock = Lock()
        self._stop_event: Event | None = None
        self._thread: Thread | None = None
        self._profile_id: str | None = None
        self._interval_s = 0.0
        self._last_scenario: str | None = None

    def start(self, profile_id: str, interval_s: float) -> str:
        if interval_s <= 0:
            msg = "Feeder interval must be greater than zero."
            raise ValueError(msg)

        sequence = self._profiles.get(profile_id)
        if sequence is None:
            msg = f"Unknown feeder profile: {profile_id}"
            raise ValueError(msg)

        self.stop()
        self._apply_scenario(sequence[0])

        stop_event = Event()
        thread = Thread(
            target=self._run,
            args=(stop_event, profile_id, interval_s),
            daemon=True,
            name="power-system-feeder",
        )

        with self._lock:
            self._stop_event = stop_event
            self._thread = thread
            self._profile_id = profile_id
            self._interval_s = interval_s
            self._last_scenario = sequence[0]

        thread.start()
        return sequence[0]

    def stop(self) -> None:
        with self._lock:
            stop_event = self._stop_event
            thread = self._thread
            self._stop_event = None
            self._thread = None
            self._profile_id = None
            self._interval_s = 0.0

        if stop_event is not None:
            stop_event.set()

        if thread is not None and thread.is_alive():
            thread.join(timeout=1.0)

    def status(self) -> dict[str, Any]:
        with self._lock:
            running = self._thread is not None and self._thread.is_alive()
            return {
                "running": running,
                "profile": self._profile_id,
                "interval_s": self._interval_s,
                "last_scenario": self._last_scenario,
                "available_profiles": sorted(self._profiles),
            }

    def _run(self, stop_event: Event, profile_id: str, interval_s: float) -> None:
        sequence = self._profiles[profile_id]
        index = 0

        while not stop_event.wait(interval_s):
            index = (index + 1) % len(sequence)
            scenario_id = sequence[index]
            self._apply_scenario(scenario_id)
            with self._lock:
                self._last_scenario = scenario_id

    def _apply_scenario(self, scenario_id: str) -> None:
        preset = self._presets[scenario_id]
        timestamp = _utc_timestamp()

        for component_id, channels in preset.items():
            payload = {
                "channels": {
                    **channels,
                    "LastUpdateTs": timestamp,
                }
            }
            self._store.update_component(component_id, payload)
            if self._event_callback is not None:
                self._event_callback(
                    origin="feeder",
                    action="scenarioHeartbeat",
                    component_id=component_id,
                    request_payload={
                        "scenario": scenario_id,
                        "component": component_id,
                        "channels": payload["channels"],
                    },
                    response_payload={
                        "message": "Feeder refreshed subsystem input.",
                        "scenario": scenario_id,
                        "component": component_id,
                    },
                    summary=f"Heartbeat feeder refreshed {component_id} using scenario '{scenario_id}'.",
                    merge_key=f"scenarioHeartbeat:{scenario_id}:{component_id}",
                )
