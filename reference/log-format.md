# LTspice `.log` format

Written next to the schematic after a run (`rc.asc` → `rc.log`). Plain text,
but subject to the **same encoding traps as `.asc`**: LTspice may write UTF-16LE
with no BOM. Decode with `read_ltspice_text()` from `scripts/ltspice_common.py`,
never a bare `open()`.

Parsed by `scripts/ltspice_log.py`.

## Overall shape

A real LTspice 17.2.4 transient log, complete and verbatim apart from the path:

```
LTspice 17.2.4 for MacOS
Circuit: * diffamp_delayed_window.asc
Start Time: Sun Aug 23 01:51:48 2026
Warning: Multiple definitions of model "bc847b" Type: BJT
solver = Normal
Maximum thread count: 12
tnom = 27
temp = 27
method = modified trap
CompressWinPoints = 1024
WARNING: Node VO2 is floating.

WARNING: Less than two connections to node vo2.  This node is used by c3.
Direct Newton iteration for .op point succeeded.
Total elapsed time: 2.386 seconds.
```

Order is not guaranteed. Parse by line shape, not by position.

## Run context

The banner and the `key = value` / `key: value` block are worth capturing, not
discarding: `temp` and `method` change how the results must be read (a run at
`temp = 27` is not comparable to one at 85, and `modified trap` versus `gear`
affects damping of ringing). `scripts/ltspice_log.py` returns these as
`ltspice_version`, `circuit` and a `settings` dict.

**Trap:** several diagnostic lines are shaped exactly like a setting —
`WARNING: Node VO2 is floating.` parses as key `WARNING`, value
`Node VO2 is floating.` A naive `key: value` sweep files warnings as settings.
Classify diagnostics first, or exclude any line matching the warning/error
patterns from the settings sweep.

## `.measure` results

This is where naive parsers fail. The value is usually **after `=`**, not after
the colon.

**1. Windowed / expression measure.** The standard single-run form:

```
vpp: MAX(v(out))-MIN(v(out))=2.5 FROM 0 TO 0.001
```

Name before `:`, expression next, value after `=`, then an optional
`FROM a TO b` window. A pattern of `name: <number>` matches nothing here and
yields an empty measurement list for a perfectly healthy log.

**2. Point measure**, with `at` instead of a window:

```
vmid: v(out)=2.49999 at 0.0005
```

LTspice 17.2.4 uses different case for two point measurements. In the first
line below, `FIND` measured gain at a specified frequency. In the second,
`WHEN` measured the frequency at which a condition became true.

```
gain: mag(v(vout))=(-1.44507dB,0°) at 1000
numeric: mag(v(vout))=.7 AT 1623.72
```

Keep the original case when reading the log. The lowercase `at` gives the
position of a measured value. With uppercase `AT`, the parser returns 1623.72
as both `value` and `at` and preserves `mag(v(vout))=.7` as the condition.

**3. Multi-line TRIG/TARG measure.** The first line is *not* the result — the
final indented line repeats the measure name and carries the answer:

```
tr: trig=1.4999 at 1.0055e-05
	targ=3.4999 at 2.7069e-05
	tr=1.7014e-05
```

Reading `1.4999` as `tr` is a real trap: it is a trigger threshold, not a time.

LTspice 17.2.4 also writes a compact duration result with the two crossing
locations. The [Wien bridge log](../examples/wien_bridge/wien_reference.log)
has this line:

```
tp=0.0101355 FROM 0.0200701 TO 0.0302056
```

The parser returns the duration as `value` and the crossings as `from` and
`to`.

**4. Stepped table.** With `.step` active, each measure becomes a table with one
row per step:

```
Measurement: vpp
  step	MAX(v(out))-MIN(v(out))	vpp
     1	2.5	2.5
     2	1.25	1.25
```

The header names each column. LTspice may label the result column by the
measure name or by its expression and append `at`, `FROM`, or `TO`
coordinates. `ltspice_log.py` returns tables as `stepped_measurements` and
also flattens results into `measurements` with a one-based `step` number.
The flattened entry carries the result expression when the header gives one,
along with any `at`, `from`, or `to` columns. If the result cell is missing or
the columns cannot be aligned, its `value` is `null`.

### AC result encoding

The [stepped RC log](../examples/skill_samples/rc_ac_step/rc_ac_step.log)
contains these native results:

