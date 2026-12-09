#!/usr/bin/env python3
"""Self-test for the .log reader using synthetic and real LTspice logs.

The case that matters most is the standard single-run .meas line, where the
value follows "=" rather than the colon. A reader that misses it returns an
empty measurement list for a healthy log, which looks like "no measurements
were requested" instead of "the parser failed".

Usage:
    python scripts/log_selftest.py
"""
from __future__ import annotations

import math
import os
import sys
import tempfile
from typing import Dict, List, Optional

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import ltspice_log  # noqa: E402

EXAMPLES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "examples")

FAILURES: List[str] = []
CHECKS = 0


def check(label: str, condition: bool, detail: str = "") -> None:
    global CHECKS
    CHECKS += 1
    if not condition:
        FAILURES.append(f"{label}: {detail}")


def close(a: Optional[float], b: float, tol: float = 1e-9) -> bool:
    if a is None:
        return False
    return abs(float(a) - b) <= tol * max(1.0, abs(b))


def write_log(directory: str, name: str, text: str, encoding: str = "utf-8") -> str:
    path = os.path.join(directory, name)
    with open(path, "wb") as handle:
        handle.write(text.encode(encoding))
    return path


def by_name(parsed: Dict[str, object], name: str) -> Optional[dict]:
    for entry in parsed["measurements"]:  # type: ignore[index]
        if entry["name"].lower() == name.lower():
            return entry
    return None


SINGLE_RUN = """Circuit: * rc_lowpass.asc

Direct Newton iteration for .op point succeeded.

vpp: MAX(v(out))-MIN(v(out))=2.5 FROM 0 TO 0.001
vmid: v(out)=2.49999 at 0.0005
tr: trig=1.4999 at 1.0055e-05
\ttarg=3.4999 at 2.7069e-05
\ttr=1.7014e-05

Total elapsed time: 0.043 seconds.
"""

OP_POINT = """Circuit: * divider.asc

       --- Operating Point ---

V(out):\t2.5\tvoltage
V(in):\t5\tvoltage
I(R1):\t0.0025\tdevice_current

Total elapsed time: 0.012 seconds.
"""

STEPPED = """Circuit: * rc_lowpass.asc

.step r=1000
.step r=2000

Measurement: vpp
  step\tMAX(v(out))-MIN(v(out))\tvpp
     1\t2.5\t2.5
     2\t1.25\t1.25

Total elapsed time: 0.128 seconds.
"""

FAILING = """Circuit: * boost.asc

WARNING: Less than two connections to node N002.
Fatal error: Time step too small; trouble with node N003.
Analysis aborted.
"""


AC_COMPLEX = """cutoff: mag(v(vout)/v(vin))=1/sqrt(2) AT 1592.04
numeric: mag(v(vout))=.7 AT 1623.72
response: v(vout)/v(vin)=(-1.44507dB,-32.1419°) at 1000
zero: 0=(-infdB,0°)

Measurement "bad" FAIL'ed

Measurement: max_gain
  step\tMAX(mag(v(vout)/v(vin)))\tFROM\tTO
     1\t(-0.000171449dB,0°)\t10\t1000

"""

TABLE_EDGES = """Measurement: missing
  step\tv(out)\tat
     2\t\t1000

Measurement: coordinates
  step\tFROM\tTO
     1\t10\t1000

Measurement: delay
  step\tTRIG\tDELAY\tTARG
     1\t0.1\t0.25\t0.35

Measurement: response
  step  v(out)  at
     3  (-4.11474dB, -51.4881°)  1000

.step rr=10000 cc=1e-08
.step rr=10000 cc=2e-08
"""


