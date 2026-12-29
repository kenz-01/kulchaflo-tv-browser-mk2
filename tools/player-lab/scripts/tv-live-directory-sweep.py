#!/usr/bin/env python3
"""Run one bounded, passive, data-driven Live TV catalog sweep on an emulator."""

import argparse
import hashlib
import json
import math
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

from tv_pid_logcat import capture_pid_logcat


ROOT = Path(__file__).resolve().parents[3]
CONFIG = ROOT / "tools/player-lab/config/live-tv-directory.json"
PACKAGE = "com.kulchaflo.tv.mk2.gv"
ACTIVITY = PACKAGE + "/.app.GeckoBrowserActivity"
MAX_CHANNELS = 71
MAX_CHANNEL_SECONDS = 15
MAX_TOTAL_SECONDS = 1500
MAX_LOG_BYTES = 1024 * 1024
MAX_LOG_LINES = 3000
CAPTURE_CONTROLS = ("telemicro-canal-5", "zns-tv", "bizz-tv")
MAX_SCREENSHOT_BYTES = 256 * 1024
TAG = re.compile(
    r"^\s*(?:\S+\s+)?\d+\s+\d+\s+[VDIWEF]\s+"
    r"KfMkIIGV:(GvNav|GvExt|GvMedia|GvBrowserMedia)\s*:\s*(.*)$"
)
LOG_HEADER = re.compile(r"^\s*(\d{10}(?:\.\d{1,9})?)\s+(\d{1,10})\s+\d{1,10}\s+[VDIWEF]\s+")
TAB = re.compile(r"\btabId=([A-Za-z0-9_-]{1,64})\b")
CHANNEL_PATH = re.compile(r"^/channels/([a-z0-9]+(?:-[a-z0-9]+)*)/?$")
POSITION = re.compile(r"\bbrowser media position\b.*?\bposition=(\d+(?:\.\d+)?)\s+duration=(\d+(?:\.\d+)?)\s+rate=(-?\d+(?:\.\d+)?)\b")
MEDIA_EVENTS = {"browser media session activated", "browser media session deactivated", "browser media play", "browser media pause", "browser media stop"}
TAB_PLACEHOLDERS = {"unknown", "null", "none", "-", "undefined"}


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


def channel_route_id(raw_url):
    try:
        parsed = urlsplit(raw_url.rstrip(".,;)]}"))
        match = CHANNEL_PATH.fullmatch(parsed.path)
        if (parsed.scheme.lower() != "https"
                or (parsed.hostname or "").lower() not in {"kulchaflo.com", "www.kulchaflo.com"}
                or parsed.username is not None or parsed.password is not None
                or parsed.port not in (None, 443) or not match):
            return None
        return match.group(1)
    except ValueError:
        return None


def valid_tab_id(message):
    matches = TAB.findall(message)
    if len(matches) != 1 or matches[0].casefold() in TAB_PLACEHOLDERS:
        return None
    return matches[0]


def capture_observation(pid, timeout):
    status, text = capture_pid_logcat(
        pid, TAG.match, timeout=timeout, scan_limit=MAX_LOG_BYTES,
        byte_limit=MAX_LOG_BYTES, line_limit=MAX_LOG_LINES, threadtime=True,
    )
    return status, text if status == "complete" else ""


