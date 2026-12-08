#!/usr/bin/env python3
"""Run one bounded, passive, data-driven Live TV catalog sweep on an emulator."""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit


ROOT = Path(__file__).resolve().parents[3]
CONFIG = ROOT / "tools/player-lab/config/live-tv-directory.json"
PACKAGE = "com.kulchaflo.tv.mk2.gv"
ACTIVITY = PACKAGE + "/.app.GeckoBrowserActivity"
MAX_CHANNELS = 71
MAX_CHANNEL_SECONDS = 15
MAX_TOTAL_SECONDS = 1500
MAX_LOG_BYTES = 1024 * 1024
MAX_SCREENSHOT_BYTES = 256 * 1024
TAG = re.compile(r"\bKfMkIIGV:(GvNav|GvExt|GvMedia|GvBrowserMedia):\s*(.*)$")
EPOCH = re.compile(r"^\s*(\d{10}(?:\.\d{1,9})?)\s+")
TAB = re.compile(r"\btabId=([A-Za-z0-9_-]{1,64})\b")
POSITION = re.compile(r"\bbrowser media position\b.*?\bposition=(\d+(?:\.\d+)?)\s+duration=(\d+(?:\.\d+)?)\s+rate=(-?\d+(?:\.\d+)?)\b")
MEDIA_EVENTS = {"browser media session activated", "browser media session deactivated", "browser media play", "browser media pause", "browser media stop"}


def load_catalog(path=CONFIG):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    channels = data.get("channels") if isinstance(data, dict) else None
    if not isinstance(channels, list) or len(channels) != MAX_CHANNELS:
        raise ValueError("catalog channel count did not match the 71-entry snapshot")
    seen = set()
    for item in channels:
        if not isinstance(item, dict):
            raise ValueError("catalog entry is malformed")
        channel_id = item.get("id")
        if not isinstance(channel_id, str) or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", channel_id) or channel_id in seen:
            raise ValueError("catalog entry id is invalid or duplicated")
        seen.add(channel_id)
        route = urlsplit(item.get("catalogRoute", ""))
        if (route.scheme != "https" or route.hostname != "kulchaflo.com"
                or route.path != f"/channels/{channel_id}/" or route.query or route.fragment
                or route.username or route.password or route.port not in (None, 443)):
            raise ValueError("catalog entry is not a canonical first-party channel route")
    return data


def normalize_route(raw_url, expected_id):
    try:
        parsed = urlsplit(raw_url.rstrip(".,;)]}"))
        path = parsed.path.rstrip("/")
        return (parsed.scheme.lower() == "https"
                and (parsed.hostname or "").lower() in {"kulchaflo.com", "www.kulchaflo.com"}
                and path == f"/channels/{expected_id}"
                and parsed.username is None and parsed.password is None
                and parsed.port in (None, 443))
    except ValueError:
        return False


