# Creating LTspice schematics and netlists

## Generate both files from named pins

Copy the [RC filter JSON](../examples/from_pins/rc_filter.json) and edit its parts and directives.
Each entry gives an LTspice symbol, an instance name, a SPICE value and a mapping from
pin names to net names. Write the ground net as `"0"`. The generator also accepts `"GND"`
and emits `0`. Use strings for values and nets, including numeric ones.

```json
{"name": "R1", "symbol": "res", "value": "10k", "rotation": "R270", "pins": {"A": "Vin", "B": "Vout"}}
```

```bash
python3 scripts/ltspice_generate.py build examples/from_pins/rc_filter.json --output-dir build
```

- The `.cir` writer visits pins in the symbol's SPICE order. The resistor above becomes
  `R1 Vin Vout 10k` for every rotation and every JSON key order.
- The `.asc` writer places each part in its own area of the sheet. It rotates or mirrors
  the stock pin offsets, draws a short wire from each pin, and labels its free end.
  LTspice electrically joins every occurrence of the same label. Name spelling is
  case-insensitive for nets and instance names. Pin keys use the spelling in the table.
- Before publishing either file, the builder reopens both, traces the schematic wires to
  their labels, and compares the ordered terminal nets to the design. A missing pin, an
  unknown symbol or a connection mismatch stops the build. An existing destination file
  is preserved. Use a fresh output directory to keep another revision.

| Stock symbol | Instance prefix | Pin keys in SPICE order |
|---|---|---|
| `res`, `cap`, `ind` | `R`, `C`, `L` respectively | `A`, `B` |
| `voltage`, `current`, `diode` | `V`, `I`, `D` respectively | `+`, `-` |
| `npn`, `pnp` | `Q` | `C`, `B`, `E`. LTspice adds substrate node `0` to the card. |
| `sw` | `S` | `A`, `B`, `NC+`, `NC-` |
| `Opamps/opamp2` | `U` or `X` | `In+`, `In-`, `V+`, `V-`, `OUT`. LTspice prepends `X` to the schematic name, e.g. `U1` becomes `XU1`. |

The optional `rotation` defaults to `R0` and accepts all eight entries in the transform
table below. The stock pin data comes from LTspice 17.2.4. For another symbol, use the
coordinate builder with the part's own `.asy`, as shown below.

Put top-level SPICE statements such as `.ac`, `.tran`, `.param`, `.model` or
`.include` in the JSON `directives` array, one statement per string. The deck writer
adds `.end`. To simulate semiconductor, switch and subcircuit models, supply their
definitions with `.model`, `.include` or `.lib`. A standalone deck needs explicit
library references for catalog parts. Place relative model files beside the generated
outputs. See [SPICE values and prefixes](spice-dialect.md).

### Check the generated wiring

```bash
# Offline, check the label and terminal at each end of the generated circuit.
python3 scripts/ltspice_generate.py verify examples/from_pins/rc_filter.json build/rc_filter.asc

# After opening build/rc_filter.asc in LTspice and running it, check LTspice's own export.
python3 scripts/ltspice_generate.py verify examples/from_pins/rc_filter.json build/rc_filter.net
```

The first command uses the bundled stock pin geometry and the generated named-wire
layout. The second compares the top-level device terminals in an independently
exported deck. It also works offline when the user supplies that export. These checks
cover wiring. Run the circuit to validate the models, directives and electrical response.

For the RC example, the repository includes a [native netlist from an independently
drawn schematic of the same circuit](../examples/skill_samples/rc_ac_step/rc_ac_step.net).
That file can be passed to `verify` immediately on a machine with only Python.

On LTspice 17.2.4 for macOS, the [generated RC schematic](../examples/from_pins/rc_filter.asc)
and [direct deck](../examples/from_pins/rc_filter.cir) produced identical complex AC
samples and cutoffs of 1,591.58 Hz (10 nF) and 795.783 Hz (20 nF). A separate 88-instance
schematic exercised every symbol above at all eight rotations and mirrors. Its native
export matched every generated device card, including the BJT substrate and op-amp pin order.

## Place components and continuous wires at specific coordinates

Use the [coordinate builder](../scripts/ltspice_asc.py) when the drawing calls for
custom symbols, specific placement or continuous interconnects. Each command appends
a record and reparses the file. See the [schematic record grammar](asc-format.md).

```bash
python scripts/ltspice_asc.py new circuit.asc                    # Version 4 + SHEET header
python scripts/ltspice_asc.py add-symbol circuit.asc res 160 96 --inst R1 --value 10k
python scripts/ltspice_asc.py add-wire   circuit.asc 176 112 176 80
python scripts/ltspice_asc.py add-flag   circuit.asc 176 80 in
python scripts/ltspice_asc.py add-wire   circuit.asc 176 192 176 224
python scripts/ltspice_asc.py add-flag   circuit.asc 176 224 0
python scripts/ltspice_asc.py add-directive circuit.asc ".tran 10m"
python scripts/ltspice_asc.py add-comment circuit.asc "RC low-pass filter" --x 16 --y 32 --size 3
```

