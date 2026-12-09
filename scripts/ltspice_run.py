"""Run LTspice headless and return produced artifacts."""

from __future__ import annotations

import argparse
import json
import plistlib
import shutil
import subprocess
import time
from pathlib import Path
from typing import Optional, Tuple
from xml.parsers.expat import ExpatError


MAC_DECK_ONLY_VERSION = "17.2.4"
MAC_SCHEMATIC_GUIDANCE = (
    "LTspice 17.2.4 on macOS takes a .net or .cir deck in batch mode. "
    "Open a scratch copy of the .asc in LTspice and click Run to generate "
    "its companion .net. Read that .net for connectivity or pass it to "
    "ltspice_run.py run for batch simulation."
)


def locate_ltspice(explicit: Optional[str] = None) -> str:
    if explicit:
        if Path(explicit).is_file():
            return str(Path(explicit).absolute())
        wrapper = shutil.which(explicit)
        if wrapper:
            return wrapper

    candidates = [
        shutil.which("LTspice"),
        shutil.which("ltspice"),
        shutil.which("XVIIx64.exe"),
        shutil.which("LTspice.exe"),
        "/Applications/LTspice.app/Contents/MacOS/LTspice",
    ]
    for candidate in candidates:
        if candidate and Path(candidate).exists():
            return candidate
    raise FileNotFoundError(
        "No LTspice binary found. Set --ltspice or install LTspice (or Wine on Linux)."
    )


def _mac_bundle_version(binary: str) -> Optional[str]:
    executable = Path(binary).resolve()
    contents = executable.parent.parent
    if (
        executable.parent.name != "MacOS"
        or contents.name != "Contents"
        or contents.parent.suffix.lower() != ".app"
    ):
        return None
    try:
        with (contents / "Info.plist").open("rb") as source:
            metadata = plistlib.load(source)
    except (OSError, plistlib.InvalidFileException, ValueError, ExpatError):
        return None
    if not isinstance(metadata, dict):
        return None
    if (
        metadata.get("CFBundleIdentifier") != "com.analog.LTspice.App"
        or metadata.get("CFBundleExecutable") != executable.name
    ):
        return None
    version = metadata.get("CFBundleShortVersionString")
    return version if isinstance(version, str) else None


def _output_signature(path: Path) -> Optional[Tuple[int, int, int, int]]:
    """File identity and write metadata. Permission changes alone leave output stale."""
    try:
        state = path.stat()
    except FileNotFoundError:
        return None
    return (state.st_dev, state.st_ino, state.st_size, state.st_mtime_ns)


def run_headless(
    schematic: str,
    ltspice_binary: Optional[str] = None,
    ascii_raw: bool = False,
    timeout_s: int = 300,
) -> dict:
    binary = locate_ltspice(ltspice_binary)
    sch = Path(schematic).resolve()
    if not sch.is_file():
        raise FileNotFoundError(f"LTspice input not found: {sch}")

    if _mac_bundle_version(binary) == MAC_DECK_ONLY_VERSION:
        if sch.suffix.lower() == ".asc":
            raise RuntimeError(MAC_SCHEMATIC_GUIDANCE)
        if sch.suffix.lower() not in {".net", ".cir"}:
            raise ValueError("Pass a .net or .cir SPICE deck to the macOS batch runner.")
        cmd = [binary, "-b", str(sch)]
    else:
        cmd = [binary, "-b", "-Run", str(sch)]
    if ascii_raw:
        cmd.insert(1, "-ascii")

    raw_path = sch.with_suffix(".raw")
    log_path = sch.with_suffix(".log")
    outputs = (raw_path, log_path)
    before = {path: _output_signature(path) for path in outputs}

    start = time.monotonic()
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_s)
    except subprocess.TimeoutExpired as exc:
        raise TimeoutError(
            f"Headless LTspice run timed out after {timeout_s}s for {sch.name}"
        ) from exc

    duration = time.monotonic() - start
    after = {path: _output_signature(path) for path in outputs}
    fresh = {path: after[path] is not None and after[path] != before[path] for path in outputs}
    stale_outputs = [path.name for path in outputs if after[path] is not None and not fresh[path]]
    if proc.returncode != 0:
        details = proc.stderr.strip() or proc.stdout.strip() or f"exit status {proc.returncode}"
        if fresh[log_path]:
            details += f". See {log_path}"
        raise RuntimeError(f"Headless LTspice run failed: {details}")

    if not any(fresh.values()):
        if stale_outputs:
            raise RuntimeError(
                "LTspice reported success but wrote no new output. "
                f"These files are unchanged from before the run: {', '.join(stale_outputs)}."
            )
        raise RuntimeError(
            "LTspice reported success but produced neither .raw nor .log output."
        )

    return {
        "ltspice_binary": binary,
        "schematic": str(sch),
        "duration_s": round(duration, 3),
        "raw": str(raw_path) if fresh[raw_path] else None,
        "log": str(log_path) if fresh[log_path] else None,
        "stale_outputs": stale_outputs,
        "stdout": proc.stdout.strip(),
        "stderr": proc.stderr.strip(),
    }


