---
name: ltspice
description: "Generate new LTspice .asc schematics and .cir netlists from named component pins. Read, edit and verify LTspice schematics and symbols, run simulations, and interpret .net, .raw, .log or .plt files, including offline wiring checks and analysis of saved runs with Python."
---

**Generate a new schematic and netlist with Python alone.** Copy the [RC pin map](examples/from_pins/rc_filter.json) and specify each component's symbol, value and pin connections. For example, `"pins": {"A": "Vin", "B": "Vout"}` connects a resistor between those two nets.

```bash
python3 scripts/ltspice_generate.py build examples/from_pins/rc_filter.json --output-dir build
```

This writes `build/rc_filter.asc` and `build/rc_filter.cir`. The generator positions short, labeled wires at the stock symbol pins and checks every ordered terminal against the input. Equal labels join across the sheet. See the [supported symbols and native verification command](reference/authoring-asc.md#generate-both-files-from-named-pins).

Hard warning first: never read `.asc` or `.asy` with a plain `open()` text decode guess. Use [scripts/ltspice_asc.py](scripts/ltspice_asc.py) and [scripts/ltspice_asy.py](scripts/ltspice_asy.py), or manually apply this decode order: BOM, UTF-16LE no-BOM heuristic (`b[1]==0 and b[3]==0`), strict UTF-8, then cp1252. Never use replacement decoding because it corrupts component values containing `µ`.

Second warning: in LTspice, `M` means **milli**, not mega. `1M` is 1/1000 the value of `1Meg`. Before reporting or writing any value with an SI prefix, read [reference/spice-dialect.md](reference/spice-dialect.md).

Routing tree:

1) User has a schematic (`.asc`) and wants to understand or edit it
- Primary script: [scripts/ltspice_asc.py](scripts/ltspice_asc.py)
- Format details: [reference/asc-format.md](reference/asc-format.md)
- Value/prefix rules before quoting or writing numbers: [reference/spice-dialect.md](reference/spice-dialect.md)
- For edits, use `set-value`, `add-directive`, `remove-directive`, or `add-comment`. Set `--x`, `--y`, and `--size` to position and size new text.
- To establish connectivity, use a native netlist generated from the current schematic when available. On macOS 17.2.4, opening the schematic and clicking **Run** writes the netlist beside it. Offline, use the geometric fallback and inspect its warnings.
- The fallback's built-in pin offsets for stock parts (`res`, `cap`, `voltage`, `npn`, `pnp`, `sw`, `opamp2`, …) were checked against the LTspice 17.2.4 `lib/sym`, but your library may differ. Pass `--symbol-dir <LTspice lib/sym>` to resolve them from the real files. Always read the `warnings` list before quoting connectivity: a `GEOMETRY FAILURE` warning means every pin landed on its own node and the netlist describes a disconnected circuit — report that, do not describe it as the circuit.

2) User wants to create a new schematic (`.asc`) or netlist (`.cir`) from scratch
- For the ten supported stock symbols, use [ltspice_generate.py](scripts/ltspice_generate.py) with the pin map above. Run `verify DESIGN.json CIRCUIT.asc` for an offline wiring check. After exporting the current schematic in LTspice, run `verify DESIGN.json CIRCUIT.net` for an independent terminal comparison.
- For custom symbols or a specified continuous-wire layout, use the [coordinate builder](scripts/ltspice_asc.py) commands `new`, `add-symbol`, `add-wire`, `add-flag`, `add-directive` and `add-comment`. Read the pin positions from the relevant `.asy`.
- Read [reference/authoring-asc.md](reference/authoring-asc.md) first: the record grammar, the 16-unit grid, the y-down coordinate/rotation system, and how a component pin only connects when a wire endpoint or flag lands exactly on its absolute pin coordinate.
- Value/prefix rules before writing numbers: [reference/spice-dialect.md](reference/spice-dialect.md).
- Check which node each component terminal belongs to. Use LTspice's current netlist as an independent reference. Offline, pass real `.asy` files to `netlist --force-fallback --symbol-dir` when available. With stock pin data, run the [offline connectivity tests](scripts/netlist_selftest.py) and report any uncertain symbol or junction in the user's design.
- Inspect the open schematic for gaps at pins, crowded labels and crossings. Use terminal order and node names in the netlist for electrical checks. Report which checks you performed and identify the simulator when reporting waveforms. The [stepped RC example](reference/stepped-rc.md) walks through both native and offline verification.
- **Vendor parts not in stock LTspice** (LF353, TL072, …): save the `.SUBCKT` as a `.lib` next to the `.asc`, place `Opamps\opamp2` with `--value <subckt name>`, and add `.include <file>.lib`. Ship the `.lib` with the `.asc`. Details: [reference/ngspice-fallback.md](reference/ngspice-fallback.md).
- For an oscillator that sits at an equilibrium, check supply polarity, feedback and startup conditions. The [Wien bridge worked example](reference/wien-bridge-check.md) explains its 10 mV seed, the two feedback probes and its measured startup. Choose initial conditions to suit the circuit.
- **Tunable values:** put `{Rf}` on the part and `.param Rf=16.5k` in a directive, so sweeping means editing one line.
- Layout rules (readable schematics, not just valid ones):
  - Space parallel branches at least 320 units apart; a resistor plus its two labels needs about 150 units.
  - Keep part values short: move expressions like `{if(b3,Ron,Roff)}` into `.param S3=…` and put `{S3}` on the part.
  - Run ground legs vertically. Sideways ground symbols collide with labels.
  - Put an op-amp's feedback resistor well above the op-amp so it clears the VCC/VEE flags.
  - Split directive blocks into separate `TEXT` records, about 24 units per line, and never let two blocks share a column.
  - Put the title and notes at the top as `;` comments.
  - Write `.asc` files with CRLF line endings.

