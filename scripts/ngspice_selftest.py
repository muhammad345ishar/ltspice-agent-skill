#!/usr/bin/env python3
"""Self-test for asc_to_ngspice.py.

Always checks the deck conversion (no simulator needed). If ngspice is
installed, also simulates the shipped Wien bridge oscillator and checks it
oscillates near its design point (about 5 V peak, about 4.9 kHz).

Usage:
    python scripts/ngspice_selftest.py
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import asc_to_ngspice as conv  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
WIEN = os.path.join(os.path.dirname(HERE), "examples", "wien_bridge", "Wien_Bridge_Oscillator.asc")

CHECKS = 0
FAILURES = []


def check(label: str, cond: bool, detail: str = "") -> None:
    global CHECKS
    CHECKS += 1
    if not cond:
        FAILURES.append(f"{label}: {detail}")


# --- SI parsing: M is milli, Meg is mega ---
check("parse 40m", abs(conv.parse_si("40m") - 0.04) < 1e-15)
check("parse 1M is milli", abs(conv.parse_si("1M") - 1e-3) < 1e-15)
check("parse 1Meg is mega", conv.parse_si("1Meg") == 1e6)
check("parse 0.2u", abs(conv.parse_si("0.2u") - 2e-7) < 1e-20)
check("parse junk", conv.parse_si("uic") is None)

# --- .tran conversion ---
notes = []
check("tran one-arg", conv.convert_tran(".tran 40m", notes) == ".tran 4e-05 40m")
check("tran tstep 0 uses tmax",
      conv.convert_tran(".tran 0 40m 0 0.2u uic", notes) == ".tran 2e-07 40m 0 0.2u uic")
check("tran normal untouched", conv.convert_tran(".tran 1u 10m", notes) == ".tran 1u 10m")

# --- full deck from the shipped example ---
deck, notes = conv.build_deck(WIEN)
lines = deck.splitlines()
check("op-amp renamed to X", any(l.startswith("XU1 ") for l in lines), deck)
check("no bare U instance", not any(l.startswith("U") for l in lines), deck)
check("1N4148 model added", any(l.startswith(".model 1N4148") for l in lines), deck)
check("meas commented out", all(not l.startswith(".meas") for l in lines), deck)
check("four commented out", all(not l.startswith(".four") for l in lines), deck)
check("include kept", ".include LF353.lib" in lines, deck)
check("comments dropped", not any(l.startswith(";") for l in lines), deck)
check("ends with .end", lines[-1] == ".end", deck)

# --- optional real simulation ---
binary = conv.find_ngspice(None)
if binary:
    with tempfile.TemporaryDirectory() as tmp:
        data = os.path.join(tmp, "w.txt")
        deck, _ = conv.build_deck(WIEN, wrdata=data, signals=["v(out)"])
        cir = os.path.join(tmp, "w.cir")
        with open(cir, "w") as fh:
            fh.write(deck)
        proc = subprocess.run([binary, "-b", cir], cwd=os.path.dirname(WIEN),
                              capture_output=True, text=True, timeout=600)
        check("ngspice exit 0", proc.returncode == 0, proc.stdout[-500:] + proc.stderr[-500:])
        if os.path.exists(data):
            rows = [tuple(map(float, ln.split())) for ln in open(data) if ln.strip()]
            late = [(t, v) for t, v in rows if t > 30e-3]
            vpk = max(v for _, v in late)
            rises = [late[i][0] for i in range(1, len(late)) if late[i - 1][1] < 0 <= late[i][1]]
            f = (len(rises) - 1) / (rises[-1] - rises[0])
            check("oscillates ~5 V peak", 4.5 < vpk < 5.5, f"Vpk={vpk}")
            check("frequency ~4.9 kHz", 4800 < f < 5100, f"f={f}")
    print(f"(ngspice found at {binary}: simulation checks ran)")
else:
    print("(ngspice not found: simulation checks skipped)")

if FAILURES:
    print(f"FAIL {len(FAILURES)}/{CHECKS}")
    for f in FAILURES:
        print("  -", f)
    sys.exit(1)
print(f"OK {CHECKS} checks")