`new` writes LTspice-style bytes (CRLF, ASCII). It refuses to overwrite an existing
file unless `--force`. `--encoding {utf-8,cp1252,utf-16le}` and `--newline {crlf,lf}`
are available but the defaults are what you want.

## Minimal file anatomy

```
Version 4
SHEET 1 880 680
<WIRE / FLAG / SYMBOL / TEXT records, in any order>
```

- `Version 4` and one `SHEET 1 <w> <h>` line are the whole header. `880 680` is the
  usual starting sheet; it grows automatically.
- Record order does not matter — LTspice re-sorts on its next save.
- A `SYMBOL` block needs only the `SYMBOL` line plus its `SYMATTR` lines. **Omit
  `WINDOW` records** — LTspice regenerates them at default positions on open. The
  builder omits them for this reason.

## Coordinate system

- Integer units, origin top-left, **+x is right, +y is DOWN** (screen coordinates,
  not math). A pin above another has the smaller `y`.
- Everything snaps to a **16-unit grid**. Keep symbol origins, wire endpoints and
  flags on multiples of 16 or pins will not meet wires.

## Records you place

| Record | Form | Notes |
|---|---|---|
| Component | `SYMBOL <name> <x> <y> <rot>` | `<name>` is the symbol path under LTspice `lib/sym` without `.asy` (e.g. `res`, `cap`, `ind`, `voltage`, `current`, `diode`, `sw`, `npn`, `nmos`, `UniversalOpamp2`). `<rot>` ∈ R0/R90/R180/R270/M0/M90/M180/M270. |
| Name/value | `SYMATTR InstName R1` / `SYMATTR Value 10k` | The **first letter of InstName must match the device** (R/C/L/V/I/D/Q/M/…) or the netlist is wrong. |
| Wire | `WIRE <x1> <y1> <x2> <y2>` | Endpoints join anything sharing that exact coordinate. |
| Net label | `FLAG <x> <y> <label>` | `label` `0` is ground. Same label anywhere = same net. |
| Directive | `TEXT <x> <y> Left <size> !<directive>` | Use `add-directive` for SPICE instructions such as `.tran`. |
| Comment | `TEXT <x> <y> Left <size> ;<comment>` | Use `add-comment` for text displayed on the schematic. |

Pass the text to either command without the record marker. Use `--x` and `--y`
for the text anchor and `--size` for the LTspice size code, which defaults to
`2`. With `--output`, the script saves the edited schematic to a separate file.

## Connectivity: pins must land on wire endpoints

Two things share a node when their coordinates coincide (unioned across wires) or when
they carry the same `FLAG` label. A **component pin connects only when a wire endpoint
or a flag sits exactly on the pin's absolute coordinate**:

```
pin_abs = (symbol_x, symbol_y) + transform(pin_offset, rotation)
```

The rotation transform is y-down and clockwise on screen (see `_transform_offset` /
`_rotate` in the script):

| rot | (dx, dy) → |
|---|---|
| R0 | (dx, dy) |
| R90 | (−dy, dx) |
| R180 | (−dx, −dy) |
| R270 | (dy, −dx) |
| M0 | (−dx, dy) |
| M90 | (dy, dx) |
| M180 | (dx, −dy) |
| M270 | (−dy, −dx) |

Sanity check: under R90 a pin to the right of the origin, `(16,0)`, moves straight
**down** to `(0,16)`. A stock `res` at `R90` therefore has its pins at `(x−16, y+16)`
and `(x−96, y+16)`, a horizontal resistor running left from the origin. This was
checked against a schematic drawn in LTspice itself, not just this script.

So you must know each symbol's pin offsets. Read them from the symbol's `.asy`:

```bash
python scripts/ltspice_asy.py summary /path/to/lib/sym/res.asy   # x, y, SpiceOrder per pin
```

Example — the shipped [my_resistor.asy](../examples/skill_samples/my_resistor.asy) has
pins at offsets `(16,0)` and `(16,96)`: placed at `SYMBOL my_resistor 100 100 R0` its
pins are at `(116,100)` and `(116,196)`; rotated `R90` at `(300,196)` they are at
`(300,212)` and `(204,212)`.

## Pin geometry for stock parts

`PRIMITIVE_PIN_OFFSETS` in the script is the fallback used when no `lib/sym` is
available. Offsets are at R0, listed in SpiceOrder:

| Symbol | Pins | Confirmed by |
|---|---|---|
| `res`, `ind` | A (16,16), B (16,96) | LTspice 17.2.4 `.asy`; DAC build |
| `cap` | A (16,0), B (16,64) | LTspice 17.2.4 `.asy`; Class AB build |
| `diode` | A (16,0), K (16,64) | LTspice 17.2.4 `.asy` |
| `voltage` | + (0,16), − (0,96) | LTspice 17.2.4 `.asy` |
| `current` | (0,0), (0,80) | LTspice 17.2.4 `.asy` |
| `npn`, `pnp` | C (64,0), B (0,48), E (64,96) | LTspice 17.2.4 `.asy`; screenshot of opened schematic |
| `sw` | A (0,16), B (0,96), NC+ (−48,80), NC− (−48,32) | LTspice 17.2.4 `.asy`; screenshot |
| `Opamps\opamp2` | In+ (−32,80), In− (−32,48), V+ (0,32), V− (0,96), OUT (32,64) | LTspice 17.2.4 `.asy`; DAC build |

A `pnp` at **M180** (emitter on top, arrow pointing in) is a tested orientation: its
pins land at C (x+64, y), B (x, y−48), E (x+64, y−96).

Instances resolved through this table still get a warning, because another LTspice
version or an edited library can differ. To build stock circuits whose wiring is
known to be real:

1. Pass `--symbol-dir <LTspice lib/sym>` so pins come from the actual `.asy`, **or**
2. open the finished file in LTspice to confirm the nodes, **or**
3. define your own symbol whose geometry you know (see [asy-format.md](asy-format.md)).

Never report connectivity you did not verify. A `GEOMETRY FAILURE` warning from
`netlist` means every pin landed on its own node — the wiring is wrong, not the circuit.

## Values: prefer ASCII prefixes

Values use SPICE metric prefixes, and the one that bites everyone is `M`:

- **`M` means milli, not mega.** `10M` is 10 milliohms. For megohms write `10Meg`.
- Prefixes: `f p n u µ m k Meg g t` — `u` and `µ` are both micro; prefer plain ASCII
  `u` so the file stays clean under either cp1252 or utf-8. `add-symbol --value 100n`,
  not `100 nano`.
- Function values are literal strings: `--value "SINE(0 1 1k)"`, `--value "AC 1"`,
  `--value "PULSE(0 5 0 1n 1n 1u 2u)"`. Quote them so the shell keeps the parentheses.

See [spice-dialect.md](spice-dialect.md) for the full prefix/number grammar.

## Worked example: built and verified against a real symbol

Everything below runs against the shipped
[my_resistor.asy](../examples/skill_samples/my_resistor.asy), whose pin offsets
`(16,0)`/`(16,96)` are known — so the netlist that comes back is real ground truth, not
a guess. This is exactly what [../scripts/build_selftest.py](../scripts/build_selftest.py)
proves.

```bash
python scripts/ltspice_asc.py new ladder.asc
python scripts/ltspice_asc.py add-symbol ladder.asc my_resistor 100 100 --inst R1 --value 1k
python scripts/ltspice_asc.py add-symbol ladder.asc my_resistor 100 196 --inst R2 --value 2k
python scripts/ltspice_asc.py add-symbol ladder.asc my_resistor 300 180 --rotation R90 --inst R3 --value 3k
python scripts/ltspice_asc.py add-wire  ladder.asc 204 196 116 196
python scripts/ltspice_asc.py add-flag  ladder.asc 116 100 in
python scripts/ltspice_asc.py add-flag  ladder.asc 116 196 mid
python scripts/ltspice_asc.py add-flag  ladder.asc 116 292 0
python scripts/ltspice_asc.py add-flag  ladder.asc 300 196 out
```

Then confirm the wiring resolved the way you intended — point `netlist` at the folder
holding the real symbol and force the in-process fallback (there is no LTspice binary in
a chat sandbox):

```bash
python scripts/ltspice_asc.py netlist ladder.asc --force-fallback --symbol-dir examples/skill_samples
```

It prints JSON; the `"netlist"` field is the resolved circuit, and `"warnings"` is empty
when every pin found its node:

```json
{ "mode": "geometric-fallback",
  "netlist": "R1 in mid 1k\nR2 mid 0 2k\nR3 out mid 3k",
  "unresolved": [], "warnings": [] }
```

Build with stock `res`/`cap`/`voltage` instead and that same call leans on
`PRIMITIVE_PIN_OFFSETS` — point `--symbol-dir` at a real LTspice `lib/sym`, or open the
file in LTspice, before you believe the nodes.

## After building — checklist

- [ ] Every pin sits on a wire endpoint or a flag (`netlist` shows no `GEOMETRY FAILURE`).
- [ ] `InstName` first letter matches the device (R/C/L/V/I/D/Q/M/…).
- [ ] Exactly one net is labelled `0` (ground); analyses need a ground reference.
- [ ] Origins, wire endpoints and flags are all on the 16-unit grid.
- [ ] Identify the source of the pin positions and compare terminal membership with the intended circuit. An emitted native netlist can be used offline. Compare node membership and terminal order, since autogenerated node numbers can change.
- [ ] For simulation claims, check the current run's diagnostics and the requested response. The original RC sample produced a waveform with five disconnected terminals. The [repaired RC example](stepped-rc.md) gives the native connections and measurements to use as a reference.