def parse_observation(text, channel, capture_status="complete"):
    """Reduce raw app log lines to route/tab-bound booleans and counts only."""
    if capture_status not in {"complete", "truncated", "incomplete"}:
        capture_status = "incomplete"
    starts = []
    stops = []
    candidate_events = []
    browser_events = []
    positions = []
    for line in text.splitlines():
        tag_match = TAG.search(line)
        if not tag_match:
            continue
        tag, message = tag_match.groups()
        timestamp_match = EPOCH.match(line)
        try:
            timestamp = float(timestamp_match.group(1)) if timestamp_match else None
        except ValueError:
            timestamp = None
        tab_match = TAB.search(message)
        tab_id = tab_match.group(1) if tab_match else None
        if tag == "GvNav" and message.startswith(("page start ", "page stop ", "load error ")):
            url_match = re.search(r"\burl=(https?://\S+)", message)
            if not url_match or not normalize_route(url_match.group(1), channel["id"]):
                continue
            event = {"timestamp": timestamp, "tab_id": tab_id}
            if message.startswith("page start "):
                starts.append(event)
            elif message.startswith("page stop "):
                success_match = re.search(r"\bsuccess=(true|false)\b", message)
                stops.append({**event, "success": success_match.group(1) if success_match else None})
            else:
                stops.append({**event, "success": "false"})
        elif tag == "GvExt" and message.startswith("media observer message "):
            count_match = re.search(r"\bcandidateCount=(\d{1,3})\b", message)
            if count_match and tab_id:
                candidate_events.append({"timestamp": timestamp, "tab_id": tab_id, "count": int(count_match.group(1))})
        elif tag == "GvBrowserMedia":
            if any(message.startswith(event) for event in MEDIA_EVENTS):
                browser_events.append({"timestamp": timestamp, "tab_id": tab_id, "kind": message.split(" tabId=", 1)[0]})
            position_match = POSITION.search(message)
            if position_match and tab_id:
                positions.append({"timestamp": timestamp, "tab_id": tab_id, "position": float(position_match.group(1))})

    # The logcat buffer is cleared before each explicit route request. Use the
    # first matching route event from that fresh buffer; do not compare host and
    # emulator wall clocks or infer an exact dispatch timestamp.
    selected_start = starts[0] if starts else None
    tab_id = selected_start["tab_id"] if selected_start else None
    if capture_status != "complete":
        route_association = "unknown"
    elif selected_start and not tab_id:
        route_association = "unknown"
    elif selected_start:
        route_association = "associated"
    else:
        route_association = "not_observed"

    associated_stops = [item for item in stops if selected_start and item["tab_id"] == tab_id
                        and item["timestamp"] is not None and item["timestamp"] >= selected_start["timestamp"]]
    completed = any(item["success"] == "true" for item in associated_stops)
    failed = any(item["success"] == "false" for item in associated_stops)
    if capture_status != "complete":
        navigation = "unknown"
    elif completed:
        navigation = "completed"
    elif failed:
        navigation = "failed"
    elif selected_start:
        navigation = "started"
    else:
        navigation = "not_observed"

    def same_route_events(items):
        return [item for item in items if selected_start and item.get("tab_id") == tab_id
                and item.get("timestamp") is not None and item["timestamp"] >= selected_start["timestamp"]]

    candidate_observations = same_route_events(candidate_events)
    candidate_detected = any(item["count"] > 0 for item in candidate_observations)
    media_events_for_tab = same_route_events(browser_events)
    position_samples = same_route_events(positions)
    progression_pair = next(((before, after)
                             for index, before in enumerate(position_samples)
                             for after in position_samples[index + 1:]
                             if after["timestamp"] is not None and before["timestamp"] is not None
                             and after["timestamp"] >= before["timestamp"]
                             and after["position"] > before["position"] + 0.25), None) if capture_status == "complete" else None
    advanced = progression_pair is not None
    progression = "observed" if advanced else "not_observed_within_window" if capture_status == "complete" and route_association == "associated" else "unknown"
    candidate_status = "observed" if capture_status == "complete" and candidate_detected else "not_observed_within_window" if capture_status == "complete" and route_association == "associated" else "unknown"
    return {
        "navigation_status": navigation,
        "route_event_association": route_association,
        "process_local_tab_associated": "yes" if capture_status == "complete" and tab_id else "unknown",
        "candidate_signal": candidate_status,
        "candidate_signal_samples": len(candidate_observations) if capture_status == "complete" else None,
        "browser_media_session_events": [item["kind"] for item in media_events_for_tab] if capture_status == "complete" else None,
        "media_position_samples": len(position_samples) if capture_status == "complete" else None,
        "media_time_progression": progression,
        "page_start_to_confirmed_progression_ms": round((progression_pair[1]["timestamp"] - selected_start["timestamp"]) * 1000, 1) if progression_pair and selected_start else None,
        "fullscreen": "not_tested",
        "transport_controls": "not_tested",
        "remote_navigation": "not_tested",
        "physical_bravia_acceptance": "not_tested",
        "log_capture": capture_status,
    }


def command(args, timeout=8, max_bytes=MAX_LOG_BYTES):
    try:
        result = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        return {"status": "timeout", "stdout": ""}
    except OSError:
        return {"status": "command_unavailable", "stdout": ""}
    stdout = result.stdout or b""
    stderr = (result.stderr or b"").decode("utf-8", errors="replace").lower()
    if len(stdout) > max_bytes:
        return {"status": "output_truncated", "stdout": ""}
    text = stdout.decode("utf-8", errors="replace")
    if result.returncode == 0:
        return {"status": "success", "stdout": text}
    if any(marker in stderr for marker in ("device offline", "no devices", "device not found", "cannot connect")):
        status = "transport_failure"
    else:
        status = "command_failed"
    return {"status": status, "stdout": ""}


