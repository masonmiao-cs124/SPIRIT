"""Sensor backend for the secondary screen.  Owner: Myles

Everything between the cDAQ and the GUI lives here:

    channels.toml  ->  Sensor list  ->  source thread (sim or NI-DAQmx)  ->  one Ring per sensor

The GUI only calls the methods in the "GUI side" block of Backend. As long as
those keep their signatures, anything else in this file can be rewritten.

Run with real hardware by setting SPIRIT_SOURCE=daqmx before starting the app.
The default is the simulator so the GUI works on any laptop.

Recorder (bottom of the file) writes every sample to CSV while the GUI's Record button is on.
"""
from __future__ import annotations

import json
import math
import os
import queue
import threading
import time
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import numpy as np

ELECTRICAL = Path(__file__).resolve().parents[1]   # this file is Electrical/project_2/backend.py
CONFIG_PATH = ELECTRICAL / "config" / "channels.toml"
RUNS_DIR = ELECTRICAL / "runs"

HISTORY_S = 120      # seconds of data kept per sensor
READ_PERIOD_S = 0.02  # how often the DAQ threads pull a block; smaller = lower latency


# --------------------------------------------------------------------------- config

@dataclass
class Sensor:
    id: str
    tag: str                      # P&ID tag, "PT9-OX-PROP"
    system: str                   # key into [system] in channels.toml
    label: str
    model: str
    kind: str                     # "voltage", "bridge" or "thermocouple"
    units: str
    device: str                   # "cDAQ1Mod4"
    channel: str                  # "ai0"
    rate_hz: float
    terminal: str = "differential"
    input_range_v: tuple[float, float] = (-10.0, 10.0)
    volts: tuple[float, float] = (0.0, 1.0)    # volts[0] -> eng[0], volts[1] -> eng[1]
    eng: tuple[float, float] = (0.0, 1.0)
    range: tuple[float, float] = (0.0, 1.0)    # normal operating range
    warn: tuple[float | None, float | None] = (None, None)   # (low, high)
    alarm: tuple[float | None, float | None] = (None, None)
    decimals: int = 1
    tc_type: str = "T"
    zero_v: float = 0.0           # tare offset for bridge sensors
    cal_text: str = ""            # human readable calibration, shown in the detail view

    @property
    def physical_channel(self) -> str:
        return f"{self.device}/{self.channel}"

    def to_eng(self, raw: np.ndarray) -> np.ndarray:
        if self.kind == "thermocouple":
            return raw
        (v0, v1), (e0, e1) = self.volts, self.eng
        return e0 + (raw - self.zero_v - v0) * ((e1 - e0) / (v1 - v0))

    def to_volts(self, eng: np.ndarray) -> np.ndarray:
        if self.kind == "thermocouple":
            return eng
        (v0, v1), (e0, e1) = self.volts, self.eng
        return v0 + (eng - e0) * ((v1 - v0) / (e1 - e0)) + self.zero_v


def load_systems(path: Path = CONFIG_PATH) -> dict[str, str]:
    """{system key: display name}, in screen order."""
    systems = dict(tomllib.loads(path.read_text()).get("system", {}))
    systems.setdefault("other", "Other")
    return systems


