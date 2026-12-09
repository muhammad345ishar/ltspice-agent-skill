"""Offline tests for LTspice command selection and output freshness."""

import os
import plistlib
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

try:
    from . import ltspice_asc, ltspice_run
except ImportError:
    import ltspice_asc
    import ltspice_run


class RunnerTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix="ltspice_run_test_")
        self.addCleanup(scratch.cleanup)
        self.directory = Path(scratch.name).resolve()
        self.schematic = self.directory / "RC sample.asc"
        samples = Path(__file__).resolve().parents[1] / "examples" / "skill_samples"
        shutil.copyfile(samples / "rc_lowpass.asc", self.schematic)
        self.wrapper = self.directory / "LTspice.exe"
        self.wrapper.touch()

        mock_process = patch.object(ltspice_run.subprocess, "run")
        self.process = mock_process.start()
        self.addCleanup(mock_process.stop)
        self.success = subprocess.CompletedProcess([], 0, "", "")
        self.process.return_value = self.success

    def app_bundle(self, version, identifier="com.analog.LTspice.App"):
        contents = self.directory / f"{identifier}-{version}.app" / "Contents"
        binary = contents / "MacOS" / "LTspice"
        binary.parent.mkdir(parents=True)
        binary.touch()
        (contents / "Info.plist").write_bytes(plistlib.dumps({
            "CFBundleIdentifier": identifier,
            "CFBundleExecutable": binary.name,
            "CFBundleShortVersionString": version,
        }))
        return str(binary)

    def simulate_writing(self, suffix, content):
        def run(command, **kwargs):
            Path(command[-1]).with_suffix(suffix).write_bytes(content)
            return self.success

        self.process.side_effect = run

    def test_mac_17_probe_and_schematic_commands_do_not_start_ltspice(self):
        binary = self.app_bundle("17.2.4")
        self.schematic.with_suffix(".net").write_bytes(b"stale native netlist")
        info = ltspice_run.probe_capabilities(binary)
        self.assertEqual((info["version"], info["version_source"]), ("17.2.4", "Info.plist"))
        self.assertEqual(info["commands"], {})
        for action in (ltspice_run.run_headless, ltspice_run.emit_netlist):
            with self.assertRaisesRegex(RuntimeError, "click Run"):
                action(str(self.schematic), binary)
        result = ltspice_asc.build_netlist(str(self.schematic), binary)
        self.assertEqual(result["mode"], "geometric-fallback")
        self.assertIn("click Run", " ".join(result["warnings"]))
        self.assertNotIn("stale", result["netlist"])
        self.process.assert_not_called()

    def test_mac_17_deck_commands(self):
        binary = self.app_bundle("17.2.4")
        for suffix, ascii_raw in [(".net", False), (".cir", True)]:
            with self.subTest(suffix=suffix):
                deck = self.schematic.with_suffix(suffix)
                deck.touch()
                self.simulate_writing(".raw", b"text samples" if ascii_raw else b"binary")
                result = ltspice_run.run_headless(str(deck), binary, ascii_raw=ascii_raw)
                flags = ["-ascii", "-b"] if ascii_raw else ["-b"]
                self.assertEqual(self.process.call_args.args[0], [binary, *flags, str(deck)])
                self.assertEqual(result["raw"], str(deck.with_suffix(".raw")))
                self.assertEqual(result["stale_outputs"], [])

    def test_other_binaries_keep_generic_flags(self):
        binaries = [
            str(self.wrapper),
            self.app_bundle("24.1"),
            self.app_bundle("17.2.4", "org.example.wrapper"),
        ]
        for binary in binaries:
            with self.subTest(binary=binary):
                self.process.reset_mock()
                self.process.side_effect = None
                info = ltspice_run.probe_capabilities(binary)
                self.assertEqual(set(info["commands"]), {"version", "help"})
                probes = [call.args[0] for call in self.process.call_args_list]
                self.assertEqual(probes, [[binary, "-help"], [binary, "-version"]])

                self.simulate_writing(".raw", binary.encode())
                ltspice_run.run_headless(str(self.schematic), binary, ascii_raw=True)
                self.assertEqual(self.process.call_args.args[0],
                                 [binary, "-ascii", "-b", "-Run", str(self.schematic)])
                self.simulate_writing(".net", binary.encode())
                ltspice_run.emit_netlist(str(self.schematic), binary)
                self.assertEqual(self.process.call_args.args[0],
                                 [binary, "-netlist", str(self.schematic)])

    def test_explicit_wrapper_name_on_path(self):
        wrapper = self.directory / "custom-wine-wrapper.exe"
        wrapper.touch()
        wrapper.chmod(0o755)
        with patch.dict(os.environ, {"PATH": str(self.directory)}):
            self.assertEqual(ltspice_run.locate_ltspice(wrapper.name), str(wrapper))

    def test_unchanged_recent_same_stem_files_are_rejected(self):
        for suffix in (".raw", ".log", ".net"):
            self.schematic.with_suffix(suffix).write_bytes(b"earlier simulation")
        with self.assertRaisesRegex(RuntimeError, r"unchanged.*RC sample.raw, RC sample.log"):
            ltspice_run.run_headless(str(self.schematic), str(self.wrapper))
        with self.assertRaisesRegex(RuntimeError, "did not rewrite RC sample.net"):
            ltspice_run.emit_netlist(str(self.schematic), str(self.wrapper))
        fallback = ltspice_asc.build_netlist(str(self.schematic), str(self.wrapper))
        self.assertEqual(fallback["mode"], "geometric-fallback")
        self.assertIn("did not rewrite", " ".join(fallback["warnings"]))
        self.assertNotIn("earlier simulation", fallback["netlist"])

    def test_only_refreshed_output_is_returned(self):
        for written, stale in [("raw", "log"), ("log", "raw")]:
            with self.subTest(written=written):
                previous = self.schematic.with_suffix("." + stale)
                current = self.schematic.with_suffix("." + written)
                previous.write_bytes(b"previous result")
                current.write_bytes(b"previous result")
                self.simulate_writing(current.suffix, b"current")
                result = ltspice_run.run_headless(str(self.schematic), str(self.wrapper))
                self.assertEqual(result[written], str(current))
                self.assertIsNone(result[stale])
                self.assertEqual(result["stale_outputs"], [previous.name])
                self.assertEqual(previous.read_bytes(), b"previous result")

    def test_permission_change_leaves_previous_waveform_stale(self):
        raw = self.schematic.with_suffix(".raw")
        raw.write_bytes(b"previous waveform")
        self.addCleanup(raw.chmod, 0o600)

        def change_permissions(command, **kwargs):
            raw.chmod(0o400)
            return self.success

        self.process.side_effect = change_permissions
        with self.assertRaisesRegex(RuntimeError, "unchanged.*RC sample.raw"):
            ltspice_run.run_headless(str(self.schematic), str(self.wrapper))

    def test_replaced_native_netlist_with_same_timestamp_and_size(self):
        netlist = self.schematic.with_suffix(".net")
        netlist.write_bytes("C1 in 0 1µ\r\n".encode("cp1252"))
        stamp = netlist.stat().st_mtime_ns

        def replace_netlist(command, **kwargs):
            replacement = netlist.with_suffix(".tmp")
            replacement.write_bytes("C2 in 0 2µ\r\n".encode("cp1252"))
            os.utime(replacement, ns=(stamp, stamp))
            replacement.replace(netlist)
            return self.success

        self.process.side_effect = replace_netlist
        result = ltspice_asc.build_netlist(str(self.schematic), str(self.wrapper))
        self.assertEqual(result["mode"], "ltspice")
        self.assertEqual(result["netlist"], "C2 in 0 2µ\n")

    def test_missing_outputs_and_netlist_timeout(self):
        with self.assertRaisesRegex(RuntimeError, "neither .raw nor .log"):
            ltspice_run.run_headless(str(self.schematic), str(self.wrapper))
        with self.assertRaisesRegex(RuntimeError, "no .net file"):
            ltspice_run.emit_netlist(str(self.schematic), str(self.wrapper))
        self.process.side_effect = subprocess.TimeoutExpired("-netlist", 120)
        result = ltspice_asc.build_netlist(str(self.schematic), str(self.wrapper))
        self.assertEqual(result["mode"], "geometric-fallback")
        self.assertIn("timed out", " ".join(result["warnings"]))


if __name__ == "__main__":
    unittest.main()
