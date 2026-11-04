#!/usr/bin/env python3
"""Turn an LTspice .asc into an ngspice deck, and optionally run it.

Use this when there is no LTspice binary (a cloud sandbox, a CI box) but you
still want real simulation numbers instead of "built but not simulated".

What it does:
  * Gets the netlist from ``ltspice_asc.build_netlist`` (LTspice ``-netlist`` if
    available, otherwise the geometric fallback).
  * Renames subcircuit instances LTspice calls ``U1`` to ``XU1`` -- ngspice only
    treats lines starting with ``X`` as subcircuit calls.
  * Copies SPICE directives across, fixing the ones whose syntax differs:
      - ``.tran 40m``            -> ``.tran <tstop/1000> 40m``
      - ``.tran 0 40m ...``      -> Tstep 0 replaced (ngspice rejects 0)
      - ``.meas`` / ``.four`` / ``.step`` / ``.backanno`` / ``.save`` etc. are
        commented out with a note: their LTspice syntax is not ngspice syntax.
  * Appends ``.model`` cards for common parts LTspice ships in its built-in
    libraries (1N4148, 2N3904, ...) when the schematic uses them and nothing else
    defines them. These are generic approximations, not LTspice's exact cards.
  * With ``--wrdata``, adds a ``.control`` block that runs and writes the listed
    signals as columns (time, v1, time, v2, ...), ready for numpy.

Honesty notes:
  * This proves how the *circuit* behaves. It does not prove the *wiring* of the
    .asc: in fallback mode the netlist comes from the same pin table the builder
    used. A screenshot from LTspice is still the wiring check.
  * Refuses to emit a deck when the netlist has a GEOMETRY FAILURE warning
    (every pin on its own node) unless ``--allow-geometry-failure`` is passed.

Usage:
    python scripts/asc_to_ngspice.py circuit.asc -o circuit.cir
    python scripts/asc_to_ngspice.py circuit.asc -o circuit.cir \\
        --wrdata wave.txt --signal "v(out)" --signal "v(np)" --run

Stdlib only. ngspice itself is not bundled -- see reference/ngspice-fallback.md
for how to install it in a sandbox (micromamba + conda-forge).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import ltspice_asc  # noqa: E402

# Generic models for parts LTspice resolves from its own standard.* libraries.
# ngspice has no such libraries, so an un-modelled "D1 a k 1N4148" fails there.
BUILTIN_MODELS: Dict[str, str] = {
    "1N4148": ".model 1N4148 D(Is=2.52n Rs=0.568 N=1.752 Cjo=4p M=0.4 tt=20n Bv=100 Ibv=100u)",
    "1N914": ".model 1N914 D(Is=2.52n Rs=0.568 N=1.752 Cjo=4p M=0.4 tt=20n Bv=100 Ibv=100u)",
    "2N3904": ".model 2N3904 NPN(Is=1e-14 Vaf=100 Bf=300 Ikf=0.4 Xtb=1.5 Br=4 Cjc=4p Cje=8p "
              "Rb=20 Rc=0.1 Re=0.1 Tr=250n Tf=350p Itf=1 Vtf=2 Xtf=3)",
    "2N3906": ".model 2N3906 PNP(Is=1e-14 Vaf=100 Bf=200 Ikf=0.4 Xtb=1.5 Br=4 Cjc=4.5p Cje=10p "
              "Rb=20 Rc=0.1 Re=0.1 Tr=250n Tf=350p Itf=1 Vtf=2 Xtf=3)",
    "2N2222": ".model 2N2222 NPN(Is=1e-14 Vaf=100 Bf=200 Ikf=0.3 Xtb=1.5 Br=3 Cjc=8p Cje=25p "
              "Tr=100n Tf=400p Itf=1 Vtf=2 Xtf=3 Rb=10 Rc=0.3 Re=0.2)",
}

# Directives whose LTspice form ngspice would misread or reject.
COMMENT_OUT = (".meas", ".measure", ".four", ".fourier", ".step", ".backanno",
               ".save", ".wave", ".net", ".options plotwinsize")

_SI = {"f": 1e-15, "p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "m": 1e-3,
       "k": 1e3, "meg": 1e6, "g": 1e9, "t": 1e12}


def parse_si(text: str) -> Optional[float]:
    """Parse a SPICE number ('40m', '1Meg', '2.2u'). M is milli, Meg is mega."""
    m = re.fullmatch(r"([-+]?\d*\.?\d+(?:[eE][-+]?\d+)?)([a-zA-Zµ]*)", text.strip())
    if not m:
        return None
    num, suffix = float(m.group(1)), m.group(2).lower()
    if suffix.startswith("meg"):
        return num * 1e6
    if suffix and suffix[0] in _SI:
        return num * _SI[suffix[0]]
    return num


def fmt(x: float) -> str:
    return f"{x:.4g}"


def convert_tran(body: str, notes: List[str]) -> str:
    tokens = body.split()
    args = [t for t in tokens[1:] if parse_si(t) is not None]
    flags = [t for t in tokens[1:] if parse_si(t) is None]
    if len(args) == 1:  # .tran Tstop
        tstop = parse_si(args[0])
        notes.append(f"'{body}': LTspice one-argument form; added Tstep = Tstop/1000")
        return " ".join([".tran", fmt(tstop / 1000), args[0]] + flags)
    if args and parse_si(args[0]) == 0:
        tstop = parse_si(args[1]) if len(args) > 1 else None
        tmax = parse_si(args[3]) if len(args) > 3 else None
        step = tmax if tmax else (tstop / 1000 if tstop else 1e-6)
        notes.append(f"'{body}': Tstep 0 is LTspice-only; used {fmt(step)}")
        args[0] = fmt(step)
        return " ".join([".tran"] + args + flags)
    return body


def _defined_models(directives: List[str], base: Path) -> str:
    """All text that could define a model: directives plus included files."""
    text = "\n".join(directives)
    for d in directives:
        m = re.match(r"\.(?:include|inc|lib)\s+\"?([^\"\s]+)", d, re.I)
        if m:
            p = (base / m.group(1)).resolve()
            if p.is_file():
                text += "\n" + p.read_text(errors="replace")
    return text.lower()


def build_deck(asc: str, symbol_dirs: Optional[List[str]] = None,
               allow_geometry_failure: bool = False,
               wrdata: Optional[str] = None, signals: Optional[List[str]] = None
               ) -> Tuple[str, List[str]]:
    result = ltspice_asc.build_netlist(asc, force_fallback=True, symbol_dirs=symbol_dirs)
    warnings = [str(w) for w in result.get("warnings", [])]
    if any("GEOMETRY FAILURE" in w for w in warnings) and not allow_geometry_failure:
        raise SystemExit("GEOMETRY FAILURE in netlist -- the .asc is not wired; refusing to simulate.")
    notes: List[str] = []
    elements: List[str] = []
    for line in str(result["netlist"]).splitlines():
        line = line.strip()
        if not line:
            continue
        if line[0] in "Uu":
            notes.append(f"renamed {line.split()[0]} -> X{line.split()[0]} (ngspice subckt call)")
            line = "X" + line
        elements.append(line)

    doc = ltspice_asc.parse_asc(asc)
    raw_dirs = [d["body"].strip() for d in doc.directives if not d["body"].lstrip().startswith(";")]
    directives: List[str] = []
    for body in raw_dirs:
        for sub in body.splitlines():  # a TEXT block can hold several directives
            sub = sub.strip()
            if not sub:
                continue
            low = sub.lower()
            if low.startswith(COMMENT_OUT):
                notes.append(f"commented out (LTspice syntax): {sub}")
                directives.append("* [ltspice-only] " + sub)
            elif low.startswith(".tran"):
                directives.append(convert_tran(sub, notes))
            else:
                directives.append(sub)

    defined = _defined_models(directives, Path(asc).parent)
    models: List[str] = []
    used = {ln.split()[-1].upper() for ln in elements if ln[0] in "DdQq"}
    for name in sorted(used):
        if name in BUILTIN_MODELS and f".model {name.lower()}" not in defined:
            models.append(BUILTIN_MODELS[name])
            notes.append(f"added generic .model for {name} (LTspice built-in library part)")

    deck = [f"* ngspice deck generated from {Path(asc).name} by asc_to_ngspice.py"]
    deck += elements + models + directives
    if wrdata:
        sigs = " ".join(signals or [])
        deck += [".control", "run", f"wrdata {wrdata} {sigs}".rstrip(), ".endc"]
    deck.append(".end")
    return "\n".join(deck) + "\n", notes + warnings


def find_ngspice(explicit: Optional[str]) -> Optional[str]:
    for cand in [explicit, shutil.which("ngspice"), "/opt/ng/bin/ngspice"]:
        if cand and Path(cand).is_file():
            return cand
    return None


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("asc")
    ap.add_argument("-o", "--output", help="deck path (default: <asc>.cir next to the .asc)")
    ap.add_argument("--symbol-dir", action="append")
    ap.add_argument("--allow-geometry-failure", action="store_true")
    ap.add_argument("--wrdata", help="file ngspice writes signals to (columns)")
    ap.add_argument("--signal", action="append", help="signal for --wrdata, e.g. v(out)")
    ap.add_argument("--run", action="store_true", help="run ngspice -b on the deck")
    ap.add_argument("--ngspice", help="path to ngspice binary")
    a = ap.parse_args()

    deck, notes = build_deck(a.asc, a.symbol_dir, a.allow_geometry_failure, a.wrdata, a.signal)
    out = Path(a.output) if a.output else Path(a.asc).with_suffix(".cir")
    out.write_text(deck)
    report = {"deck": str(out), "notes": notes}
    if a.run:
        binary = find_ngspice(a.ngspice)
        if not binary:
            report["run"] = "ngspice not found -- see reference/ngspice-fallback.md"
        else:
            # Run from the .asc's folder so relative .include paths resolve.
            proc = subprocess.run([binary, "-b", str(out.resolve())], cwd=Path(a.asc).parent,
                                  capture_output=True, text=True, timeout=600)
            log = proc.stdout + proc.stderr
            report["returncode"] = proc.returncode
            report["errors"] = [ln for ln in log.splitlines() if re.search(r"error|fatal", ln, re.I)]
            report["log_tail"] = log.splitlines()[-15:]
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
