# Verify a stepped RC low-pass filter

The [sample directory](../examples/skill_samples/rc_ac_step/) contains the schematic, the native netlist, the complete binary waveform and log, and the saved plot. A 1 V AC source drives a 10 kΩ series resistor. The output is the voltage across the shunt capacitor, which steps from 10 nF to 20 nF.

## Read the result offline

From the skill directory, run these with Python's standard library.

```bash
python3 scripts/netlist_selftest.py
python3 scripts/raw_selftest.py
python3 scripts/log_selftest.py
python3 scripts/ltspice_log.py examples/skill_samples/rc_ac_step/rc_ac_step.log
```

The connectivity test compares each terminal with LTspice's saved netlist. The positive source terminal and R1 pin 1 share `Vin`. R1 pin 2 and C1 pin 1 share `Vout`. The negative source terminal and C1 pin 2 share ground. This also checks the rotated resistor in the [transient version](../examples/skill_samples/rc_lowpass.asc). Before repair, LTspice assigned five separate `NC_` nodes and issued eight wiring warnings, even though it produced a waveform file.

The waveform test computes the complex ratio `V(vout)/V(vin)` and checks it against `1/(1 + j·2πfRC)` for every stored sample. The two sweeps each contain 401 points. The log echoes `cap_value=1e-08` first and `cap_value=2e-08` second. Associate each sweep with its log entry. Colors depend on the viewer settings.

| Capacitance | Calculated cutoff | LTspice cutoff | Gain at 1 kHz | Phase at 1 kHz |
| --- | ---: | ---: | ---: | ---: |
| 10 nF | 1,591.55 Hz | 1,591.58 Hz | −1.44507 dB | −32.142° |
| 20 nF | 795.77 Hz | 795.783 Hz | −4.11474 dB | −51.488° |

At each cutoff, the gain is `1/√2` (−3.0103 dB) and the phase is −45°. The analytical frequency `1/(2πRC)` falls between stored samples. Interpolating the magnitude from the RAW file gives 1,591.5814 Hz and 795.7826 Hz. The native `.meas` log prints the same crossings to its displayed precision.

Read the column headers when interpreting a stepped `.meas` table. For example, the first `phase` row is `(30.1414dB,180°)` followed by `1000`. LTspice displays the real result of `ph(...)` in polar form. The angle of 180° supplies the minus sign, so the measured phase is `-10**(30.1414/20)` degrees. The last column gives the 1,000 Hz probe frequency. [Log field definitions](log-format.md)

## Repeat the measurement on macOS 17.2.4

1. Copy the `.asc` and same-named `.plt` into a scratch folder so the run writes its own results. Open the schematic in LTspice. Inspect the wire endpoints and the clearance between the rotated resistor's value and the title.
2. Click **Run** in the schematic window. LTspice writes the `.net`, `.raw` and `.log` beside the schematic. With the matching `.plt` present, the waveform window opens directly on both steps of the transfer function. The solid curves show gain against the left axis and the dotted curves show phase against the right axis.
3. For another circuit, use **Add Trace(s)** in the waveform window to enter the output-to-input ratio. Save the waveform window with **Command-S** to retain the plot settings. Open other schematics from the schematic window. **Command-O** in the waveform viewer opens a plot-settings chooser.
4. Read the native measurement rows in the log and compare them with the corresponding RAW trace, step and frequency. A new schematic or new part values need their own results. The stored files are a reference for the circuit in this directory. [Capture formats](raw-format.md) · [Batch runs](cli-automation.md)
