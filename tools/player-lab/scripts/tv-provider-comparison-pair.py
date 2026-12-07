#!/usr/bin/env python3
"""Verify that two emulator receipts describe the identical universal APK."""

import json
import re
import sys

SHA256 = re.compile(r"^[a-fA-F0-9]{64}$")


def apk_identity(android_receipt, google_receipt):
    hashes = []
    for receipt in (android_receipt, google_receipt):
        value = receipt.get("apk_sha256") if isinstance(receipt, dict) else None
        if not isinstance(value, str) or not SHA256.fullmatch(value):
            return {"status": "unknown", "sha256": "unknown"}
        hashes.append(value.lower())
    if hashes[0] != hashes[1]:
        return {"status": "no", "sha256": "unknown"}
    return {"status": "yes", "sha256": hashes[0]}


def process_comparable(baseline):
    """Require verified process boundaries while leaving app data retained."""
    if not isinstance(baseline, dict):
        return "unknown"
    phase = baseline.get("phase")
    if phase == "cold_process":
        if baseline.get("process_stopped_before_navigation") == "no":
            return "no"
        if (baseline.get("process_stopped_before_navigation") == "yes"
                and baseline.get("process_running_after_navigation") == "yes"):
            return "yes"
    elif phase == "warm_navigation":
        if (baseline.get("process_running_before_navigation") == "no"
                or baseline.get("same_process_after_navigation") == "no"):
            return "no"
        if (baseline.get("process_running_before_navigation") == "yes"
                and baseline.get("same_process_after_navigation") == "yes"):
            return "yes"
    return "unknown"


def read_receipt(path):
    try:
        with open(path, encoding="utf-8") as stream:
            value = json.load(stream)
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def main():
    if sys.argv[1:] == ["--process-baseline-json"]:
        try:
            baseline = json.load(sys.stdin)
        except ValueError:
            print('{"status":"unknown"}')
            return 0
        print(json.dumps({"status": process_comparable(baseline)}, sort_keys=True))
        return 0
    if len(sys.argv) != 3:
        print("usage: tv-provider-comparison-pair.py ANDROID_TV_RECEIPT GOOGLE_TV_RECEIPT | --process-baseline-json", file=sys.stderr)
        return 2
    print(json.dumps(apk_identity(read_receipt(sys.argv[1]), read_receipt(sys.argv[2])), sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
