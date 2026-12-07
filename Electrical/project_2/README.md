# Sensor screen (Project 2)

Live plots for every sensor on the cDAQ, grouped by system, with a P&ID that shows which
system is healthy and which isn't. Runs in a browser, works without hardware.

![sensor screen](docs/assets/sensor-screen.png)

Everything for Project 2 is in this folder. How to *use* the screen, task by task, is in
[docs/user-guide.md](docs/user-guide.md). This file covers running it, what it does, and working on the code.

## Run guide

You need Python 3.12 or newer (`python --version` to check, python.org to install). No NI hardware
or drivers are needed to try it, it runs on a built-in simulator.

**1. Get the code** (skip if you already have the repo)

```powershell
git clone https://github.com/masonmiao-cs124/SPIRIT.git
cd SPIRIT/Electrical
```

**2. Install, first time only**

Windows:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[gui]"
```

Mac / Linux:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e ".[gui]"
```

**3. Start it**

```powershell
.\.venv\Scripts\python.exe -m project_2      # Windows
.venv/bin/python -m project_2                 # Mac / Linux
```

Your browser opens http://localhost:8082/sensors. If it doesn't, open that address yourself.
The header says **Simulated data** while it's on the simulator. A fake hot fire happens every 40 s.

**4. Stop it** with `Ctrl+C` in the terminal. Next time, only step 3.

**On the real test stand**

1. Install the NI-DAQmx driver and check in NI MAX that the chassis shows up as `cDAQ1`.
2. Close any NI MAX test panels (only one program can use a module at a time).
3. Install the hardware extras once: `pip install -e ".[gui,hardware]"` (same python as above).
4. Start it with `--hardware` on the end of the command in step 3.

| Option | Does |
| --- | --- |
| `--hardware` | read the real cDAQ instead of the simulator |
| `--port 8090` | use a different port |
| `--no-browser` | don't open a browser tab |

**If something's off**

| Problem | Fix |
| --- | --- |
| `address already in use` | it's already running somewhere, or use `--port 8090` |
| `No module named project_2` | run the command from inside the `Electrical` folder |
| Fonts look plain | the fonts come from Google Fonts, so the laptop is offline. Everything still works |
| A sensor is grey | no data is coming from it. On hardware, check its wiring and channel in `Electrical/config/channels.toml` |

## Screenshots

**Main screen.** System boxes on top, plots grouped by system, P&ID and event log on the right.

![main screen](docs/assets/sensor-screen.png)

**Focus mode.** Double click a system box to see only that system, big and simple.

![focus mode](docs/assets/focus-mode.png)

**P&ID panel.** Click a system and its lines light up, with live readings underneath. The oxidizer feed here is mid-burn.

![P&ID panel](docs/assets/pid-panel.png)

**Detail view.** Click a big number for calibration, limits, live stats, filters and CSV or PNG download.

![detail view](docs/assets/detail-view.png)

**View menu.** Turn parts of the screen on and off.

![view menu](docs/assets/view-menu.png)

**On a phone.** Everything stacks.

<img src="docs/assets/phone.png" alt="phone layout" width="300">

## Features

- Live time plots at full rate (1 kHz pressure and thrust, 10 Hz thermocouples), 5/10/30/60 s windows
- Sensors grouped into systems (engine, oxidizer feed, fuel feed, oxidizer press, fuel press, GN2 actuation)
- System boxes that go green / yellow / red, with the problem written out in words
- P&ID side panel in the same layout as the fluids P&ID, coloured by system status, animated while flowing
- Warn and alarm limits checked on every raw sample, with hysteresis, latched until acknowledged
- Display filters per sensor: low pass, high pass, FIR. They never touch the stored data
- Detail view per sensor: calibration, operating range, live stats, tare for the load cell
- Record button: every sample of every sensor to CSV, plus events and calibration
- Export: plotted sensors, last 2 minutes of everything, limit events, last recording, single sensor CSV or PNG
- Drag to plot and reorder, foldable and draggable cards and panels, resizable side panel
- View menu to turn parts of the screen on and off, remembered per browser
- Focus mode: double click a system box to see only that system, one big tile per sensor
- Built-in help (the `i` button), keyboard shortcuts, works on phone, tablet and big monitors
- Small animations: the time window bubble, smooth zoom between windows, staggered cards, pulsing warning dots
- Simulator with a hot fire every 40 s (every third one trips the alarms) so everything can be tested on a laptop

## How it works

```
cDAQ or simulator thread
  └─ backend.write()           volts -> engineering units, into a ring buffer per sensor (120 s)
       ├─ limits.LimitMonitor  checks every block at full rate, before any filtering
       ├─ backend.Recorder     queues blocks, a writer thread turns them into CSV
       └─ app.Screen.push()    30x a second per browser tab, only the new samples
            └─ static/bus.js   the browser's copy of the data, filters, one draw loop for every plot
```

- **Python** (`app.py`) builds the page with NiceGUI and owns everything that matters: which sensors
  are plotted, limit states, recording, export.
- **The browser** (`static/bus.js` and the `sx_*.js` components) only draws. Samples arrive as base64
  float32, filters run there on a copy, and one `requestAnimationFrame` loop draws all the plots.
  Nothing is sent per frame.
- **Config** is all in [`Electrical/config/channels.toml`](../config/channels.toml), shared with the rest of the
  electrical code. No sensor, channel, calibration or limit is hard coded here.

## Files

