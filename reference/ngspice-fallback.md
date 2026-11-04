# Simulating without LTspice (ngspice fallback)

Use this when `ltspice_run.py probe` finds no LTspice binary (a cloud sandbox, CI,
Linux without Wine) but the user wants real numbers: peak voltage, frequency,
distortion. ngspice is an open-source SPICE engine that reads nearly the same
netlist language. Running it turns "built and structurally checked, not
simulated" into "simulated in ngspice".

## What it proves, and what it doesn't

- **Proves:** how the circuit in the netlist behaves (start-up, amplitude,
  frequency, distortion).
- **Does not prove:** that the `.asc` is wired the way the netlist says. In
  fallback mode the netlist comes from the same pin table the builder used to
  place the parts, so the wiring is still unchecked. Ask for an LTspice screenshot
  for that, as before, and report both checks separately.
- ngspice models can differ slightly from LTspice's built-in ones. Expect
  agreement to within a few percent, not exactly the same numbers.

## Installing ngspice in a sandbox

`apt-get install ngspice` often fails ("Unable to locate package"). conda-forge has
it, and micromamba is a single binary from GitHub:

```bash
curl -sSL -o /usr/local/bin/micromamba \
  https://github.com/mamba-org/micromamba-releases/releases/latest/download/micromamba-linux-64
chmod +x /usr/local/bin/micromamba
micromamba create -y -p /opt/ng -c conda-forge ngspice     # ~1-3 min
/opt/ng/bin/ngspice -v
```

`asc_to_ngspice.py` looks for `ngspice` on `PATH` and at `/opt/ng/bin/ngspice`.
If neither the network nor conda-forge is reachable, say so and fall back to the
screenshot route. Don't claim results.

## One command: `.asc` → deck → run

```bash
python scripts/asc_to_ngspice.py circuit.asc -o circuit.cir \
    --wrdata wave.txt --signal "v(out)" --signal "v(in)" --run
```

It prints JSON with `notes` (every change it made) and, with `--run`,
`returncode`, `errors` and `log_tail`. Read the notes and pass the relevant ones
on to the user. `wave.txt` columns are `time v1 time v2 ...` (ngspice repeats the
time column for each signal), ready for `numpy.loadtxt`.

## LTspice → ngspice differences the script handles

| LTspice | ngspice | Script action |
|---|---|---|
| `U1 ... LF353` (opamp2 instance) | subcircuit calls must start with `X` | renames to `XU1` |
| `1N4148`, `2N3904`, `2N3906`, `2N2222` resolve from LTspice's own `standard.*` libs | no built-in libs: an undefined model is an error | appends a generic `.model` unless a directive or an included file already defines it |
| `.tran 40m` | needs Tstep | `.tran <Tstop/1000> 40m` |
| `.tran 0 40m 0 0.2u` | Tstep 0 rejected | Tstep = Tmax (or Tstop/1000) |
| `.meas ... FROM 30m TO 40m`, `.four f N P V(x)`, `.step` | different or unsupported syntax | commented out as `* [ltspice-only]` and listed in notes |
| `; comment` TEXT | n/a | dropped |

Re-express the measurements yourself in numpy from the `--wrdata` output (below).
Don't hand-translate `.meas` lines one by one.

## Parts that aren't in LTspice's library (vendor op-amps etc.)

Stock LTspice has no LF353, TL072, NE5532 and so on. The pattern that works in
**both** LTspice and ngspice:

1. Save the vendor subcircuit (`.SUBCKT LF353 1 2 3 4 5 ... .ENDS`) as
   `LF353.lib` **next to the `.asc`**.
2. Place `Opamps\opamp2` with `--value LF353` (the subcircuit name).
3. Add `.include LF353.lib` as a directive.

The usual 5-pin op-amp macromodel order (IN+, IN−, V+, V−, OUT) matches opamp2's
SpiceOrder, so no pin remapping is needed. Check the `.SUBCKT` header comment of
any model you use; a model with a different pin order will connect wrong without
any error. Deliver the `.lib` together with the `.asc`, because LTspice fails on a
missing include.

## Oscillators need a kick

A perfectly balanced simulation starts at the DC operating point (0 V) and stays
there in both simulators. Seed it:

```
.ic V(np)=10m
.tran 0 40m 0 0.2u uic
```

`uic` ("use initial conditions") skips the operating-point solve so the `.ic`
takes effect. Put the kick on a node inside the feedback loop.

## Measuring from the waveform: don't trust single-period Fourier

ngspice's `fourier` (and LTspice's `.four` with one period) analyses only the last
period at the frequency **you give it**. If the real frequency is off by even
1 % (4.93 vs 4.98 kHz, typical for op-amp oscillators), THD (total harmonic
distortion) comes out inflated. Instead:

```python
import numpy as np
d = np.loadtxt("wave.txt"); t, v = d[:, 0], d[:, 1]
dt = 0.2e-6; tu = np.arange(20e-3, 40e-3, dt)       # steady state only, ~100 cycles
y = np.interp(tu, t, v); y -= y.mean()               # resample to uniform steps
Y = np.abs(np.fft.rfft(y * np.blackman(len(y)))); k = Y.argmax()
h = [Y[int(round(n*k))-3:int(round(n*k))+4].max() for n in range(1, 11)]
thd = np.sqrt(sum(x*x for x in h[1:])) / h[0] * 100
f0 = np.fft.rfftfreq(len(y), dt)[k]
```

For frequency, counting rising zero crossings over many cycles is more precise than
the FFT bin.

## Tuning a value

Write the value as a parameter so you can sweep it: `--value "{Rf}"` on the part
plus `.param Rf=16.5k`. In ngspice, loop in the shell (rewrite the `.param` line,
re-run) because `.step` is LTspice-only. Then set the chosen value in the `.asc`.

## Worked example

`examples/wien_bridge/` is an LF353 Wien bridge oscillator (R = 6.8k, C = 4.7n,
diode amplitude control) built with the builder commands.
`scripts/ngspice_selftest.py` converts it and, when ngspice is present, checks it
oscillates at about 5 V peak and about 4.93 kHz.
