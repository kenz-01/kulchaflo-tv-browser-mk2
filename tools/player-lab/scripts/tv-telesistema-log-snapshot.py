#!/usr/bin/env python3
"""Extract fixed, time-anchored Telesistema observations from logcat."""

import argparse
import json
import os
import re
import selectors
import subprocess
import sys
import time
from urllib.parse import urlsplit

MAX_LOG_BYTES = 96 * 1024
MAX_SCAN_BYTES = 1024 * 1024
MAX_LINE_BYTES = 8192
CAPTURE_SECONDS = 8
APP_TAG = re.compile(r"\b[VDIWEF]\s+KfMkIIGV:(GvBrowserMedia|GvNav|GvMedia|GvInput|GvTabs):\s*(.*)$")
LEGACY_TAG = re.compile(r"\b[VDIWEF]/(GvBrowserMedia|GvNav|GvMedia|GvInput|GvTabs):\s*(.*)$")
EPOCH = re.compile(r"^(\d{10}(?:\.\d{1,9})?)\s+")
URL = re.compile(r"\burl=(https?://[^\s]+)")
POSITION = re.compile(r"^browser media position\b.*?\bposition=(\d+(?:\.\d+)?)\s+duration=(\d+(?:\.\d+)?)\s+rate=(-?\d+(?:\.\d+)?)\b")
ALIGNMENT = re.compile(r"^telesistema viewport alignment visibleBefore=(true|false) scrollChanged=(true|false)\b")
MEDIA_EVENTS = ("activated", "deactivated", "play", "pause", "stop", "metadata")


def official_route(message):
    match = URL.search(message)
    if not match:
        return False
    try:
        parsed = urlsplit(match.group(1).rstrip(".,;)]}"))
        return (
            parsed.scheme.lower() == "https"
            and (parsed.hostname or "").lower() == "telesistema11.com.do"
            and parsed.path.rstrip("/") == "/en-vivo"
            and parsed.username is None
            and parsed.password is None
            and parsed.port in (None, 443)
        )
    except ValueError:
        return False


def progression(positions, complete):
    """Classify only a complete, internally monotonic media-time series."""
    if not complete or len(positions) < 2:
        return "unknown", "unknown"
    reset = any(right[1] + 0.25 < left[1] for left, right in zip(positions, positions[1:]))
    if reset:
        return "unknown", "yes"
    advanced = any(right[1] > left[1] + 0.25 for left, right in zip(positions, positions[1:]))
    return ("yes" if advanced else "no"), "no"


def first_progression_ms(positions, origin_epoch, complete):
    if not complete or not isinstance(origin_epoch, (int, float)):
        return None
    for left, right in zip(positions, positions[1:]):
        if right[1] > left[1] + 0.25 and right[0] is not None:
            delta = round((right[0] - origin_epoch) * 1000)
            return delta if 0 <= delta <= 600000 else None
    return None