def parse_observation(text, channel, capture_status="complete", *, observation_window_status="complete",
                      process_continuity="unknown", expected_pid=None, route_command_status="success",
                      route_classifier=channel_route_id):
    """Reduce one cleared-logcat observation to route/tab/process-bound evidence."""
    if capture_status not in {"complete", "truncated", "incomplete", "missing_app_telemetry"}:
        capture_status = "incomplete"
    if observation_window_status not in {"complete", "short", "not_started"}:
        observation_window_status = "short"

    nav_events = []
    telemetry = []
    for order, line in enumerate(text.splitlines()):
        match = TAG.match(line)
        if not match:
            continue
        tag, message = match.groups()
        header = LOG_HEADER.match(line)
        try:
            timestamp = float(header.group(1)) if header else None
            if timestamp is not None and not math.isfinite(timestamp):
                timestamp = None
        except (ValueError, OverflowError):
            timestamp = None
        pid = header.group(2) if header else None
        tab_id = valid_tab_id(message)

        if tag == "GvNav" and message.startswith(("page start ", "page stop ", "load error ")):
            url_match = re.search(r"\b(?:url|uri)=(https?://\S+)", message)
            route_id = (route_classifier(url_match.group(1)) or "other") if url_match else None
            event = {"order": order, "timestamp": timestamp, "tab_id": tab_id, "pid": pid, "route_id": route_id}
            if message.startswith("page start "):
                event["kind"] = "start"
            elif message.startswith("page stop "):
                event["kind"] = "stop"
                success_match = re.search(r"\bsuccess=(true|false)\b", message)
                event["success"] = success_match.group(1) if success_match else None
            else:
                event["kind"] = "error"
                event["success"] = "false"
            nav_events.append(event)
        elif tag == "GvExt" and message.startswith("media observer message "):
            count_match = re.search(r"\bcandidateCount=(\d{1,3})\b", message)
            if count_match:
                telemetry.append({"order": order, "timestamp": timestamp, "tab_id": tab_id, "pid": pid,
                                  "kind": "candidate", "count": int(count_match.group(1))})
        elif tag == "GvBrowserMedia":
            for event_name in MEDIA_EVENTS:
                if message.startswith(event_name):
                    telemetry.append({"order": order, "timestamp": timestamp, "tab_id": tab_id, "pid": pid,
                                      "kind": event_name})
                    break
            position_match = POSITION.search(message)
            if position_match:
                telemetry.append({"order": order, "timestamp": timestamp, "tab_id": tab_id, "pid": pid,
                                  "kind": "position", "position": float(position_match.group(1))})

    process_valid = process_continuity in {"yes", "cold_process_launched"} and expected_pid is not None
    starts = [event for event in nav_events if event["kind"] == "start"]
    selected_start = starts[0] if starts else None
    tab_id = selected_start["tab_id"] if selected_start else None
    if (capture_status != "complete" or observation_window_status == "not_started"
            or route_command_status != "success"):
        route_association = "unknown"
        route_association_reason = ("capture_incomplete" if capture_status != "complete" else
                                    "observation_not_started" if observation_window_status == "not_started" else
                                    "navigation_command_not_successful")
    elif selected_start is None:
        route_association = "not_observed" if observation_window_status == "complete" else "unknown"
        route_association_reason = "route_start_not_observed" if observation_window_status == "complete" else "route_start_unknown_in_short_window"
    elif selected_start["route_id"] is None:
        route_association = "unknown"
        route_association_reason = "route_start_route_identity_unavailable"
    elif selected_start["timestamp"] is None:
        route_association = "unknown"
        route_association_reason = "route_start_timestamp_missing"
    elif tab_id is None:
        route_association = "unknown"
        route_association_reason = "route_start_tab_missing"
    elif selected_start["pid"] is None:
        route_association = "unknown"
        route_association_reason = "route_start_process_missing"
    elif selected_start["route_id"] != channel["id"]:
        route_association = "requested_route_mismatch"
        route_association_reason = "requested_route_mismatch"
    elif expected_pid is None:
        route_association = "unknown"
        route_association_reason = "expected_process_identity_unavailable"
    elif selected_start["pid"] != expected_pid:
        route_association = "unknown"
        route_association_reason = "route_start_process_identity_mismatch"
    elif not process_valid:
        route_association = "unknown"
        route_association_reason = "process_continuity_unverified"
    else:
        route_association = "associated"
        route_association_reason = "requested_route_process_and_tab_associated"

    route_transitions = []
    invalid_route_event_boundary = False
    for event in starts[1:] if selected_start else []:
        if (event["timestamp"] is None or event["tab_id"] is None or event["pid"] is None
                or selected_start["timestamp"] is None or event["timestamp"] <= selected_start["timestamp"]):
            invalid_route_event_boundary = True
            continue
        if event["pid"] != selected_start["pid"]:
            route_transitions.append("different_process_route_start")
        elif event["tab_id"] == tab_id:
            if selected_start["route_id"] is None:
                route_transitions.append(
                    "unclassified_initial_start_then_requested_route_start"
                    if event["route_id"] == channel["id"]
                    else "unclassified_initial_start_then_other_route_start")
            elif selected_start["route_id"] != channel["id"]:
                route_transitions.append(
                    "unmatched_initial_start_then_requested_route_start"
                    if event["route_id"] == channel["id"]
                    else "same_tab_route_change")
            else:
                route_transitions.append("repeated_same_route_page_start" if event["route_id"] == channel["id"] else "same_tab_route_change")
        else:
            route_transitions.append("other_tab_route_start")
    if (invalid_route_event_boundary or capture_status != "complete" or not selected_start
            or observation_window_status == "not_started"
            or observation_window_status == "short" and not route_transitions):
        route_transition_status = "unknown"
    else:
        route_transition_status = route_transitions[-1] if route_transitions else "none_observed"

    stops = [event for event in nav_events if event["kind"] in {"stop", "error"}]
    associated_stops = [event for event in stops if selected_start
                        and event["order"] > selected_start["order"]
                        and event["tab_id"] == tab_id and event["pid"] == selected_start["pid"]
                        and event["route_id"] == channel["id"]
                        and event["timestamp"] is not None and selected_start["timestamp"] is not None
                        and event["timestamp"] > selected_start["timestamp"]]
    completed = any(event["kind"] == "stop" and event.get("success") == "true" for event in associated_stops)
    failed = any(event["kind"] == "error" or event.get("success") == "false" for event in associated_stops)
    if capture_status != "complete":
        navigation = "unknown"
    elif selected_start is None:
        navigation = "not_observed" if observation_window_status == "complete" else "unknown"
    elif route_association == "requested_route_mismatch":
        navigation = "requested_route_mismatch"
    elif route_association != "associated":
        navigation = "unknown"
    elif completed:
        navigation = "completed"
    elif failed:
        navigation = "failed"
    else:
        navigation = "started"

    after_start = [event for event in telemetry if selected_start and event["order"] > selected_start["order"]]
    pre_route_telemetry = [event for event in after_start if event["timestamp"] is not None
                           and selected_start and selected_start["timestamp"] is not None
                           and event["timestamp"] < selected_start["timestamp"]]
    boundary_equal_telemetry = [event for event in after_start if event["timestamp"] is not None
                                and selected_start and selected_start["timestamp"] is not None
                                and event["timestamp"] == selected_start["timestamp"]]
    post_route = [event for event in after_start if event not in pre_route_telemetry]
    relevant_tab_items = [event for event in post_route if event["tab_id"] == tab_id]
    invalid_attribution = (route_association != "associated" or invalid_route_event_boundary
                           or bool(boundary_equal_telemetry))
    if any(event["timestamp"] is None or event["pid"] != expected_pid for event in relevant_tab_items):
        invalid_attribution = True
    if any(event["tab_id"] is None and event["pid"] == expected_pid for event in post_route):
        invalid_attribution = True
    if any(event["pid"] != expected_pid for event in post_route):
        invalid_attribution = True
    if any(transition in {"same_tab_route_change", "different_process_route_start"} for transition in route_transitions):
        invalid_attribution = True

    attributable = capture_status == "complete" and not invalid_attribution
    candidate_observations = [event for event in relevant_tab_items if event["kind"] == "candidate"]
    media_events = [event for event in relevant_tab_items if event["kind"] in MEDIA_EVENTS]
    position_samples = [event for event in relevant_tab_items if event["kind"] == "position"]
    route_start_boundary_events = []
    for index, event in enumerate(starts[:4]):
        route_start_boundary_events.append({
            "ordinal": index + 1,
            "timestamp": "available" if event["timestamp"] is not None else "missing",
            "process": "available" if event["pid"] is not None else "missing",
            "tab": "available" if event["tab_id"] is not None else "missing",
            "route": ("requested" if event["route_id"] == channel["id"] else
                      "other" if event["route_id"] is not None else "unavailable"),
        })

    # Split samples at session boundaries, counter resets, and every repeated
    # top-level page-start in the same route/tab/process. A repeated callback
    # is not proof of a player reload, but samples cannot be paired across it.
    session_segments = []
    segment_positions = []
    previous_position = None
    session_active = False
    session_deactivated = False
    session_cycle = False
    session_activation_after_route = False
    unanchored_position_samples = 0
    reset_observed = False
    progression_pair = None
    route_start_events = [event for event in starts[1:] if selected_start
                          and event["pid"] == selected_start["pid"]
                          and event["tab_id"] == tab_id
                          and event["route_id"] == channel["id"]]
    timeline = [(event["order"], "route_start", event) for event in route_start_events]
    timeline.extend((event["order"], "telemetry", event) for event in relevant_tab_items)
    for _, item_kind, event in sorted(timeline, key=lambda item: item[0]):
        if item_kind == "route_start":
            if segment_positions:
                session_segments.append(segment_positions)
            segment_positions = []
            previous_position = None
            session_active = False
            continue
        kind = event["kind"]
        if kind == "browser media session deactivated":
            if segment_positions:
                session_segments.append(segment_positions)
            segment_positions = []
            previous_position = None
            session_active = False
            session_deactivated = True
        elif kind == "browser media session activated":
            if segment_positions:
                session_segments.append(segment_positions)
            segment_positions = []
            previous_position = None
            session_cycle = session_cycle or session_deactivated
            session_deactivated = False
            session_active = True
            session_activation_after_route = True
        elif kind == "position":
            if not session_active:
                unanchored_position_samples += 1
                continue
            position = event["position"]
            if previous_position is not None and position < previous_position - 0.25:
                reset_observed = True
                if segment_positions:
                    session_segments.append(segment_positions)
                segment_positions = []
            segment_positions.append(event)
            previous_position = position
    if segment_positions:
        session_segments.append(segment_positions)

    for segment in session_segments:
        for before, after in zip(segment, segment[1:]):
            if (before["timestamp"] is not None and after["timestamp"] is not None
                    and after["timestamp"] > before["timestamp"]
                    and after["position"] > before["position"] + 0.25):
                # Use the page-start that owns this sample segment. The public
                # navigation reference below remains fixed to the first start.
                pair_start = selected_start
                for boundary in route_start_events:
                    if boundary["order"] <= before["order"]:
                        pair_start = boundary
                progression_pair = (before, after, pair_start)
                break
        if progression_pair:
            break
    session_bound_position_count = sum(len(segment) for segment in session_segments)

    full_window = observation_window_status == "complete"
    if attributable and progression_pair:
        progression = "observed"
    elif not attributable:
        progression = "unknown"
    elif route_transition_status == "repeated_same_route_page_start" and position_samples:
        progression = "unknown_after_observation_boundary"
    elif not position_samples:
        progression = "unknown_missing_or_insufficient_position_telemetry"
    elif not session_activation_after_route:
        progression = "unknown_no_media_session_activation_after_route"
    elif session_bound_position_count < 2:
        progression = "unknown_missing_or_insufficient_position_telemetry"
    elif not full_window:
        progression = "unknown_short_triage_window"
    elif reset_observed or session_cycle or route_transition_status != "none_observed":
        progression = "unknown_after_observation_boundary"
    else:
        progression = "not_observed_within_window"

    if not attributable or not full_window:
        candidate_status = "unknown"
    elif not candidate_observations:
        candidate_status = "unknown_missing_candidate_telemetry"
    elif any(event.get("count", 0) > 0 for event in candidate_observations):
        candidate_status = "observed"
    else:
        candidate_status = "not_observed_within_window"

    measurement_status = ("measured_with_repeated_same_route_page_start"
                          if attributable and full_window and route_transition_status == "repeated_same_route_page_start"
                          else "measured" if attributable and full_window and route_transition_status == "none_observed"
                          else "short_window" if capture_status == "complete" and not full_window else "incomplete")
    if not attributable:
        interpretation = "unknown_route_tab_or_process_attribution"
    elif not position_samples:
        interpretation = "unknown_missing_media_position_telemetry"
    elif not session_activation_after_route:
        interpretation = "unknown_warm_or_stale_media_session_association"
    elif progression == "observed":
        interpretation = "browser_media_time_progression_observed_picture_and_sound_not_verified"
    elif not full_window:
        interpretation = "triage_window_incomplete_no_failure_inference"
    elif progression == "not_observed_within_window":
        interpretation = "no_progression_signal_in_window_source_and_app_health_unclassified"
    else:
        interpretation = "inconclusive_media_boundary_or_insufficient_samples"

    return {
        "navigation_status": navigation,
        "route_event_association": route_association,
        "route_event_association_reason": route_association_reason,
        "process_continuity_status": process_continuity if process_continuity in {"yes", "cold_process_launched"} else "unknown",
        "process_local_tab_associated": "yes" if attributable and tab_id else "unknown",
        "route_start_events_observed": len(starts),
        # Safe field-presence diagnostics explain an unqualified first start
        # without retaining its URL, PID, tab ID, or a guessed replacement.
        "route_start_boundary_events": route_start_boundary_events,
        "route_start_boundary_events_omitted_count": max(0, len(starts) - len(route_start_boundary_events)),
        "route_transition_status": route_transition_status,
        "same_tab_route_reload_observed": "unknown" if any(item in route_transitions for item in {
            "repeated_same_route_page_start", "different_process_route_start"}) or route_transition_status == "unknown" else "no",
        "same_tab_route_change_observed": "yes" if "same_tab_route_change" in route_transitions else "unknown" if route_transition_status == "unknown" else "no",
        "other_tab_route_start_observed": "yes" if "other_tab_route_start" in route_transitions else "unknown" if route_transition_status == "unknown" else "no",
        "telemetry_attribution_status": "associated" if attributable else "unknown",
        "telemetry_presence_status": "observed" if relevant_tab_items and attributable else "unknown",
        "media_telemetry_presence_status": "observed" if (media_events or position_samples) and attributable else "unknown",
        "media_session_activation_after_route": ("yes" if attributable and session_activation_after_route else
                                                 "unknown" if not attributable or not (media_events or position_samples) else "no"),
        "pre_route_telemetry_excluded_count": len(pre_route_telemetry) if attributable else None,
        "measurement_status": measurement_status,
        "triage_interpretation": interpretation,
        "source_availability_assessment": "not_assessed_by_browser_media_telemetry",
        "application_failure_assessment": "not_classified_by_initial_triage",
        "candidate_signal": candidate_status,
        "candidate_signal_samples": len(candidate_observations) if attributable else None,
        "browser_media_session_events": [event["kind"] for event in media_events] if attributable else None,
        "media_position_samples": len(position_samples) if attributable else None,
        "session_bound_position_samples": session_bound_position_count if attributable else None,
        "unanchored_position_samples": unanchored_position_samples if attributable else None,
        "media_time_progression": progression,
        "media_time_counter_reset": "observed" if attributable and reset_observed else "unknown" if not attributable or not full_window else "not_observed",
        "media_session_cycle": "observed" if attributable and session_cycle else "unknown" if not attributable or not full_window else "not_observed",
        "media_progression_page_start_epoch": progression_pair[2]["timestamp"] if attributable and progression_pair else None,
        "page_start_to_confirmed_progression_ms": round((progression_pair[1]["timestamp"] - progression_pair[2]["timestamp"]) * 1000, 1) if attributable and progression_pair and progression_pair[2] and progression_pair[2]["timestamp"] is not None else None,
        "fullscreen": "not_tested",
        "transport_controls": "not_tested",
        "remote_navigation": "not_tested",
        "physical_bravia_acceptance": "not_tested",
        "log_capture": capture_status,
    }


