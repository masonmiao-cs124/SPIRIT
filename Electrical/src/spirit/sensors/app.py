"""SPIRIT secondary screen: live time plots for every sensor on the cDAQ, grouped by system,
with the P&ID next to them.

    python -m spirit.sensors.app                 # simulator, opens the browser
    python -m spirit.sensors.app --hardware      # real cDAQ through backend.py

Page lives at /sensors. /sensors?sensor=pt_13 opens straight into that sensor's detail view,
which is how the main P&ID screen can link over here.

How data moves:
    backend thread -> Ring buffers -> push() 30x/s, only the new samples -> bus.js in the browser
Filters and plotting happen in the browser on its own copy, so they can't change the data.
"""
from __future__ import annotations

import argparse
import base64
import io
import os
import sys
import time
import zipfile
from pathlib import Path

import numpy as np
from nicegui import app, ui

if "--hardware" in sys.argv:    # has to be set before the backend gets built below
    os.environ["SPIRIT_SOURCE"] = "daqmx"

from .backend import HISTORY_S, Sensor, get_backend  # noqa: E402
from .filters import clamp_cutoff, default_spec, describe, design  # noqa: E402
from .limits import LEVEL_NAMES, LimitEvent, LimitMonitor  # noqa: E402
from .widgets import LiveValue, Pid, Readout, Stream, Trace, first  # noqa: E402

HERE = Path(__file__).parent
STATIC = HERE / "static"
PUSH_HZ = 30
LIVE_EVERY = 6           # every 6th push (5x a second) also carries every sensor's latest value
BACKFILL_S = 60          # history sent when a trace is added, matches the longest window
DEFAULT_ROWS = ["pt_13", "lc_thrust", "tc_07", "pt_09", "pt_10"]
FONTS = ("https://fonts.googleapis.com/css2?family=Archivo:wdth,wght@62..125,100..900"
         "&family=Doto:ROND,wght@0..100,100..900&family=Martian+Mono:wdth,wght@75..112.5,100..800&display=swap")

RANK = {"ok": 0, "stale": 1, "latched": 2, "warn": 3, "alarm": 4}
STATE_TEXT = {"ok": "Nominal", "stale": "No data", "latched": "Check", "warn": "Warning", "alarm": "Alarm"}

backend = get_backend()
monitor = LimitMonitor(backend.sensors)
backend.add_listener(monitor.on_block)
app.on_startup(backend.start)
app.on_shutdown(backend.stop)
app.add_static_files("/spirit-sensors", STATIC)


def _head() -> str:
    # mtime in the url so the browser picks up edits without a hard refresh
    v = int(max(p.stat().st_mtime for p in STATIC.iterdir()))
    return f"""
    <link rel="preconnect" href="https://fonts.googleapis.com">
    <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
    <link rel="stylesheet" href="{FONTS}">
    <link rel="stylesheet" href="/spirit-sensors/scope.css?v={v}">
    <script src="/spirit-sensors/bus.js?v={v}"></script>
    """


# --------------------------------------------------------------------------- helpers

def pack(t: np.ndarray, v: np.ndarray, rate_hz: float) -> list:
    """Evenly spaced runs of samples as [t0, dt, base64 float32]. About 5 bytes a sample on the wire."""
    dt = 1.0 / rate_hz
    cuts = np.flatnonzero(np.diff(t) > 1.5 * dt) + 1
    return [[float(t[a]), dt, base64.b64encode(v[a:b].astype("<f4").tobytes()).decode()]
            for a, b in zip(np.r_[0, cuts], np.r_[cuts, len(t)])]


def sensor_csv(s: Sensor, t: np.ndarray, eng: np.ndarray, raw: np.ndarray, t0: float) -> str:
    raw_units = "degC" if s.kind == "thermocouple" else "V"
    head = f"time_unix,time_s,raw_{raw_units},value_{s.units.replace('°', 'deg')}\n"
    cols = np.column_stack((t, t - t0, raw, eng))
    return head + ("%.6f,%.6f,%.7g,%.7g\n" * len(t)) % tuple(cols.ravel())


def events_csv(events: list[LimitEvent]) -> str:
    lines = ["time_unix,time,tag,level,value,message"]
    for e in events:
        lines.append(f"{e.t:.3f},{clock(e.t)},{e.tag},{LEVEL_NAMES[e.level]},{e.value:.4g},{e.text}")
    return "\n".join(lines) + "\n"


def stamp() -> str:
    return time.strftime("%Y-%m-%d_%H%M%S")


def rate_text(hz: float) -> str:
    return f"{hz / 1000:g} kHz" if hz >= 1000 else f"{hz:g} Hz"


def limit_bits(low: float | None, high: float | None) -> str:
    bits = []
    if low is not None:
        bits.append(f"< {low:g}")
    if high is not None:
        bits.append(f"> {high:g}")
    return " ".join(bits)


def limits_text(s: Sensor) -> str:
    parts = [f"{name} {limit_bits(*pair)}" for name, pair in (("warn", s.warn), ("alarm", s.alarm)) if limit_bits(*pair)]
    return f"{' · '.join(parts)} {s.units}" if parts else ""


def clock(t: float) -> str:
    return time.strftime("%H:%M:%S", time.localtime(t))


def display_state(live: str, latched: LimitEvent | None) -> str:
    """What a sensor shows. A live warning wins; one that already cleared stays up as
    'latched' until someone acks it, so a 100 ms spike can't slip past."""
    if live != "ok":
        return live
    return "latched" if latched else "ok"


def issue_text(s: Sensor, state: str, latched: LimitEvent | None, events: list[LimitEvent]) -> str:
    if state == "stale":
        return f"{s.tag} no data"
    if state == "latched" and latched:
        return f"{latched.text} at {clock(latched.t)}, cleared"
    return events[-1].text if events else f"{s.tag} {state}"


def set_classes(el, classes: str) -> None:
    # only touch the socket when something actually changed
    if getattr(el, "_sx_classes", None) != classes:
        el._sx_classes = classes
        el.classes(replace=classes)