```
Measurement: cutoff
  step  mag(v(vout)/v(vin))=1/sqrt(2)
     1  1591.58

Measurement: gain
  step  mag(v(vout)/v(vin))  at
     1  (-1.44507dB,0°)      1000

Measurement: phase
  step  ph(v(vout)/v(vin))   at
     1  (30.1414dB,180°)     1000
```

The cutoff is a frequency in Hz. The gain and phase rows each report the
expression result in polar form at 1 kHz. This applies even to a signed
real `ph(...)` result. The 180° in the displayed tuple supplies the negative
sign, so `(30.1414dB,180°)` decodes to about −32.14° for this expression.

For these tuples the parser returns `value_bode` with `magnitude_db` and
`phase_degrees`. It also returns the signed linear `value` for a real
result at 0° or ±180°. A general complex result is available via
`value_bode`, with `value` set to `null`. A displayed `-infdB`
corresponds to zero and is represented by `magnitude_db: null`.

## Operating point block

Emitted by `.op`. Note the blank line **after** the header — a parser that ends
the block on the first blank line captures nothing:

```
       --- Operating Point ---

V(out):	2.5	voltage
V(in):	5	voltage
I(R1):	0.0025	device_current
```

Format is `name:<tab>value<tab>type`. Types seen: `voltage`,
`device_current`, `subckt_current`. Returned as the `operating_point` dict.

## Step directives

Echoed when `.step` is present:

```
.step r=1000
.step r=2000
```

Step 1 corresponds to the first echoed parameter set. Each table row and its
flattened measurement include a `step_directive` string, such as `r=1000`.
The string preserves all assignments for a nested sweep. A row whose step
number has no corresponding echo has `step_directive: null`.

When a crossing falls outside the sweep, LTspice can print
`Measurement "name" FAIL'ed`. The parser puts this line in `warnings`.
In a stepped AC run with a crossing on only some steps, LTspice 17.2.4 also
printed a numeric zero for the missing crossings. Before accepting a reported
crossing at 0 Hz, check that the waveform spans that frequency and
that adjacent samples bracket the requested level.

## Fourier / THD

Present when `.four` is used:

```
Fourier components of V(out)
...
Total Harmonic Distortion: 0.123456%
```

Returned as `total_harmonic_distortion_percent`.

## Warnings and errors

Check `errors` **before** quoting any number. A convergence failure invalidates
the results printed before it.

Strings that indicate a failed or degraded run:

- `Fatal error:` — run did not complete
- `Time step too small` — convergence failure, results untrustworthy
- `Analysis aborted`
- `failed to converge`
- `Iteration limit reached`
- `Singular matrix` — usually a floating node or missing ground
- `WARNING: Less than two connections to node <N>` — dangling net; often the
  actual bug in the user's schematic and worth surfacing unprompted
- `WARNING: Node <N> is floating`
- `Missing model` / `Unknown subcircuit` — netlist will be incomplete

`ltspice_log.py` classifies lines containing `error`, `fatal`, `aborted` or
`failed to converge` as errors, and lines containing `warning` as warnings.
This is deliberately broad; read the `raw` text before drawing conclusions.

**Casing is inconsistent.** The same real log contains both `Warning: Multiple
definitions of model ...` and `WARNING: Node VO2 is floating.` Match
case-insensitively.

Note that a floating-node warning is not an error — the run above completed with
eight warnings and produced valid output. Do not escalate warnings to failure,
but do surface dangling-net warnings, since they are usually the real bug in the
schematic.

## Timing

```
Total elapsed time: 0.043 seconds.
```

Returned as `elapsed_seconds`. A suspiciously long time next to few output
points suggests convergence trouble even without an explicit error.

## Validation status

`scripts/log_selftest.py` checks real output and spec-derived fixtures.

Real LTspice 17.2.4 logs cover UTF-16LE decoding, run settings, diagnostics,
stepped cutoff and gain/phase results, and transient expression/window and
duration results. The AC log came from the same macOS GUI run as the RAW
fixture. Only the absolute path in its `Circuit` line was replaced with
`rc_ac_step.asc`. Single-run `FIND`, `WHEN`, and `FAIL'ed` examples in the
log self-test reproduce lines from separate native batch runs.

The operating-point block, the multiline trigger/target format, and failure
strings use spec-derived fixtures. Coverage of `.noise`, `.tf`, and other
analysis-specific summaries remains unverified.
