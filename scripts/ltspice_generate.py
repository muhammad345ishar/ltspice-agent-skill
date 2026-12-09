"""Build an LTspice schematic and deck from named component pins."""

from __future__ import annotations

import argparse
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

if __package__:
    from . import ltspice_asc as asc
    from .ltspice_common import new_ltspice_buffer, read_ltspice_text, write_ltspice_text
else:
    import ltspice_asc as asc
    from ltspice_common import new_ltspice_buffer, read_ltspice_text, write_ltspice_text


# Stock PinName attributes in SpiceOrder. Geometry comes from the same lib/sym
# revision in ltspice_asc.PRIMITIVE_PIN_OFFSETS. Path keys are exact symbol IDs.
SYMBOLS = {
    "res": ("R", ("A", "B")),
    "cap": ("C", ("A", "B")),
    "ind": ("L", ("A", "B")),
    "voltage": ("V", ("+", "-")),
    "current": ("I", ("+", "-")),
    "diode": ("D", ("+", "-")),
    "npn": ("Q", ("C", "B", "E")),
    "pnp": ("Q", ("C", "B", "E")),
    "sw": ("S", ("A", "B", "NC+", "NC-")),
    "Opamps/opamp2": ("X", ("In+", "In-", "V+", "V-", "OUT")),
}
SYMBOL_PATHS = {path.lower(): path for path in SYMBOLS}


@dataclass
class Part:
    name: str
    symbol: str
    value: str
    rotation: str
    nets: tuple  # One net for each named .asy pin, in SpiceOrder.

    @property
    def deck_name(self):
        if self.symbol == "Opamps/opamp2":
            return "X" + self.name
        return self.name

    @property
    def deck_nodes(self):
        if self.symbol in ("npn", "pnp"):
            return (*self.nets, "0")  # Stock three-pin symbols ground the substrate.
        return self.nets


@dataclass
class Design:
    title: str
    parts: list
    directives: list


def unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON key {key!r}")
        result[key] = value
    return result


def one_line(value, field):
    if not isinstance(value, str) or not value.strip() or not value.isprintable() or r"\n" in value:
        raise ValueError(f"{field} must be a nonempty, single line of text")
    return value.strip()


def check_fields(obj, allowed, what):
    if not isinstance(obj, dict):
        raise ValueError(f"{what} must be an object")
    extra = sorted(obj.keys() - allowed)
    if extra:
        raise ValueError(f"Unknown {what} fields: {', '.join(extra)}")


def load_design(path):
    data = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique_keys)
    check_fields(data, {"title", "components", "directives"}, "design")
    title = one_line(data.get("title", path.stem), "title")
    items = data.get("components")
    if not isinstance(items, list) or not items:
        raise ValueError("components must be a nonempty array")
    parts = []
    names = set()
    net_spelling = {"gnd": "0"}
    for item in items:
        check_fields(item, {"name", "symbol", "pins", "value", "rotation"}, "component")
        name = one_line(item.get("name"), "component name")
        requested = one_line(item.get("symbol"), f"{name} symbol").replace("\\", "/")
        symbol = SYMBOL_PATHS.get(requested.lower())
        if symbol is None:
            raise ValueError(f"{name}: unsupported symbol {requested!r}. Choose from {', '.join(SYMBOLS)}")
        prefix, pin_names = SYMBOLS[symbol]
        allowed_initials = "UX" if prefix == "X" else prefix
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", name) or name[0].upper() not in allowed_initials:
            raise ValueError(f"{name}: invalid instance name for {symbol} (SPICE prefix {prefix})")
        rotation = one_line(item.get("rotation", "R0"), f"{name} rotation").upper()
        if rotation not in asc.VALID_ROTATIONS:
            raise ValueError(f"{name}: unknown rotation {rotation!r}")
        pins = item.get("pins")
        if not isinstance(pins, dict) or set(pins) != set(pin_names):
            raise ValueError(f"{name}: supply exactly these pins: {', '.join(pin_names)}")
        nets = []
        for pin in pin_names:
            net = pins[pin]
            if not isinstance(net, str) or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.+-]*", net):
                raise ValueError(f"{name}.{pin}: invalid net name {net!r} (use a string, e.g. \"0\")")
            nets.append(net_spelling.setdefault(net.casefold(), net))
        part = Part(name, symbol, one_line(item.get("value"), f"{name} value"), rotation, tuple(nets))
        if part.deck_name.casefold() in names:
            raise ValueError(f"Duplicate SPICE instance name {part.deck_name!r}")
        names.add(part.deck_name.casefold())
        parts.append(part)
    directives = data.get("directives", [])
    if not isinstance(directives, list):
        raise ValueError("directives must be an array of SPICE statements")
    directives = [one_line(line, "directive") for line in directives]
    for line in directives:
        if not re.match(r"^\.[a-zA-Z]", line) or line.split()[0].lower() in {
            ".end", ".subckt", ".ends", ".control", ".endc",
        }:
            raise ValueError(f"Expected a top-level dot directive, got {line!r}")
    return Design(title, parts, directives)


