"""Small in-memory event and trend recorder used by the dashboard."""

from __future__ import annotations

import json
import os
from collections import deque
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path


@dataclass(frozen=True)
class Event:
    timestamp: str
    level: str
    message: str


@dataclass(frozen=True)
class AlarmHistoryEntry:
    recorded_at: str
    program_time: str
    program_time_s: float
    event_type: str
    signal_name: str
    display_name: str
    state: str
    reason: str


class EventLog:
    def __init__(
        self,
        limit: int = 500,
        alarm_history_limit: int = 20,
        history_file: Path | None = None,
    ) -> None:
        self.events: deque[Event] = deque(maxlen=limit)
        self.trends: deque[dict[str, float]] = deque(maxlen=1200)
        # Five-simulated-minute historian samples are retained for the whole
        # application session. There is no row limit or silent truncation.
        self.readings: list[dict[str, object]] = []
        self._alarm_state: dict[str, bool] = {}
        self.alarm_history: deque[AlarmHistoryEntry] = deque(
            maxlen=max(1, int(alarm_history_limit)),
        )
        self.history_file = Path(history_file) if history_file else None
        self._load_alarm_history()

    def add(self, message: str, level: str = "INFO") -> None:
        self.events.append(Event(datetime.now().isoformat(timespec="seconds"), level, message))

    @staticmethod
    def _program_time(total_simulated_s: float) -> str:
        total_seconds = max(0, int(float(total_simulated_s)))
        hours, remainder = divmod(total_seconds, 3600)
        minutes, seconds = divmod(remainder, 60)
        return f"{hours:02d}:{minutes:02d}:{seconds:02d}"

    def capture_alarms(
        self,
        values: dict[str, bool],
        program_time_s: float = 0.0,
        reasons: dict[str, str] | None = None,
        labels: dict[str, str] | None = None,
        categories: dict[str, str] | None = None,
    ) -> None:
        history_changed = False
        for name, active in values.items():
            previous = self._alarm_state.get(name, False)
            if active != previous:
                state = "ACTIVE" if active else "CLEARED"
                event_type = (
                    categories.get(name, "") if categories else ""
                ) or ("TRIP" if name.endswith("_TRIP") else "ALARM")
                display_name = (
                    labels.get(name, "") if labels else ""
                ) or name.replace("_", " ").title()
                reason = (
                    reasons.get(name, "") if reasons else ""
                ) or (
                    "Trip condition became active"
                    if active and event_type == "TRIP"
                    else "Alarm condition became active"
                    if active
                    else "Condition returned to normal"
                )
                self.add(
                    f"{display_name} {state}: {reason}",
                    event_type if active else "INFO",
                )
                now = datetime.now().isoformat(timespec="seconds")
                self.alarm_history.append(
                    AlarmHistoryEntry(
                        recorded_at=now,
                        program_time=self._program_time(program_time_s),
                        program_time_s=max(0.0, float(program_time_s)),
                        event_type=event_type,
                        signal_name=name,
                        display_name=display_name,
                        state=state,
                        reason=reason,
                    )
                )
                history_changed = True
            self._alarm_state[name] = active
        if history_changed:
            self._save_alarm_history()

    def _load_alarm_history(self) -> None:
        path = self.history_file
        if path is None or not path.exists():
            return
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            rows = payload.get("events", []) if isinstance(payload, dict) else []
            for row in rows[-self.alarm_history.maxlen:]:
                if not isinstance(row, dict):
                    continue
                self.alarm_history.append(
                    AlarmHistoryEntry(
                        recorded_at=str(row.get("recorded_at", "")),
                        program_time=str(row.get("program_time", "00:00:00")),
                        program_time_s=max(
                            0.0, float(row.get("program_time_s", 0.0)),
                        ),
                        event_type=str(row.get("event_type", "ALARM")),
                        signal_name=str(row.get("signal_name", "")),
                        display_name=str(row.get("display_name", "")),
                        state=str(row.get("state", "ACTIVE")),
                        reason=str(row.get("reason", "")),
                    )
                )
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            # A damaged optional history file must never stop the simulator.
            self.alarm_history.clear()

    def _save_alarm_history(self) -> None:
        path = self.history_file
        if path is None:
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_suffix(path.suffix + ".tmp")
            payload = {
                "version": 1,
                "limit": self.alarm_history.maxlen,
                "events": [asdict(event) for event in self.alarm_history],
            }
            temporary.write_text(
                json.dumps(payload, indent=2), encoding="utf-8",
            )
            os.replace(temporary, path)
        except OSError:
            # Event capture stays available in memory if persistence fails.
            return

    def clear_alarm_history(self) -> None:
        self.alarm_history.clear()
        self._save_alarm_history()

    def capture_trend(self, values: dict[str, float]) -> None:
        self.trends.append(dict(values))

    def capture_readings(self, values: dict[str, object]) -> None:
        # Historian rows use program/simulation time exclusively. Wall-clock
        # timestamps remain appropriate for operator events, not process data.
        self.readings.append(dict(values))

    def clear_readings(self) -> None:
        self.trends.clear()
        self.readings.clear()
        self.add("Reading history cleared")
