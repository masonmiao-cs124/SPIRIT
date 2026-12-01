
## DAQ scripts

1. Figure out how DAQ digital outputs should be written to. (Right now, if a digital-output task is added to SpiritGui, it can only cleanly handle being written to via SpiritGui's switches => no continuous digital patterns/signals can be written to that task.)
2. Consider LPF beforehand, when displaying downsampled data on the GUI (to prevent aliasing)
3. Extend the [DAQ GUI example](../examples/live_daq_gui.py) to support multiple analog-input tasks
4. Standardize SPIRIT's DAQ scripts
5. Per-channel logging option (enables capturing data with better time resolution compared to what is seen from the gui)
6. Evaluate using the [channel map](../config/channels.toml) 
7. If logging functionality is added to DAQ scripts, you could save the data/outputs in a folder called 'runs' (see .gitignore)

Note: make sure to read about the limitations of the specific DAQ and modules you're using.
