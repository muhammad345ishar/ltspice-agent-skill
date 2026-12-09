"""Parse LTspice .log files for measurements, steps, and diagnostics.

The formats LTspice actually emits, which drive the patterns below:

Single-run ``.meas`` result -- the value follows ``=``, not the colon::

    vpp: MAX(v(out))-MIN(v(out))=2.5 FROM 0 TO 0.001
    vout: v(out)=2.49999 at 0.0005

Single-run WHEN -- the value is the sweep coordinate after uppercase AT::

    cutoff: mag(v(vout))=1/sqrt(2) AT 1591.58

Multi-line ``.meas`` (trig/targ), where the final line repeats the name::

    tr: trig=1.4999 at 1.0055e-05
        targ=3.4999 at 2.7069e-05
        tr=1.7014e-05

Stepped run -- one table per measurement, one row per step::

    Measurement: tr
      step    trig         targ         tr
         1    1.0055e-05   2.7069e-05   1.7014e-05

Trigger-to-target duration, also emitted as a single line::

    tp=0.0101355 FROM 0.0200701 TO 0.0302056

Operating point, tab separated::

           --- Operating Point ---
    V(out):  2.5   voltage

A parser that only matches ``name: <number>`` finds none of these and
returns an empty measurement list for a healthy log, so each shape is
handled explicitly.
"""

from __future__ import annotations

import argparse
import json
import math
import re
from typing import Dict, List, Optional, Tuple

try:
    from .ltspice_common import read_ltspice_text
except ImportError:
    from ltspice_common import read_ltspice_text


NUMBER = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?"
BODE = rf"\(\s*(?P<db>{NUMBER}|-inf)dB,\s*(?P<degrees>{NUMBER})°\s*\)"
BODE_RESULT = re.compile(BODE, re.IGNORECASE)
TABLE_CELL = re.compile(rf"{BODE}|\S+", re.IGNORECASE)
POSITION_COLUMNS = {"at", "from", "to"}

# name: <expression>=<value> [FROM a TO b] | [AT t]
MEASURE_EXPR = re.compile(
    rf"^(?P<name>[A-Za-z_][\w.]*)\s*:\s*(?P<expr>.*?)=\s*(?P<value>{NUMBER}|{BODE})"
    rf"(?:\s+FROM\s+(?P<from>{NUMBER})\s+TO\s+(?P<to>{NUMBER}))?"
    rf"(?:\s+AT\s+(?P<at>{NUMBER}))?\s*$",
    re.IGNORECASE,
)
# In native logs WHEN keeps its original condition and prints uppercase AT.
# FIND prints the evaluated result and lowercase at (even for FIND ... WHEN).
MEASURE_WHEN = re.compile(
    rf"^(?P<name>[A-Za-z_][\w.]*)\s*:\s*(?P<expr>.+?=.+?)\s+AT\s+(?P<at>{NUMBER})\s*$"
)
# name=<duration> FROM a TO b, without the colon or expression.
MEASURE_SPAN = re.compile(
    rf"^(?P<name>[A-Za-z_][\w.]*)\s*=\s*(?P<value>{NUMBER})"
    rf"\s+FROM\s+(?P<from>{NUMBER})\s+TO\s+(?P<to>{NUMBER})\s*$",
    re.IGNORECASE,
)
# name: <value>   (plain form, optionally followed by a type word)
MEASURE_PLAIN = re.compile(
    rf"^(?P<name>[A-Za-z_][\w.()\[\]]*)\s*:\s*(?P<value>{NUMBER})\s*(?P<unit>[A-Za-z_]\w*)?\s*$"
)
# continuation line inside a multi-line measure: key=value [at t]
CONTINUATION = re.compile(
    rf"^(?P<key>[A-Za-z_][\w.]*)\s*=\s*(?P<value>{NUMBER})"
    rf"(?:\s+AT\s+(?P<at>{NUMBER}))?\s*$",
    re.IGNORECASE,
)
MEASUREMENT_HEADER = re.compile(r"^Measurement:\s*(?P<name>\S+)\s*$", re.IGNORECASE)
STEP_DIRECTIVE = re.compile(r"^\.step\b(?P<body>.*)$", re.IGNORECASE)
STEP_ROW = re.compile(r"^(?P<step>\d+)(?: *\t| +)(?P<cells>.*)$")
OP_HEADER = re.compile(r"^-+\s*Operating Point\s*-+$", re.IGNORECASE)
ELAPSED = re.compile(rf"Total elapsed time:\s*(?P<seconds>{NUMBER})", re.IGNORECASE)
ERROR_PATTERN = re.compile(r"\b(error|fatal|aborted|failed to converge)\b", re.IGNORECASE)
WARNING_PATTERN = re.compile(r"\bwarning\b", re.IGNORECASE)
FAILED_MEASUREMENT = re.compile(r"""^Measurement\s+["'].+?["']\s+fail'?ed\b""", re.IGNORECASE)
THD = re.compile(rf"Total Harmonic Distortion:\s*(?P<value>{NUMBER})", re.IGNORECASE)
# Run-context lines, all observed in a real LTspice 17.2.4 log:
#   "LTspice 17.2.4 for MacOS"
#   "Circuit: * /path/to/circuit.asc"
#   "solver = Normal" / "tnom = 27" / "method = modified trap"
#   "Maximum thread count: 12"
VERSION_BANNER = re.compile(r"^LTspice\s+\S+.*$", re.IGNORECASE)
CIRCUIT_LINE = re.compile(r"^Circuit:\s*(?P<value>.+)$", re.IGNORECASE)
SETTING = re.compile(r"^(?P<key>[A-Za-z][\w .]*?)\s*[=:]\s*(?P<value>.+?)\s*$")
# Lines that look like settings but are handled elsewhere or are not settings.
_SETTING_SKIP = {
    "circuit",
    "title",
    "date",
    "start time",
    "total elapsed time",
    "measurement",
    "total harmonic distortion",
}