def set_text(el, text: str) -> None:
    if el.text != text:
        el.set_text(text)


def drag_source(el, sid: str, *, whole_row: bool = False, image: str = "") -> None:
    """sid is a sensor id, or "group:<key>" / "panel:<key>" when dragging a card or panel."""
    closest = ".sx-row" if whole_row else image
    image = f"e.dataTransfer.setDragImage(e.currentTarget.closest('{closest}'), 30, 20);" if closest else ""
    el.on("dragstart", js_handler=(
        f"(e) => {{ e.dataTransfer.setData('text/plain', '{sid}'); e.dataTransfer.effectAllowed = 'copyMove'; "
        f"{image} document.body.classList.add('sx-dragging'); }}"))
    el.on("dragend", js_handler="() => document.body.classList.remove('sx-dragging')")


def drop_target(el, on_drop) -> None:
    # dragover fires constantly, so it stays in the browser and never hits the server
    el.on("dragover.prevent", js_handler="(e) => e.currentTarget.classList.add('sx-over')")
    el.on("dragleave", js_handler=(
        "(e) => { if (!e.currentTarget.contains(e.relatedTarget)) e.currentTarget.classList.remove('sx-over'); }"))
    el.on("drop.prevent.stop", lambda e: on_drop(first(e.args)), js_handler=(
        "(e) => { e.currentTarget.classList.remove('sx-over'); document.body.classList.remove('sx-dragging'); "
        "emit(e.dataTransfer.getData('text/plain')); }"))


def kv(key: str, value: str = "", cls: str = ""):
    with ui.element("div").classes("sx-kv"):
        ui.label(key)
        return ui.label(value).classes(f"v {cls}".strip())


def button(text: str, on_click=None, cls: str = "", title: str = ""):
    b = ui.label(text).classes(f"sx-btn {cls}".strip())
    if title:
        b.props(f'title="{title}"')
    if on_click:
        b.on("click", on_click)
    return b


# --------------------------------------------------------------------------- pieces

class FilterCell:
    def __init__(self, screen: "Screen", s: Sensor, *, note: bool = False):
        self.screen, self.s = screen, s
        spec = screen.specs[s.id]
        self.chips, self.inputs = {}, {}
        with ui.element("div").classes("sx-filters") as self.el:
            for key, name, tip in (("lp", "LP", "Low pass, 4th order Butterworth"),
                                   ("hp", "HP", "High pass, 4th order Butterworth"),
                                   ("fir", "FIR", "FIR low pass, lag shifted out")):
                with ui.element("div").classes("sx-fchip").props(f'title="{tip}. Cutoff in Hz."') as chip:
                    ui.label(name).classes("n").on("click", lambda key=key: screen.toggle_filter(s.id, key))
                    self.inputs[key] = ui.element("input").props(
                        f'type=number step=any min=0 value="{spec[key]["hz"]:g}" aria-label="{name} cutoff in Hz"')
                    self.inputs[key].on("change", lambda e, key=key: screen.set_cutoff(s.id, key, first(e.args)),
                                        js_handler="(e) => emit(e.target.value)")
                self.chips[key] = chip
        self.note = ui.label("").classes("sx-fnote") if note else None
        self.sync()

    def sync(self) -> None:
        spec = self.screen.specs[self.s.id]
        for key, chip in self.chips.items():
            set_classes(chip, "sx-fchip on" if spec[key]["on"] else "sx-fchip")
            self.inputs[key].props(f'value="{spec[key]["hz"]:g}"')
        if self.note:
            on = any(f["on"] for f in spec.values())
            set_text(self.note, describe(spec, self.s.rate_hz) if on else "Raw data, no filter")
            set_classes(self.note, "sx-fnote on" if on else "sx-fnote")


class Row:
    def __init__(self, screen: "Screen", s: Sensor):
        self.s = s
        with ui.element("div").classes("sx-row").props(f'data-sid="{s.id}"') as self.el:
            with ui.element("div").classes("sx-cell-ro"):
                grip = ui.element("div").classes("sx-grip").props("draggable=true title='Drag to reorder'")
                drag_source(grip, s.id, whole_row=True)
                ui.label("×").classes("sx-x").props(f"title='Remove {s.tag} from the plots'").on(
                    "click.stop", lambda: screen.remove_row(s.id))
                Readout(s).on("open", lambda: screen.open_detail(s.id))
            self.trace = Trace(s).on("open", lambda: screen.open_detail(s.id))
            with ui.element("div").classes("sx-cell-side"):
                ui.label("Filter").classes("sx-k")
                screen.add_filter_cell(s)
                text = limits_text(s)
                ui.label(text or "no limits set").classes("sx-lim" if text else "sx-lim none")
                with ui.element("div").classes("sx-last") as self.last:
                    self.last_text = ui.label("")
                    self.ack = button("Ack", lambda: screen.ack(s.id), "sm warn", "Acknowledge")
        drop_target(self.el, lambda payload: screen.drop_payload(payload, before=s.id))

    def update(self, state: str, latched: LimitEvent | None, events: list[LimitEvent]) -> None:
        if latched:
            text = f"{clock(latched.t)} {latched.text.removeprefix(self.s.tag + ' ')}"
        elif events:
            e = events[-1]
            text = f"{clock(e.t)} {e.text.removeprefix(self.s.tag + ' ')}"
        else:
            text = "no limit events"
        set_text(self.last_text, text)
        set_classes(self.last, f"sx-last {state}")
        self.ack.set_visibility(latched is not None)


class Group:
    """One card in the plot column per system. Drag the grip to reorder, chevron to fold."""

    def __init__(self, screen: "Screen", key: str, name: str):
        self.key = key
        self.collapsed = False
        with ui.element("section").classes("sx-group") as self.el:
            with ui.element("div").classes("sx-group-head").on("click", lambda: screen.select(key)):
                grip = ui.element("div").classes("sx-grip sx-grip-h").props("draggable=true title='Drag to move this card'")
                drag_source(grip, f"group:{key}", image=".sx-group")
                ui.label(name).classes("sx-heavy sx-group-name")
                self.pill = ui.label("Nominal").classes("sx-pill")
                self.count = ui.label("").classes("sx-group-count")
                self.chev = ui.label("").classes("sx-chev").props("title='Fold'").on(
                    "click.stop", lambda: screen.fold_group(key))
            self.rows = ui.element("div").classes("sx-rows")
        drop_target(self.el, lambda payload: screen.drop_payload(payload, group=key))
        self.el.set_visibility(False)


