# Authoring a `.asc` from scratch

Use this when the task is to **create a new LTspice schematic**, not edit an existing
one. Read [asc-format.md](asc-format.md) for the record grammar and
[spice-dialect.md](spice-dialect.md) for value/prefix rules first.

## Build with the script, not by hand

Do not free-hand raw coordinate records into a file with a text editor — that is the
positional editing this skill exists to avoid. Use the builder commands in
[../scripts/ltspice_asc.py](../scripts/ltspice_asc.py); each one appends a valid record
and re-parses the file so structure, encoding and record counts stay correct:

```bash
python scripts/ltspice_asc.py new circuit.asc                    # Version 4 + SHEET header
python scripts/ltspice_asc.py add-symbol circuit.asc res 160 96 --inst R1 --value 10k
python scripts/ltspice_asc.py add-wire   circuit.asc 144 112 64 112
python scripts/ltspice_asc.py add-flag   circuit.asc 64 160 0     # label 0 = ground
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
| M0 | mirror x (−dx, dy), then rotate |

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