def draw(design, path, encoding):
    # Each supported symbol and all its rotated pins fit in a 192-unit square
    # around its origin. Give each part its own cell, including room for labels.
    columns = min(3, len(design.parts))
    rows = (len(design.parts) + columns - 1) // columns
    longest = max(len(text) for part in design.parts for text in (*part.nets, part.value, part.name))
    cell_width = max(352, 224 + 16 * longest)
    directive_y = 112 + rows * 320
    doc = asc.new_document(
        str(path), max(880, columns * cell_width),
        max(680, directive_y + 48 * len(design.directives) + 64), encoding=encoding, bom=b"",
    )
    doc.add_comment(design.title, 32, 32)
    for i, part in enumerate(design.parts):
        x = (i % columns) * cell_width + 160
        y = (i // columns) * 320 + 192
        doc.add_symbol(part.symbol.replace("/", "\\"), x, y, part.rotation, part.name, part.value)
        offsets = asc.PRIMITIVE_PIN_OFFSETS[part.symbol.split("/")[-1]]
        xs, ys = zip(*offsets)
        for (px, py), net in zip(offsets, part.nets):
            # Extend from the pin box outwards. Rotating the far endpoint too
            # keeps the stub on the physical pin for rotated and mirrored parts.
            dx = dy = 0
            if min(ys) != max(ys) and py in (min(ys), max(ys)):
                dy = -32 if py == min(ys) else 32
            elif min(xs) != max(xs) and px in (min(xs), max(xs)):
                dx = -32 if px == min(xs) else 32
            ax, ay = asc._transform_offset(px, py, part.rotation)
            bx, by = asc._transform_offset(px + dx, py + dy, part.rotation)
            if (ax, ay) != (bx, by):
                doc.add_wire(x + ax, y + ay, x + bx, y + by)
            doc.add_flag(x + bx, y + by, net)
    for i, directive in enumerate(design.directives):
        doc.add_directive(directive, 32, directive_y + 48 * i)
    asc.write_asc(doc)


def deck_lines(design):
    lines = ["* " + design.title]
    for part in design.parts:
        lines.append(" ".join((part.deck_name, *part.deck_nodes, part.value)))
    return [*lines, *design.directives, ".end"]


def verify_cards(design, lines, *, schematic=False):
    expected = {(part.name if schematic else part.deck_name).casefold(): part for part in design.parts}
    seen = set()
    depth = 0
    for line in lines:
        fields = line.split(";", 1)[0].split()
        if not fields:
            continue
        name = fields[0].casefold()
        if name.startswith("x§"):  # Some LTspice netlists delimit the instance prefix.
            name = "x" + name[2:]
        if name == ".subckt":
            depth += 1
        elif name == ".ends":
            if depth == 0:
                raise ValueError("Unexpected .ends outside a subcircuit")
            depth -= 1
        elif name == ".end" and depth == 0:
            break
        elif depth == 0 and name[0] not in ".*+":
            if name not in expected or name in seen:
                raise ValueError(f"Unexpected or duplicate top-level instance {fields[0]!r}")
            seen.add(name)
            part = expected[name]
            nodes = part.nets if schematic else part.deck_nodes
            actual = fields[1:1 + len(nodes)]
            if [n.casefold() for n in actual] != [n.casefold() for n in nodes]:
                raise ValueError(f"{part.name}: expected nodes {' '.join(nodes)}, got {' '.join(actual)}")
            if len(fields) < len(nodes) + 2:
                raise ValueError(f"{part.name}: missing component value or model after the nodes")
            if part.symbol == "Opamps/opamp2":
                model = part.value.split()[0]
                if fields[len(nodes) + 1].casefold() != model.casefold():
                    raise ValueError(f"{part.name}: expected subcircuit {model} after its five pins")
    if depth:
        raise ValueError("Unclosed .subckt in netlist")
    missing = expected.keys() - seen
    if missing:
        raise ValueError("Missing top-level instances: " + ", ".join(sorted(missing)))


def verify(design, path):
    suffix = path.suffix.lower()
    if suffix == ".asc":
        doc = asc.parse_asc(str(path))
        expected = {part.name.casefold(): part.symbol.casefold() for part in design.parts}
        for symbol in doc.symbols:
            name = symbol.symattrs.get("InstName", "")
            if symbol.symbol_name.replace("\\", "/").casefold() != expected.get(name.casefold()):
                raise ValueError(f"Unexpected schematic symbol {symbol.symbol_name!r} for {name!r}")
        result = asc._build_geometric_netlist(doc, require_named_pins=True)
        if result["unresolved"]:
            raise ValueError("\n".join(result["unresolved"]))
        verify_cards(design, result["netlist"].splitlines(), schematic=True)
    elif suffix in {".net", ".cir"}:
        # SPICE reserves the first physical line for the deck title.
        verify_cards(design, read_ltspice_text(str(path)).lines[1:])
    else:
        raise ValueError("Pass a generated .asc, a SPICE .cir or an LTspice-exported .net")


def build(design, stem, output_dir):
    output_dir.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output_dir) as temp:
        schematic = Path(temp) / (stem + ".asc")
        deck = Path(temp) / (stem + ".cir")
        lines = deck_lines(design)
        # LTspice 17.2.4 reads UTF-8 µ as two legacy characters and treats
        # a UTF-16 BOM as part of "Version". Its native wide format has no BOM.
        encoding = "utf-8" if all(line.isascii() for line in lines) else "utf-16le"
        draw(design, schematic, encoding)
        write_ltspice_text(new_ltspice_buffer(str(deck), lines=lines, encoding=encoding, bom=b""))
        verify(design, schematic)
        verify(design, deck)
        # A hard link publishes a complete, verified file only if the name is
        # still free. Concurrent builds acquire the same two names in this order.
        final_asc, final_cir = (output_dir / p.name for p in (schematic, deck))
        os.link(schematic, final_asc)
        try:
            os.link(deck, final_cir)
        except BaseException:
            final_asc.unlink()
            raise
    return final_asc, final_cir


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("build", help="write and check a new .asc and .cir")
    create.add_argument("design", type=Path, help="JSON component and pin map")
    create.add_argument("--output-dir", type=Path, default=Path("."))
    check = commands.add_parser("verify", help="compare ordered terminal nets to the JSON design")
    check.add_argument("design", type=Path)
    check.add_argument("file", type=Path, help="generated .asc or deck, or a fresh native .net")
    args = parser.parse_args()
    try:
        design = load_design(args.design)
        if args.command == "build":
            for path in build(design, args.design.stem, args.output_dir):
                print(path)
        else:
            verify(design, args.file)
            print(f"{args.file}: ordered terminal nets match for {len(design.parts)} components")
    except FileExistsError as error:
        parser.exit(1, f"Output already exists: {error.filename2 or error.filename}\n")
    except (ValueError, OSError) as error:
        parser.exit(1, f"{parser.prog}: {error}\n")


if __name__ == "__main__":
    main()
