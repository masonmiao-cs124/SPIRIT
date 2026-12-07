"""Display filters.

Python designs the coefficients (scipy), the browser runs them on its copy of the data.
That keeps toggling instant and means the logged data and limit checks never see a filter.

A filter spec for one sensor looks like:
    {"lp": {"on": True, "hz": 20}, "hp": {"on": False, "hz": 0.5}, "fir": {"on": False, "hz": 25}}
"""
from __future__ import annotations

from scipy import signal

IIR_ORDER = 4
MAX_TAPS = 101


def default_spec(rate_hz: float) -> dict:
    return {
        "lp": {"on": False, "hz": round(min(20.0, rate_hz / 10), 3)},
        "hp": {"on": False, "hz": round(min(0.5, rate_hz / 100), 3)},
        "fir": {"on": False, "hz": round(min(25.0, rate_hz / 8), 3)},
    }


def clamp_cutoff(hz: float, rate_hz: float) -> float:
    nyquist = rate_hz / 2
    return float(min(max(hz, nyquist * 0.001), nyquist * 0.95))


def fir_taps(hz: float, rate_hz: float) -> int:
    # roughly 4 samples per cutoff period on each side, odd so the delay is a whole sample
    n = int(4 * rate_hz / hz)
    n = max(5, min(MAX_TAPS, n))
    return n | 1


def design(spec: dict, rate_hz: float) -> list[dict]:
    """Turn a spec into stages the browser can run in order: high pass, low pass, then FIR."""
    stages = []
    if spec["hp"]["on"]:
        sos = signal.butter(IIR_ORDER, clamp_cutoff(spec["hp"]["hz"], rate_hz), btype="highpass",
                            fs=rate_hz, output="sos")
        stages.append({"kind": "sos", "sos": sos.tolist(), "dc": False})
    if spec["lp"]["on"]:
        sos = signal.butter(IIR_ORDER, clamp_cutoff(spec["lp"]["hz"], rate_hz), btype="lowpass",
                            fs=rate_hz, output="sos")
        stages.append({"kind": "sos", "sos": sos.tolist(), "dc": True})
    if spec["fir"]["on"]:
        hz = clamp_cutoff(spec["fir"]["hz"], rate_hz)
        taps = signal.firwin(fir_taps(hz, rate_hz), hz, fs=rate_hz)
        # linear phase, so the browser can shift it back by half the length and line it up
        stages.append({"kind": "fir", "taps": taps.tolist(), "delay": (len(taps) - 1) / 2 / rate_hz})
    return stages


def describe(spec: dict, rate_hz: float) -> str:
    parts = []
    if spec["hp"]["on"]:
        parts.append(f"HP {clamp_cutoff(spec['hp']['hz'], rate_hz):g} Hz")
    if spec["lp"]["on"]:
        parts.append(f"LP {clamp_cutoff(spec['lp']['hz'], rate_hz):g} Hz")
    if spec["fir"]["on"]:
        hz = clamp_cutoff(spec["fir"]["hz"], rate_hz)
        lag_ms = (fir_taps(hz, rate_hz) - 1) / 2 / rate_hz * 1000
        parts.append(f"FIR {hz:g} Hz, {lag_ms:g} ms lag")
    return " · ".join(parts) if parts else "none"
