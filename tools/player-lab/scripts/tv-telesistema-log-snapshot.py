#!/usr/bin/env python3
"""Extract fixed, time-anchored Telesistema observations from logcat."""

import argparse
import hashlib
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
EPOCH = re.compile(r"^\s*(\d{10}(?:\.\d{1,9})?)\s+")
URL = re.compile(r"\burl=(https?://[^\s]+)")
POSITION = re.compile(r"^browser media position\b.*?\bposition=(\d+(?:\.\d+)?)\s+duration=(\d+(?:\.\d+)?)\s+rate=(-?\d+(?:\.\d+)?)\b")
TAB_ID = re.compile(r"\btabId=([A-Za-z0-9_-]{1,64})\b")
ALIGNMENT = re.compile(r"^telesistema viewport alignment visibleBefore=(true|false) scrollChanged=(true|false)\b")
MEDIA_EVENTS = ("activated", "deactivated", "play", "pause", "stop", "metadata")
BOUNDARY_PHASES = {"standalone", "cold_process", "warm_navigation"}
FINGERPRINT = re.compile(r"^[a-f0-9]{16}$")
MARKER_ID = re.compile(r"^[a-f0-9]{32}$")
MAX_BOUNDARY_AGE_SECONDS = 180


def fingerprint(value):
    return hashlib.sha256(str(value).encode("utf-8")).hexdigest()[:16]


def navigation_fingerprint(timestamp, tab_id):
    if not isinstance(timestamp, (int, float)) or not tab_id:
        return None
    identity = f"{float(timestamp):.9f}\0{tab_id}"
    return fingerprint(identity)


def prepare_boundary_context(snapshot, phase, device_serial, marker_id):
    """Bind the upcoming marker to this phase's current route, tab and device."""
    if phase not in BOUNDARY_PHASES or not MARKER_ID.fullmatch(str(marker_id)):
        return {"status": "unknown", "reason": "invalid_phase_or_marker_identity"}
    serial = str(device_serial or "")
    route = snapshot.get("current_route_binding") if isinstance(snapshot, dict) else None
    if not serial or not isinstance(route, dict) or route.get("status") != "associated":
        return {"status": "unknown", "reason": "current_route_binding_unavailable"}
    nav = route.get("navigation_fingerprint")
    tab = route.get("tab_fingerprint")
    epoch = route.get("page_start_epoch")
    if not FINGERPRINT.fullmatch(str(nav)) or not FINGERPRINT.fullmatch(str(tab)):
        return {"status": "unknown", "reason": "current_route_binding_unavailable"}
    if not isinstance(epoch, (int, float)) or not 0 <= epoch <= 4102444800:
        return {"status": "unknown", "reason": "current_route_timestamp_unavailable"}
    return {
        "status": "prepared",
        "phase": phase,
        "marker_id": marker_id,
        "device_fingerprint": fingerprint(serial),
        "navigation_fingerprint": nav,
        "tab_fingerprint": tab,
        "page_start_epoch": float(epoch),
    }