class SystemBox:
    def __init__(self, screen: "Screen", key: str, name: str, sensors: list[Sensor]):
        with ui.element("div").classes("sx-sys").props(
                f'title="Click to show {name} on the P&ID, double click for focus mode"') as self.el:
            with ui.element("div").classes("sx-sys-head"):
                ui.label(name).classes("sx-heavy sx-sys-name")
                button("Focus", None, "sm sx-focus-btn", f"Only {name}, nothing else").on(
                    "click.stop", lambda: screen.open_focus(key))
                self.pill = ui.label("Nominal").classes("sx-pill")
            self.el.on("click", lambda: screen.select(key))
            self.el.on("dblclick", lambda: screen.open_focus(key))
            self.note = ui.label("").classes("sx-sys-note")
            with ui.element("div").classes("sx-chips"):
                for s in sensors:
                    screen.chips[s.id] = screen.make_chip(s)


class Panel:
    """A side panel (P&ID, event log). Drag the head to reorder, chevron to fold."""

    def __init__(self, screen: "Screen", key: str, title: str):
        self.key = key
        self.collapsed = False
        with ui.element("section").classes("sx-panel").props(f'data-panel="{key}"') as self.el:
            with ui.element("div").classes("sx-panel-head"):
                grip = ui.element("div").classes("sx-grip sx-grip-h").props("draggable=true title='Drag to move this panel'")
                drag_source(grip, f"panel:{key}", image=".sx-panel")
                ui.label(title).classes("sx-heavy sx-panel-title")
                self.sub = ui.label("").classes("sx-panel-sub")
                ui.label("").classes("sx-chev").props("title='Fold'").on("click", self.fold)
            self.body = ui.element("div").classes("sx-panel-body")
        drop_target(self.el, lambda payload: screen.drop_payload(payload, panel=key))

    def fold(self) -> None:
        self.collapsed = not self.collapsed
        set_classes(self.el, "sx-panel collapsed" if self.collapsed else "sx-panel")


HELP = [
    ("What this is", "Live data from every sensor on the cDAQ, grouped by system. The top boxes give the "
                     "status of each system at a glance, the cards below plot whatever you pick, and the "
                     "P&ID on the right shows where each sensor sits."),
    ("Colours", "Green is nominal. Yellow is a potential failure: past a warning limit, or a warning that "
                "already cleared but hasn't been acknowledged. Red is a failure: past an alarm limit. Grey "
                "means no data. Blue only means something you selected or plotted."),
    ("Plotting", "Click a sensor chip in a system box, a bubble on the P&ID, or a reading to plot it. Click "
                 "it again, or the × on its row, to take it off. You can also drag chips into the plot area. "
                 "Hover a plot and every plot shows its value at that same moment."),
    ("Systems", "Click anywhere on a system box (or a line on the P&ID) to highlight that system everywhere "
                "and list its readings. Click it again, or any empty part of the P&ID, to let go."),
    ("Focus mode", "Double click a system box (or its Focus button) to see only that system: one big tile per "
                   "sensor with its value, status, plot, limits and last event. Back or Esc to leave."),
    ("Warnings", "Limits are checked on every raw sample, before any filter. A warning that clears on its own "
                 "stays yellow with an Ack button until someone acknowledges it. Ack all clears them all."),
    ("Filters", "LP and HP are 4th order Butterworth, FIR is a windowed low pass. Click the name to switch one "
                "on, type in the box to set the cutoff in Hz. They only change what's drawn, never the data."),
    ("Details", "Click a big number (or double click a plot) for calibration, operating range, live stats, "
                "and CSV or PNG download for that sensor. Load cells get a Tare button."),
    ("Saving data", "Record writes every sample of every sensor to CSV in runs/<date_time>/ until you press "
                    "Stop. Export downloads what's on screen, the last 2 minutes of everything, the limit "
                    "events, or the last recording."),
    ("Layout", "View turns parts of the screen on and off. Drag a card or panel by its dotted grip to move "
               "it, fold it with its arrow, and drag the left edge of the P&ID to resize it. Your browser "
               "remembers the View settings and panel width."),
    ("Keys", "Space pauses the plots (data keeps recording). 1 to 4 pick a 5, 10, 30 or 60 second window. "
             "Esc closes a popup."),
]


def build_help(close) -> None:
    with ui.element("div").classes("sx-help"):
        with ui.element("div").classes("sx-dhead"):
            ui.label("How it works").classes("sx-heavy sx-dtitle")
            ui.element("div").classes("sx-spacer")
            button("Close", close)
        with ui.element("div").classes("sx-help-grid"):
            for title, text in HELP:
                with ui.element("div").classes("sx-help-item"):
                    ui.label(title).classes("sx-k")
                    ui.label(text).classes("sx-help-text")
        ui.label("Sensor map and limits live in config/channels.toml. "
                 "Full docs: documentation/sensor-screen.md").classes("sx-help-foot")


# --------------------------------------------------------------------------- the page

