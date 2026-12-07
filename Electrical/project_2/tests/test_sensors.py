"""Quick checks for the sensor screen backend. No hardware or browser needed.

    python -m pytest project_2/tests        (from Electrical/)
"""
import numpy as np
import pytest
from scipy import signal

from project_2.backend import Ring, load_sensors
from project_2.filters import default_spec, design
from project_2.limits import ALARM, OK, WARN, LimitMonitor


@pytest.fixture(scope="module")
def sensors():
    return load_sensors()


def test_config_loads_every_sensor(sensors):
    assert len(sensors) == 23
    assert sensors["pt_01"].kind == "voltage"
    assert sensors["lc_thrust"].kind == "bridge"
    assert sensors["tc_01"].kind == "thermocouple"
    assert sensors["pt_13"].warn == (None, 330.0)
    assert sensors["pt_09"].tag == "PT9-OX-PROP"


def test_pressure_conversion(sensors):
    pt = sensors["pt_01"]
    assert pt.to_eng(np.array([0.0, 5.0, 10.0])) == pytest.approx([0, 1500, 3000])
    assert pt.to_volts(pt.to_eng(np.array([2.5]))) == pytest.approx([2.5])


def test_load_cell_conversion(sensors):
    lc = sensors["lc_thrust"]
    # 3 mV/V at 10 V is 30 mV full scale
    assert lc.to_eng(np.array([0.030])) == pytest.approx([3000])


def test_ring_wraps_and_keeps_order():
    ring = Ring(10)
    for start in range(0, 25, 5):
        t = np.arange(start, start + 5, dtype=float)
        ring.write(t, t.astype(np.float32), t.astype(np.float32))
    t, eng, raw, cursor = ring.since(0)
    assert list(t) == list(range(15, 25))     # only the last 10 survive
    assert cursor == 25
    t, *_ = ring.since(22)
    assert list(t) == [22, 23, 24]


def test_limits_have_hysteresis(sensors):
    m = LimitMonitor(sensors)
    pc = sensors["pt_13"]
    t = np.zeros(1)
    m.check(pc, t, np.array([335.0]))
    assert m.levels["pt_13"] == WARN
    m.check(pc, t, np.array([325.0]))          # under 330, but inside the 30 psi deadband
    assert m.levels["pt_13"] == WARN
    m.check(pc, t, np.array([290.0]))
    assert m.levels["pt_13"] == OK
    m.check(pc, t, np.array([370.0]))
    assert m.levels["pt_13"] == ALARM
    assert [e.level for e in m.events_after(0)] == [WARN, OK, ALARM]


def test_lowpass_kills_60hz(sensors):
    spec = default_spec(1000)
    spec["lp"]["on"] = True
    sos = np.array(design(spec, 1000)[0]["sos"])
    t = np.arange(0, 2, 0.001)
    hum = np.sin(2 * np.pi * 60 * t)
    out = signal.sosfilt(sos, hum)[1000:]
    assert np.abs(out).max() < 0.02


def test_recorder_writes_csv(tmp_path, monkeypatch, sensors):
    import time
    from project_2 import backend as b
    monkeypatch.setattr(b, "RUNS_DIR", tmp_path)
    be = b.Backend(sensors)
    folder = be.recorder.start()
    s = sensors["pt_01"]
    t = time.time() + np.arange(5) / 1000
    be.write(s, t, np.full(5, 5.0))
    time.sleep(0.4)
    be.recorder.stop()
    lines = (folder / "PT1-OX-PRS.csv").read_text().splitlines()
    assert lines[0] == "time_unix,time_s,raw_V,value_psig"
    assert len(lines) == 6
    assert float(lines[1].split(",")[3]) == pytest.approx(1500)