| File | What's in it |
| --- | --- |
| `app.py` | the page: header, system boxes, plot cards, side panels, detail view, record, export, help text |
| `backend.py` | config loading, ring buffers, NI-DAQmx reader, simulator, CSV recorder. **Owner: Myles** |
| `limits.py` | warn/alarm checks, hysteresis, latching, the event list |
| `filters.py` | filter design with scipy (the browser runs them) |
| `widgets.py` | Python side of each browser component |
| `sx_trace.js` | one scrolling plot |
| `sx_readout.js` | the big dot-matrix number and range bar |
| `sx_pid.js` | the P&ID drawing |
| `sx_live.js` | small live numbers in chips and lists |
| `sx_stream.js` | window and pause buttons, and the entry point for pushed data |
| `static/bus.js` | browser data store, filters, draw loop, hover highlight, View settings, panel resize |
| `static/scope.css` | all the styling. Colours and fonts are the variables at the top |
| `tests/test_sensors.py` | conversion, ring buffer, limits, filters, recorder |
| `docs/user-guide.md` | how to use the screen, task by task |
| `docs/assets/` | the screenshots in this README |

## Adding onto it

**A new sensor.** Add a line under `[sensor]` in `Electrical/config/channels.toml`:

```toml
pt_14 = { tag = "PT14-OX-PROP", system = "ox_prop", model = "px309_3kg10v", module = "ni9205",
          channel = "ai24", label = "Ox pump inlet", warn_high = 600.0 }
```

It shows up in its system box, the plots, the recorder and the exports with no code changes.
To put it on the P&ID, add its tag's first part to `POS` in `sx_pid.js`:
`PT14: [x, y, pipe_x, pipe_y, 'r']` (bubble centre, where its stub meets the pipe, label side).
To give it a realistic simulator signal, add it to `_PROFILES` in `backend.py`, otherwise it gets a flat noisy line.

**A new sensor model.** Add a `[model.<name>]` block. Use `volts`/`eng` for anything linear,
`sensitivity_mv_v`/`excitation_v`/`capacity` for a bridge, or `tc_type` for a thermocouple. Something
else (a lookup table, a polynomial) goes in `Sensor.to_eng()` and `load_sensors()` in `backend.py`.

**A new system.** Add it under `[system]` in `channels.toml` and point sensors at it. Its box and plot
card appear automatically. For the P&ID, add its lines to `PIPES` in `sx_pid.js` keyed by the same
system name, and a tank to `TANKS` or a label to `CAPTIONS` if it needs one.

**Different limits.** `warn_high`, `alarm_high`, `warn_low`, `alarm_low` on the sensor line. How far a
value has to come back before a warning clears is `DEADBAND` in `limits.py`.

**A new filter type.** Return another stage from `design()` in `filters.py`: `{"kind": "sos", "sos": ...}`
for IIR or `{"kind": "fir", "taps": ..., "delay": ...}` for FIR. The browser already runs both. Add
its default to `default_spec()` and a chip to the list in `FilterCell` in `app.py`.

**A new View switch.** Add the key to `VIEW` in `static/bus.js`, a row to `view_menu()` in `app.py`,
and two CSS rules in `scope.css`: what it hides (`html:not(.sx-v-<key>) ...`) and its switch's on state
(copy one of the `html.sx-v-...` lines).

**Something in the detail view.** `open_detail()` in `app.py`. Use `kv("Name", "value")` for another
row in a column, and update it in `update_stats()` if it's live.

**Colours and fonts.** The variables at the top of `scope.css`: each status has a light shade (text, lines)
and a dark shade (borders, fills), Illinois orange is for accents only, Illinois blue means selected or
plotted. The plot colours are `C` at the top of `sx_trace.js`, the P&ID status colours are `COLOR` in
`sx_pid.js`. Fonts are Archivo, Doto and Martian Mono from Google Fonts; offline it falls back to system fonts.

**Real hardware.** Start with `--hardware`. `DaqmxSource` in `backend.py` makes one continuous task per
module and reads 20 ms blocks. It hasn't been on the bench yet; its docstring lists what to check.
Set `SPIRIT_LOG_DIR` to also have DAQmx write raw TDMS files.

**Connecting to the main P&ID (Project 1).** Both screens can run in one process: import
`project_2.app` in the P&ID app before `ui.run()` and `/sensors` comes with it. Live values are
`get_backend().latest(sid)`, and `/sensors?sensor=pt_13` opens straight into a sensor's detail view.

### What the GUI needs from the backend

If `backend.py` gets rewritten, keep these working and the screen won't notice:

| Call | Returns |
| --- | --- |
| `get_backend()` | the shared `Backend` |
| `backend.sensors`, `backend.systems` | what's in channels.toml |
| `backend.read_since(sid, cursor)` | `(times, values, next_cursor)` |
| `backend.cursor_back(sid, seconds)` | cursor that replays the last N seconds |
| `backend.window(sid, seconds)` | `(times, eng, raw)` |
| `backend.latest(sid)` | `(time, eng, raw)` or `None` |
| `backend.tare(sid)` | new zero offset in volts |
| `backend.recorder.start()` / `.stop()` | the run folder |
| `backend.add_listener(fn)` | calls `fn(sensor, times, raw, eng)` for every block |

## Tests

```powershell
.\.venv\Scripts\python.exe -m pip install pytest
.\.venv\Scripts\python.exe -m pytest project_2/tests
```

## Still open

- Bench test `DaqmxSource` on the real chassis
- Real limits and labels from fluids (the current ones are placeholders)
- Flow meter part and calibration
- PT13-ENG and TC7-ENG are test article sensors on spare channels until those parts are bought
- Valve states on the P&ID once the digital outputs go through the backend
- Remembering card order and plotted sensors between reloads (View settings and panel width already are)