def load_sensors(path: Path = CONFIG_PATH) -> dict[str, Sensor]:
    cfg = tomllib.loads(path.read_text())
    modules, models = cfg.get("module", {}), cfg.get("model", {})
    sensors: dict[str, Sensor] = {}

    for sid, s in cfg.get("sensor", {}).items():
        model = models[s["model"]]
        module = modules[s["module"]]
        units = model.get("units", "").replace("degC", "°C")

        if "tc_type" in model:
            kind = "thermocouple"
            volts, eng = (0.0, 1.0), (0.0, 1.0)
            cal = f"Type {model['tc_type']}, built-in CJC. DAQmx returns °C directly."
        elif "sensitivity_mv_v" in model:
            kind = "bridge"
            full_scale_v = model["sensitivity_mv_v"] / 1000 * model["excitation_v"]
            volts, eng = (0.0, full_scale_v), (0.0, model["capacity"])
            cal = (f"{model['sensitivity_mv_v']:g} mV/V at {model['excitation_v']:g} V excitation, "
                   f"{model['capacity']:g} {units} full scale")
        else:
            kind = "voltage"
            volts, eng = tuple(model.get("volts", (0.0, 10.0))), tuple(model.get("eng", (0.0, 10.0)))
            cal = f"{volts[0]:g} to {volts[1]:g} V  ->  {eng[0]:g} to {eng[1]:g} {units}"

        sensors[sid] = Sensor(
            id=sid,
            tag=s.get("tag", sid.upper()),
            system=s.get("system", "other"),
            label=s.get("label", ""),
            model=s["model"],
            kind=kind,
            units=units,
            device=module["device"],
            channel=s["channel"],
            rate_hz=float(module.get("rate_hz", 10)),
            terminal=model.get("terminal", "differential"),
            input_range_v=tuple(model.get("range_v", (-10.0, 10.0))),
            volts=volts,
            eng=eng,
            range=tuple(model.get("range", eng)),
            warn=(s.get("warn_low"), s.get("warn_high")),
            alarm=(s.get("alarm_low"), s.get("alarm_high")),
            decimals=int(model.get("decimals", 1)),
            tc_type=model.get("tc_type", "T"),
            cal_text=cal,
        )

    # grouped by system, then pressure, thrust, temperature, flow, then by number
    systems = list(load_systems(path))
    kinds = {"pt": 0, "lc": 1, "tc": 2, "fm": 3}

    def key(item):
        sid, s = item
        number = int("".join(ch for ch in s.tag.split("-")[0] if ch.isdigit()) or 0)
        return (systems.index(s.system) if s.system in systems else 99, kinds.get(sid[:2], 9), number)

    return dict(sorted(sensors.items(), key=key))


# --------------------------------------------------------------------------- storage

class Ring:
    """Fixed-size history for one sensor. One thread writes, any number read."""

    def __init__(self, capacity: int):
        self.cap = capacity
        self.t = np.zeros(capacity)
        self.raw = np.zeros(capacity, dtype=np.float32)
        self.eng = np.zeros(capacity, dtype=np.float32)
        self.count = 0  # total samples ever written, used as a cursor
        self.lock = threading.Lock()

    def write(self, t: np.ndarray, raw: np.ndarray, eng: np.ndarray) -> None:
        n = len(t)
        if n > self.cap:
            t, raw, eng, n = t[-self.cap:], raw[-self.cap:], eng[-self.cap:], self.cap
        with self.lock:
            i = self.count % self.cap
            first = min(n, self.cap - i)
            for dst, src in ((self.t, t), (self.raw, raw), (self.eng, eng)):
                dst[i:i + first] = src[:first]
                dst[:n - first] = src[first:]
            self.count += n

    def since(self, cursor: int) -> tuple[np.ndarray, np.ndarray, np.ndarray, int]:
        """Everything written after `cursor`, oldest first, plus the new cursor."""
        with self.lock:
            end = self.count
            start = max(cursor, end - self.cap)
            n = end - start
            if n <= 0:
                return _EMPTY_F64, _EMPTY_F32, _EMPTY_F32, end
            i = start % self.cap
            if i + n <= self.cap:
                sl = slice(i, i + n)
                return self.t[sl].copy(), self.eng[sl].copy(), self.raw[sl].copy(), end
            head = self.cap - i
            return (np.concatenate((self.t[i:], self.t[:n - head])),
                    np.concatenate((self.eng[i:], self.eng[:n - head])),
                    np.concatenate((self.raw[i:], self.raw[:n - head])),
                    end)


_EMPTY_F64 = np.zeros(0)
_EMPTY_F32 = np.zeros(0, dtype=np.float32)

Listener = Callable[[Sensor, np.ndarray, np.ndarray, np.ndarray], None]


# --------------------------------------------------------------------------- backend

