#!/usr/bin/env python3
"""Return a bounded, fail-closed app-process observation from adb."""

import argparse
import json
import os
import re
import selectors
import subprocess
import sys
import time


MAX_PROBE_BYTES = 32768


def parse_pidof(returncode, stdout):
    """Separate an explicit pidof no-match from adb/command failures."""
    if not isinstance(returncode, int) or isinstance(returncode, bool) or returncode != 0:
        return {"state": "unknown", "diagnostic_status": "command_failed", "process_id": None,
                "probe_method": "pidof"}
    if not isinstance(stdout, str):
        return {"state": "unknown", "diagnostic_status": "malformed_output", "process_id": None,
                "probe_method": "pidof"}
    lines = stdout.splitlines()
    markers = [re.fullmatch(r"__KF_PIDOF_STATUS=(0|[1-9][0-9]*)", line.strip()) for line in lines]
    markers = [match for match in markers if match]
    if len(markers) != 1:
        return {"state": "unknown", "diagnostic_status": "status_unavailable", "process_id": None}
    marker_index = next(i for i, line in enumerate(lines) if re.fullmatch(r"__KF_PIDOF_STATUS=(0|[1-9][0-9]*)", line.strip()))
    payload = " ".join(line.strip() for line in lines[:marker_index] if line.strip())
    tokens = payload.split()
    command_status = int(markers[0].group(1))
    if command_status == 1 and not tokens:
        return {"state": "absent", "diagnostic_status": "success", "process_id": None,
                "probe_method": "pidof", "pidof_diagnostic_status": "success"}
    if command_status == 0 and tokens and all(re.fullmatch(r"[1-9][0-9]{0,9}", token) for token in tokens):
        return {"state": "running", "diagnostic_status": "success", "process_id": tokens[0],
                "probe_method": "pidof", "pidof_diagnostic_status": "success"}
    if command_status == 127:
        return {"state": "unknown", "diagnostic_status": "command_unavailable", "process_id": None,
                "probe_method": "pidof", "pidof_diagnostic_status": "command_unavailable",
                "fallback_required": True}
    return {"state": "unknown", "diagnostic_status": "malformed_output", "process_id": None,
            "probe_method": "pidof", "pidof_diagnostic_status": "malformed_output"}


def parse_ps(returncode, stdout, package):
    """Parse a complete, bounded `ps -A -o PID,NAME` response.

    A successful empty exact-package result establishes absence only when the
    command status sentinel and PID/NAME header are both present. A private
    process suffix or duplicate package processes remain ambiguous.
    """
    unknown = {"state": "unknown", "diagnostic_status": "malformed_output", "process_id": None,
               "probe_method": "ps_fallback", "pidof_diagnostic_status": "command_unavailable"}
    if not isinstance(returncode, int) or isinstance(returncode, bool) or returncode != 0:
        return {**unknown, "diagnostic_status": "command_failed"}
    if not isinstance(stdout, str):
        return unknown
    lines = stdout.splitlines()
    markers = [(index, re.fullmatch(r"__KF_PS_STATUS=(0|[1-9][0-9]*)", line.strip()))
               for index, line in enumerate(lines)]
    markers = [(index, match) for index, match in markers if match]
    if len(markers) != 1:
        return {**unknown, "diagnostic_status": "status_unavailable"}
    marker_index, marker = markers[0]
    command_status = int(marker.group(1))
    if command_status != 0:
        return {**unknown, "diagnostic_status": "command_failed", "ps_command_status": command_status}
    header_index = next((index for index, line in enumerate(lines[:marker_index])
                         if "PID" in line.split() and "NAME" in line.split()), None)
    if header_index is None:
        return {**unknown, "diagnostic_status": "malformed_output"}
    columns = lines[header_index].split()
    pid_column, name_column = columns.index("PID"), columns.index("NAME")
    exact = set()
    suffix = set()
    for line in lines[header_index + 1:marker_index]:
        values = line.split()
        if len(values) <= max(pid_column, name_column):
            if line.strip():
                return {**unknown, "diagnostic_status": "malformed_output"}
            continue
        process_id, process_name = values[pid_column], values[name_column]
        if not re.fullmatch(r"[1-9][0-9]{0,9}", process_id):
            return {**unknown, "diagnostic_status": "malformed_output"}
        if process_name == package:
            exact.add(process_id)
        elif process_name.startswith(package + ":"):
            suffix.add(process_id)
    if len(exact) == 1:
        return {"state": "running", "diagnostic_status": "success", "process_id": next(iter(exact)),
                "probe_method": "ps_fallback", "pidof_diagnostic_status": "command_unavailable",
                "fallback_status": "success"}
    if len(exact) > 1 or (not exact and suffix):
        return {**unknown, "diagnostic_status": "ambiguous_process_identity", "fallback_status": "ambiguous"}
    return {"state": "absent", "diagnostic_status": "success", "process_id": None,
            "probe_method": "ps_fallback", "pidof_diagnostic_status": "command_unavailable",
            "fallback_status": "success"}