def validate_boundary_marker(text, marker_log, context, capture_status,
                             current_device_serial=None, expected_phase=None,
                             marker_log_status="command_succeeded"):
    """Validate one exact pre-dispatch marker against its test phase and live route."""
    unknown = {"status": "unknown", "reason": "boundary_context_unavailable", "epoch": None}
    if capture_status != "complete":
        return {**unknown, "reason": "application_log_capture_incomplete"}
    if marker_log_status != "command_succeeded":
        return {**unknown, "reason": "marker_log_" + marker_log_status}
    if not isinstance(context, dict) or context.get("status") != "prepared":
        return unknown
    phase = context.get("phase")
    marker_id = context.get("marker_id")
    device_fp = context.get("device_fingerprint")
    nav_fp = context.get("navigation_fingerprint")
    tab_fp = context.get("tab_fingerprint")
    context_route_epoch = context.get("page_start_epoch")
    if (phase not in BOUNDARY_PHASES or (expected_phase and phase != expected_phase)
            or not MARKER_ID.fullmatch(str(marker_id))
            or not FINGERPRINT.fullmatch(str(device_fp))
            or not FINGERPRINT.fullmatch(str(nav_fp))
            or not FINGERPRINT.fullmatch(str(tab_fp))
            or not isinstance(context_route_epoch, (int, float))
            or not 0 <= context_route_epoch <= 4102444800):
        return {**unknown, "reason": "boundary_context_malformed"}
    if current_device_serial is None:
        return {**unknown, "reason": "device_identity_unavailable"}
    if fingerprint(current_device_serial) != device_fp:
        return {**unknown, "reason": "device_context_mismatch"}

    occurrences = [line for line in marker_log.splitlines() if f"marker={marker_id}" in line]
    if not occurrences:
        return {**unknown, "reason": "marker_missing"}
    if len(occurrences) != 1:
        return {**unknown, "reason": "marker_ambiguous"}
    marker_pattern = re.compile(
        r"^\s*(\d{10}(?:\.\d{1,9})?)\s+\d+\s+\d+\s+I\s+KfTvTestInput:\s+"
        r"boundary marker=([a-f0-9]{32}) phase=(standalone|cold_process|warm_navigation) "
        r"device=([a-f0-9]{16}) nav=([a-f0-9]{16}) tab=([a-f0-9]{16})\s*$"
    )
    match = marker_pattern.match(occurrences[0])
    if not match:
        return {**unknown, "reason": "marker_text_or_timestamp_malformed"}
    epoch_s, actual_id, actual_phase, actual_device, actual_nav, actual_tab = match.groups()
    marker_epoch = float(epoch_s)
    if (actual_id != marker_id or actual_phase != phase
            or (expected_phase is not None and actual_phase != expected_phase)
            or actual_device != device_fp or actual_nav != nav_fp or actual_tab != tab_fp):
        return {**unknown, "reason": "marker_context_mismatch"}

    page_starts = []
    for line in text.splitlines():
        tag_match = APP_TAG.search(line) or LEGACY_TAG.search(line)
        if not tag_match or tag_match.group(1) != "GvNav":
            continue
        _, message = tag_match.groups()
        if not official_route(message) or not re.search(r"\bpage start\b", message):
            continue
        timestamp_match = EPOCH.match(line)
        tab_match = TAB_ID.search(message)
        timestamp = float(timestamp_match.group(1)) if timestamp_match else None
        page_starts.append((timestamp, tab_match.group(1) if tab_match else None))
    # An untimed or tabless route event could be newer than the marker.
    # Retain an unknown boundary rather than silently reusing an older route.
    if any(timestamp is None or tab_id is None for timestamp, tab_id in page_starts):
        return {**unknown, "reason": "route_start_timestamp_or_tab_missing"}
    before_marker = [item for item in page_starts if item[0] <= marker_epoch]
    if not before_marker:
        return {**unknown, "reason": "route_context_missing_before_marker"}
    current_start, current_tab = before_marker[-1]
    if current_start is None or current_tab is None:
        return {**unknown, "reason": "route_context_ambiguous_before_marker"}
    if (abs(float(current_start) - float(context_route_epoch)) > 0.000001
            or navigation_fingerprint(current_start, current_tab) != nav_fp
            or fingerprint(current_tab) != tab_fp):
        return {**unknown, "reason": "route_context_mismatch"}
    age = marker_epoch - current_start
    if age < 0 or age > MAX_BOUNDARY_AGE_SECONDS:
        return {**unknown, "reason": "marker_stale_for_current_navigation"}
    return {"status": "verified", "reason": "exact_marker_matches_phase_device_navigation_and_tab",
            "epoch": marker_epoch, "phase": phase, "navigation_fingerprint": nav_fp,
            "tab_fingerprint": tab_fp, "route_epoch": float(current_start),
            "_route_tab_id": current_tab}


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