def run() -> None:
    directory = tempfile.mkdtemp(prefix="ltspice_log_selftest_")

    # 1. Standard single-run .meas lines.
    parsed = ltspice_log.parse_log(write_log(directory, "single.log", SINGLE_RUN))
    vpp = by_name(parsed, "vpp")
    check("single/vpp_found", vpp is not None, "measurement missing entirely")
    if vpp:
        check("single/vpp_value", close(vpp["value"], 2.5), str(vpp["value"]))
        check(
            "single/vpp_expr",
            vpp["expression"] == "MAX(v(out))-MIN(v(out))",
            str(vpp["expression"]),
        )
        check("single/vpp_from", close(vpp["from"], 0.0), str(vpp["from"]))
        check("single/vpp_to", close(vpp["to"], 0.001), str(vpp["to"]))

    vmid = by_name(parsed, "vmid")
    check("single/vmid_found", vmid is not None)
    if vmid:
        check("single/vmid_value", close(vmid["value"], 2.49999), str(vmid["value"]))
        check("single/vmid_at", close(vmid["at"], 0.0005), str(vmid["at"]))

    # 2. Multi-line trig/targ measure: final value comes from the last line.
    tr = by_name(parsed, "tr")
    check("single/tr_found", tr is not None)
    if tr:
        check("single/tr_value", close(tr["value"], 1.7014e-05), str(tr["value"]))
        parts = tr.get("parts") or {}
        check("single/tr_trig", close(parts.get("trig"), 1.4999), str(parts))
        check("single/tr_targ", close(parts.get("targ"), 3.4999), str(parts))

    check("single/elapsed", close(parsed["elapsed_seconds"], 0.043), str(parsed["elapsed_seconds"]))
    check("single/no_errors", parsed["errors"] == [], str(parsed["errors"]))

    # 3. Operating point block.
    parsed = ltspice_log.parse_log(write_log(directory, "op.log", OP_POINT))
    op = parsed["operating_point"]
    check("op/count", len(op) == 3, str(sorted(op)))
    check("op/vout", close(op.get("V(out)", {}).get("value"), 2.5), str(op.get("V(out)")))
    check("op/vout_type", op.get("V(out)", {}).get("type") == "voltage", str(op.get("V(out)")))
    check("op/current", close(op.get("I(R1)", {}).get("value"), 0.0025), str(op.get("I(R1)")))

    # 4. Stepped measurement table.
    parsed = ltspice_log.parse_log(write_log(directory, "stepped.log", STEPPED))
    check("stepped/directives", len(parsed["step_directives"]) == 2, str(parsed["step_directives"]))
    tables = parsed["stepped_measurements"]
    check("stepped/tables", len(tables) == 1, str(len(tables)))
    if tables:
        rows = tables[0]["rows"]
        check("stepped/rows", len(rows) == 2, str(len(rows)))
        if len(rows) == 2:
            check("stepped/step1", rows[0]["step"] == 1, str(rows[0]))
            check("stepped/value1", close(rows[0]["value"], 2.5), str(rows[0]))
            check("stepped/value2", close(rows[1]["value"], 1.25), str(rows[1]))
    check(
        "stepped/flattened",
        len([m for m in parsed["measurements"] if m["name"] == "vpp"]) == 2,
        str(parsed["measurement_count"]),
    )

    # 5. A failed run must surface as an error, not silence.
    parsed = ltspice_log.parse_log(write_log(directory, "fail.log", FAILING))
    check("fail/errors", len(parsed["errors"]) >= 2, str(parsed["errors"]))
    check("fail/warnings", len(parsed["warnings"]) == 1, str(parsed["warnings"]))
    check(
        "fail/mentions_timestep",
        any("Time step too small" in e for e in parsed["errors"]),
        str(parsed["errors"]),
    )

    # 6. UTF-16LE logs must decode (LTspice writes these on some systems).
    parsed = ltspice_log.parse_log(
        write_log(directory, "utf16.log", SINGLE_RUN, encoding="utf-16-le")
    )
    vpp = by_name(parsed, "vpp")
    check("utf16/vpp_value", vpp is not None and close(vpp["value"], 2.5), str(vpp))

    # These formats were observed in separate LTspice AC probe runs.
    parsed = ltspice_log.parse_log(write_log(directory, "complex.log", AC_COMPLEX))
    for name, condition, frequency in (
        ("cutoff", "mag(v(vout)/v(vin))=1/sqrt(2)", 1592.04),
        ("numeric", "mag(v(vout))=.7", 1623.72),
    ):
        result = by_name(parsed, name)
        check(
            f"complex/when_{name}", result is not None and result["expression"] == condition
            and result["value"] == result["at"] == frequency, str(result),
        )
    response = by_name(parsed, "response")
    check(
        "complex/polar_response",
        response is not None and response["value"] is None and response["at"] == 1000
        and response["value_bode"] == {"magnitude_db": -1.44507, "phase_degrees": -32.1419},
        str(response),
    )
    zero = by_name(parsed, "zero")
    check(
        "complex/zero", zero is not None and zero["value"] == 0.0
        and zero["value_bode"] == {"magnitude_db": None, "phase_degrees": 0.0}, str(zero),
    )
    check(
        "complex/failed_measurement", parsed["warnings"] == ['Measurement "bad" FAIL\'ed']
        and not parsed["errors"] and by_name(parsed, "bad") is None, str(parsed["warnings"]),
    )
    max_gain = by_name(parsed, "max_gain")
    check(
        "complex/windowed_result",
        max_gain is not None and close(max_gain["value"], 10 ** (-0.000171449 / 20))
        and (max_gain["from"], max_gain["to"]) == (10, 1000),
        str(max_gain),
    )

    parsed = ltspice_log.parse_log(write_log(directory, "table_edges.log", TABLE_EDGES))
    missing = by_name(parsed, "missing")
    check(
        "table/empty_result", missing is not None and missing["value"] is None
        and missing["at"] == 1000 and missing["step_directive"] == "rr=10000 cc=2e-08", str(missing),
    )
    coordinates = by_name(parsed, "coordinates")
    check(
        "table/coordinates_only", coordinates is not None and coordinates["value"] is None
        and (coordinates["from"], coordinates["to"]) == (10, 1000), str(coordinates),
    )
    delay = by_name(parsed, "delay")
    check("table/named_column", delay is not None and delay["value"] == 0.25, str(delay))
    response = by_name(parsed, "response")
    check(
        "table/complex_without_step_echo", response is not None and response["at"] == 1000
        and response["value"] is None and response["step_directive"] is None
        and response.get("value_bode") == {"magnitude_db": -4.11474, "phase_degrees": -51.4881},
        str(response),
    )

    real_file_checks()
    real_ac_checks()
    real_duration_checks()

    print(f"log self-test: {CHECKS - len(FAILURES)}/{CHECKS} checks passed")
    for failure in FAILURES:
        print("  FAIL", failure)
    print(
        "\nReal LTspice 17.2.4 logs cover solver diagnostics, stepped AC "
        "measurements, and transient expression, window, and duration results."
    )
    if FAILURES:
        sys.exit(1)


