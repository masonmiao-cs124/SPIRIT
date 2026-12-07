# SPIRIT Electrical and Data Acquisition

This repository contains the live piping and instrumentation diagram (P&ID)
prototype and sensor validation work for the University of Illinois
Subscale Propulsion Integration, Research, and Instruction Testbed (SPIRIT).
See the [electrical overview](documentation/electrical-overview.md) for the preliminary
design and project scope.

## Run the P&ID demo

Run these commands from the repository root with Python 3.12 or newer.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[gui]"
.\.venv\Scripts\python.exe -m spirit.ui.app
```

Open [localhost:8081](http://localhost:8081). Hover over a component to inspect
it, drag components and connect ports in edit mode, or turn on simulated
readings to see live updates. The demo runs without NI hardware.

[P&ID demo screenshot](docs/assets/live_pid_gui.png)

## Run the sensor screen (Project 2)

Live plots for every sensor in [channels.toml](config/channels.toml), grouped by
system, with display filters, latching limit warnings, a P&ID status panel, and
CSV recording and export. Same install as above, then:

```powershell
.\.venv\Scripts\python.exe -m project_2
```

Opens [localhost:8082/sensors](http://localhost:8082/sensors) on the simulator. Add
`--hardware` to read the real cDAQ. Details are in the
[Project 2 README](project_2/README.md).

## Repository guide

- [Project 2](project_2/) is the sensor screen: code, docs, screenshots and tests all in one folder.
- [Application code](src/spirit/) contains the P&ID UI and the existing DAQ GUI helper.
- [Channel configuration](config/channels.toml) records the draft channel map.
  Its placeholder values are for reference. The bench scripts currently define
  their settings in Python.
- [Hardware test scripts](src/spirit/hardware_tests/) cover load-cell and
  thermocouple measurements. Install their Python dependencies with
  `python -m pip install -e ".[hardware]"` in your virtual environment.
  The bench also requires the NI-DAQmx driver and hardware.
- [DAQ GUI example](previous_code/live_daq_gui.py) uses both extras
  (`python -m pip install -e ".[gui,hardware]"`) and can write to real digital
  outputs. Use it only on an approved bench setup.
- [Thermocouple analysis](plot_generation/thermocouple/) regenerates the processed
  plots from the logs in [thermocouple data and results](data_and_results/thermocouple/).
- [DAQ development notes](src/spirit/daq/daq-notes.md) capture open prototype work.