def sanitize(text, capture_status="complete", anchor_epoch=None, anchor_requested=False):
    page_starts = []
    page_stops = []
    media_events = []
    positions = []
    alignment_events = []
    for line in text.splitlines():
        timestamp_match = EPOCH.match(line)
        timestamp = None
        if timestamp_match:
            try:
                timestamp = float(timestamp_match.group(1))
            except ValueError:
                pass
        tag_match = APP_TAG.search(line) or LEGACY_TAG.search(line)
        if not tag_match:
            continue
        tag, message = tag_match.groups()
        if tag == "GvNav" and official_route(message):
            if re.search(r"\bpage start\b", message):
                page_starts.append(timestamp)
            elif re.search(r"\bpage stop\b.*\bsuccess=true\b", message):
                page_stops.append(timestamp)
        if tag == "GvBrowserMedia":
            for name, pattern in (
                ("activated", "browser media session activated"),
                ("deactivated", "browser media session deactivated"),
            ):
                if pattern in message:
                    media_events.append((timestamp, name))
                    break
            else:
                event = next((name for name in ("play", "pause", "stop", "metadata")
                              if re.match(rf"browser media {name}\b", message)), None)
                if event:
                    media_events.append((timestamp, event))
            position_match = POSITION.match(message)
            if position_match:
                try:
                    position = float(position_match.group(1))
                    duration = float(position_match.group(2))
                    rate = float(position_match.group(3))
                except ValueError:
                    continue
                if all(0 <= value <= 86400 for value in (position, duration)) and -16 <= rate <= 16:
                    positions.append((timestamp, position, rate))
        if tag == "GvMedia":
            alignment = ALIGNMENT.match(message)
            if alignment:
                alignment_events.append((timestamp, alignment.group(1), alignment.group(2)))

    status = capture_status if capture_status in ("complete", "incomplete", "truncated") else "incomplete"
    complete = status == "complete"
    anchor_valid = isinstance(anchor_epoch, (int, float)) and 0 <= anchor_epoch <= 4102444800
    if anchor_requested:
        before_pages = [value for value in page_starts if value is not None and anchor_valid and value <= anchor_epoch]
        after_pages = [value for value in page_starts if value is not None and anchor_valid and value > anchor_epoch]
        before_stops = [value for value in page_stops if value is not None and anchor_valid and value <= anchor_epoch]
        after_stops = [value for value in page_stops if value is not None and anchor_valid and value > anchor_epoch]
        before_positions = [item for item in positions if item[0] is not None and anchor_valid and item[0] <= anchor_epoch]
        after_positions = [item for item in positions if item[0] is not None and anchor_valid and item[0] > anchor_epoch]
        before_events = [item for item in media_events if item[0] is not None and anchor_valid and item[0] <= anchor_epoch]
        after_events = [item for item in media_events if item[0] is not None and anchor_valid and item[0] > anchor_epoch]
        selected_alignment = [item for item in alignment_events if item[0] is not None and anchor_valid and item[0] > anchor_epoch]
    else:
        before_pages = list(page_starts)
        after_pages = []
        before_stops = list(page_stops)
        after_stops = []
        before_positions = list(positions)
        after_positions = []
        before_events = list(media_events)
        after_events = []
        selected_alignment = list(alignment_events)

    before_advanced, before_reset = progression(before_positions, complete)
    after_advanced, after_reset = progression(after_positions, complete) if anchor_valid else ("unknown", "unknown")
    navigation_start = next((value for value in page_starts if value is not None), None)
    first_position_time = next((value[0] for value in positions if value[0] is not None), None)
    time_to_first_position_ms = None
    if complete and navigation_start is not None and first_position_time is not None:
        delta = round((first_position_time - navigation_start) * 1000)
        if 0 <= delta <= 600000:
            time_to_first_position_ms = delta
    post_input_first_position_ms = None
    if complete and anchor_valid and after_positions:
        delta = round((after_positions[0][0] - anchor_epoch) * 1000)
        if 0 <= delta <= 600000:
            post_input_first_position_ms = delta
    before_progression_ms = first_progression_ms(before_positions, navigation_start, complete) if before_advanced == "yes" else None
    after_progression_ms = first_progression_ms(after_positions, anchor_epoch if anchor_valid else None, complete) if after_advanced == "yes" else None

    # On a post-input capture, compatibility fields describe only events after
    # the dispatch-complete anchor. Pre-input samples remain separately visible.
    selected_positions = after_positions if anchor_requested and anchor_valid else before_positions
    selected_events = after_events if anchor_requested and anchor_valid else before_events
    selected_advanced = after_advanced if anchor_requested and anchor_valid else before_advanced
    selected_reset = after_reset if anchor_requested and anchor_valid else before_reset
    event_counts = {name: sum(1 for _, event in selected_events if event == name) for name in MEDIA_EVENTS}
    if not complete or (anchor_requested and not anchor_valid):
        event_counts = {name: None for name in MEDIA_EVENTS}
    last_position_bucket = int(selected_positions[-1][1]) if complete and (not anchor_requested or anchor_valid) and selected_positions else None
    count_or_unknown = lambda value: value if complete else None
    count_in_anchor_phase = lambda value: value if complete and (not anchor_requested or anchor_valid) else None

    return {
        "capture_status": status,
        "observation_anchor": {
            "kind": "test_dpad_dispatch_begin" if anchor_requested else "none",
            "status": "observed" if anchor_valid else "unknown" if anchor_requested else "not_applicable",
            "post_input_boundary_exclusive": True if anchor_requested and anchor_valid else None,
        },
        "official_top_level_page_start_count": count_or_unknown(len(page_starts)),
        "official_top_level_page_stop_count": count_or_unknown(len(page_stops)),
        "browser_media": {
            "session_activated_count": event_counts["activated"],
            "session_deactivated_count": event_counts["deactivated"],
            "play_count": event_counts["play"],
            "pause_count": event_counts["pause"],
            "stop_count": event_counts["stop"],
            "metadata_observed": "yes" if event_counts["metadata"] and complete else "no" if complete else "unknown",
            "position_sample_count": count_in_anchor_phase(len(selected_positions)),
            "position_advanced": selected_advanced if not anchor_requested or anchor_valid else "unknown",
            "position_counter_reset": selected_reset if not anchor_requested or anchor_valid else "unknown",
            "last_position_bucket_seconds": last_position_bucket,
            "time_to_first_position_ms": time_to_first_position_ms,
            "time_to_first_progression_ms": before_progression_ms if not anchor_requested else after_progression_ms,
        },
        "input_phase": {
            "before_test_dpad": {
                "top_level_page_start_count": count_in_anchor_phase(len(before_pages)),
                "top_level_page_stop_count": count_in_anchor_phase(len(before_stops)),
                "position_sample_count": count_in_anchor_phase(len(before_positions)),
                "position_advanced": before_advanced if not anchor_requested or anchor_valid else "unknown",
                "position_counter_reset": before_reset if not anchor_requested or anchor_valid else "unknown",
                "time_to_first_progression_ms": before_progression_ms if not anchor_requested or anchor_valid else None,
            },
            "after_test_dpad": {
                "top_level_page_start_count": count_in_anchor_phase(len(after_pages)) if anchor_requested else None,
                "top_level_page_stop_count": count_in_anchor_phase(len(after_stops)) if anchor_requested else None,
                "position_sample_count": count_in_anchor_phase(len(after_positions)) if anchor_requested else None,
                "position_advanced": after_advanced if anchor_valid else "unknown",
                "position_counter_reset": after_reset if anchor_valid else "unknown",
                "time_to_first_position_ms_after_input": post_input_first_position_ms,
                "time_to_first_progression_ms_after_input": after_progression_ms if anchor_valid else None,
            },
        },
        "app_generated_telesistema_hover": {
            "viewport_alignment_event_count": count_in_anchor_phase(len(selected_alignment)),
            "startup_hover_dispatch": "not_logged_by_current_app_build",
            "visible_before": selected_alignment[0][1] if complete and len({item[1] for item in selected_alignment}) == 1 and selected_alignment else "unknown",
            "scroll_changed": selected_alignment[0][2] if complete and len({item[2] for item in selected_alignment}) == 1 and selected_alignment else "unknown",
        },
        "embedded_frame_navigation": "not_observable_in_top_level_navigation_events",
        "audio_output": "not_tested",
        "moving_picture": "not_tested",
    }