def app_pid(timeout=5, runner=command):
    result = runner([sys.executable, str(ROOT / "tools/player-lab/scripts/tv-provider-process.py"), "probe", "--package", PACKAGE], timeout=timeout, max_bytes=4096)
    if result["status"] != "success":
        return {"state": "unknown", "pid": None, "diagnostic_status": result["status"]}
    try:
        item = json.loads(result["stdout"])
    except ValueError:
        return {"state": "unknown", "pid": None, "diagnostic_status": "malformed_output"}
    return {"state": item.get("state", "unknown"), "pid": item.get("process_id"), "diagnostic_status": item.get("diagnostic_status", "unknown")}


def devices_ready(timeout=5, runner=command):
    result = runner(["adb", "devices"], timeout=timeout, max_bytes=4096)
    if result["status"] != "success":
        return {"status": result["status"], "device_count": 0}
    devices = []
    for line in result["stdout"].splitlines()[1:]:
        match = re.fullmatch(r"(emulator-[0-9]+)\s+device", line.strip())
        if match:
            devices.append(match.group(1))
    return {"status": "success" if len(devices) == 1 else "ambiguous" if len(devices) > 1 else "unavailable", "device_count": len(devices)}


def bounded_screenshot(channel_id, report_dir):
    screenshots = report_dir / "screenshots"
    screenshots.mkdir(parents=True, exist_ok=True)
    remote = f"/sdcard/kf-live-directory-{channel_id}.png"
    raw = screenshots / f".{channel_id}-raw.png"
    output = screenshots / f"{channel_id}.png"
    metadata_path = screenshots / f"{channel_id}.json"
    capture = command(["adb", "shell", "screencap", "-p", remote], timeout=8, max_bytes=4096)
    pull = command(["adb", "pull", remote, str(raw)], timeout=8, max_bytes=4096) if capture["status"] == "success" else {"status": capture["status"]}
    command(["adb", "shell", "rm", "-f", remote], timeout=3, max_bytes=4096)
    if pull.get("status") != "success" or not raw.is_file() or raw.stat().st_size == 0:
        raw.unlink(missing_ok=True)
        metadata = {"status": "missing"}
    else:
        bound = command(["java", str(ROOT / "tools/player-lab/scripts/tv-screenshot-bound.java"), str(raw), str(output), str(MAX_SCREENSHOT_BYTES), str(metadata_path)], timeout=12, max_bytes=4096)
        raw.unlink(missing_ok=True)
        try:
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            metadata = {"status": "missing" if bound["status"] == "success" else "oversize"}
    return {"status": metadata.get("status", "unknown"), "file": str(output.relative_to(report_dir)) if metadata.get("status") == "captured" else None}


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def execute(apk, output_dir, expected_hash, capture_screenshots=False, observe_seconds=MAX_CHANNEL_SECONDS,
            total_budget=MAX_TOTAL_SECONDS, sleeper=time.sleep, runner=command):
    start_clock = time.monotonic()
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    catalog = load_catalog()
    if not 1 <= observe_seconds <= MAX_CHANNEL_SECONDS or not 1 <= total_budget <= MAX_TOTAL_SECONDS:
        raise ValueError("observation bounds exceed the approved directory sweep limits")
    digest = hashlib.sha256(Path(apk).read_bytes()).hexdigest()
    receipt = {
        "schema_version": 1,
        "receipt_finalized": False,
        "selected_profile": "live-directory",
        "catalog_source": catalog["source"]["url"],
        "catalog_snapshot_date": catalog["snapshotDate"],
        "catalog_channel_count": len(catalog["channels"]),
        "source_commit": os.environ.get("GITHUB_SHA", "unknown"),
        "universal_apk_sha256": digest,
        "expected_universal_apk_sha256_match": "yes" if digest == expected_hash else "no",
        "system_image": "android-tv-api36-x86_64-requested",
        "device_identity_status": "unknown",
        "harness_status": "FAIL",
        "failure_stage": "preflight",
        "failure_observation": "not_completed",
        "planned_channel_count": len(catalog["channels"]),
        "attempted_channel_count": 0,
        "automatic_retries": 0,
        "observation_limits": {"per_channel_seconds": observe_seconds, "overall_seconds": total_budget, "screenshots_max_bytes_each": MAX_SCREENSHOT_BYTES if capture_screenshots else 0},
        "test_actions": {"autoplay_policy_changed": False, "play_or_pause_dispatched": False, "mute_or_volume_changed": False, "fullscreen_forced": False, "synthetic_remote_input": False, "embedded_stream_urls_retained": False},
        "acceptance": {"visible_picture": "not_tested", "audible_output": "not_tested", "physical_bravia": "not_tested"},
        "channels": [],
    }
    if digest != expected_hash or not re.fullmatch(r"[a-f0-9]{64}", expected_hash or ""):
        receipt["failure_stage"] = "apk_identity"
        receipt["failure_observation"] = "universal_apk_hash_missing_or_mismatched"
        write_json(output_dir / "directory-sweep.json", receipt)
        return receipt
    environment_path = output_dir / "environment.json"
    environment_result = runner([
        sys.executable, str(ROOT / "tools/player-lab/scripts/tv-emulator-environment.py"),
        "capture", "--target", "android-tv", "--apk", str(apk), "--output", str(environment_path),
    ], timeout=60, max_bytes=65536)
    try:
        environment = json.loads(environment_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        environment = {}
    receipt["environment"] = {
        "capture_status": environment_result["status"],
        "essential_prerequisites_status": environment.get("essential_prerequisites_status", "unknown"),
        "image_identity_status": environment.get("image_identity_status", "unknown"),
        "runtime_image_identity_status": environment.get("runtime_image_identity_status", "unknown"),
        "api": environment.get("api", "unknown"),
        "abi": environment.get("abi", "unknown"),
        "leanback_feature": environment.get("leanback_feature", "unknown"),
        "sdk_package_id": environment.get("sdk_package_id", "unknown"),
        "build_fingerprint": environment.get("build_fingerprint", "unknown"),
        "launcher_qualification_status": environment.get("launcher_qualification_status", "INCOMPLETE"),
    }
    if (environment_result["status"] != "success"
            or environment.get("essential_prerequisites_status") != "PASS"
            or environment.get("workflow_build_apk_match") != "yes"):
        receipt["failure_stage"] = "environment_identity"
        receipt["failure_observation"] = "essential_image_or_apk_identity_not_verified"
        write_json(output_dir / "directory-sweep.json", receipt)
        return receipt
    remaining = max(0.1, total_budget - (time.monotonic() - start_clock))
    device = devices_ready(timeout=min(5, remaining), runner=runner)
    receipt["device_identity_status"] = device["status"]
    if device["status"] != "success":
        receipt["failure_stage"] = "device_preflight"
        receipt["failure_observation"] = "expected_one_online_emulator_device"
        write_json(output_dir / "directory-sweep.json", receipt)
        return receipt

    install = runner(["adb", "install", "-r", "-t", str(apk)], timeout=90, max_bytes=4096)
    receipt["apk_install"] = install["status"]
    if install["status"] != "success":
        receipt["failure_stage"] = "apk_install"
        receipt["failure_observation"] = install["status"]
        write_json(output_dir / "directory-sweep.json", receipt)
        return receipt

    force_stop = runner(["adb", "shell", "am", "force-stop", PACKAGE], timeout=10, max_bytes=4096)
    baseline = app_pid(timeout=5, runner=runner)
    baseline_status = "confirmed_absent" if force_stop["status"] == "success" and baseline["state"] == "absent" and baseline["diagnostic_status"] == "success" else "unknown"
    receipt["cold_process_baseline"] = {
        "force_stop_status": force_stop["status"],
        "process_state": baseline["state"],
        "diagnostic_status": baseline["diagnostic_status"],
        "status": baseline_status,
        "browser_profile_data_cleared": False,
    }

    sweep_started = time.monotonic()
    receipt["failure_stage"] = "channel_observation"
    receipt["failure_observation"] = "channel_sweep_incomplete"
    for index, channel in enumerate(catalog["channels"]):
        remaining = total_budget - (time.monotonic() - sweep_started)
        if remaining <= 0.05:
            break
        before = app_pid(timeout=min(4, remaining), runner=runner)
        remaining = total_budget - (time.monotonic() - sweep_started)
        if remaining <= 0.05:
            break
        log_clear = runner(["adb", "logcat", "-c"], timeout=min(3, remaining), max_bytes=4096)
        remaining = total_budget - (time.monotonic() - sweep_started)
        navigation_command = runner(["adb", "shell", "am", "start", "-W", "-n", ACTIVITY, "-e", "url", channel["catalogRoute"]], timeout=min(10, remaining), max_bytes=8192) if log_clear["status"] == "success" and remaining > 0.05 else {"status": log_clear["status"] if log_clear["status"] != "success" else "observation_budget_exhausted", "stdout": ""}
        raw_log = ""
        capture_status = "incomplete"
        remaining = total_budget - (time.monotonic() - sweep_started)
        if navigation_command["status"] == "success" and remaining > 0.05:
            observe_for = min(observe_seconds, remaining)
            sleeper(observe_for)
        remaining = total_budget - (time.monotonic() - sweep_started)
        if navigation_command["status"] == "success" and remaining > 0.05:
            snapshot = runner(["adb", "logcat", "-d", "-v", "epoch", "-t", "3000", "KfMkIIGV:V", "*:S"], timeout=min(6, remaining), max_bytes=MAX_LOG_BYTES)
            if snapshot["status"] == "success":
                raw_log = snapshot["stdout"]
                capture_status = "complete"
            elif snapshot["status"] == "output_truncated":
                capture_status = "truncated"
                raw_log = ""
            else:
                capture_status = "incomplete"
                raw_log = ""
        else:
            capture_status = "incomplete"
        remaining = total_budget - (time.monotonic() - sweep_started)
        after = app_pid(timeout=min(4, remaining), runner=runner) if remaining > 0.05 else {"state": "unknown", "pid": None, "diagnostic_status": "observation_budget_exhausted"}
        observation = parse_observation(raw_log, channel, capture_status)
        if navigation_command["status"] != "success":
            observation["navigation_command_status"] = navigation_command["status"]
            observation["navigation_status"] = "unknown"
        else:
            observation["navigation_command_status"] = "success"
        observation["app_process_before"] = before["state"]
        observation["app_process_after"] = after["state"]
        if before["state"] == "running" and after["state"] == "running" and before["pid"] == after["pid"]:
            observation["app_process_continuity"] = "yes"
        elif before["state"] == "absent" and after["state"] == "running":
            observation["app_process_continuity"] = "cold_process_launched"
        elif after["state"] == "unknown" or before["state"] == "unknown":
            observation["app_process_continuity"] = "unknown"
        else:
            observation["app_process_continuity"] = "no_or_changed"
        if index == 0:
            observation["observation_phase"] = "cold_process_launch" if before["state"] == "absent" and after["state"] == "running" else "first_route_cold_baseline_unconfirmed"
        else:
            observation["observation_phase"] = "warm_navigation_same_process" if observation["app_process_continuity"] == "yes" else "warm_navigation_process_continuity_unconfirmed"
        observation["channel_id"] = channel["id"]
        observation["channel_name"] = channel["name"]
        observation["country"] = channel["country"]
        observation["catalog_route"] = channel["catalogRoute"]
        observation["runtime_profile"] = channel["runtimeProfile"]
        observation["historical_evidence_state"] = channel["evidenceState"]
        observation["provider_notes"] = channel["providerNotes"]
        observation["channel_switching"] = "app_intent_route_request_only" if index > 0 else "first_route_after_cold_process_baseline"
        observation["screenshot"] = bounded_screenshot(channel["id"], output_dir) if capture_screenshots else {"status": "not_requested", "file": None}
        receipt["channels"].append(observation)
        receipt["attempted_channel_count"] = len(receipt["channels"])
        write_json(output_dir / "directory-sweep.json", receipt)
        if after["state"] == "absent":
            receipt["failure_stage"] = "app_process"
            receipt["failure_observation"] = "app_process_absent_after_navigation"
            break

    receipt["receipt_finalized"] = True
    receipt["duration_seconds"] = round(time.monotonic() - start_clock, 3)
    receipt["channel_sweep_duration_seconds"] = round(time.monotonic() - sweep_started, 3)
    receipt["overall_observation_budget_exceeded"] = receipt["channel_sweep_duration_seconds"] > total_budget
    if receipt["attempted_channel_count"] == len(catalog["channels"]) and receipt.get("apk_install") == "success":
        receipt["harness_status"] = "PASS"
        receipt["failure_stage"] = "complete"
        receipt["failure_observation"] = "all_catalog_routes_attempted_once"
    elif receipt["attempted_channel_count"] > 0 and receipt.get("apk_install") == "success":
        receipt["harness_status"] = "INCOMPLETE"
        if receipt["failure_observation"] == "channel_sweep_incomplete":
            receipt["failure_observation"] = "overall_budget_or_app_process_stopped_remaining_routes"
    write_json(output_dir / "directory-sweep.json", receipt)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        navigation = sum(item.get("navigation_status") == "completed" for item in receipt["channels"])
        candidates = sum(item.get("candidate_signal") == "observed" for item in receipt["channels"])
        progression = sum(item.get("media_time_progression") == "observed" for item in receipt["channels"])
        with open(summary, "a", encoding="utf-8") as stream:
            stream.write("## Whole-directory passive TV sweep\n\n")
            stream.write(f"- Harness `{receipt['harness_status']}`; requested {receipt['planned_channel_count']} catalog routes, attempted {receipt['attempted_channel_count']} once; automatic retries `0`.\n")
            stream.write(f"- App install `{receipt.get('apk_install','unknown')}`; universal APK SHA-256 `{digest}`; emulator device preflight `{receipt['device_identity_status']}`.\n")
            stream.write(f"- Cold-process baseline `{receipt.get('cold_process_baseline',{}).get('status','unknown')}`; browser profile data cleared `no`; later routes use same-process warm navigation where continuity is observed.\n")
            stream.write(f"- Official Kulcha Flo channel route completed `{navigation}`; media candidate signals `{candidates}`; browser media-time progression `{progression}`.\n")
            stream.write("- Missing route/player/progression observations remain `not observed` or `unknown`; they do not classify a broadcaster as offline or the app as defective.\n")
            stream.write("- Picture, audible output, fullscreen usability, real remote behavior, and physical Bravia acceptance: `not tested`. No remote input or player state changes were sent.\n")
    return receipt


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--apk", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--expected-sha256", required=True)
    parser.add_argument("--observe-seconds", type=int, default=MAX_CHANNEL_SECONDS)
    parser.add_argument("--total-budget-seconds", type=int, default=MAX_TOTAL_SECONDS)
    parser.add_argument("--no-screenshots", action="store_true")
    parser.add_argument("--parse", action="store_true")
    parser.add_argument("--channel-id")
    parser.add_argument("--request-epoch", type=float, default=0)
    parser.add_argument("--capture-status", choices=("complete", "truncated", "incomplete"), default="complete")
    args = parser.parse_args()
    try:
        if args.parse:
            catalog = load_catalog()
            channel = next((item for item in catalog["channels"] if item["id"] == args.channel_id), None)
            if channel is None:
                raise ValueError("unknown channel id")
            print(json.dumps(parse_observation(sys.stdin.read(MAX_LOG_BYTES + 1), channel, args.capture_status), sort_keys=True))
            return 0
        result = execute(args.apk, args.output_dir, args.expected_sha256,
                          capture_screenshots=not args.no_screenshots,
                          observe_seconds=args.observe_seconds,
                          total_budget=args.total_budget_seconds)
        print(json.dumps({key: result.get(key) for key in ("harness_status", "failure_stage", "failure_observation", "attempted_channel_count", "universal_apk_sha256")}, sort_keys=True))
        return 0 if result["harness_status"] == "PASS" else 1
    except (OSError, ValueError, json.JSONDecodeError) as error:
        print(f"live_directory_sweep_error={type(error).__name__}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