def real_file_checks() -> None:
    """Ground truth: a real transient log from LTspice 17.2.4 for MacOS.

    Only the author's file path was scrubbed; every other byte is LTspice's own.
    This is what the diagnostic paths look like in practice -- note that LTspice
    mixes "Warning:" and "WARNING:" casing in the same file, and that several
    warning lines are shaped exactly like `key: value` settings, which is the
    trap that briefly put them in the settings dict.
    """
    path = os.path.join(EXAMPLES, "skill_samples", "real_transient_offset.log")
    if not os.path.exists(path):
        check("real_file/present", False, f"missing fixture {path}")
        return

    parsed = ltspice_log.parse_log(path)

    # UTF-16LE with no BOM -- a plain text open() mangles or rejects this.
    check("real_file/encoding", parsed["encoding"] == "utf-16le", str(parsed["encoding"]))
    check(
        "real_file/version",
        parsed["ltspice_version"] == "LTspice 17.2.4 for MacOS",
        str(parsed["ltspice_version"]),
    )

    # Settings that change how results must be interpreted.
    settings = parsed["settings"]
    check("real_file/temp", settings.get("temp") == "27", str(settings))
    check("real_file/method", settings.get("method") == "modified trap", str(settings))
    check("real_file/solver", settings.get("solver") == "Normal", str(settings))
    # Diagnostics must not be filed as settings.
    check(
        "real_file/no_warning_in_settings",
        not any(k.lower().startswith("warning") for k in settings),
        str(list(settings)),
    )

    # Eight diagnostics, in both casings, and none misread as a hard error.
    check("real_file/warning_count", len(parsed["warnings"]) == 8, str(len(parsed["warnings"])))
    joined = " ".join(parsed["warnings"])
    check("real_file/lowercase_warning", "Multiple definitions of model" in joined, joined[:80])
    check("real_file/uppercase_warning", "is floating" in joined, joined[:80])
    check("real_file/no_false_errors", parsed["errors"] == [], str(parsed["errors"]))

    check(
        "real_file/op_succeeded_note",
        any("Newton iteration" in note for note in parsed["solver_notes"]),
        str(parsed["solver_notes"]),
    )
    check(
        "real_file/elapsed",
        isinstance(parsed["elapsed_seconds"], float) and parsed["elapsed_seconds"] > 0,
        str(parsed["elapsed_seconds"]),
    )
    # No .meas in this run: the count must be honestly zero, not a stray parse.
    check("real_file/no_measurements", parsed["measurement_count"] == 0, str(parsed["measurements"]))