def emit_netlist(
    schematic: str, ltspice_binary: Optional[str] = None, timeout_s: int = 120
) -> dict:
    binary = locate_ltspice(ltspice_binary)
    sch = Path(schematic).resolve()
    if not sch.is_file():
        raise FileNotFoundError(f"LTspice input not found: {sch}")
    if _mac_bundle_version(binary) == MAC_DECK_ONLY_VERSION:
        if sch.suffix.lower() in {".net", ".cir"}:
            raise ValueError(
                f"{sch.name} is already a netlist. Pass it to the run command to simulate."
            )
        raise RuntimeError(MAC_SCHEMATIC_GUIDANCE)
    cmd = [binary, "-netlist", str(sch)]
    net_path = sch.with_suffix(".net")
    before = _output_signature(net_path)
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_s)
    except subprocess.TimeoutExpired as exc:
        raise TimeoutError(
            f"LTspice netlist generation timed out after {timeout_s}s for {sch.name}"
        ) from exc
    if proc.returncode != 0:
        details = proc.stderr.strip() or proc.stdout.strip() or f"exit status {proc.returncode}"
        raise RuntimeError(f"LTspice netlist generation failed: {details}")
    after = _output_signature(net_path)
    if after is None:
        raise RuntimeError("Netlist command returned success but no .net file was produced.")
    if after == before:
        raise RuntimeError(
            f"LTspice returned success but did not rewrite {net_path.name}. "
            "The existing file is unchanged from before the run."
        )
    return {
        "ltspice_binary": binary,
        "schematic": str(sch),
        "netlist": str(net_path),
    }


def probe_capabilities(ltspice_binary: Optional[str] = None) -> dict:
    binary = locate_ltspice(ltspice_binary)
    results = {"binary": binary, "commands": {}}
    if _mac_bundle_version(binary) == MAC_DECK_ONLY_VERSION:
        results.update(
            version=MAC_DECK_ONLY_VERSION,
            version_source="Info.plist",
            guidance=[MAC_SCHEMATIC_GUIDANCE],
        )
        return results
    probes = {
        "help": [binary, "-help"],
        "version": [binary, "-version"],
    }
    for name, cmd in probes.items():
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
            results["commands"][name] = {
                "returncode": proc.returncode,
                "stdout": proc.stdout.strip(),
                "stderr": proc.stderr.strip(),
            }
        except subprocess.TimeoutExpired as exc:
            results["commands"][name] = {"error": f"timeout: {exc}"}
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description="LTspice headless runner")
    sub = parser.add_subparsers(dest="cmd", required=True)

    run = sub.add_parser("run")
    run.add_argument("schematic", help="LTspice schematic or SPICE deck")
    run.add_argument("--ltspice")
    run.add_argument("--ascii", action="store_true")
    run.add_argument("--timeout", type=int, default=300)

    netlist = sub.add_parser("netlist")
    netlist.add_argument("schematic")
    netlist.add_argument("--ltspice")
    netlist.add_argument("--timeout", type=int, default=120)

    probe = sub.add_parser("probe")
    probe.add_argument("--ltspice")

    args = parser.parse_args()
    try:
        if args.cmd == "run":
            result = run_headless(
                args.schematic, args.ltspice, ascii_raw=args.ascii, timeout_s=args.timeout
            )
        elif args.cmd == "netlist":
            result = emit_netlist(args.schematic, args.ltspice, timeout_s=args.timeout)
        else:
            result = probe_capabilities(args.ltspice)
    except (OSError, RuntimeError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