def capture_control_result(observation):
    if observation["navigation_command_status"] != "success":
        return "navigation_command_" + observation["navigation_command_status"]
    if observation["log_capture"] != "complete":
        return observation["log_snapshot_status"]
    if observation["observation_window_status"] != "complete":
        return "observation_window_short"
    if observation["app_process_continuity"] not in {"yes", "cold_process_launched"}:
        return "process_continuity_unverified"
    if observation["route_start_events_observed"] == 0:
        return "application_tags_seen_without_route_start"
    if observation["route_event_association"] != "associated":
        return "route_start_" + observation["route_event_association"]
    if observation["route_measurement_status"] != "measured":
        return "route_tab_pid_or_epoch_unverified"
    return "verified"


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
    return {"state": item.get("state", "unknown"), "pid": item.get("process_id"),
            "diagnostic_status": item.get("diagnostic_status", "unknown"),
            "probe_method": item.get("probe_method", "unknown"),
            "pidof_diagnostic_status": item.get("pidof_diagnostic_status", "unknown"),
            "fallback_status": item.get("fallback_status", "not_used")}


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


def bounded_screenshot(channel_id, report_dir, *, runner=command, fast=False):
    screenshots = report_dir / "screenshots"
    screenshots.mkdir(parents=True, exist_ok=True)
    remote = f"/sdcard/kf-live-directory-{channel_id}.png"
    raw = screenshots / f".{channel_id}-raw.png"
    output = screenshots / f"{channel_id}.png"
    metadata_path = screenshots / f"{channel_id}.json"
    capture_timeout, convert_timeout, cleanup_timeout = (4, 6, 2) if fast else (8, 12, 3)
    capture = runner(["adb", "shell", "screencap", "-p", remote], timeout=capture_timeout, max_bytes=4096)
    pull = runner(["adb", "pull", remote, str(raw)], timeout=capture_timeout, max_bytes=4096) if capture["status"] == "success" else {"status": capture["status"]}
    try:
        runner(["adb", "shell", "rm", "-f", remote], timeout=cleanup_timeout, max_bytes=4096)
    except Exception:
        pass
    if pull.get("status") != "success" or not raw.is_file() or raw.stat().st_size == 0:
        raw.unlink(missing_ok=True)
        metadata = {"status": "missing"}
    else:
        try:
            bound = runner(["java", str(ROOT / "tools/player-lab/scripts/tv-screenshot-bound.java"), str(raw), str(output), str(MAX_SCREENSHOT_BYTES), str(metadata_path)], timeout=convert_timeout, max_bytes=4096)
        except Exception:
            bound = {"status": "budget_exhausted"}
        raw.unlink(missing_ok=True)
        try:
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            metadata = {"status": "missing" if bound["status"] == "success" else bound["status"]}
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
    channels_by_id = {channel["id"]: channel for channel in catalog["channels"]}
    controls = [channels_by_id[channel_id] for channel_id in CAPTURE_CONTROLS]
    remaining_channels = [channel for channel in catalog["channels"] if channel["id"] not in CAPTURE_CONTROLS]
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
        "measured_channel_count": 0,
        "not_attempted_channel_count": len(catalog["channels"]),
        "automatic_retries": 0,
        "capture_qualification": {"status": "not_run", "planned_controls": list(CAPTURE_CONTROLS), "results": {}},
        "observation_limits": {"per_channel_seconds": observe_seconds, "overall_seconds": total_budget, "logcat_line_cap": MAX_LOG_LINES, "logcat_byte_cap": MAX_LOG_BYTES, "screenshots_max_bytes_each": MAX_SCREENSHOT_BYTES if capture_screenshots else 0},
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
    qualification = receipt["capture_qualification"]
    qualification["status"] = "incomplete"
    receipt["failure_stage"] = "channel_observation"
    receipt["failure_observation"] = "channel_sweep_incomplete"
    stopped_reason = None
    for index, channel in enumerate(controls + remaining_channels):
        remaining = total_budget - (time.monotonic() - sweep_started)
        if remaining <= 0.05:
            stopped_reason = "overall_budget_exhausted_before_route"
            break
        before = app_pid(timeout=min(4, remaining), runner=runner)
        remaining = total_budget - (time.monotonic() - sweep_started)
        if remaining <= 0.05:
            stopped_reason = "overall_budget_exhausted_before_route"
            break
        log_clear = runner(["adb", "logcat", "-c"], timeout=min(3, remaining), max_bytes=4096)
        remaining = total_budget - (time.monotonic() - sweep_started)
        if log_clear["status"] != "success" or remaining <= 0.05:
            row = parse_observation("", channel, "incomplete", observation_window_status="not_started")
            row.update({
                "channel_id": channel["id"], "channel_name": channel["name"], "country": channel["country"],
                "catalog_route": channel["catalogRoute"], "runtime_profile": channel["runtimeProfile"],
                "historical_evidence_state": channel["evidenceState"], "provider_notes": channel["providerNotes"],
                "route_attempted": False, "route_command_status": "not_started", "log_clear_status": log_clear["status"],
                "observation_phase": "not_started", "actual_observation_seconds": 0.0,
                "observation_window_status": "not_started", "route_measurement_status": "not_attempted",
                "route_attempt_observation": "log_clear_failed_before_navigation" if log_clear["status"] != "success" else "overall_budget_exhausted_before_navigation",
                "app_process_before": before["state"], "app_process_after": "unknown",
                "app_process_continuity": "unknown", "channel_switching": "not_attempted",
                "screenshot": {"status": "not_requested", "file": None},
            })
            receipt["channels"].append(row)
            stopped_reason = "log_clear_failed_before_route" if log_clear["status"] != "success" else "overall_budget_exhausted_before_route"
            write_json(output_dir / "directory-sweep.json", receipt)
            break

        observation_started = time.monotonic()
        navigation_command = runner(["adb", "shell", "am", "start", "-W", "-n", ACTIVITY, "-e", "url", channel["catalogRoute"]], timeout=min(10, remaining), max_bytes=8192)
        receipt["attempted_channel_count"] += 1
        remaining = total_budget - (time.monotonic() - sweep_started)
        if remaining > 0.05:
            elapsed = time.monotonic() - observation_started
            observe_for = min(max(0.0, observe_seconds - elapsed), remaining)
            if observe_for > 0:
                sleeper(observe_for)
        remaining = total_budget - (time.monotonic() - sweep_started)
        snapshot_process = before
        if before["state"] != "running" and remaining > 0.05:
            snapshot_process = app_pid(timeout=min(4, remaining), runner=runner)
        pid = (snapshot_process["pid"] if snapshot_process["state"] == "running"
               and snapshot_process["diagnostic_status"] == "success" else None)
        remaining = total_budget - (time.monotonic() - sweep_started)
        if remaining > 0.05:
            snapshot_status, raw_log = capture_observation(pid, min(6, remaining))
        else:
            snapshot_status, raw_log = "observation_budget_exhausted", ""
        capture_status = (snapshot_status if snapshot_status in {"complete", "truncated", "missing_app_telemetry"}
                          else "incomplete")
        actual_observation_seconds = max(0.0, time.monotonic() - observation_started)
        window_status = "complete" if actual_observation_seconds >= observe_seconds else "short"

        remaining = total_budget - (time.monotonic() - sweep_started)
        after = app_pid(timeout=min(4, remaining), runner=runner) if remaining > 0.05 else {"state": "unknown", "pid": None, "diagnostic_status": "observation_budget_exhausted"}
        if (before["diagnostic_status"] != "success" or after["diagnostic_status"] != "success"
                or before["state"] == "unknown" or after["state"] == "unknown"):
            process_continuity = "unknown"
        elif before["state"] == "running" and after["state"] == "running" and pid == after["pid"]:
            process_continuity = "yes"
        elif before["state"] == "absent" and after["state"] == "running" and pid == after["pid"]:
            process_continuity = "cold_process_launched"
        else:
            process_continuity = "no_or_changed"
        observation = parse_observation(
            raw_log, channel, capture_status,
            observation_window_status=window_status,
            process_continuity=process_continuity,
            expected_pid=pid,
            route_command_status=navigation_command["status"],
        )
        observation["navigation_command_status"] = navigation_command["status"]
        observation["route_attempt_status"] = ("intent_invoked_command_succeeded" if navigation_command["status"] == "success"
                                                else "intent_invoked_command_failed")
        observation["log_snapshot_status"] = snapshot_status
        observation["log_clear_status"] = log_clear["status"]
        observation["route_attempted"] = True
        observation["route_attempt_observation"] = "navigation_intent_command_invoked"
        observation["actual_observation_seconds"] = round(actual_observation_seconds, 3)
        observation["observation_window_status"] = window_status
        observation["app_process_before"] = before["state"]
        observation["app_process_after"] = after["state"]
        observation["app_process_probe_status_after"] = after["diagnostic_status"]
        observation["snapshot_process_probe_status"] = snapshot_process["diagnostic_status"]
        observation["app_process_continuity"] = process_continuity
        observation["observation_phase"] = "cold_process_launch" if index == 0 and process_continuity == "cold_process_launched" else "warm_navigation_same_process" if index > 0 and process_continuity == "yes" else "process_continuity_unconfirmed"
        observation["channel_id"] = channel["id"]
        observation["channel_name"] = channel["name"]
        observation["country"] = channel["country"]
        observation["catalog_route"] = channel["catalogRoute"]
        observation["runtime_profile"] = channel["runtimeProfile"]
        observation["historical_evidence_state"] = channel["evidenceState"]
        observation["provider_notes"] = channel["providerNotes"]
        observation["channel_switching"] = "app_intent_route_request_only" if index > 0 else "first_route_after_cold_process_baseline"
        observation["screenshot"] = bounded_screenshot(channel["id"], output_dir) if capture_screenshots else {"status": "not_requested", "file": None}
        observation["route_measurement_status"] = observation["measurement_status"]
        receipt["channels"].append(observation)
        if observation["measurement_status"] == "measured":
            receipt["measured_channel_count"] += 1
        receipt["not_attempted_channel_count"] = receipt["planned_channel_count"] - receipt["attempted_channel_count"]
        if index < len(controls):
            qualification["results"][channel["id"]] = capture_control_result(observation)
            if index == len(controls) - 1:
                if "verified" in qualification["results"].values():
                    qualification["status"] = "verified"
                else:
                    qualification["status"] = "unverified"
                    stopped_reason = "no_representative_route_with_attributed_application_telemetry"
        write_json(output_dir / "directory-sweep.json", receipt)
        if after["state"] == "absent" and after["diagnostic_status"] == "success":
            receipt["failure_stage"] = "app_process"
            receipt["failure_observation"] = "app_process_absent_after_navigation"
            stopped_reason = "app_process_absent_after_navigation"
        elif navigation_command["status"] == "transport_failure":
            stopped_reason = "navigation_command_transport_failure"
        if stopped_reason:
            break
    if qualification["status"] != "verified":
        qualification["stop_reason"] = stopped_reason or "controls_did_not_finish"
        if receipt["failure_stage"] == "channel_observation":
            receipt["failure_stage"] = "capture_qualification"
            receipt["failure_observation"] = qualification["stop_reason"]

    processed_ids = {row.get("channel_id") for row in receipt["channels"]}
    if len(processed_ids) < len(catalog["channels"]):
        reason = stopped_reason or "overall_budget_exhausted_before_route"
        for channel in catalog["channels"]:
            if channel["id"] in processed_ids:
                continue
            row = parse_observation("", channel, "incomplete", observation_window_status="not_started")
            row.update({
                "channel_id": channel["id"], "channel_name": channel["name"], "country": channel["country"],
                "catalog_route": channel["catalogRoute"], "runtime_profile": channel["runtimeProfile"],
                "historical_evidence_state": channel["evidenceState"], "provider_notes": channel["providerNotes"],
                "route_attempted": False, "route_command_status": "not_started", "log_clear_status": "not_started",
                "observation_phase": "not_started", "actual_observation_seconds": 0.0,
                "observation_window_status": "not_started", "route_measurement_status": "not_attempted",
                "route_attempt_observation": reason, "app_process_before": "unknown", "app_process_after": "unknown",
                "app_process_continuity": "unknown", "channel_switching": "not_attempted",
                "screenshot": {"status": "not_requested", "file": None},
            })
            receipt["channels"].append(row)

    receipt["receipt_finalized"] = True
    receipt["duration_seconds"] = round(time.monotonic() - start_clock, 3)
    receipt["channel_sweep_duration_seconds"] = round(time.monotonic() - sweep_started, 3)
    receipt["overall_observation_budget_exceeded"] = receipt["channel_sweep_duration_seconds"] > total_budget
    receipt["not_attempted_channel_count"] = receipt["planned_channel_count"] - receipt["attempted_channel_count"]
    command_failures = any(row.get("route_attempted") and row.get("navigation_command_status") != "success"
                           for row in receipt["channels"])
    capture_failures = any(row.get("route_attempted") and row.get("log_capture") != "complete"
                           for row in receipt["channels"])
    log_clear_failures = any(row.get("log_clear_status") != "success" for row in receipt["channels"])
    if (receipt["attempted_channel_count"] == len(catalog["channels"])
            and qualification["status"] == "verified"
            and stopped_reason is None
            and not receipt["overall_observation_budget_exceeded"]
            and receipt.get("apk_install") == "success"
            and not command_failures and not capture_failures and not log_clear_failures):
        receipt["harness_status"] = "PASS"
        receipt["failure_stage"] = "complete"
        receipt["failure_observation"] = "all_catalog_route_intents_and_bounded_captures_completed_once"
    elif receipt["attempted_channel_count"] > 0 and receipt.get("apk_install") == "success":
        receipt["harness_status"] = "INCOMPLETE"
        if receipt["failure_observation"] == "channel_sweep_incomplete":
            receipt["failure_observation"] = stopped_reason or (
                "route_command_failed" if command_failures else
                "one_or_more_log_captures_incomplete" if capture_failures else
                "overall_budget_exceeded" if receipt["overall_observation_budget_exceeded"] else
                "route_sweep_incomplete"
            )
    write_json(output_dir / "directory-sweep.json", receipt)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        navigation = sum(item.get("navigation_status") == "completed" for item in receipt["channels"])
        candidates = sum(item.get("candidate_signal") == "observed" for item in receipt["channels"])
        progression = sum(item.get("media_time_progression") == "observed" for item in receipt["channels"])
        measured = sum(item.get("route_measurement_status") == "measured" for item in receipt["channels"])
        unknown_telemetry = sum(item.get("media_telemetry_presence_status") == "unknown" for item in receipt["channels"] if item.get("route_attempted"))
        no_progression = sum(item.get("media_time_progression") == "not_observed_within_window" for item in receipt["channels"])
        with open(summary, "a", encoding="utf-8") as stream:
            stream.write("## Whole-directory passive TV sweep\n\n")
            stream.write(f"- Harness `{receipt['harness_status']}`; requested {receipt['planned_channel_count']} catalog routes, attempted {receipt['attempted_channel_count']} once; automatic retries `0`.\n")
            stream.write(f"- Representative capture qualification `{qualification['status']}`; outcomes `{json.dumps(qualification['results'], sort_keys=True)}`.\n")
            stream.write(f"- App install `{receipt.get('apk_install','unknown')}`; universal APK SHA-256 `{digest}`; emulator device preflight `{receipt['device_identity_status']}`.\n")
            stream.write(f"- Cold-process baseline `{receipt.get('cold_process_baseline',{}).get('status','unknown')}`; browser profile data cleared `no`; later routes use same-process warm navigation where continuity is observed.\n")
            stream.write(f"- Official Kulcha Flo channel route completed `{navigation}`; media candidate signals `{candidates}`; browser media-time progression `{progression}`; progression not observed in the full window `{no_progression}`.\n")
            stream.write(f"- Fully attributed full-window route observations `{measured}/{receipt['planned_channel_count']}`; short windows and missing/ambiguous telemetry remain unknown.\n")
            stream.write(f"- Attempted routes with missing or unassociated telemetry `{unknown_telemetry}`; the initial 15-second pass is triage only. A negative result does not identify a slow start, source outage, or app defect.\n")
            stream.write("- Source availability is not independently measured; application failure is not classified by this sweep.\n")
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
    parser.add_argument("--capture-status", choices=("complete", "truncated", "incomplete", "missing_app_telemetry"), default="complete")
    parser.add_argument("--observation-window-status", choices=("complete", "short", "not_started"), default="complete")
    parser.add_argument("--process-continuity", choices=("yes", "cold_process_launched", "no_or_changed", "unknown"), default="unknown")
    parser.add_argument("--expected-pid")
    parser.add_argument("--route-command-status", choices=("success", "command_failed", "transport_failure", "timeout", "command_unavailable", "output_truncated"), default="success")
    args = parser.parse_args()
    try:
        if args.parse:
            catalog = load_catalog()
            channel = next((item for item in catalog["channels"] if item["id"] == args.channel_id), None)
            if channel is None:
                raise ValueError("unknown channel id")
            print(json.dumps(parse_observation(
                sys.stdin.read(MAX_LOG_BYTES + 1), channel, args.capture_status,
                observation_window_status=args.observation_window_status,
                process_continuity=args.process_continuity,
                expected_pid=args.expected_pid,
                route_command_status=args.route_command_status,
            ), sort_keys=True))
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