3) User has a symbol (`.asy`)
- Primary script: [scripts/ltspice_asy.py](scripts/ltspice_asy.py)
- Format details: [reference/asy-format.md](reference/asy-format.md)

4) User has waveform output (`.raw`) or asks for plotted/derived numeric results
- Primary script: [scripts/ltspice_raw.py](scripts/ltspice_raw.py)
- Format details: [reference/raw-format.md](reference/raw-format.md)
- The header's `Offset` field must be **added** to every x value; it is non-zero whenever a transient run delays data collection (`.tran 0 10.02 10` stores times 0..0.02 with `Offset: 10`). `ltspice_raw.py` applies it and reports `x_offset`. If you read the payload by hand instead, times will be wrong by exactly that offset and will still look plausible.
- AC (`Flags: complex`) samples are `[real, imaginary]` pairs. Use `magnitude_phase()` for magnitude/dB/degrees; never report the real part alone as "the value".
- `.step` runs are concatenated in one file. Use the `steps` index ranges to separate them before comparing runs.
- Match each sweep to the matching log's parameter order. [validate_raw_log.py](scripts/validate_raw_log.py) checks file structure and solver errors. For a numerical check, compare the same trace, step, coordinate and units. See the [worked RC comparison](reference/stepped-rc.md).

5) User has a log (`.log`) or asks for `.measure`/solver results
- Primary script: [scripts/ltspice_log.py](scripts/ltspice_log.py)
- Format details: [reference/log-format.md](reference/log-format.md)
- Always check the `errors` list before quoting numbers. A convergence failure invalidates the results that precede it.
- Warnings are not errors: a run with floating-node warnings can still be valid. Do not escalate, but do surface `Less than two connections to node` warnings, which usually indicate a real wiring mistake.
- `settings` carries `temp` and `method`; mention them if the user compares runs.
- In AC `.meas` results, the trailing `at` field is the frequency. LTspice may display even a signed real result as a dB/angle pair. Follow the [log format](reference/log-format.md) before assigning units to a gain or phase.

6) User asks to run simulation or emit authoritative netlist
- Primary script: [scripts/ltspice_run.py](scripts/ltspice_run.py)
- CLI behavior details: [reference/cli-automation.md](reference/cli-automation.md)
- Run `ltspice_run.py probe` first to confirm a usable binary before promising results.

7) User has a netlist (`.net`, `.cir`) or plot settings (`.plt`)
- These are plain text with the same encoding traps as `.asc`. Decode with `read_ltspice_text()` from [scripts/ltspice_common.py](scripts/ltspice_common.py), then read directly. There is no dedicated parser and none is needed.
- A native `.net` gives the terminal order and connections for the schematic revision that produced it. Generate a fresh copy after changing wires, labels, symbols or directives.
- `.plt` holds plot pane/trace settings only. It contains no circuit or simulation data, so do not infer results from it.

8) No LTspice binary, but the user wants simulated numbers
- Primary script: [scripts/asc_to_ngspice.py](scripts/asc_to_ngspice.py): `.asc` → ngspice deck (`U`→`X` subckt rename, generic `.model`s for LTspice built-in parts like 1N4148/2N3904, `.tran` fixes, LTspice-only `.meas`/`.four`/`.step` commented out), with optional `--wrdata` and `--run`.
- Read [reference/ngspice-fallback.md](reference/ngspice-fallback.md) first: installing ngspice in a sandbox (`apt` usually lacks it; micromamba + conda-forge works), what the run does and doesn't prove, and measuring from waveforms.
- Measure THD and frequency in numpy over many steady-state cycles. Single-period `fourier`/`.four` at a guessed frequency inflates THD when the real frequency is off by even 1 %.
- Report results as "simulated in ngspice (generic models)", never as an LTspice run, and keep the wiring caveat from route 2.

Default schematic summary output:
- Focus on topology and function: power rails, signal path, stages, major component values, and what directives (`.tran`, `.ac`, `.step`, `.meas`) do.
- Include unresolved dependencies (missing symbols, unknown pin mapping, missing binary) explicitly.
- Do not default to record-count telemetry for user-facing answers.

Honest-failure rule:
- If symbol library data is missing and a pin/net cannot be resolved, state that it is unresolved.
- With Python alone, interpret supplied native captures or trace supported geometry. Label analytical predictions, archived measurements and new simulation results according to their source. For a compatible new circuit, route 8 covers ngspice.
- Never silently omit unresolved connections from a netlist-like answer.
- Native LTspice 17.2.4 fixtures cover transient time offset, a two-step complex AC sweep, and AC and transient measurements. FastAccess and other layouts listed in [RAW format](reference/raw-format.md) use synthetic fixtures. These examples can be checked with Python alone.

Write-safety rule:
- Apply targeted semantic edits only.
- Preserve untouched bytes (encoding/BOM/newline style and unchanged lines).
- Never regenerate an entire schematic when changing one component value or one directive.
- When creating a new schematic, follow the [pin-map or coordinate workflow](reference/authoring-asc.md) and verify the resulting terminals.
- After any edit, confirm the change read back. See [scripts/mutation_gate.py](scripts/mutation_gate.py) for the property an edit must satisfy: exactly one changed line, correct readback, encoding/BOM/newline intact.