def real_ac_checks() -> None:
    path = os.path.join(EXAMPLES, "skill_samples", "rc_ac_step", "rc_ac_step.log")
    if not os.path.exists(path):
        check("real_ac/present", False, f"missing fixture {path}")
        return

    parsed = ltspice_log.parse_log(path)
    check("real_ac/no_errors", parsed["errors"] == [], str(parsed["errors"]))
    check(
        "real_ac/steps",
        parsed["step_directives"] == ["cap_value=1e-08", "cap_value=2e-08"],
        str(parsed["step_directives"]),
    )
    measurements = {(entry["name"], entry["step"]): entry for entry in parsed["measurements"]}
    step_count = 2
    measure_names = ("cutoff", "gain", "phase")
    expected_keys = {(name, step) for name in measure_names for step in range(1, step_count + 1)}
    check(
        "real_ac/measurement_set",
        set(measurements) == expected_keys and parsed["measurement_count"] == 6, str(list(measurements)),
    )
    if set(measurements) != expected_keys:
        return

    tables = {table["name"]: table["rows"] for table in parsed["stepped_measurements"]}
    for step, (capacitance, logged_cutoff) in enumerate(((10e-9, 1591.58), (20e-9, 795.783)), 1):
        time_constant = 10_000 * capacitance
        omega_rc = 2 * math.pi * 1000 * time_constant
        expected = {
            "cutoff": (1 / (2 * math.pi * time_constant), 3e-5),
            "gain": (1 / math.sqrt(1 + omega_rc**2), 1e-6),
            "phase": (-math.degrees(math.atan(omega_rc)), 1e-5),
        }
        for name, (value, tolerance) in expected.items():
            measurement = measurements[(name, step)]
            check(f"real_ac/{name}{step}", close(measurement["value"], value, tolerance), str(measurement))
            check(
                f"real_ac/{name}{step}_parameters",
                measurement["step_directive"] == f"cap_value={capacitance:g}", str(measurement),
            )
        cutoff = measurements[("cutoff", step)]
        check(f"real_ac/cutoff{step}_printed", cutoff["value"] == logged_cutoff, str(cutoff))
        for name, display_phase in (("gain", 0.0), ("phase", 180.0)):
            row = tables[name][step - 1]
            point = measurements[(name, step)]
            check(f"real_ac/{name}{step}_at", row.get("at") == point.get("at") == 1000, str(point))
            bode = measurements[(name, step)].get("value_bode", {})
            check(
                f"real_ac/{name}{step}_bode",
                bode.get("phase_degrees") == display_phase
                and close(bode.get("magnitude_db"), 20 * math.log10(abs(expected[name][0])), 1e-5),
                str(bode),
            )


def real_duration_checks() -> None:
    path = os.path.join(EXAMPLES, "wien_bridge", "wien_reference.log")
    if not os.path.exists(path):
        check("real_duration/present", False, f"missing fixture {path}")
        return

    parsed = ltspice_log.parse_log(path)
    check(
        "real_duration/settings",
        set(parsed["settings"]) == {"solver", "tnom", "temp", "method"}, str(parsed["settings"]),
    )
    span = by_name(parsed, "tp")
    check("real_duration/50_periods", span is not None and close(span["value"], 0.0101355), str(span))
    if span:
        check("real_duration/from", close(span["from"], 0.0200701), str(span))
        check("real_duration/to", close(span["to"], 0.0302056), str(span))
        check("real_duration/interval", close(span["to"] - span["from"], span["value"]), str(span))
    for name, value in (("vpk", 4.95576), ("fosc", 4933.15)):
        result = by_name(parsed, name)
        check(f"real_duration/{name}", result is not None and close(result["value"], value), str(result))
    peak = by_name(parsed, "vpk")
    frequency = by_name(parsed, "fosc")
    check(
        "real_duration/peak_window", peak is not None and (peak["from"], peak["to"]) == (0.03, 0.04),
        str(peak),
    )
    if span and frequency:
        check(
            "real_duration/frequency", frequency["expression"] == "50/tp"
            and close(frequency["value"], 50 / span["value"], 5e-6), str(frequency),
        )


if __name__ == "__main__":
    run()
