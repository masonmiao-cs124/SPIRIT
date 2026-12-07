"""Limit checking for every sensor.

Runs on the acquisition thread (hooked in with backend.add_listener) so it sees every
sample at full rate, whether or not anyone has the sensor on screen. Filters in the GUI
never touch this, so smoothing a plot can't hide a pressure spike.
"""
from __future__ import annotations

import itertools
import threading
from collections import deque
from dataclasses import dataclass

import numpy as np

from .backend import Sensor

OK, WARN, ALARM = 0, 1, 2
LEVEL_NAMES = {OK: "ok", WARN: "warn", ALARM: "alarm"}
DEADBAND = 0.01   # fraction of the operating range a value has to come back by before a warning clears


@dataclass
class LimitEvent:
    id: int
    t: float
    sid: str
    level: int
    value: float
    text: str
    tag: str = ""

    def as_dict(self) -> dict:
        return {"id": self.id, "t": self.t, "sid": self.sid, "tag": self.tag, "level": LEVEL_NAMES[self.level],
                "value": self.value, "text": self.text}


class LimitMonitor:
    def __init__(self, sensors: dict[str, Sensor]):
        self.sensors = sensors
        self.levels = {sid: OK for sid in sensors}
        self.events: deque[LimitEvent] = deque(maxlen=500)
        self.latched: dict[str, LimitEvent] = {}   # worst event per sensor since someone acked it
        self._ids = itertools.count(1)
        self._lock = threading.Lock()

    def check(self, s: Sensor, t: np.ndarray, values: np.ndarray) -> None:
        if not len(values) or s.warn == (None, None) and s.alarm == (None, None):
            return
        current = self.levels[s.id]
        peak = self._level(s, values, 0.0)
        # Hysteresis: once in a level, stay there until the value is back by DEADBAND.
        held = self._level(s, values, DEADBAND * (s.range[1] - s.range[0]))
        new = peak if peak >= current else min(current, held)
        if new == current:
            return

        self.levels[s.id] = new
        worst = int(np.argmax(np.abs(values - np.mean(s.range))))
        value = float(values[worst])
        if new == OK:
            text = f"{s.tag} back in range"
        else:
            limit = self._crossed(s, new, value)
            text = f"{s.tag} {LEVEL_NAMES[new].upper()} {limit}"
        with self._lock:
            event = LimitEvent(next(self._ids), float(t[worst]), s.id, new, value, text, s.tag)
            self.events.append(event)
            if new > OK and (s.id not in self.latched or new > self.latched[s.id].level):
                self.latched[s.id] = event

    def on_block(self, s: Sensor, t: np.ndarray, raw: np.ndarray, eng: np.ndarray) -> None:
        """Backend listener hook."""
        self.check(s, t, eng)

    def ack(self, sid: str | None = None) -> None:
        """Clear the latch for one sensor, or all of them."""
        with self._lock:
            if sid is None:
                self.latched.clear()
            else:
                self.latched.pop(sid, None)

    def latched_now(self) -> dict[str, LimitEvent]:
        with self._lock:
            return dict(self.latched)

    def events_after(self, event_id: int) -> list[LimitEvent]:
        with self._lock:
            return [e for e in self.events if e.id > event_id]

    def last_id(self) -> int:
        with self._lock:
            return self.events[-1].id if self.events else 0

    @staticmethod
    def _level(s: Sensor, values: np.ndarray, margin: float) -> int:
        hi, lo = float(values.max()), float(values.min())
        for level, (low, high) in ((ALARM, s.alarm), (WARN, s.warn)):
            if (high is not None and hi > high - margin) or (low is not None and lo < low + margin):
                return level
        return OK

    @staticmethod
    def _crossed(s: Sensor, level: int, value: float) -> str:
        low, high = s.alarm if level == ALARM else s.warn
        if high is not None and value >= high:
            return f"> {high:g} {s.units}"
        if low is not None:
            return f"< {low:g} {s.units}"
        return f"> {high:g} {s.units}"