class Screen:
    """Everything for one browser tab."""

    def __init__(self, focus: str | None = None):
        self.sensors = backend.sensors
        self.systems = {k: v for k, v in backend.systems.items()
                        if any(s.system == k for s in self.sensors.values())}
        self.rows: dict[str, Row] = {}
        self.cursors: dict[str, int] = {}
        self.specs = {sid: default_spec(s.rate_hz) for sid, s in self.sensors.items()}
        self.filter_cells: dict[str, list[FilterCell]] = {}
        self.events: dict[str, list[LimitEvent]] = {sid: [] for sid in self.sensors}
        self.chips: dict[str, object] = {}
        self.boxes: dict[str, SystemBox] = {}
        self.groups: dict[str, Group] = {}
        self.states: dict[str, str] = {}
        self.last_event = 0
        self.pushes = 0
        self.window = 10.0
        self.selected: str | None = None
        self.detail_sid: str | None = None
        self.stats_timer = None
        self.last_run: Path | None = None
        self.read_rows: dict[str, object] = {}
        self.log_dirty = True
        self.panels: dict[str, Panel] = {}
        self.focus_key: str | None = None
        self.focus_tiles: dict[str, tuple] = {}

        self.build()
        for sid in DEFAULT_ROWS:
            if sid in self.sensors:
                self.add_row(sid)
        ui.timer(1 / PUSH_HZ, self.push)
        ui.timer(0.5, self.slow_update)
        if focus in self.sensors:
            ui.timer(0.3, lambda: self.open_detail(focus), once=True)

    # ---- layout --------------------------------------------------------------

    def build(self) -> None:
        ui.add_head_html(_head())
        ui.dark_mode(True)
        with ui.element("div").classes("sx-app"):
            with ui.element("header").classes("sx-top"):
                ui.element("div").classes("sx-logo").props('role=img aria-label="Illinois"')
                ui.label("Sensor Trace").classes("sx-heavy sx-title")
                with ui.element("div").classes("sx-overall") as self.overall:
                    self.overall_pill = ui.label("All systems nominal").classes("sx-pill")
                self.ack_all = button("Ack all", lambda: self.ack(None), "warn", "Acknowledge every cleared warning")
                ui.element("div").classes("sx-spacer")
                if backend.source_name == "sim":
                    ui.label("Simulated data").classes("sx-sim")
                self.rec_info = ui.label("").classes("sx-rec-info")
                self.rec_btn = button("Record", self.toggle_record, "rec", "Write every sample of every sensor to CSV")
                with button("Export", title="Download data as CSV"):
                    with ui.menu().props("anchor='bottom right' self='top right' :offset='[0, 6]'") as self.menu:
                        pass
                self.export_menu()
                with button("View", title="Show or hide parts of the screen"):
                    with ui.menu().props("anchor='bottom right' self='top right' :offset='[0, 6]'"):
                        self.view_menu()
                self.stream = Stream(on_window=self.set_window)
                button("i", self.show_help, "sx-info", "How this screen works")

            with ui.element("section").classes("sx-systems") as self.systems_box:
                for key, name in self.systems.items():
                    members = [s for s in self.sensors.values() if s.system == key]
                    self.boxes[key] = SystemBox(self, key, name, members)

            with ui.element("div").classes("sx-body") as self.body:
                with ui.element("main").classes("sx-plots") as self.plots:
                    for key, name in self.systems.items():
                        self.groups[key] = Group(self, key, name)
                    with ui.element("div").classes("sx-drop") as drop:
                        ui.label("Drag a sensor here, or click one above, to plot it")
                    drop_target(drop, lambda payload: self.drop_payload(payload))
                drop_target(self.plots, lambda payload: self.drop_payload(payload))

                with ui.element("aside").classes("sx-side") as self.side:
                    ui.element("div").classes("sx-resize").props("title='Drag to resize, double click to reset'")
                    pid_panel = self.make_panel("pid", "P&ID")
                    self.pid_sub = pid_panel.sub
                    set_text(self.pid_sub, "click a line to inspect a system")
                    with pid_panel.body:
                        self.pid = Pid(self.sensors, self.systems)
                        self.pid.on("select", lambda e: self.select(first(e.args)))
                        self.pid.on("sensor", lambda e: self.toggle_row(first(e.args)))
                        self.readings = ui.element("div").classes("sx-readings")
                        self.readings.set_visibility(False)
                    log_panel = self.make_panel("log", "Event log")
                    set_text(log_panel.sub, "newest first, click to open")
                    with log_panel.body:
                        self.log = ui.element("div").classes("sx-log")

        with ui.dialog().props('transition-show="fade" transition-hide="fade"') as self.dialog:
            self.detail = ui.element("div").classes("sx-detail")
        self.dialog.on_value_change(lambda e: None if e.value else self.close_detail())
        self.ack_all.set_visibility(False)
        with ui.dialog().props('transition-show="fade" transition-hide="fade"') as self.help_dialog:
            build_help(self.help_dialog.close)
        with ui.dialog().props('maximized transition-show="fade" transition-hide="fade"') as self.focus_dialog:
            self.focus_box = ui.element("div").classes("sx-focus")
        self.focus_dialog.on_value_change(lambda e: None if e.value else self.close_focus())

    def export_menu(self) -> None:
        self.menu.clear()
        items = [
            ("Plotted sensors", "One CSV per trace on screen, current window", self.export_window),
            ("All sensors", f"Last {HISTORY_S // 60} minutes of everything, zipped", self.export_all),
            ("Limit events", "Every warning, alarm and clear this session", self.export_events),
        ]
        if self.last_run:
            items.append(("Last recording", f"runs/{self.last_run.name}, zipped", self.download_run))
        with self.menu, ui.element("div").classes("sx-menu"):
            for title, desc, fn in items:
                with ui.element("div").classes("sx-menu-item").on("click", lambda fn=fn: (self.menu.close(), fn())):
                    ui.label(title).classes("t")
                    ui.label(desc).classes("d")

    def make_chip(self, s: Sensor):
        with ui.element("div").classes("sx-chip").props(
                f'draggable=true data-sid="{s.id}" title="{s.tag} · {s.label}. Click to plot or unplot, or drag."') as chip:
            ui.label(s.tag.split("-")[0])
            LiveValue(s)
        drag_source(chip, s.id)
        chip.on("click.stop", lambda: self.toggle_row(s.id))
        return chip

    def make_panel(self, key: str, title: str) -> "Panel":
        panel = Panel(self, key, title)
        self.panels[key] = panel
        return panel

    def view_menu(self) -> None:
        # switches flip a class on <html> in the browser, no round trip, remembered per browser
        with ui.element("div").classes("sx-menu"):
            ui.label("Show").classes("sx-k sx-menu-k")
            for key, title in (("systems", "System boxes"), ("pid", "P&ID"), ("log", "Event log"),
                               ("controls", "Filter and limit column"), ("limits", "Limit lines on plots"),
                               ("markers", "Event markers on plots"), ("compact", "Compact rows")):
                with ui.element("div").classes("sx-sw-row").props(f'data-k="{key}"') as row:
                    ui.label(title).classes("t")
                    ui.element("span").classes("sx-sw")
                row.on("click", js_handler=f"() => SpiritView.toggle('{key}')")
            ui.label("Drag card and panel grips to rearrange. Drag the P&ID edge to resize.").classes("sx-menu-note")

    # ---- rows ----------------------------------------------------------------

    def order(self, system: str) -> list[str]:
        return [sid for sid in self.rows if self.sensors[sid].system == system]

    def add_row(self, sid: str, index: int | None = None) -> None:
        if sid not in self.sensors:
            return
        if sid in self.rows:
            ui.run_javascript(f"getHtmlElement({self.rows[sid].el.id}).scrollIntoView({{behavior: 'smooth', block: 'nearest'}})")
            return
        s = self.sensors[sid]
        with self.groups[s.system].rows:
            row = Row(self, s)
        order = self.order(s.system)
        index = len(order) if index is None else index
        row.el.move(target_index=index)
        order.insert(index, sid)
        self.rows[sid] = row
        self.resort(s.system, order)
        self.subscribe(sid)
        self.layout_changed()

    def toggle_row(self, sid: str) -> None:
        if sid in self.rows:
            self.remove_row(sid)
        else:
            self.add_row(sid)

    def remove_row(self, sid: str) -> None:
        row = self.rows.pop(sid, None)
        if row:
            self.groups[row.s.system].rows.remove(row.el)
            self.unsubscribe(sid)
            self.layout_changed()

    def drop(self, sid: str, before: str | None = None) -> None:
        if sid not in self.sensors or sid == before:
            return
        system = self.sensors[sid].system
        order = [k for k in self.order(system) if k != sid]
        # rows only reorder inside their own system; anywhere else means "end of my card"
        index = order.index(before) if before in order else len(order)
        if sid not in self.rows:
            self.add_row(sid, index)
            return
        self.rows[sid].el.move(target_index=index)
        order.insert(index, sid)
        self.resort(system, order)
        self.layout_changed()

    def drop_payload(self, payload: str, *, before: str | None = None, group: str | None = None,
                     panel: str | None = None) -> None:
        """Everything that can be dropped goes through here: sensors, plot cards, side panels."""
        if not payload:
            return
        if payload.startswith("group:"):
            target = group or (self.sensors[before].system if before else None)
            if target:
                self.move_card(payload[6:], target)
        elif payload.startswith("panel:"):
            if panel:
                self.move_panel(payload[6:], panel)
        else:
            self.drop(payload, before=before)

    def move_card(self, key: str, target: str) -> None:
        order = list(self.groups)
        if key == target or key not in order:
            return
        # dragging down drops it after the target, dragging up drops it before
        down = order.index(key) < order.index(target)
        order.remove(key)
        index = order.index(target) + (1 if down else 0)
        order.insert(index, key)
        self.groups[key].el.move(target_index=index)
        self.groups = {k: self.groups[k] for k in order}

    def move_panel(self, key: str, target: str) -> None:
        order = list(self.panels)
        if key == target:
            return
        down = order.index(key) < order.index(target)
        order.remove(key)
        index = order.index(target) + (1 if down else 0)
        order.insert(index, key)
        self.panels[key].el.move(target_index=index + 1)     # +1 for the resize handle
        self.panels = {k: self.panels[k] for k in order}

    def fold_group(self, key: str) -> None:
        group = self.groups[key]
        group.collapsed = not group.collapsed
        self.style_group(key)

    def style_group(self, key: str) -> None:
        group = self.groups[key]
        cls = "sx-group"
        if key == self.selected:
            cls += " selected"
        elif self.selected:
            cls += " dim"
        if group.collapsed:
            cls += " collapsed"
        set_classes(group.el, cls)

    def show_help(self) -> None:
        self.help_dialog.open()

    # ---- focus mode: one system, big tiles, nothing else ----------------------

    def open_focus(self, key: str) -> None:
        if key not in self.systems:
            return
        if self.selected != key:
            self.select(key)
        self.focus_key = key
        members = [s for s in self.sensors.values() if s.system == key]
        for s in members:
            self.subscribe(s.id)
        self.focus_tiles = {}
        self.focus_box.clear()
        with self.focus_box:
            with ui.element("div").classes("sx-focus-head"):
                button("← Back", self.focus_dialog.close, title="Back to everything (Esc)")
                ui.label(self.systems[key]).classes("sx-heavy sx-focus-title")
                self.focus_pill = ui.label("").classes("sx-pill")
                self.focus_note = ui.label("").classes("sx-focus-note")
                ui.element("div").classes("sx-spacer")
                ui.label("Esc to leave · Space pauses · 1-4 change the window").classes("sx-focus-hint")
            # fewer sensors, taller plots, so a small system still fills the screen
            size = "few" if len(members) <= 3 else "some" if len(members) <= 6 else "many"
            with ui.element("div").classes(f"sx-focus-grid {size}"):
                for s in members:
                    with ui.element("div").classes("sx-ftile").props(f'data-sid="{s.id}"') as tile:
                        Readout(s, big=True).on("open", lambda sid=s.id: self.open_detail(sid))
                        Trace(s, axis=True)
                        with ui.element("div").classes("sx-ffoot"):
                            text = limits_text(s)
                            ui.label(text or "no limits set").classes("sx-lim" if text else "sx-lim none")
                            with ui.element("div").classes("sx-last") as last:
                                last_text = ui.label("")
                                ack = button("Ack", lambda sid=s.id: self.ack(sid), "sm warn", "Acknowledge")
                    self.focus_tiles[s.id] = (tile, last, last_text, ack)
        self.focus_dialog.open()
        self.slow_update()

    def close_focus(self) -> None:
        key, self.focus_key = self.focus_key, None
        self.focus_tiles = {}
        self.focus_box.clear()
        if key:
            for s in self.sensors.values():
                if s.system == key:
                    self.unsubscribe(s.id)

    def update_focus(self, states: dict, latched: dict) -> None:
        if not self.focus_key or not self.focus_tiles:
            return
        counts = {}
        for sid, (tile, last, last_text, ack) in self.focus_tiles.items():
            state = states[sid]
            counts[state] = counts.get(state, 0) + 1
            set_classes(tile, f"sx-ftile {state}")
            lat = latched.get(sid)
            ev = lat or (self.events[sid][-1] if self.events[sid] else None)
            tag = self.sensors[sid].tag
            set_text(last_text, f"{clock(ev.t)} {ev.text.removeprefix(tag + ' ')}" if ev else "no limit events")
            set_classes(last, f"sx-last {state}")
            ack.set_visibility(lat is not None)
        worst = max(counts, key=RANK.get)
        set_text(self.focus_pill, STATE_TEXT[worst])
        set_classes(self.focus_pill, f"sx-pill {worst}")
        words = {"alarm": "alarm", "warn": "warning", "latched": "to acknowledge", "stale": "with no data"}
        bits = [f"{counts[k]} {w}" for k, w in words.items() if counts.get(k)]
        total = len(self.focus_tiles)
        set_text(self.focus_note, f"{total} sensors · " + (", ".join(bits) if bits else "all nominal"))

    def resort(self, system: str, order: list[str]) -> None:
        others = {k: v for k, v in self.rows.items() if self.sensors[k].system != system}
        self.rows = {**others, **{k: self.rows[k] for k in order}}

    def layout_changed(self) -> None:
        for key, group in self.groups.items():
            ids = self.order(key)
            for i, sid in enumerate(ids):
                self.rows[sid].trace.set_edges(labels=i == 0, axis=i == len(ids) - 1)
            group.el.set_visibility(bool(ids))
            set_text(group.count, f"{len(ids)} of {sum(s.system == key for s in self.sensors.values())} plotted")
        set_classes(self.plots, "sx-plots" if self.rows else "sx-plots empty")
        self.pid.set_view(selected=self.selected, plotted=list(self.rows))
        self.slow_update()

    def subscribe(self, sid: str) -> None:
        if sid not in self.cursors:
            self.cursors[sid] = backend.cursor_back(sid, BACKFILL_S)

    def unsubscribe(self, sid: str) -> None:
        in_focus = self.focus_key is not None and self.sensors[sid].system == self.focus_key
        if sid not in self.rows and sid != self.detail_sid and not in_focus:
            self.cursors.pop(sid, None)

    # ---- selection, P&ID -----------------------------------------------------

    def select(self, key: str | None) -> None:
        self.selected = None if key == self.selected or key not in self.systems else key
        for k in self.groups:
            self.style_group(k)
        set_classes(self.systems_box, "sx-systems has-sel" if self.selected else "sx-systems")
        set_text(self.pid_sub, self.systems[self.selected] if self.selected else "click a line to inspect a system")
        self.pid.set_view(selected=self.selected, plotted=list(self.rows))
        self.render_readings()
        self.slow_update()
        if self.selected and self.order(self.selected):
            ui.run_javascript(f"getHtmlElement({self.groups[self.selected].el.id}).scrollIntoView({{behavior: 'smooth', block: 'nearest'}})")

    def render_readings(self) -> None:
        """Live list of the selected system's sensors under the P&ID."""
        self.readings.clear()
        self.read_rows = {}
        self.readings.set_visibility(self.selected is not None)
        if not self.selected:
            return
        with self.readings:
            with ui.element("div").classes("sx-k sx-readings-k"):
                ui.label(f"{self.systems[self.selected]} readings")
                ui.label("click to plot or unplot")
            for s in self.sensors.values():
                if s.system != self.selected:
                    continue
                with ui.element("div").classes("sx-read").props(f'data-sid="{s.id}"').on(
                        "click", lambda sid=s.id: self.toggle_row(sid)) as el:
                    ui.element("i")
                    ui.label(s.tag.split("-")[0]).classes("t")
                    ui.label(s.label).classes("d")
                    with ui.element("div").classes("lv"):
                        LiveValue(s)
                        ui.label(f" {s.units}").style("display:inline")
                self.read_rows[s.id] = el

    def render_log(self) -> None:
        self.log_dirty = False
        recent = monitor.events_after(0)[-30:][::-1]
        self.log.clear()
        with self.log:
            if not recent:
                ui.label("No limit events yet").classes("sx-empty-note")
            for e in recent:
                with ui.element("div").classes(f"sx-log-row {LEVEL_NAMES[e.level]}").props(f'data-sid="{e.sid}"').on(
                        "click", lambda sid=e.sid: self.open_detail(sid)):
                    ui.label(clock(e.t)).classes("tm")
                    ui.element("i")
                    ui.label(e.text)

    # ---- filters -------------------------------------------------------------

    def add_filter_cell(self, s: Sensor, *, note: bool = False) -> FilterCell:
        cells = [c for c in self.filter_cells.get(s.id, []) if not c.el.is_deleted]
        cell = FilterCell(self, s, note=note)
        self.filter_cells[s.id] = cells + [cell]
        return cell

    def toggle_filter(self, sid: str, key: str) -> None:
        self.specs[sid][key]["on"] = not self.specs[sid][key]["on"]
        self.apply_filter(sid)

    def set_cutoff(self, sid: str, key: str, text: str) -> None:
        try:
            hz = float(text)
        except (TypeError, ValueError):
            hz = self.specs[sid][key]["hz"]
        self.specs[sid][key]["hz"] = round(clamp_cutoff(hz, self.sensors[sid].rate_hz), 4)
        self.specs[sid][key]["on"] = True    # typing a cutoff means you want the filter
        self.apply_filter(sid)

    def apply_filter(self, sid: str) -> None:
        s = self.sensors[sid]
        self.stream.set_filter(sid, s.rate_hz, design(self.specs[sid], s.rate_hz))
        for cell in self.filter_cells.get(sid, []):
            if not cell.el.is_deleted:
                cell.sync()

    def set_window(self, seconds: float) -> None:
        self.window = seconds

    # ---- live updates --------------------------------------------------------

    def live_state(self, sid: str, now: float) -> str:
        s = self.sensors[sid]
        latest = backend.latest(sid)
        if latest is None or now - latest[0] > max(0.75, 6 / s.rate_hz):
            return "stale"
        return LEVEL_NAMES[monitor.levels[sid]]

    def push(self) -> None:
        now = time.time()
        msg: dict = {"t": now, "ch": {}}
        for sid, cursor in self.cursors.items():
            t, v, self.cursors[sid] = backend.read_since(sid, cursor)
            if len(t):
                msg["ch"][sid] = pack(t, v, self.sensors[sid].rate_hz)

        latched = monitor.latched_now()
        states = {sid: display_state(self.live_state(sid, now), latched.get(sid)) for sid in self.sensors}
        if states != self.states:
            msg["st"] = self.states = states

        self.pushes += 1
        if self.pushes % LIVE_EVERY == 1:
            msg["lv"] = {}
            for sid in self.sensors:
                _, eng, _ = backend.window(sid, 0.1)
                if len(eng):
                    msg["lv"][sid] = round(float(eng.mean()), 4)

        new = monitor.events_after(self.last_event)
        if new:
            self.last_event = new[-1].id
            msg["ev"] = [e.as_dict() for e in new]
            for e in new:
                self.events[e.sid] = (self.events[e.sid] + [e])[-5:]
            self.log_dirty = True
        self.stream.push(msg)

    def slow_update(self) -> None:
        if not self.states:
            return
        latched = monitor.latched_now()
        states = self.states

        for sid, chip in self.chips.items():
            set_classes(chip, f"sx-chip {states[sid]}" + (" on" if sid in self.rows else ""))
        for sid, row in self.rows.items():
            row.update(states[sid], latched.get(sid), self.events[sid])
        for sid, el in self.read_rows.items():
            set_classes(el, f"sx-read {states[sid]}")
        self.update_focus(states, latched)
        if self.log_dirty:
            self.render_log()

        worst_overall, problems = "ok", []
        for key, box in self.boxes.items():
            members = [s for s in self.sensors.values() if s.system == key]
            worst = max((states[s.id] for s in members), key=RANK.get)
            bad = sorted((s for s in members if states[s.id] != "ok"), key=lambda s: -RANK[states[s.id]])
            if bad:
                note = issue_text(bad[0], states[bad[0].id], latched.get(bad[0].id), self.events[bad[0].id])
                if len(bad) > 1:
                    note += f"  +{len(bad) - 1} more"
                problems.append(key)
            else:
                note = f"{len(members)} sensors nominal"
            set_classes(box.el, f"sx-sys {worst}" + (" selected" if key == self.selected else ""))
            box.el._sx_state = worst
            set_classes(box.pill, f"sx-pill {worst}")
            set_text(box.pill, STATE_TEXT[worst])
            set_text(box.note, note)
            group = self.groups[key]
            set_classes(group.pill, f"sx-pill {worst}")
            set_text(group.pill, STATE_TEXT[worst])
            if RANK[worst] > RANK[worst_overall]:
                worst_overall = worst

        if not problems:
            text = "All systems nominal"
        elif len(problems) == 1:
            text = f"{self.systems[problems[0]]}: {STATE_TEXT[worst_overall].lower()}"
        else:
            text = f"{len(problems)} systems need attention"
        set_text(self.overall_pill, text)
        set_classes(self.overall_pill, f"sx-pill {worst_overall}")
        set_classes(self.overall, f"sx-overall {worst_overall}")
        self.ack_all.set_visibility(bool(latched))

        rec = backend.recorder
        if rec.active:
            elapsed = int(time.time() - rec.started_at)
            set_text(self.rec_info, f"{elapsed // 60:02d}:{elapsed % 60:02d} · {rec.samples / 1e6:.2f} M samples")
        set_classes(self.rec_btn, "sx-btn rec on" if rec.active else "sx-btn rec")
        set_text(self.rec_btn, "Stop" if rec.active else "Record")
        self.rec_info.set_visibility(rec.active)

    def ack(self, sid: str | None) -> None:
        monitor.ack(sid)
        self.push()
        self.slow_update()

    # ---- recording and export ------------------------------------------------

    def toggle_record(self) -> None:
        rec = backend.recorder
        if rec.active:
            folder = rec.stop()
            (folder / "events.csv").write_text(events_csv([e for e in monitor.events_after(0) if e.t >= rec.started_at]))
            self.last_run = folder
            self.export_menu()
            ui.notify(f"Saved to runs/{folder.name}. Download it from Export.", position="bottom-right")
        else:
            folder = rec.start()
            ui.notify(f"Recording every sensor to runs/{folder.name}", position="bottom-right")
        self.slow_update()

    def export_window(self) -> None:
        if not self.rows:
            ui.notify("Nothing plotted yet", position="bottom-right")
            return
        self.send_csvs(list(self.rows), self.window, f"spirit_{stamp()}_{self.window:g}s")

    def export_all(self) -> None:
        self.send_csvs(list(self.sensors), HISTORY_S, f"spirit_{stamp()}_all")

    def export_events(self) -> None:
        ui.download.content(events_csv(monitor.events_after(0)), f"spirit_{stamp()}_events.csv", "text/csv")

    def send_csvs(self, sids: list[str], seconds: float, name: str) -> None:
        now = time.time()
        files = {}
        for sid in sids:
            s = self.sensors[sid]
            t, eng, raw = backend.window(sid, seconds)
            files[f"{s.tag}.csv"] = sensor_csv(s, t, eng, raw, now - seconds)
        if len(files) == 1:
            (fname, text), = files.items()
            ui.download.content(text, f"{name}_{fname}", "text/csv")
            return
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for fname, text in files.items():
                z.writestr(fname, text)
        ui.download.content(buf.getvalue(), f"{name}.zip", "application/zip")

    def download_run(self) -> None:
        folder = self.last_run
        size = sum(p.stat().st_size for p in folder.iterdir())
        if size > 400e6:
            ui.notify(f"Too big to download here ({size / 1e6:.0f} MB). It's in {folder}", position="bottom-right")
            return
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for p in sorted(folder.iterdir()):
                z.write(p, p.name)
        ui.download.content(buf.getvalue(), f"spirit_run_{folder.name}.zip", "application/zip")

    # ---- detail view ---------------------------------------------------------

    def open_detail(self, sid: str) -> None:
        s = self.sensors[sid]
        self.detail_sid = sid
        self.subscribe(sid)
        self.detail.clear()
        with self.detail:
            with ui.element("div").classes("sx-dhead"):
                ui.label(s.tag).classes("sx-heavy sx-dtitle")
                ui.label(s.label).classes("sx-dlabel")
                self.detail_pill = ui.label("").classes("sx-pill")
                ui.element("div").classes("sx-spacer")
                self.detail_ack = button("Ack", lambda: self.ack(sid), "warn")
                if s.kind == "bridge":
                    button("Tare", lambda: self.tare(sid), title="Zero the load cell on the last half second")
                button("CSV", lambda: self.send_csvs([sid], self.window, f"spirit_{stamp()}_{self.window:g}s"),
                       title="Download the current window as CSV")
                self.png_btn = button("PNG", title="Save the plot as an image")
                button("Close", self.dialog.close)

            with ui.element("div").classes("sx-dbody"):
                with ui.element("div").classes("sx-cell-ro"):
                    Readout(s, big=True)
                trace = Trace(s, labels=True, axis=True)
            self.png_btn.on("click", lambda: ui.run_javascript(
                f"const c = getHtmlElement({trace.id}).querySelector('canvas');"
                f"const a = document.createElement('a'); a.download = '{s.tag}_{stamp()}.png';"
                "a.href = c.toDataURL('image/png'); a.click();"))

            with ui.element("div").classes("sx-dgrid"):
                with ui.element("div").classes("sx-dcol"):
                    ui.label("Calibration").classes("sx-k")
                    kv("Model", s.model)
                    kv("Type", s.kind)
                    kv("Channel", s.physical_channel)
                    if s.kind != "thermocouple":
                        kv("Terminal", s.terminal)
                        kv("Input range", f"{s.input_range_v[0]:g} to {s.input_range_v[1]:g} V")
                    kv("Sample rate", rate_text(s.rate_hz))
                    self.zero_label = kv("Zero offset", f"{s.zero_v * 1e6:.1f} µV") if s.kind == "bridge" else None
                    ui.label(s.cal_text).classes("sx-cal")

                with ui.element("div").classes("sx-dcol"):
                    ui.label("Operating range").classes("sx-k")
                    kv("System", self.systems.get(s.system, s.system))
                    kv("Range", f"{s.range[0]:g} to {s.range[1]:g} {s.units}")
                    for name, pair, cls in (("Warn", s.warn, "w"), ("Alarm", s.alarm, "a")):
                        bits = limit_bits(*pair)
                        kv(name, f"{bits} {s.units}" if bits else "not set", cls if bits else "")
                    kv("Checked", "every raw sample")
                    kv("Clears", "1% of range back")

                with ui.element("div").classes("sx-dcol"):
                    self.stats_title = ui.label("").classes("sx-k")
                    self.stats = {name: kv(name) for name in ("Min", "Max", "Mean", "Std dev", "Raw", "Samples")}

                with ui.element("div").classes("sx-dcol"):
                    ui.label("Display filter").classes("sx-k")
                    self.add_filter_cell(s, note=True)

            self.stats_timer = ui.timer(0.25, lambda: self.update_stats(sid))
        self.dialog.open()

    def close_detail(self) -> None:
        sid, self.detail_sid = self.detail_sid, None
        if self.stats_timer:
            self.stats_timer.active = False
        if sid:
            self.unsubscribe(sid)

    def update_stats(self, sid: str) -> None:
        s = self.sensors[sid]
        state = self.states.get(sid, "ok")
        set_text(self.detail_pill, STATE_TEXT[state])
        set_classes(self.detail_pill, f"sx-pill {state}")
        self.detail_ack.set_visibility(sid in monitor.latched_now())
        set_text(self.stats_title, f"Last {self.window:g} s")
        _, eng, raw = backend.window(sid, self.window)
        if not len(eng):
            return
        d, u = s.decimals, s.units
        set_text(self.stats["Min"], f"{eng.min():.{d}f} {u}")
        set_text(self.stats["Max"], f"{eng.max():.{d}f} {u}")
        set_text(self.stats["Mean"], f"{eng.mean():.{d}f} {u}")
        set_text(self.stats["Std dev"], f"{eng.std():.{d + 1}f} {u}")
        if s.kind == "thermocouple":
            set_text(self.stats["Raw"], "°C from DAQmx")
        elif s.kind == "bridge":
            set_text(self.stats["Raw"], f"{raw[-1] * 1000:.4f} mV")
        else:
            set_text(self.stats["Raw"], f"{raw[-1]:.4f} V")
        set_text(self.stats["Samples"], f"{len(eng):,}")

    def tare(self, sid: str) -> None:
        offset = backend.tare(sid)
        if self.zero_label:
            self.zero_label.set_text(f"{offset * 1e6:.1f} µV")


@ui.page("/sensors", title="Sensor Trace")
def sensors_page(sensor: str | None = None) -> None:
    Screen(focus=sensor)


def main() -> None:
    parser = argparse.ArgumentParser(description="SPIRIT sensor screen")
    parser.add_argument("--port", type=int, default=8082)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--hardware", action="store_true", help="read the real cDAQ instead of the simulator")
    args = parser.parse_args()

    @ui.page("/")
    def index() -> None:
        ui.navigate.to("/sensors")

    ui.run(
        title="Sensor Trace",
        port=args.port,
        reload=False,
        dark=True,
        show=False if args.no_browser else "/sensors",
        favicon=STATIC / "favicon.svg",
    )


if __name__ in {"__main__", "__mp_main__"}:
    main()