def _to_float(text: Optional[str]) -> Optional[float]:
    if text is None:
        return None
    try:
        value = float(text)
        return value if math.isfinite(value) else None
    except ValueError:
        return None


def _measurement_value(text: str) -> Tuple[Optional[float], Optional[dict]]:
    match = BODE_RESULT.fullmatch(text)
    if match is None:
        return _to_float(text), None

    db = _to_float(match["db"])
    degrees = _to_float(match["degrees"])
    if degrees is None or (db is None and match["db"].lower() != "-inf"):
        return None, None
    bode = {"magnitude_db": db, "phase_degrees": degrees}

    # LTspice also displays real-valued AC expressions in Bode form. A
    # negative real result (such as ph(V(out))) has a displayed angle of
    # 180 degrees. Keep the original display for genuinely complex results.
    if db is None:
        return 0.0, bode
    if degrees != 0.0 and abs(degrees) != 180.0:
        return None, bode
    try:
        magnitude = 10.0 ** (db / 20.0)
    except OverflowError:
        return None, bode
    signed = magnitude if degrees == 0.0 else -magnitude
    return signed, bode


def _table_row(match: re.Match, columns: List[str], name: str) -> dict:
    """Read the labeled result separately from its sweep coordinates."""
    body = match["cells"]
    if "\t" in body:
        cells = [cell.strip() for cell in body.split("\t")]
    else:
        cells = [cell[0] for cell in TABLE_CELL.finditer(body)]
    row = {"step": int(match["step"]), "value": None, "raw": match[0].strip()}
    if not columns:
        # A headerless row with just one value is unambiguous.
        if len(cells) != 1:
            return row
        result = _measurement_value(cells[0])
    else:
        if len(columns) - 1 != len(cells):
            return row
        results = {
            column: _measurement_value(cell) for column, cell in zip(columns[1:], cells)
        }
        for column, parsed in results.items():
            if column not in row:
                row[column] = parsed[0]
        candidates = [column for column in results if column.lower() not in POSITION_COLUMNS]
        if len(candidates) == 1:
            result_column = candidates[0]
        else:
            result_column = next(
                (column for column in candidates if column.lower() == name.lower()), None
            )
        if result_column is None:
            return row
        result = results[result_column]
        if result_column.lower() != name.lower():
            row["expression"] = result_column
    row["value"], bode = result
    if bode is not None:
        row["value_bode"] = bode
    return row