class Backend:
    def __init__(self, sensors: dict[str, Sensor], source: str = "sim", systems: dict[str, str] | None = None):
        self.sensors = sensors
        self.systems = systems or {"other": "Other"}
        self.source_name = source
        self.rings = {sid: Ring(int(s.rate_hz * HISTORY_S) + 1) for sid, s in sensors.items()}
        self.listeners: list[Listener] = []
        self.started_at = time.time()
        self._source = SimSource(self) if source == "sim" else DaqmxSource(self)
        self.recorder = Recorder(self)
        self.add_listener(self.recorder.on_block)

    # ---- GUI side ------------------------------------------------------------

    def start(self) -> None:
        self.started_at = time.time()
        self._source.start()

    def stop(self) -> None:
        self.recorder.stop()
        self._source.stop()

    def read_since(self, sid: str, cursor: int) -> tuple[np.ndarray, np.ndarray, int]:
        """New (times, eng values) for a sensor since `cursor`. Returns the next cursor."""
        t, eng, _, cursor = self.rings[sid].since(cursor)
        return t, eng, cursor

    def cursor_back(self, sid: str, seconds: float) -> int:
        """A cursor that replays the last `seconds` of data. Used to backfill a new plot."""
        ring = self.rings[sid]
        return max(0, ring.count - int(seconds * self.sensors[sid].rate_hz))

    def window(self, sid: str, seconds: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """(times, eng, raw) for the last `seconds`."""
        t, eng, raw, _ = self.rings[sid].since(self.cursor_back(sid, seconds))
        return t, eng, raw

    def latest(self, sid: str) -> tuple[float, float, float] | None:
        """(time, eng, raw) of the newest sample, or None before the first one."""
        ring = self.rings[sid]
        with ring.lock:
            if ring.count == 0:
                return None
            i = (ring.count - 1) % ring.cap
            return float(ring.t[i]), float(ring.eng[i]), float(ring.raw[i])

    def tare(self, sid: str, seconds: float = 0.5) -> float:
        """Zero a bridge sensor on the last half second of readings. Returns the new offset in volts."""
        s = self.sensors[sid]
        _, _, raw = self.window(sid, seconds)
        if s.kind == "bridge" and len(raw):
            s.zero_v = float(np.mean(raw))
        return s.zero_v

    def add_listener(self, fn: Listener) -> None:
        """fn(sensor, times, raw, eng) runs on the acquisition thread for every new block. Keep it fast."""
        self.listeners.append(fn)

    # ---- source side ---------------------------------------------------------

    def write(self, sensor: Sensor, t: np.ndarray, raw: np.ndarray) -> None:
        raw = raw.astype(np.float32)
        eng = sensor.to_eng(raw).astype(np.float32)
        self.rings[sensor.id].write(t, raw, eng)
        for fn in self.listeners:
            fn(sensor, t, raw, eng)


_backend: Backend | None = None


def get_backend() -> Backend:
    """One backend per process, shared by the P&ID page and the sensor screen."""
    global _backend
    if _backend is None:
        _backend = Backend(load_sensors(), source=os.environ.get("SPIRIT_SOURCE", "sim").lower(),
                           systems=load_systems())
    return _backend


# --------------------------------------------------------------------------- NI-DAQmx

class DaqmxSource:
    """One continuous task per module, each read on its own thread.

    Not bench tested yet. Things to check on the real chassis:
      - the 9205 and 9213 tasks running at the same time (AI timing engines on the chassis)
      - differential pairing on the 9205 (ai0 pairs with ai8 and so on)
      - TDMS logging: set SPIRIT_LOG_DIR to log raw data straight from the driver
    """

    def __init__(self, backend: Backend):
        self.backend = backend
        self.stop_event = threading.Event()
        self.threads: list[threading.Thread] = []

    def start(self) -> None:
        by_device: dict[str, list[Sensor]] = {}
        for s in self.backend.sensors.values():
            by_device.setdefault(s.device, []).append(s)
        for device, sensors in by_device.items():
            th = threading.Thread(target=self._run, args=(device, sensors), daemon=True, name=f"daq-{device}")
            th.start()
            self.threads.append(th)

    def stop(self) -> None:
        self.stop_event.set()
        for th in self.threads:
            th.join(timeout=2)

    def _run(self, device: str, sensors: list[Sensor]) -> None:
        import nidaqmx
        from nidaqmx.constants import (ADCTimingMode, AcquisitionType, CJCSource, LoggingMode,
                                       LoggingOperation, TerminalConfiguration, ThermocoupleType)
        from nidaqmx.stream_readers import AnalogMultiChannelReader

        terminals = {
            "differential": TerminalConfiguration.DIFF,
            "rse": TerminalConfiguration.RSE,
            "nrse": TerminalConfiguration.NRSE,
        }
        rate = sensors[0].rate_hz
        block = max(1, int(rate * READ_PERIOD_S))

        with nidaqmx.Task(f"spirit_{device}") as task:
            for s in sensors:
                if s.kind == "thermocouple":
                    ch = task.ai_channels.add_ai_thrmcpl_chan(
                        s.physical_channel, name_to_assign_to_channel=s.id,
                        min_val=s.range[0], max_val=s.range[1],
                        thermocouple_type=ThermocoupleType[s.tc_type], cjc_source=CJCSource.BUILT_IN)
                    ch.ai_adc_timing_mode = ADCTimingMode.HIGH_SPEED
                else:
                    task.ai_channels.add_ai_voltage_chan(
                        s.physical_channel, name_to_assign_to_channel=s.id,
                        terminal_config=terminals.get(s.terminal, TerminalConfiguration.DEFAULT),
                        min_val=s.input_range_v[0], max_val=s.input_range_v[1])

            # big driver buffer so a slow GUI frame never overflows it
            task.timing.cfg_samp_clk_timing(rate, sample_mode=AcquisitionType.CONTINUOUS,
                                            samps_per_chan=int(rate * 10))

            log_dir = os.environ.get("SPIRIT_LOG_DIR")
            if log_dir:
                Path(log_dir).mkdir(parents=True, exist_ok=True)
                stamp = time.strftime("%Y-%m-%d_%H%M%S")
                task.in_stream.configure_logging(str(Path(log_dir) / f"{stamp}_{device}.tdms"),
                                                 logging_mode=LoggingMode.LOG_AND_READ,
                                                 operation=LoggingOperation.CREATE_OR_REPLACE)

            reader = AnalogMultiChannelReader(task.in_stream)
            buf = np.zeros((len(sensors), block))
            task.start()
            # Sample k is at t0 + k/rate on the module clock. Good enough for plotting;
            # if we need tighter sync between modules, share a start trigger.
            t0, k = time.time(), 0
            while not self.stop_event.is_set():
                reader.read_many_sample(buf, number_of_samples_per_channel=block, timeout=10.0)
                t = t0 + (k + np.arange(block)) / rate
                k += block
                for row, s in enumerate(sensors):
                    self.backend.write(s, t, buf[row])


# --------------------------------------------------------------------------- simulator

CYCLE_S = 40.0               # one fake hot fire every 40 s
FIRE_ON, FIRE_OFF = 14.0, 19.0


def _burn(tc, tau_on, tau_off):
    """0 before ignition, rises to 1 during the burn, falls back after cutoff."""
    on = 1 - np.exp(-np.clip(tc - FIRE_ON, 0, None) / tau_on)
    at_off = 1 - math.exp(-(FIRE_OFF - FIRE_ON) / tau_on)
    off = at_off * np.exp(-np.clip(tc - FIRE_OFF, 0, None) / tau_off)
    # slow things (nozzle temp) are still cooling from the last fire when the cycle wraps,
    # so carry that tail over or the trace jumps at the wrap
    carry = at_off * np.exp(-(tc + CYCLE_S - FIRE_OFF) / tau_off)
    return np.where(tc < FIRE_ON, 0.0, np.where(tc < FIRE_OFF, on, off)) + carry


def _overshoot(tc, zeta, f_n, tau_off):
    """Second order step at ignition. Chamber pressure overshoots a little on startup."""
    x = np.clip(tc - FIRE_ON, 0, None)
    wn = 2 * math.pi * f_n
    wd = wn * math.sqrt(1 - zeta**2)
    step = 1 - np.exp(-zeta * wn * x) * (np.cos(wd * x) + zeta / math.sqrt(1 - zeta**2) * np.sin(wd * x))
    tail = np.exp(-np.clip(tc - FIRE_OFF, 0, None) / tau_off)
    return np.where(tc < FIRE_ON, 0.0, np.where(tc < FIRE_OFF, step, tail))


def _ring(tc, t_event, freq, decay):
    """Damped ringing after a valve slams, like water hammer."""
    x = tc - t_event
    return np.where(x >= 0, np.exp(-np.clip(x, 0, None) / decay) * np.sin(2 * math.pi * freq * x), 0.0)


def _pulse(tc, t_on, t_off, tau):
    x_on = np.clip(tc - t_on, 0, None)
    x_off = np.clip(tc - t_off, 0, None)
    return np.where(tc < t_on, 0.0, (1 - np.exp(-x_on / tau)) * np.where(tc < t_off, 1.0, np.exp(-x_off / tau)))


# Each entry: (cycle time, hard start?) -> engineering values, noise gets added later.
def _chamber(tc, hard):
    return 300 * np.where(hard, _overshoot(tc, 0.35, 7.0, 0.09), _overshoot(tc, 0.55, 7.0, 0.09))


_PROFILES: dict[str, Callable[[np.ndarray, np.ndarray], np.ndarray]] = {
    "pt_01": lambda tc, hard: 2842 - 40 * _burn(tc, 2.0, 9.0),
    "pt_02": lambda tc, hard: 560 - 12 * _burn(tc, 0.3, 0.8) + 5 * _ring(tc, FIRE_ON, 3.0, 0.4),
    "pt_03": lambda tc, hard: 2838 - 30 * _burn(tc, 2.0, 9.0),
    "pt_04": lambda tc, hard: 558 - 10 * _burn(tc, 0.3, 0.8) + 4 * _ring(tc, FIRE_ON, 3.2, 0.4),
    "pt_05": lambda tc, hard: 2210 - 15 * _burn(tc, 1.0, 6.0),
    "pt_06": lambda tc, hard: (120 - 12 * _pulse(tc, FIRE_ON - 0.1, FIRE_ON + 0.4, 0.08)
                               - 12 * _pulse(tc, FIRE_OFF, FIRE_OFF + 0.5, 0.08)),
    "pt_07": lambda tc, hard: 551 - 30 * _burn(tc, 0.6, 1.5),
    "pt_08": lambda tc, hard: 548 - 26 * _burn(tc, 0.6, 1.5),
    "pt_09": lambda tc, hard: 545 - 58 * _burn(tc, 0.15, 0.1) - 30 * _ring(tc, FIRE_ON, 28, 0.12) + 70 * _ring(tc, FIRE_OFF, 24, 0.15),
    "pt_10": lambda tc, hard: 542 - 50 * _burn(tc, 0.15, 0.1) - 26 * _ring(tc, FIRE_ON, 31, 0.12) + 60 * _ring(tc, FIRE_OFF, 27, 0.15),
    "pt_11": lambda tc, hard: 3 + 422 * _burn(tc, 0.06, 0.08) + 18 * _ring(tc, FIRE_ON + 0.05, 45, 0.1),
    "pt_12": lambda tc, hard: 3 + 430 * _burn(tc, 0.07, 0.09) + 15 * _ring(tc, FIRE_ON + 0.05, 41, 0.1),
    "pt_13": _chamber,
    "tc_01": lambda tc, hard: -182.6 + 0.3 * np.sin(2 * math.pi * tc / CYCLE_S),
    "tc_02": lambda tc, hard: -176.0 + 0.4 * np.sin(2 * math.pi * tc / CYCLE_S) + 1.5 * _burn(tc, 2.0, 10.0),
    "tc_03": lambda tc, hard: 21.3 + 0 * tc,
    "tc_04": lambda tc, hard: 21.8 - 0.4 * _burn(tc, 2.0, 10.0),
    "tc_05": lambda tc, hard: -171 - 9 * _burn(tc, 1.5, 10.0),
    "tc_06": lambda tc, hard: 21.0 - 1.2 * _burn(tc, 1.5, 10.0),
    "tc_07": lambda tc, hard: 22 + 235 * _burn(tc, 3.0, 12.0),
    "lc_thrust": lambda tc, hard: 3.65 * _chamber(tc, hard),
    "fm_01": lambda tc, hard: 18.2 * _burn(tc, 0.12, 0.1),
    "fm_02": lambda tc, hard: 12.4 * _burn(tc, 0.12, 0.1),
}


class SimSource:
    """Fake test stand. Runs a 5 s hot fire every 40 s with realistic-ish noise:
    white noise, 60 Hz pickup on the fast channels, and combustion roughness on Pc.
    Data goes through the same volts -> eng conversion as the real hardware."""

    def __init__(self, backend: Backend):
        self.backend = backend
        self.stop_event = threading.Event()
        self.thread: threading.Thread | None = None
        self.rng = np.random.default_rng()

    def start(self) -> None:
        self.thread = threading.Thread(target=self._run, daemon=True, name="sim")
        self.thread.start()

    def stop(self) -> None:
        self.stop_event.set()
        if self.thread:
            self.thread.join(timeout=2)

    def _run(self) -> None:
        sensors = list(self.backend.sensors.values())
        t0 = time.time()
        p0 = time.perf_counter()
        made = {s.id: 0 for s in sensors}
        while not self.stop_event.is_set():
            elapsed = time.perf_counter() - p0
            for s in sensors:
                due = int(elapsed * s.rate_hz)
                n = due - made[s.id]
                if n <= 0:
                    continue
                k = made[s.id] + np.arange(n)
                t = t0 + k / s.rate_hz
                made[s.id] = due
                eng = self._signal(s, t, t - t0)
                self.backend.write(s, t, s.to_volts(eng))
            time.sleep(0.005)

    def _signal(self, s: Sensor, t: np.ndarray, since_start: np.ndarray) -> np.ndarray:
        cycle = (since_start + 6.0) / CYCLE_S     # first fire ~8 s after launch
        tc = (cycle % 1) * CYCLE_S
        hard = np.floor(cycle) % 3 == 1           # every third fire is a hard start that trips the alarms
        span = s.range[1] - s.range[0]
        profile = _PROFILES.get(s.id, lambda x, _: s.range[0] + 0.3 * span + 0 * x)
        y = profile(tc, hard)

        if s.kind == "thermocouple":
            noise = 0.08
        elif s.kind == "bridge":
            noise = 0.6
        else:
            noise = 0.00017 * span      # about 0.5 psi on a 3000 psi transducer
        y = y + self.rng.normal(0, noise, len(t))

        if s.rate_hz >= 500:
            y = y + 1.6 * noise * np.sin(2 * math.pi * 60 * t)    # mains pickup, what the LP filter is for
        if s.id in ("pt_13", "lc_thrust"):
            rough = _burn(tc, 0.05, 0.05)
            y = y + rough * (self.rng.normal(0, 3.5, len(t)) + 2.0 * np.sin(2 * math.pi * 180 * t))
        return y


# --------------------------------------------------------------------------- recording

class Recorder:
    """Writes every sample of every sensor to CSV while it's on.

    One file per sensor in runs/<start time>/, columns: time_unix, time_s (since start),
    raw (volts, or degC for thermocouples), value (engineering units). Samples queue up
    on the acquisition thread and a writer thread formats them a few times a second,
    so the DAQ never waits on the disk.
    """

    def __init__(self, backend: Backend):
        self.backend = backend
        self.folder: Path | None = None
        self.started_at = 0.0
        self.samples = 0
        self._q: queue.SimpleQueue = queue.SimpleQueue()
        self._on = False
        self._thread: threading.Thread | None = None

    @property
    def active(self) -> bool:
        return self._on

    def start(self) -> Path:
        if self._on:
            return self.folder
        self.started_at = time.time()
        self.samples = 0
        self.folder = RUNS_DIR / time.strftime("%Y-%m-%d_%H%M%S", time.localtime(self.started_at))
        self.folder.mkdir(parents=True, exist_ok=True)
        meta = {
            "started": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(self.started_at)),
            "source": self.backend.source_name,
            "sensors": {sid: {"tag": s.tag, "label": s.label, "units": s.units, "rate_hz": s.rate_hz,
                              "channel": s.physical_channel, "calibration": s.cal_text, "zero_v": s.zero_v}
                        for sid, s in self.backend.sensors.items()},
        }
        (self.folder / "run.json").write_text(json.dumps(meta, indent=2))
        self._on = True
        self._thread = threading.Thread(target=self._write_loop, daemon=True, name="recorder")
        self._thread.start()
        return self.folder

    def stop(self) -> Path | None:
        if not self._on:
            return self.folder
        self._on = False
        if self._thread:
            self._thread.join(timeout=5)
        return self.folder

    def on_block(self, s: Sensor, t: np.ndarray, raw: np.ndarray, eng: np.ndarray) -> None:
        if self._on:
            self._q.put((s.id, t, raw, eng))

    def _write_loop(self) -> None:
        files = {}
        try:
            while self._on or not self._q.empty():
                time.sleep(0.25)
                pending: dict[str, list] = {}
                while not self._q.empty():
                    sid, t, raw, eng = self._q.get()
                    pending.setdefault(sid, []).append((t, raw, eng))
                for sid, blocks in pending.items():
                    fh = files.get(sid)
                    if fh is None:
                        s = self.backend.sensors[sid]
                        raw_units = "degC" if s.kind == "thermocouple" else "V"
                        fh = files[sid] = open(self.folder / f"{s.tag}.csv", "w", newline="")
                        fh.write(f"time_unix,time_s,raw_{raw_units},value_{s.units.replace('°', 'deg')}\n")
                    t = np.concatenate([b[0] for b in blocks])
                    keep = t >= self.started_at      # the first block can start a few ms before the button
                    t = t[keep]
                    if not len(t):
                        continue
                    cols = np.column_stack((t, t - self.started_at,
                                            np.concatenate([b[1] for b in blocks])[keep],
                                            np.concatenate([b[2] for b in blocks])[keep]))
                    # one big % format is a lot faster than np.savetxt row by row
                    fh.write(("%.6f,%.6f,%.7g,%.7g\n" * len(t)) % tuple(cols.ravel()))
                    self.samples += len(t)
        finally:
            for fh in files.values():
                fh.close()
