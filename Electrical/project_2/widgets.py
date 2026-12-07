"""Python handles for the browser components (the .js files next to this one)."""
from __future__ import annotations

from typing import Any, Callable

from nicegui.element import Element

from .backend import Sensor


def first(args: Any) -> Any:
    """NiceGUI hands back event args as a list or a bare value depending on the event."""
    return args[0] if isinstance(args, (list, tuple)) and args else args


def bar_range(s: Sensor) -> list[float]:
    """Span for the little range bar. A 3000 psi transducer on a 300 psi chamber would put the
    whole bar in the red, so when a sensor has high limits we stop a bit past the top one."""
    lo, hi = s.range
    top = s.alarm[1] if s.alarm[1] is not None else s.warn[1]
    if top is not None:
        hi = min(hi, lo + (top - lo) * 1.2)
    return [lo, hi]


class Stream(Element, component="sx_stream.js"):
    """Window and pause controls. Also the pipe every sample goes through on its way to the browser."""

    def __init__(self, on_window: Callable[[float], None] | None = None) -> None:
        super().__init__()
        if on_window:
            self.on("window", lambda e: on_window(float(first(e.args))))

    def push(self, msg: dict) -> None:
        self.run_method("ingest", msg)

    def set_filter(self, sid: str, rate_hz: float, stages: list[dict]) -> None:
        self.run_method("setFilter", sid, rate_hz, stages)


class Trace(Element, component="sx_trace.js"):
    def __init__(self, s: Sensor, *, labels: bool = False, axis: bool = False) -> None:
        super().__init__()
        self._props.update(
            sid=s.id, units=s.units, decimals=s.decimals, range=list(s.range),
            warn=list(s.warn), alarm=list(s.alarm), labels=labels, axis=axis,
        )

    def set_edges(self, *, labels: bool, axis: bool) -> None:
        """Top trace of a card carries the event labels, bottom trace carries the time axis."""
        if self._props["labels"] != labels or self._props["axis"] != axis:
            self._props["labels"] = labels
            self._props["axis"] = axis
            self.update()


class Readout(Element, component="sx_readout.js"):
    def __init__(self, s: Sensor, *, big: bool = False) -> None:
        super().__init__()
        self._props.update(
            sid=s.id, tag=s.tag, desc=s.label, units=s.units, decimals=s.decimals,
            range=bar_range(s), warn=list(s.warn), alarm=list(s.alarm), big=big,
        )


class LiveValue(Element, component="sx_live.js"):
    def __init__(self, s: Sensor) -> None:
        super().__init__()
        self._props.update(sid=s.id, decimals=s.decimals)


class Pid(Element, component="sx_pid.js"):
    """The P&ID side panel."""

    def __init__(self, sensors: dict[str, Sensor], systems: dict[str, str]) -> None:
        super().__init__()
        self._props.update(
            sensors=[{"sid": s.id, "tag": s.tag, "system": s.system, "label": s.label,
                      "units": s.units, "decimals": s.decimals} for s in sensors.values()],
            systems=systems, selected=None, plotted=[],
        )

    def set_view(self, *, selected: str | None, plotted: list[str]) -> None:
        if self._props["selected"] != selected or self._props["plotted"] != plotted:
            self._props["selected"] = selected
            self._props["plotted"] = plotted
            self.update()