def parse_log(path: str) -> Dict[str, object]:
    buffer = read_ltspice_text(path)
    lines = buffer.lines

    measurements: List[dict] = []
    stepped: List[dict] = []
    step_directives = [
        match["body"].strip()
        for line in lines
        if (match := STEP_DIRECTIVE.match(line.strip()))
    ]
    step_rows: List[str] = []
    op_point: Dict[str, dict] = {}
    op_point_lines: List[str] = []
    warnings: List[str] = []
    errors: List[str] = []
    notes: List[str] = []
    elapsed: Optional[float] = None
    thd: Optional[float] = None
    version: Optional[str] = None
    circuit: Optional[str] = None
    settings: Dict[str, str] = {}

    in_op = False
    # State for a "Measurement: name" table.
    table_name: Optional[str] = None
    table_columns: List[str] = []
    table_rows: List[dict] = []
    # Name of the measure whose continuation lines we may be reading.
    pending_measure: Optional[str] = None
    pending_parts: Dict[str, object] = {}

    def flush_table() -> None:
        nonlocal table_name, table_columns, table_rows
        if table_name is not None and table_rows:
            stepped.append(
                {"name": table_name, "columns": table_columns, "rows": table_rows}
            )
            for row in table_rows:
                step = row["step"]
                row["step_directive"] = (
                    step_directives[step - 1] if 1 <= step <= len(step_directives) else None
                )
                measurement = {
                    "name": table_name,
                    "value": row.get("value"),
                    "step": step,
                    "step_directive": row["step_directive"],
                    "expression": row.get("expression"),
                    "raw": row["raw"],
                }
                for column in table_columns[1:]:
                    if column.lower() in POSITION_COLUMNS:
                        measurement[column.lower()] = row.get(column)
                if "value_bode" in row:
                    measurement["value_bode"] = row["value_bode"]
                measurements.append(measurement)
        table_name = None
        table_columns = []
        table_rows = []

    def flush_pending() -> None:
        nonlocal pending_measure, pending_parts
        if pending_measure is not None and pending_parts:
            for entry in measurements:
                if entry["name"] == pending_measure and entry.get("parts") is None:
                    entry["parts"] = dict(pending_parts)
                    break
        pending_measure = None
        pending_parts = {}

    for line in lines:
        stripped = line.strip()
        indented = bool(line[:1] in ("\t", " ")) and bool(stripped)

        if not stripped:
            # A blank line follows the "--- Operating Point ---" header in real
            # logs, so it must not end the block; only a non-matching line does.
            flush_table()
            flush_pending()
            continue

        if OP_HEADER.match(stripped):
            in_op = True
            flush_table()
            flush_pending()
            continue

        match = ELAPSED.search(stripped)
        if match:
            elapsed = _to_float(match.group("seconds"))
        match = THD.search(stripped)
        if match:
            thd = _to_float(match.group("value"))

        # Run context. Real logs open with a version banner and a block of
        # `key = value` / `key: value` settings. `temp` and `method` in
        # particular change how results should be read (a run at temp = 27 is
        # not comparable to one at 85), so capture them rather than discarding.
        match = VERSION_BANNER.match(stripped)
        if match and version is None:
            version = stripped
        match = CIRCUIT_LINE.match(stripped)
        if match:
            circuit = match.group("value").strip()
        error = ERROR_PATTERN.search(stripped)
        warning = WARNING_PATTERN.search(stripped) or FAILED_MEASUREMENT.match(stripped)
        if error:
            errors.append(stripped)
        elif warning:
            warnings.append(stripped)

        # Operating-point block: "V(out):<tab>2.5<tab>voltage"
        if in_op:
            plain = MEASURE_PLAIN.match(stripped)
            if plain:
                op_point_lines.append(stripped)
                op_point[plain.group("name")] = {
                    "value": _to_float(plain.group("value")),
                    "type": plain.group("unit"),
                }
                continue
            # First line that is not an op-point entry closes the block; fall
            # through so it still gets its normal handling.
            in_op = False

        header = MEASUREMENT_HEADER.match(stripped)
        if header:
            flush_table()
            flush_pending()
            table_name = header.group("name")
            table_columns = []
            table_rows = []
            continue

        if table_name is not None:
            row = STEP_ROW.match(line.lstrip())
            if row:
                table_rows.append(_table_row(row, table_columns, table_name))
                step_rows.append(stripped)
                continue
            if not table_columns and stripped.lower().startswith("step"):
                if "\t" in stripped:
                    table_columns = [column.strip() for column in stripped.split("\t")]
                else:
                    table_columns = stripped.split()
                continue

        expr = MEASURE_EXPR.match(stripped) or MEASURE_SPAN.match(stripped)
        crossing = MEASURE_WHEN.match(stripped)
        if crossing:
            lhs = crossing["expr"].partition("=")[0].strip().lower()
            if lhs not in ("trig", "targ"):
                expr = crossing
        if expr and not indented:
            flush_pending()
            fields = expr.groupdict()
            value, bode = _measurement_value(fields.get("value") or fields["at"])
            expression = (fields.get("expr") or "").strip()
            measurements.append(
                {
                    "name": expr.group("name"),
                    "value": value,
                    "expression": expression or None,
                    "from": _to_float(fields.get("from")),
                    "to": _to_float(fields.get("to")),
                    "at": _to_float(fields.get("at")),
                    "step": None,
                    "parts": None,
                    "raw": stripped,
                }
            )
            if bode is not None:
                measurements[-1]["value_bode"] = bode
            pending_measure = expr.group("name")
            pending_parts = {}
            # "tr: trig=1.5 at 1e-05" carries a part, not a final value.
            key = expression.lower()
            if key in ("trig", "targ"):
                pending_parts[key] = value
                measurements[-1]["value"] = None
            continue

        if pending_measure is not None and indented:
            cont = CONTINUATION.match(stripped)
            if cont:
                key = cont.group("key")
                value = _to_float(cont.group("value"))
                if key.lower() == pending_measure.lower():
                    for entry in reversed(measurements):
                        if entry["name"] == pending_measure:
                            entry["value"] = value
                            break
                else:
                    pending_parts[key] = value
                continue

        # Classify settings after expression and duration results: those also
        # look like "name: value" or "name=value" settings. A plain numeric
        # "key: value" may itself be a run setting, e.g. "temp: 27".
        if table_name is None and not warning and not error:
            match = SETTING.match(stripped)
            if match and match["key"].strip().lower() not in _SETTING_SKIP:
                settings[match["key"].strip()] = match["value"].strip()

        plain = MEASURE_PLAIN.match(stripped)
        if plain and not indented:
            flush_pending()
            measurements.append(
                {
                    "name": plain.group("name"),
                    "value": _to_float(plain.group("value")),
                    "expression": None,
                    "from": None,
                    "to": None,
                    "at": None,
                    "step": None,
                    "parts": None,
                    "unit": plain.group("unit"),
                    "raw": stripped,
                }
            )
            continue

        if "iteration" in stripped.lower() or "solver" in stripped.lower():
            notes.append(stripped)

    flush_table()
    flush_pending()

    return {
        "path": path,
        "encoding": buffer.encoding,
        "ltspice_version": version,
        "circuit": circuit,
        "settings": settings,
        "measurements": measurements,
        "measurement_count": len(measurements),
        "stepped_measurements": stepped,
        "step_directives": step_directives,
        # Retained for compatibility with earlier callers.
        "steps": step_directives,
        "step_rows": step_rows,
        "operating_point": op_point,
        "operating_point_lines": op_point_lines,
        "total_harmonic_distortion_percent": thd,
        "elapsed_seconds": elapsed,
        "solver_notes": notes,
        "warnings": warnings,
        "errors": errors,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="LTspice log parser")
    parser.add_argument("path")
    args = parser.parse_args()
    print(json.dumps(parse_log(args.path), indent=2))


if __name__ == "__main__":
    main()