def sanitize(text, capture_status="complete", boundary_context=None, marker_log="",
             current_device_serial=None, expected_phase=None, marker_log_status="command_succeeded"):
    page_starts = []
    page_stops = []
    page_failures = []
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
        tab_match = TAB_ID.search(message)
        tab_id = tab_match.group(1) if tab_match else None
        if tag == "GvNav" and official_route(message):
            if re.search(r"\bpage start\b", message):
                page_starts.append((timestamp, tab_id))
            elif re.search(r"\bpage stop\b.*\bsuccess=true\b", message):
                page_stops.append((timestamp, tab_id))
            elif re.search(r"\bpage stop\b.*\bsuccess=false\b", message):
                page_failures.append((timestamp, tab_id))
        if tag == "GvBrowserMedia":
            for name, pattern in (
                ("activated", "browser media session activated"),
                ("deactivated", "browser media session deactivated"),
            ):
                if pattern in message:
                    media_events.append((timestamp, name, tab_id))
                    break
            else:
                event = next((name for name in ("play", "pause", "stop", "metadata")
                              if re.match(rf"browser media {name}\b", message)), None)
                if event:
                    media_events.append((timestamp, event, tab_id))
            position_match = POSITION.match(message)
            if position_match:
                try:
                    position = float(position_match.group(1))
                    duration = float(position_match.group(2))
                    rate = float(position_match.group(3))
                except ValueError:
                    continue
                if all(0 <= value <= 86400 for value in (position, duration)) and -16 <= rate <= 16:
                    positions.append((timestamp, position, rate, tab_id))
        if tag == "GvMedia":
            alignment = ALIGNMENT.match(message)
            if alignment:
                alignment_events.append((timestamp, alignment.group(1), alignment.group(2)))

    status = capture_status if capture_status in ("complete", "incomplete", "truncated") else "incomplete"
    complete = status == "complete"
    observed_start_count = len(page_starts)
    observed_stop_count = len(page_stops)
    observed_failure_count = len(page_failures)
    first_start = page_starts[0] if page_starts else (None, None)
    navigation_start, current_tab_id = first_start
    latest_start = page_starts[-1] if page_starts else (None, None)
    latest_navigation_start, latest_tab_id = latest_start
    start_count_status = lambda count: count if complete else None
    navigation_started = "yes" if observed_start_count else "no" if complete else "unknown"
    start_time_association = (
        "yes" if any(value is not None for value, _ in page_starts)
        else "no" if complete and observed_start_count else "unknown"
    )
    requested_navigation_association = (
        "yes" if navigation_start is not None and current_tab_id is not None and complete
        else "unknown" if not complete or observed_start_count else "no"
    )
    post_navigation_metadata = [
        item for item in media_events
        if navigation_start is not None and item[0] is not None and item[0] >= navigation_start
        and current_tab_id is not None and item[2] == current_tab_id
        and item[1] == "metadata"
    ]
    post_navigation_start_events = [
        item for item in media_events
        if navigation_start is not None and item[0] is not None and item[0] >= navigation_start
        and current_tab_id is not None and item[2] == current_tab_id
        and item[1] in {"activated", "play"}
    ]
    multiple_route_starts = observed_start_count > 1
    can_associate_media_events = complete and navigation_start is not None and current_tab_id is not None and not multiple_route_starts
    post_navigation_metadata_status = "yes" if post_navigation_metadata else "no" if can_associate_media_events else "unknown"
    post_navigation_start_status = "yes" if post_navigation_start_events else "no" if can_associate_media_events else "unknown"
    media_association = (
        "yes" if current_tab_id is not None and post_navigation_metadata and post_navigation_start_events
        else "unknown" if not can_associate_media_events
        else "no"
    )
    if current_tab_id is not None and post_navigation_metadata and post_navigation_start_events:
        media_association_method = "same_tab_id_with_post_navigation_activation_or_play_and_metadata"
    else:
        media_association_method = "unknown"
    associated_positions = [
        item for item in positions
        if navigation_start is not None and item[0] is not None and item[0] >= navigation_start
        and media_association == "yes" and current_tab_id is not None and item[3] == current_tab_id
    ]
    successful_current_stops = [
        item for item in page_stops
        if navigation_start is not None and item[0] is not None and item[0] >= navigation_start
        and (current_tab_id is None or item[1] is None or item[1] == current_tab_id)
    ]
    failed_current_stops = [
        item for item in page_failures
        if navigation_start is not None and item[0] is not None and item[0] >= navigation_start
        and (current_tab_id is None or item[1] is None or item[1] == current_tab_id)
    ]
    route_time_missing = observed_start_count > 0 and navigation_start is None
    navigation_completed = (
        "yes" if successful_current_stops
        else "no" if complete and navigation_start is not None and not route_time_missing
        else "unknown"
    )
    navigation_failed = (
        "yes" if failed_current_stops
        else "no" if complete and navigation_start is not None and not route_time_missing
        else "unknown"
    )
    boundary = validate_boundary_marker(text, marker_log, boundary_context, status,
                                        current_device_serial, expected_phase, marker_log_status) if boundary_context else {
        "status": "not_requested", "reason": "not_applicable", "epoch": None
    }
    anchor_requested = boundary_context is not None
    anchor_valid = boundary.get("status") == "verified"
    anchor_epoch = boundary.get("epoch") if anchor_valid else None
    anchor_route_epoch = boundary.get("route_epoch") if anchor_valid else None
    anchor_tab_id = boundary.get("_route_tab_id") if anchor_valid else None
    if anchor_requested:
        later_same_tab_starts = [item for item in page_starts
                                 if anchor_valid and item[0] > anchor_epoch and item[1] == anchor_tab_id]
        later_other_tab_starts = [item for item in page_starts
                                  if anchor_valid and item[0] > anchor_epoch and item[1] != anchor_tab_id]
        route_window_end = min((item[0] for item in later_same_tab_starts), default=None)

        def belongs_to_anchor_navigation(timestamp, tab_id, after_boundary=False):
            if (not anchor_valid or timestamp is None or tab_id is None or tab_id != anchor_tab_id
                    or anchor_route_epoch is None or timestamp < anchor_route_epoch):
                return False
            if after_boundary and timestamp <= anchor_epoch:
                return False
            if not after_boundary and timestamp > anchor_epoch:
                return False
            return route_window_end is None or timestamp < route_window_end

        before_pages = [value for value, tab in page_starts if belongs_to_anchor_navigation(value, tab)]
        after_pages = [value for value, tab in page_starts
                       if belongs_to_anchor_navigation(value, tab, after_boundary=True)]
        before_stops = [value for value, tab in page_stops if belongs_to_anchor_navigation(value, tab)]
        after_stops = [value for value, tab in page_stops
                       if belongs_to_anchor_navigation(value, tab, after_boundary=True)]
        before_positions = [item for item in positions if belongs_to_anchor_navigation(item[0], item[3])]
        after_positions = [item for item in positions
                           if belongs_to_anchor_navigation(item[0], item[3], after_boundary=True)]
        before_events = [item for item in media_events if belongs_to_anchor_navigation(item[0], item[2])]
        after_events = [item for item in media_events
                        if belongs_to_anchor_navigation(item[0], item[2], after_boundary=True)]
        selected_alignment = [item for item in alignment_events if item[0] is not None and anchor_valid and item[0] > anchor_epoch]
    else:
        later_same_tab_starts = []
        later_other_tab_starts = []
        route_window_end = None
        def belongs_to_anchor_navigation(timestamp, tab_id, after_boundary=False):
            return False
        before_pages = list(page_starts)
        after_pages = []
        before_stops = list(page_stops)
        after_stops = []
        before_positions = list(associated_positions)
        after_positions = []
        before_events = list(media_events)
        after_events = []
        selected_alignment = list(alignment_events)

    before_advanced, before_reset = progression(before_positions, complete)
    after_advanced, after_reset = progression(after_positions, complete) if anchor_valid else ("unknown", "unknown")
    first_position_time = next((value[0] for value in associated_positions if value[0] is not None), None)
    time_to_first_position_ms = None
    if complete and navigation_start is not None and first_position_time is not None:
        delta = round((first_position_time - navigation_start) * 1000)
        if 0 <= delta <= 600000:
            time_to_first_position_ms = delta
    after_boundary_first_position_ms = None
    if complete and anchor_valid and after_positions:
        delta = round((after_positions[0][0] - anchor_epoch) * 1000)
        if 0 <= delta <= 600000:
            after_boundary_first_position_ms = delta
    before_progression_ms = first_progression_ms([(v[0],v[1],v[2]) for v in before_positions], navigation_start, complete) if before_advanced == "yes" else None
    after_progression_ms = first_progression_ms([(v[0],v[1],v[2]) for v in after_positions], anchor_epoch if anchor_valid else None, complete) if after_advanced == "yes" else None

    current_route_binding = {"status": "unknown", "navigation_fingerprint": None,
                             "tab_fingerprint": None, "page_start_epoch": None}
    if complete and latest_navigation_start is not None and latest_tab_id is not None:
        current_route_binding = {
            "status": "associated",
            "navigation_fingerprint": navigation_fingerprint(latest_navigation_start, latest_tab_id),
            "tab_fingerprint": fingerprint(latest_tab_id),
            "page_start_epoch": latest_navigation_start,
        }
    elif complete and page_starts:
        current_route_binding["status"] = "ambiguous"

    route_reload_observed = (
        "yes" if later_same_tab_starts
        else "no" if complete and anchor_valid
        else "unknown"
    )
    boundary_media_events = [
        item for item in media_events
        if belongs_to_anchor_navigation(item[0], item[2], after_boundary=True)
    ]
    boundary_event_counts = {
        event: sum(1 for _, observed, _ in boundary_media_events if observed == event)
        for event in ("activated", "deactivated", "play", "pause", "stop")
    }
    if not complete or not anchor_valid:
        boundary_event_counts = {event: None for event in boundary_event_counts}
    ambiguous_media_after_boundary = anchor_valid and any(
        (item[0] is None or item[0] > anchor_epoch)
        and (item[2] is None or item[2] == anchor_tab_id)
        for item in media_events
    )
    ambiguous_position_after_boundary = anchor_valid and any(
        (item[0] is None or item[0] > anchor_epoch) and (item[3] is None or item[3] == anchor_tab_id)
        for item in positions
    )
    media_event_association_status = (
        "observed" if boundary_media_events else
        "unknown" if not complete or not anchor_valid or ambiguous_media_after_boundary else "missing"
    )
    position_association_status = (
        "observed" if after_positions else
        "unknown" if not complete or not anchor_valid or ambiguous_position_after_boundary else "missing"
    )
    media_session_reactivation = (
        "yes" if boundary_event_counts.get("activated", 0) else
        "no" if media_event_association_status == "observed" and not ambiguous_media_after_boundary else "unknown"
    )
    media_session_cycle = (
        "yes" if boundary_event_counts.get("deactivated", 0) and boundary_event_counts.get("activated", 0)
        else "no" if media_event_association_status == "observed" and not ambiguous_media_after_boundary else "unknown"
    )
    boundary_alignment_count = (
        sum(1 for timestamp, _, _ in alignment_events if timestamp is not None and timestamp > anchor_epoch)
        if complete and anchor_valid else None
    )
    position_reset_after_boundary = "unknown"
    if complete and anchor_valid and before_positions and after_positions:
        position_reset_after_boundary = (
            "yes" if after_positions[0][1] + 0.25 < before_positions[-1][1]
            else "no"
        )
    _, reset_within_post_samples = progression(after_positions, complete)
    if reset_within_post_samples == "yes":
        position_reset_after_boundary = "yes"

    # The marker is immediately before input dispatch, not its delivery time.
    # These fields describe only samples after that timestamp boundary.
    selected_positions = after_positions if anchor_requested and anchor_valid else before_positions
    selected_events = after_events if anchor_requested and anchor_valid else before_events
    selected_advanced = after_advanced if anchor_requested and anchor_valid else before_advanced
    selected_reset = after_reset if anchor_requested and anchor_valid else before_reset
    event_counts = {name: sum(1 for _, event, _ in selected_events if event == name) for name in MEDIA_EVENTS}
    if not complete or (anchor_requested and not anchor_valid):
        event_counts = {name: None for name in MEDIA_EVENTS}
    last_position_bucket = int(selected_positions[-1][1]) if complete and (not anchor_requested or anchor_valid) and selected_positions else None
    count_or_unknown = lambda value: value if complete else None
    count_in_anchor_phase = lambda value: value if complete and (not anchor_requested or anchor_valid) else None

    return {
        "capture_status": status,
        "observation_anchor": {
            "kind": "pre_dispatch_timestamp_boundary" if anchor_requested else "none",
            "status": "verified" if anchor_valid else "unknown" if anchor_requested else "not_applicable",
            "validation_reason": boundary.get("reason", "not_applicable"),
            "marker_log_capture_status": marker_log_status if anchor_requested else "not_requested",
            "phase": boundary.get("phase", "unknown"),
            "device_navigation_tab_binding": "verified" if anchor_valid else "unknown" if anchor_requested else "not_applicable",
            "after_boundary_is_exclusive": True if anchor_requested and anchor_valid else None,
            "exact_input_delivery_time_observed": False if anchor_requested else None,
            "boundary_description": "timestamped immediately before the adb input command; input delivery time is not measured" if anchor_requested else "not_applicable",
        },
        "official_top_level_page_start_count": start_count_status(observed_start_count),
        "official_top_level_page_stop_count": start_count_status(observed_stop_count),
        "official_top_level_page_failure_count": start_count_status(observed_failure_count),
        "current_route_binding": current_route_binding,
        "provider_navigation": {
            "top_level_started": navigation_started,
            "top_level_completed": navigation_completed,
            "top_level_failed": navigation_failed,
            "route_page_start_count": start_count_status(observed_start_count),
            "route_page_start_timestamp_count": start_count_status(sum(1 for value, _ in page_starts if value is not None)),
            "top_level_start_time_association": start_time_association,
            "requested_navigation_association": requested_navigation_association,
            "requested_navigation_anchor": "first_observed_official_route_start_preserved",
            "post_navigation_same_tab_metadata": post_navigation_metadata_status,
            "post_navigation_same_tab_activation_or_play": post_navigation_start_status,
            "media_association_method": media_association_method,
            "post_navigation_media_association": media_association,
        },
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
        "after_pre_dispatch_boundary": {
            "top_level_route_reload_observed_same_tab": route_reload_observed,
            "player_instance_reload_observed": "not_observable_from_current_app_instrumentation",
            "embedded_frame_reload_observed": "not_observable_from_top_level_app_logs",
            "same_tab_media_session_reactivation_observed": media_session_reactivation,
            "same_tab_media_session_cycle_observed": media_session_cycle,
            "top_level_route_start_count_same_tab": len(later_same_tab_starts) if complete and anchor_valid else None,
            "top_level_route_start_count_other_tab": len(later_other_tab_starts) if complete and anchor_valid else None,
            "media_session_events_same_tab": boundary_event_counts,
            "media_session_event_association_status_same_tab": media_event_association_status,
            "viewport_alignment_event_count": boundary_alignment_count,
            "position_reset_same_tab": position_reset_after_boundary,
            "position_samples_before_boundary_same_tab": len(before_positions) if complete and anchor_valid else None,
            "position_samples_after_boundary_same_tab": len(after_positions) if complete and anchor_valid else None,
            "position_sample_association_status_same_tab": position_association_status,
        },
        "input_phase": {
            "at_or_before_pre_dispatch_boundary": {
                "top_level_page_start_count": count_in_anchor_phase(len(before_pages)),
                "top_level_page_stop_count": count_in_anchor_phase(len(before_stops)),
                "position_sample_count": count_in_anchor_phase(len(before_positions)),
                "position_advanced": before_advanced if not anchor_requested or anchor_valid else "unknown",
                "position_counter_reset": before_reset if not anchor_requested or anchor_valid else "unknown",
                "time_to_first_progression_ms": before_progression_ms if not anchor_requested or anchor_valid else None,
            },
            "after_pre_dispatch_boundary": {
                "top_level_page_start_count": count_in_anchor_phase(len(after_pages)) if anchor_requested else None,
                "top_level_page_stop_count": count_in_anchor_phase(len(after_stops)) if anchor_requested else None,
                "position_sample_count": count_in_anchor_phase(len(after_positions)) if anchor_requested else None,
                "position_advanced": after_advanced if anchor_valid else "unknown",
                "position_counter_reset": after_reset if anchor_valid else "unknown",
                "time_to_first_position_ms_after_boundary": after_boundary_first_position_ms,
                "time_to_first_progression_ms_after_boundary": after_progression_ms if anchor_valid else None,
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


def capture_marker_log():
    try:
        result = subprocess.run(
            ["adb", "logcat", "-d", "-v", "epoch", "-s", "KfTvTestInput"],
            check=False, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=3, text=True,
        )
    except subprocess.TimeoutExpired:
        return "", "command_timeout"
    except OSError:
        return "", "command_unavailable"
    if result.returncode != 0:
        return "", "command_failed"
    if len(result.stdout.encode("utf-8")) > 32 * 1024:
        return "", "output_truncated"
    return result.stdout, "command_succeeded"


def capture_device_serial():
    try:
        result = subprocess.run(["adb", "get-serialno"], check=False,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                timeout=3, text=True)
    except (OSError, subprocess.TimeoutExpired):
        return None
    serial = result.stdout.strip()
    return serial if result.returncode == 0 and re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", serial) else None


def capture_logcat(boundary_context=None, expected_phase=None):
    try:
        pid_result = subprocess.run(["adb", "shell", "pidof", "com.kulchaflo.tv.mk2.gv"], check=False, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=3, text=True)
    except (OSError, subprocess.TimeoutExpired):
        return sanitize("", "incomplete", boundary_context=boundary_context, expected_phase=expected_phase,
                        marker_log_status="not_attempted")
    pids = pid_result.stdout.strip().split()
    if pid_result.returncode != 0 or not pids or not re.fullmatch(r"\d{1,10}", pids[0]):
        return sanitize("", "incomplete", boundary_context=boundary_context, expected_phase=expected_phase,
                        marker_log_status="not_attempted")
    try:
        process = subprocess.Popen(["adb", "logcat", "-d", "-v", "epoch", "--pid", pids[0]], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    except OSError:
        return sanitize("", "incomplete", boundary_context=boundary_context, expected_phase=expected_phase,
                        marker_log_status="not_attempted")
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
                return sanitize("\n".join(selected), "incomplete", boundary_context=boundary_context,
                                expected_phase=expected_phase, marker_log_status="not_attempted")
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
        return sanitize("\n".join(selected), "incomplete", boundary_context=boundary_context,
                        expected_phase=expected_phase, marker_log_status="not_attempted")
    status = "complete" if code == 0 and not truncated else "truncated" if truncated else "incomplete"
    marker_log = ""
    marker_log_status = "command_succeeded"
    serial = None
    if boundary_context:
        marker_log, marker_log_status = capture_marker_log()
        serial = capture_device_serial()
    return sanitize("\n".join(selected), status, boundary_context, marker_log,
                    serial, expected_phase, marker_log_status)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", nargs="?", choices=("capture", "prepare-boundary"))
    parser.add_argument("--parse", action="store_true")
    parser.add_argument("--phase", choices=tuple(sorted(BOUNDARY_PHASES)))
    parser.add_argument("--device-serial", default=None)
    parser.add_argument("--marker-id", default=None)
    parser.add_argument("--boundary-context-file", default=None)
    parser.add_argument("--boundary-context-json", default=None)
    parser.add_argument("--marker-log-json", default="")
    parser.add_argument("--marker-log-status", choices=("command_succeeded", "command_unavailable", "command_timeout", "command_failed", "output_truncated"), default="command_succeeded")
    parser.add_argument("--expected-phase", choices=tuple(sorted(BOUNDARY_PHASES)))
    args = parser.parse_args()
    if args.command == "prepare-boundary":
        raw = sys.stdin.buffer.read(MAX_LOG_BYTES + 1)
        try:
            snapshot = json.loads(raw.decode("utf-8")) if len(raw) <= MAX_LOG_BYTES else {}
        except (ValueError, UnicodeError):
            snapshot = {}
        print(json.dumps(prepare_boundary_context(snapshot, args.phase, args.device_serial, args.marker_id),
                         separators=(",", ":"), sort_keys=True))
        return 0
    if (args.parse and args.command) or (not args.parse and args.command != "capture"):
        parser.error("use capture, prepare-boundary, or --parse")
    boundary_context = None
    if args.boundary_context_json:
        try:
            boundary_context = json.loads(args.boundary_context_json)
        except ValueError:
            boundary_context = {"status": "invalid"}
    elif args.boundary_context_file:
        try:
            with open(args.boundary_context_file, encoding="utf-8") as stream:
                boundary_context = json.load(stream)
        except (OSError, ValueError):
            boundary_context = {"status": "invalid"}
    if args.parse:
        raw = sys.stdin.buffer.read(MAX_LOG_BYTES + 1)
        oversized = len(raw) > MAX_LOG_BYTES
        report = sanitize(raw[:MAX_LOG_BYTES].decode("utf-8", errors="replace"),
                          "truncated" if oversized else "complete", boundary_context,
                          args.marker_log_json, args.device_serial, args.expected_phase,
                          args.marker_log_status)
    else:
        report = capture_logcat(boundary_context, args.expected_phase)
    print(json.dumps(report, separators=(",", ":"), sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
