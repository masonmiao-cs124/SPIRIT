# Sensor screen: how to use it

Live data from every sensor on the test stand, grouped by system. This page is for using the
screen. The step-by-step run guide, screenshots, and how to add to it are in the
[sensor screen README](../src/spirit/sensors/README.md).

![sensor screen](assets/sensor-screen.png)

## Start it

From `Electrical/`:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[gui]"
.\.venv\Scripts\python.exe -m spirit.sensors.app
```

Your browser opens http://localhost:8082/sensors. Without `--hardware` it runs on the simulator,
and the header says **Simulated data**. Add `--hardware` to read the real cDAQ.

## What's on the screen

| Part | What it's for |
| --- | --- |
| Header | overall status, Record, Export, View, time window, Pause, clock, and the `i` help button |
| System boxes | one per system, colour shows its health, chips show every sensor's live value |
| Plot cards | live plots of the sensors you picked, one card per system |
| P&ID panel | where each sensor sits and which lines are healthy |
| Event log | every warning, alarm and clear, newest first |

## Colours

| | Means |
| --- | --- |
| Green | nominal |
| Yellow | potential failure: past a warning limit, or a warning that cleared but wasn't acknowledged |
| Red | failure: past an alarm limit |
| Grey | no data |
| Blue | something you selected or plotted. Never a status |
| Orange | just accents: headings, the active time window, drop targets. Never a status |

## Everyday tasks

| To | Do this |
| --- | --- |
| Plot a sensor | click its chip, its bubble on the P&ID, or its row in the readings list. Or drag a chip into the plots |
| Remove a plot | the `×` on its row, or click its chip again |
| Check one system | click anywhere on its box (or its line on the P&ID). Click again, or empty P&ID space, to let go |
| See only one system | double click its box (or its Focus button). Back or `Esc` to leave |
| Find a sensor | point at it anywhere and it lights up everywhere else |
| Read exact values | hover a plot. Every plot shows its value at that same moment |
| Acknowledge a warning | `Ack` on its row, or `Ack all` in the header |
| Smooth a noisy plot | turn on `LP` and set the cutoff in Hz. Filters only change the drawing, not the data |
| See calibration and stats | click the big number on a row |
| Zero the load cell | open its details, press `Tare` |
| Record a test | `Record` before, `Stop` after. Files go in `runs/<date_time>/` |
| Get data out | `Export`: what's on screen, the last 2 minutes of everything, the event log, or the last recording |
| Save one plot | open the sensor's details, press `CSV` or `PNG` |
| Make room | `View` turns parts of the screen on and off. Arrows fold cards and panels |
| Rearrange | drag a card or panel by its dotted grip. Drag the left edge of the side panel to resize it |

## Keys

| Key | Does |
| --- | --- |
| `Space` | pause or resume the plots (recording keeps going) |
| `1` `2` `3` `4` | 5, 10, 30 or 60 second window |
| `Esc` | close a popup |

## Recorded files

Each run folder has one CSV per sensor, named by its P&ID tag, with columns
`time_unix, time_s, raw, value`. `raw` is volts (°C for thermocouples), `value` is in engineering
units. `events.csv` lists the limit events and `run.json` records each sensor's channel and
calibration for that run.

## Changing sensors or limits

Everything is in [`config/channels.toml`](../config/channels.toml): which channel each sensor is on,
its P&ID tag, its system, its calibration, and its warn/alarm limits. Restart the app after editing.
