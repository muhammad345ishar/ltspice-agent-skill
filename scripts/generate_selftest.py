"""Offline regressions for generating a schematic and a deck from one pin map."""

import json
import subprocess
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

import ltspice_generate as gen
from ltspice_common import read_ltspice_text


ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples/from_pins/rc_filter.json"
NATIVE = ROOT / "examples/skill_samples/rc_ac_step/rc_ac_step.net"


class GeneratorTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.source = self.folder / "design.json"
        self.data = json.loads(EXAMPLE.read_text(encoding="utf-8"))

    def design(self):
        self.source.write_text(json.dumps(self.data), encoding="utf-8")
        return gen.load_design(self.source)

    def test_public_cli_and_native_reference(self):
        command = [sys.executable, str(ROOT / "scripts/ltspice_generate.py")]
        subprocess.run(command + ["build", str(EXAMPLE), "--output-dir", str(self.folder)],
                       check=True, capture_output=True)
        for path in (self.folder / "rc_filter.asc", self.folder / "rc_filter.cir", NATIVE):
            with self.subTest(file=path.name):
                subprocess.run(command + ["verify", str(EXAMPLE), str(path)], check=True, capture_output=True)
        deck = (self.folder / "rc_filter.cir").read_bytes()
        self.assertIn(b"V1 Vin 0 AC 1\r\nR1 Vin Vout 10k\r\nC1 Vout 0 {cap_value}\r\n", deck)
        self.assertTrue(deck.endswith(b".end\r\n"))

    def test_named_pins_ignore_key_order_and_normalize_net_case(self):
        self.data["components"][0]["pins"] = {"-": "gNd", "+": "Vin"}
        self.data["components"][1]["pins"] = {"B": "Vout", "A": "VIN"}
        design = self.design()
        self.assertEqual(design.parts[0].nets, ("Vin", "0"))
        self.assertEqual(design.parts[1].nets, ("Vin", "Vout"))
        gen.verify(design, NATIVE)

    def test_bad_input_is_rejected(self):
        source = self.data["components"][0]
        for changes in (
            {"pins": {"+": "in"}}, {"pins": {"+": "in", "-": "0", "B": "bad"}},
            {"pins": {"+": "in", "-": 0}}, {"pins": {"+": "in 0", "-": "0"}},
            {"symbol": "custom/voltage"}, {"name": "R1"}, {"rotation": "M45"},
            {"value": "5\nWIRE 0 0 0 16"}, {"value": "5\\n.end"}, {"x": 123},
        ):
            with self.subTest(changes=changes):
                self.data["components"][0] = dict(source, **changes)
                with self.assertRaises(ValueError):
                    self.design()
        self.data["components"] = [source, dict(source, name="v1")]
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            self.design()
        self.source.write_text('{"components":[],"components":[]}', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Duplicate JSON key"):
            gen.load_design(self.source)

    def test_missing_moved_and_shorted_labels(self):
        design = self.design()
        schematic, _ = gen.build(design, "rc", self.folder)
        doc = gen.asc.parse_asc(str(schematic))
        original = schematic.read_bytes()
        wire = doc.wires[0]
        line = f"WIRE {wire.x1} {wire.y1} {wire.x2} {wire.y2}".encode()
        moved = f"WIRE {wire.x1 + 16} {wire.y1} {wire.x2} {wire.y2}".encode()
        self.assertIn(line, original)
        a, b = doc.flags[:2]
        short = f"WIRE {a.x} {a.y} {b.x} {b.y}\r\n".encode()
        for mutated, message in (
            (original.replace(line, moved, 1), "no connected net label"),
            (original.replace(f"FLAG {a.x} {a.y} Vin".encode(), b"FLAG 0 0 Vin", 1), "no connected net label"),
            (original.replace(f"FLAG {a.x} {a.y} Vin".encode(), f"FLAG {a.x} {a.y} Vout".encode(), 1), "expected nodes"),
            (original + short, "joins different named nets"),
            (original.replace(b"SYMBOL res ", b"SYMBOL ind "), "Unexpected schematic symbol"),
        ):
            with self.subTest(message=message):
                schematic.write_bytes(mutated)
                with self.assertRaisesRegex(ValueError, message):
                    gen.verify(design, schematic)

    def test_native_mismatch_and_subcircuit_scope(self):
        design = self.design()
        native = read_ltspice_text(str(NATIVE)).lines
        deck = self.folder / "export.net"
        for device, replacement, error in (
            ("V1 Vin 0 AC 1", "V1 0 Vin AC 1", "V1: expected nodes"),
            ("R1 Vin Vout 10k", "", "Missing"),
            ("C1 Vout 0 {cap_value}", "C1 Vout 0 1n\nC1 Vout 0 2n", "duplicate"),
            (".end", "R99 Vin Vout 1k\n.end", "Unexpected"),
        ):
            with self.subTest(replacement=replacement):
                self.assertIn(device, native)
                deck.write_text("\n".join(native).replace(device, replacement), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, error):
                    gen.verify(design, deck)
        nested = ".subckt load a b\nRother a b 1k\n.ends load\n.end"
        deck.write_text("\n".join(native).lower().replace(".end", nested), encoding="utf-8")
        gen.verify(design, deck)

    def test_mirrored_multiterminal_parts(self):
        self.data["components"] = [
            {"name": "Q1", "symbol": "npn", "value": "QNT", "rotation": "M90",
             "pins": {"B": "bias", "E": "drain", "C": "Vcc"}},
            {"name": "Q2", "symbol": "pnp", "value": "QPT", "rotation": "M270",
             "pins": {"E": "Vcc", "C": "drain", "B": "bias"}},
            {"name": "U1", "symbol": "Opamps/opamp2", "value": "Probe5", "rotation": "R90",
             "pins": {"OUT": "out", "In+": "p", "In-": "m", "V+": "Vcc", "V-": "0"}},
        ]
        design = self.design()
        schematic, deck = gen.build(design, "mixed", self.folder)
        doc = gen.asc.parse_asc(str(schematic))
        endpoints = {xy for wire in doc.wires for xy in wire.endpoints()}
        # Independent pin locations verified by the LTspice 17.2.4 export.
        for symbol, offsets in zip(doc.symbols, [
            [(0, 64), (48, 0), (96, 64)], [(0, -64), (-48, 0), (-96, -64)],
        ]):
            for dx, dy in offsets:
                self.assertIn((symbol.x + dx, symbol.y + dy), endpoints)
        lines = read_ltspice_text(str(deck)).lines
        self.assertIn("Q1 Vcc bias drain 0 QNT", lines)
        self.assertIn("Q2 drain bias Vcc 0 QPT", lines)
        self.assertIn("XU1 p m Vcc 0 out Probe5", lines)
        self.data["components"][-1]["name"] = "Xprobe"
        self.assertEqual(self.design().parts[-1].deck_name, "XXprobe")
        deck.write_text("\n".join(lines).replace("out Probe5", "out extra Probe5"), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "expected subcircuit"):
            gen.verify(design, deck)

    def test_non_ascii_value_uses_native_wide_text(self):
        self.data["components"][2]["value"] = "1µ"
        schematic, deck = gen.build(self.design(), "micro", self.folder)
        for path in (schematic, deck):
            with self.subTest(file=path.name):
                buf = read_ltspice_text(str(path))
                self.assertEqual((buf.encoding, buf.bom), ("utf-16le", b""))
                self.assertIn("1µ", buf.text)

    def test_existing_outputs_and_concurrent_builds(self):
        design = self.design()
        for suffix in ("asc", "cir"):
            with self.subTest(suffix=suffix):
                existing = self.folder / ("rc." + suffix)
                existing.write_bytes(b"user file")
                with self.assertRaises(FileExistsError):
                    gen.build(design, "rc", self.folder)
                self.assertEqual(existing.read_bytes(), b"user file")
                self.assertEqual(list(self.folder.glob("rc.*")), [existing])
                existing.unlink()
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(gen.build, design, "rc", self.folder) for _ in range(2)]
        self.assertCountEqual([type(job.exception()) for job in jobs], [type(None), FileExistsError])
        for path in (self.folder / "rc.asc", self.folder / "rc.cir"):
            gen.verify(design, path)


if __name__ == "__main__":
    unittest.main()
