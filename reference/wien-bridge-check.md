# Wien bridge oscillator verification

Open the oscillator schematic with `LF353.lib` beside it. R1 and C1 feed the
non-inverting input `np` from `out`. R2 and C2 complete the bridge to ground.
With 6.8 kΩ and 4.7 nF in each arm, `1/(2πRC)` predicts 4.98 kHz. The inverting
input `nm` receives feedback through R4 and R5. With D1 and D2 off, the initial
gain is `1 + (16.5 kΩ + 10 kΩ)/10 kΩ = 3.65`. The antiparallel diodes shunt R5
as the amplitude grows, reducing the gain. [Schematic](../examples/wien_bridge/Wien_Bridge_Oscillator.asc) · [LF353 model](../examples/wien_bridge/LF353.lib)

## Check the native netlist

The **SPICE Netlist** should contain the following connections. The position of
each node in the `XU1` line follows the bundled `.SUBCKT`'s pin order.

```spice
XU1 np nm vcc vee out LF353
V1 vcc 0 12
V2 0 vee 12
```

`V2 0 vee 12` means ground is 12 V above `vee`, so the negative supply is
−12 V. If LTspice reports `Could not open include file "LF353.lib"`, place the
library beside the schematic and check the filename and `.include` directive.

## Probe startup and steady state

Run the supplied transient analysis. `.ic V(np)=10m` seeds the bridge, and
`uic` tells this transient run to skip the DC operating-point solve. Zoom to
0–2 ms for startup and 30–40 ms for steady state. Use probes referenced to
ground and add `V(np,nm)` to see the difference between the inputs.

| Probe | LTspice 17.2.4 result | What to check |
| --- | --- | --- |
| `V(vcc)`, `V(vee)` | +12 V and −12 V after the first sample | Check both polarities before diagnosing the oscillator. |
| `V(out)` | First reaches 4.9 V in magnitude at about 1.26 ms. Steady state is about ±4.96 V at 4.933 kHz. | Look for startup growth followed by a stable amplitude. |
| `V(np)`, `V(nm)` | Each is about ±1.69 V in steady state, with a maximum instantaneous difference of about 5.7 mV in the last 10 ms. | `np` shows the bridge response. `nm` shows whether the inverting path tracks it. |
| `I(D1)`, `I(D2)` | Each peaks near 120 µA in steady state on its conducting half-cycle. | The current pulses show the amplitude control path conducting. |

In a scratch run with both diodes removed, the same model and supplies reached
10.48 V peak and the two inputs differed by up to 1.22 V. If the output clips
with correct supplies, check that D1 and D2 are connected antiparallel across R5.

## Check the saved results offline

Run these commands from the skill directory.

```bash
python3 scripts/ltspice_log.py examples/wien_bridge/wien_reference.log
python3 scripts/ltspice_asc.py netlist examples/wien_bridge/Wien_Bridge_Oscillator.asc --force-fallback
```

The first command reads a native log excerpt. It preserves the solver settings
and the original measurement lines from a batch run of the netlist emitted by
the Mac app. The excerpt omits local paths, run timestamps, and the Fourier
tables. `vpk` is the maximum output from 30–40 ms (4.95576 V), `tp` is the time
over 50 positive-going zero crossing intervals (10.1355 ms), and `fosc` is
`50/tp` (4933.15 Hz). [Reference log](../examples/wien_bridge/wien_reference.log)

The second command traces the schematic and gives the expected pin order and
supply connections offline. Check its `warnings` field and use `--symbol-dir`
when you have the actual symbol library for the schematic.
