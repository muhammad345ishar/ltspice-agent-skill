# LTspice CLI automation

## Native LTspice 17.2.4 on macOS

Run `python scripts/ltspice_run.py probe` to identify the executable. For the
native 17.2.4 app the runner reads `Contents/Info.plist` and reports the version
without starting LTspice. On this build, `-help`, `-version`, `-netlist` and the
Windows schematic simulation command can open the GUI and wait for input.

Use a `.net` or `.cir` SPICE deck with this batch simulator. For an `.asc`, open
a scratch copy in LTspice and click **Run** to generate the companion `.net`.
Keep relative `.include` files in the same layout as the original circuit.
Read the generated deck for native connectivity or reuse it for batch runs.
Passing schematic drawing records directly to `-b` makes the simulator parse
them as SPICE statements.

| Runner command | Native arguments |
|---|---|
| `python scripts/ltspice_run.py run filter.net` | `-b filter.net` |
| `python scripts/ltspice_run.py run filter.cir --ascii` | `-ascii -b filter.cir` |

The deck path must immediately follow `-b`. Both commands were checked with
the shipped stepped RC deck. The default RAW contains binary samples. `--ascii`
writes the samples as text under `Values:` in a UTF-16LE RAW file.
[Stepped RC deck](../examples/skill_samples/rc_ac_step/rc_ac_step.net)

On this build, `ltspice_run.py run schematic.asc` and `ltspice_run.py netlist
schematic.asc` exit immediately with the GUI instructions. `ltspice_asc.py
netlist schematic.asc` can still return a `geometric-fallback` result. Its
`warnings` include the reason and any symbol or connectivity limitations.

## Other builds and Wine

The runner selects the native Mac commands only for the LTspice app bundle
with the matching version and executable. Other versions, Windows executables
and standalone wrappers keep the following command paths. Verify support on
the installed build.

| Operation | Arguments |
|---|---|
| Batch simulation | `-b -Run <input>` |
| Batch simulation with text RAW | `-ascii -b -Run <input>` |
| Native schematic netlist | `-netlist <schematic.asc>` |
| Capability probe | `-help`, then `-version` |

`--ltspice` accepts an executable path or a wrapper name on `PATH`. Automatic
discovery checks `LTspice`, `ltspice`, `XVIIx64.exe` and `LTspice.exe` on
`PATH`, then `/Applications/LTspice.app/Contents/MacOS/LTspice`. A Wine
wrapper can start the Windows executable and translate the input path to its
Wine drive mapping. Outputs must be accessible next to the input on the host.

## Outputs and failures

`run_headless` looks for `<stem>.raw` and `<stem>.log` next to the input.
`emit_netlist` expects `<stem>.net` next to the schematic. With parallel runs,
use a separate scratch directory for each circuit that shares an output stem.

The runner records each output's file identity, size and modification time
before launching LTspice and compares them after the process exits. An output
qualifies when it first appears or one of those attributes changes. An
unchanged file remains stale even if the previous simulation finished a
fraction of a second ago. An empty scratch directory also works on filesystems
whose timestamps cannot distinguish rapid in-place rewrites of the same size.

- `run_headless` returns `raw` and `log` paths for refreshed files. It sets a
  missing or unchanged output to `None` and lists unchanged filenames in
  `stale_outputs`. A run that refreshes neither file raises an error.
- `emit_netlist` returns a freshly written `.net` or raises an error. Schematic
  extraction uses the same check before reading the netlist.
- A nonzero exit reports stderr or stdout. A simulation failure with a newly
  written log also names the log. Check the log's `errors` before quoting
  simulation results. A current log can describe a failed simulation.
- A missing executable raises `FileNotFoundError`. The default timeout is 300
  seconds for simulation, 120 seconds for netlist generation and 15 seconds per
  command for the generic probe. `--timeout` overrides the first two.

The CLI writes JSON on success. `run` includes `ltspice_binary`, `schematic`
(the input path, including a deck), `duration_s`, `raw`, `log`, `stale_outputs`,
`stdout` and `stderr`. `netlist` includes `ltspice_binary`, `schematic` and
`netlist`. `probe` includes `binary` and `commands`. The native 17.2.4 probe
also includes `version`, `version_source` and `guidance`, with an empty
`commands` map. Other probes include the command return codes and output, or
the timeout diagnostic. [Runner implementation](../scripts/ltspice_run.py)