def capture_logcat(anchor_epoch=None, anchor_requested=False):
    try:
        pid_result = subprocess.run(["adb", "shell", "pidof", "com.kulchaflo.tv.mk2.gv"], check=False, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=3, text=True)
    except (OSError, subprocess.TimeoutExpired):
        return sanitize("", "incomplete", anchor_epoch, anchor_requested)
    pids = pid_result.stdout.strip().split()
    if pid_result.returncode != 0 or not pids or not re.fullmatch(r"\d{1,10}", pids[0]):
        return sanitize("", "incomplete", anchor_epoch, anchor_requested)
    try:
        process = subprocess.Popen(["adb", "logcat", "-d", "-v", "epoch", "--pid", pids[0]], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    except OSError:
        return sanitize("", "incomplete", anchor_epoch, anchor_requested)
    deadline = time.monotonic() + CAPTURE_SECONDS
    scanned = 0
    truncated = False
    pending = bytearray()
    selected = []
    with selectors.DefaultSelector() as selector:
        selector.register(process.stdout, selectors.EVENT_READ)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not selector.select(remaining):
                process.kill()
                process.wait()
                return sanitize("\n".join(selected), "incomplete", anchor_epoch, anchor_requested)
            chunk = os.read(process.stdout.fileno(), 8192)
            if not chunk:
                break
            scanned += len(chunk)
            if scanned > MAX_SCAN_BYTES:
                truncated = True
                process.kill()
                process.wait()
                break
            for byte in chunk:
                if byte == 10:
                    line = bytes(pending).decode("utf-8", errors="replace")
                    if (APP_TAG.search(line) or LEGACY_TAG.search(line)) and len(pending) <= MAX_LINE_BYTES:
                        selected.append(line)
                    pending.clear()
                elif len(pending) < MAX_LINE_BYTES:
                    pending.append(byte)
                else:
                    pending.clear()
                    truncated = True
    try:
        code = process.wait(timeout=max(0.1, deadline - time.monotonic()))
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()
        return sanitize("\n".join(selected), "incomplete", anchor_epoch, anchor_requested)
    status = "complete" if code == 0 and not truncated else "truncated" if truncated else "incomplete"
    return sanitize("\n".join(selected), status, anchor_epoch, anchor_requested)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", nargs="?", choices=("capture",))
    parser.add_argument("--parse", action="store_true")
    parser.add_argument("--anchor-epoch", default=None)
    args = parser.parse_args()
    if (args.parse and args.command) or (not args.parse and args.command != "capture"):
        parser.error("use capture or --parse")
    anchor_requested = args.anchor_epoch is not None
    try:
        anchor_epoch = float(args.anchor_epoch) if anchor_requested else None
    except (TypeError, ValueError):
        anchor_epoch = None
    if anchor_epoch is not None and not 0 <= anchor_epoch <= 4102444800:
        anchor_epoch = None
    if args.parse:
        raw = sys.stdin.buffer.read(MAX_LOG_BYTES + 1)
        oversized = len(raw) > MAX_LOG_BYTES
        report = sanitize(raw[:MAX_LOG_BYTES].decode("utf-8", errors="replace"), "truncated" if oversized else "complete", anchor_epoch, anchor_requested)
    else:
        report = capture_logcat(anchor_epoch, anchor_requested)
    print(json.dumps(report, separators=(",", ":"), sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