def bounded_command(args, timeout=4, max_bytes=MAX_PROBE_BYTES):
    """Run a short ADB query with a hard output and time bound."""
    try:
        process = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    except OSError:
        return {"status": "command_unavailable", "stdout": ""}
    deadline = time.monotonic() + timeout
    chunks = []
    total = 0
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(process.stdout, selectors.EVENT_READ)
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not selector.select(remaining):
                    return {"status": "timeout", "stdout": ""}
                chunk = os.read(process.stdout.fileno(), 4096)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    return {"status": "output_truncated", "stdout": ""}
                chunks.append(chunk)
        if process.wait(timeout=max(0, deadline - time.monotonic())) != 0:
            return {"status": "command_failed", "stdout": ""}
        return {"status": "success", "stdout": b"".join(chunks).decode("utf-8", errors="replace")}
    except subprocess.TimeoutExpired:
        return {"status": "timeout", "stdout": ""}
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        process.stdout.close()


def probe(package):
    if not re.fullmatch(r"[A-Za-z0-9._]+", package):
        return {"state": "unknown", "diagnostic_status": "invalid_package", "process_id": None}
    command = f'pidof {package}; rc=$?; printf "\\n__KF_PIDOF_STATUS=%s\\n" "$rc"; exit 0'
    result = bounded_command(["adb", "shell", command])
    if result["status"] != "success":
        return {"state": "unknown", "diagnostic_status": result["status"], "process_id": None,
                "probe_method": "pidof", "pidof_diagnostic_status": result["status"]}
    parsed = parse_pidof(0, result["stdout"])
    if not parsed.get("fallback_required"):
        return parsed
    ps = 'ps -A -o PID,NAME; rc=$?; printf "\\n__KF_PS_STATUS=%s\\n" "$rc"; exit 0'
    result = bounded_command(["adb", "shell", ps], timeout=4, max_bytes=MAX_PROBE_BYTES)
    if result["status"] != "success":
        return {"state": "unknown", "diagnostic_status": result["status"], "process_id": None,
                "probe_method": "ps_fallback", "pidof_diagnostic_status": "command_unavailable",
                "fallback_status": result["status"]}
    return parse_ps(0, result["stdout"], package)


def encode_tsv(report):
    state = report.get("state") if report.get("state") in {"running", "absent", "unknown"} else "unknown"
    process_id = report.get("process_id") if isinstance(report.get("process_id"), str) and report["process_id"].isdigit() else "-"
    diagnostic = report.get("diagnostic_status") if isinstance(report.get("diagnostic_status"), str) else "unknown"
    return "\t".join((state, process_id, diagnostic))


def main():
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    live = commands.add_parser("probe")
    live.add_argument("--package", required=True)
    live.add_argument("--tsv", action="store_true")
    fixture = commands.add_parser("parse-pidof")
    fixture.add_argument("--tsv", action="store_true")
    args = parser.parse_args()
    if args.command == "probe":
        report = probe(args.package)
    else:
        try:
            source = json.load(sys.stdin)
            report = parse_pidof(source.get("returncode"), source.get("stdout")) if isinstance(source, dict) else {
                "state": "unknown", "diagnostic_status": "malformed_output", "process_id": None,
            }
        except (ValueError, TypeError):
            report = {"state": "unknown", "diagnostic_status": "malformed_output", "process_id": None}
    print(encode_tsv(report) if args.tsv else json.dumps(report, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
