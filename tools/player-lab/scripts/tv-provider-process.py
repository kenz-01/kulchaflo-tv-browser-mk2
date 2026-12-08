#!/usr/bin/env python3
"""Return a bounded, fail-closed app-process observation from adb."""

import argparse
import json
import re
import subprocess
import sys


def parse_pidof(returncode, stdout):
    """Separate an explicit pidof no-match from adb/command failures."""
    if not isinstance(returncode, int) or isinstance(returncode, bool) or returncode != 0:
        return {"state": "unknown", "diagnostic_status": "command_failed", "process_id": None}
    if not isinstance(stdout, str):
        return {"state": "unknown", "diagnostic_status": "malformed_output", "process_id": None}
    lines = stdout.splitlines()
    markers = [re.fullmatch(r"__KF_PIDOF_STATUS=(0|1|[2-9][0-9]*)", line.strip()) for line in lines]
    markers = [match for match in markers if match]
    if len(markers) != 1:
        return {"state": "unknown", "diagnostic_status": "status_unavailable", "process_id": None}
    marker_index = next(i for i, line in enumerate(lines) if re.fullmatch(r"__KF_PIDOF_STATUS=(0|1|[2-9][0-9]*)", line.strip()))
    payload = " ".join(line.strip() for line in lines[:marker_index] if line.strip())
    tokens = payload.split()
    command_status = int(markers[0].group(1))
    if command_status == 1 and not tokens:
        return {"state": "absent", "diagnostic_status": "success", "process_id": None}
    if command_status == 0 and tokens and all(re.fullmatch(r"[1-9][0-9]{0,9}", token) for token in tokens):
        return {"state": "running", "diagnostic_status": "success", "process_id": tokens[0]}
    return {"state": "unknown", "diagnostic_status": "malformed_output", "process_id": None}


def probe(package):
    if not re.fullmatch(r"[A-Za-z0-9._]+", package):
        return {"state": "unknown", "diagnostic_status": "invalid_package", "process_id": None}
    command = f'pidof {package}; rc=$?; printf "\\n__KF_PIDOF_STATUS=%s\\n" "$rc"; exit 0'
    try:
        result = subprocess.run(
            ["adb", "shell", command],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=4,
            check=False,
            text=True,
        )
    except subprocess.TimeoutExpired:
        return {"state": "unknown", "diagnostic_status": "command_timeout", "process_id": None}
    except OSError:
        return {"state": "unknown", "diagnostic_status": "command_unavailable", "process_id": None}
    return parse_pidof(result.returncode, result.stdout)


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
