#!/usr/bin/env python3
"""Keep only bounded, allowlisted ZNS phase and player-state log observations."""

import argparse
import hashlib
import json
import os
import re
import selectors
import subprocess
import sys
import time
from datetime import datetime, timezone
from urllib.parse import urlsplit

MAX_LOG_BYTES = 64 * 1024
MAX_LOG_SCAN_BYTES = 1024 * 1024
MAX_LOG_LINE_BYTES = 8192
LOG_CAPTURE_TIMEOUT_SECONDS = 8
PHASES = (
    "zns-outer-player-first",
    "zns-embedded-observed",
    "zns-embedded-playing",
    "zns-video-time-advanced",
)
PHASE_SET = set(PHASES)
MEDIA_EVENTS = (
    "loadstart", "loadedmetadata", "loadeddata", "canplay", "play", "playing",
    "pause", "waiting", "stalled", "error", "abort", "emptied",
)
LIFECYCLE_PHASES = {
    "zns-outer-frame-load-watch-attached": "iframe_load_watch_attached",
    "zns-outer-frame-load-observed": "iframe_load_event_after_watch",
    "zns-embedded-helper-active": "embedded_helper_active_observed",
}
PHASE_PATTERN = re.compile(r"^zns helper phase=([a-z0-9-]+) mode=browser-first")
STATE_PATTERN = re.compile(
    r"^zns helper phase=zns-embedded-observed mode=browser-first "
    r"(?:tabId=[A-Za-z0-9_-]{1,64} )?ready=([0-4]) paused=(true|false) muted=(true|false) "
    r"volume=(0(?:\.\d+)?|1(?:\.0+)?)"
)
MEDIA_STATE_PATTERN = re.compile(
    r"\bnetworkState=([0-3]) mediaError=(-1|[0-4]) sourcePresent=(true|false) "
    r"rendered=(yes|no|unknown) autoplay=(true|false) controls=(true|false)"
)
MEDIA_SNAPSHOT_PREFIX = re.compile(
    r"^(?:zns helper phase=zns-embedded-observed mode=browser-first|"
    r"zns media event=(?:loadstart|loadedmetadata|loadeddata|canplay|play|playing|"
    r"pause|waiting|stalled|error|abort|emptied))\b"
)
MEDIA_EVENT_PATTERN = re.compile(r"^zns media event=([a-z]+)\b")
AUTOPLAY_PERMISSION_PATTERN = re.compile(
    r"^zns autoplay permission type=(audible|inaudible) "
    r"requested=(allow|deny|other) decision=(allow|deny|other)"
    r"(?: origin=(publisher|streamcomedia|other) scopeMatched=(true|false))?\b"
)
HELPER_ACTIVE_PATTERN = re.compile(
    r"^zns helper phase=zns-embedded-helper-active mode=browser-first .*"
    r"\binitialVideoCount=(-1|[0-9]{1,2}) initialVisibleVideoCount=(-1|[0-9]{1,2})\b"
)
VIDEO_DISCOVERY_PATTERN = re.compile(
    r"^zns video discovery phase=(zns-video-discovery|zns-video-discovery-window-ended) "
    r"(?:tabId=[A-Za-z0-9_-]{1,64} )?ageMs=(-1|[0-9]{1,5}) videoCount=(-1|[0-9]{1,2}) visibleVideoCount=(-1|[0-9]{1,2}) "
    r"trigger=(video_inserted|video_changed|observer_unavailable|none) "
    r"reason=(deadline|pagehide|none) videoEverObserved=(true|false)\b"
)
APP_LOG_TAG = re.compile(r"\b[VDIWEF]\s+KfMkIIGV:(GvMedia|GvNav|GvContent|GvTabs|GvBrowserMedia):\s*(.*)$")
LEGACY_APP_LOG_TAG = re.compile(r"\b[VDIWEF]/(GvMedia|GvNav|GvContent|GvTabs|GvBrowserMedia):\s*(.*)$")
URL_PATTERN = re.compile(r"\b(?:url|uri)=(https?://[^\s]+)")
EPOCH_PATTERN = re.compile(r"^\s*(\d{10}(?:\.\d{1,9})?)\s+")
WALL_PATTERN = re.compile(r"^\s*(\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d{3})\s+")
TAB_ID_PATTERN = re.compile(r"\btabId=([A-Za-z0-9_-]{1,64})\b")
BOUNDARY_PHASES = {"standalone", "cold_process", "warm_navigation"}
FINGERPRINT = re.compile(r"^[a-f0-9]{16}$")
MARKER_ID = re.compile(r"^[a-f0-9]{32}$")
MAX_BOUNDARY_AGE_SECONDS = 180
POSITION_PATTERN = re.compile(r"^browser media position\b.*?\bposition=(\d+(?:\.\d+)?)\s+duration=(\d+(?:\.\d+)?)\s+rate=(-?\d+(?:\.\d+)?)\b")
PLAYER_STATE_PATTERN = re.compile(
    r"\bready(?:State)?=([0-4])\s+paused=(true|false)\s+muted=(true|false)\s+"
    r"volume=(0(?:\.\d+)?|1(?:\.0+)?)\b"
)
AUDIO_STATE_CHANGE_PATTERN = re.compile(
    r"\bmutedBefore=(true|false) mutedAfter=(true|false) "
    r"volumeBefore=(0(?:\.\d+)?|1(?:\.0+)?) volumeAfter=(0(?:\.\d+)?|1(?:\.0+)?) "
    r"recentTrustedInput=(pointerdown|pointerup|click|keydown|none) recentTrustedInputAgeMs=(-1|\d{1,6})\b"
)


def zns_root_url_in(message):
    match = URL_PATTERN.search(message)
    if not match:
        return False
    raw_url = match.group(1).rstrip(".,;)]}")
    try:
        parsed = urlsplit(raw_url)
        host = (parsed.hostname or "").lower().removeprefix("www.")
        return (
            parsed.scheme.lower() == "https"
            and host == "znsbahamas.com"
            and parsed.path.rstrip("/") in ("", "/")
            and parsed.username is None
            and parsed.password is None
            and parsed.port in (None, 443)
        )
    except ValueError:
        return False


def fingerprint(value):
    return hashlib.sha256(str(value).encode("utf-8")).hexdigest()[:16]


def navigation_fingerprint(timestamp, tab_id):
    if not isinstance(timestamp, (int, float)) or not tab_id:
        return None
    return fingerprint(f"{float(timestamp):.9f}\0{tab_id}")


def prepare_boundary_context(snapshot, phase, device_serial, marker_id):
    route = snapshot.get("current_route_binding") if isinstance(snapshot, dict) else None
    if phase not in BOUNDARY_PHASES or not MARKER_ID.fullmatch(str(marker_id or "")):
        return {"status": "unknown", "reason": "invalid_phase_or_marker_identity"}
    if not device_serial or not isinstance(route, dict) or route.get("status") != "associated":
        return {"status": "unknown", "reason": "current_route_binding_unavailable"}
    nav = route.get("navigation_fingerprint")
    tab = route.get("tab_fingerprint")
    epoch = route.get("page_start_epoch")
    if not FINGERPRINT.fullmatch(str(nav)) or not FINGERPRINT.fullmatch(str(tab)):
        return {"status": "unknown", "reason": "current_route_binding_unavailable"}
    if not isinstance(epoch, (int, float)) or not 0 <= epoch <= 4102444800:
        return {"status": "unknown", "reason": "current_route_timestamp_unavailable"}
    return {"status": "prepared", "phase": phase, "marker_id": marker_id,
            "device_fingerprint": fingerprint(device_serial),
            "navigation_fingerprint": nav, "tab_fingerprint": tab,
            "page_start_epoch": float(epoch)}


def validate_boundary_marker(marker_log, context, capture_status, current_device_serial,
                             expected_phase, page_starts, marker_log_status="command_succeeded"):
    unknown = {"status": "unknown", "reason": "boundary_context_unavailable", "epoch": None}
    if capture_status != "complete":
        return {**unknown, "reason": "application_log_capture_incomplete"}
    if marker_log_status != "command_succeeded":
        return {**unknown, "reason": "marker_log_" + marker_log_status}
    if not isinstance(context, dict) or context.get("status") != "prepared":
        return unknown
    phase, marker_id = context.get("phase"), context.get("marker_id")
    device_fp, nav_fp, tab_fp = (context.get(key) for key in
                                 ("device_fingerprint", "navigation_fingerprint", "tab_fingerprint"))
    context_route_epoch = context.get("page_start_epoch")
    if (phase not in BOUNDARY_PHASES or (expected_phase and phase != expected_phase)
            or not MARKER_ID.fullmatch(str(marker_id))
            or not all(FINGERPRINT.fullmatch(str(value)) for value in (device_fp, nav_fp, tab_fp))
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
    pattern = re.compile(
        r"^\s*(\d{10}(?:\.\d{1,9})?)\s+\d+\s+\d+\s+I\s+KfTvTestInput:\s+"
        r"boundary marker=([a-f0-9]{32}) phase=(standalone|cold_process|warm_navigation) "
        r"device=([a-f0-9]{16}) nav=([a-f0-9]{16}) tab=([a-f0-9]{16})\s*$")
    match = pattern.match(occurrences[0])
    if not match:
        return {**unknown, "reason": "marker_text_or_timestamp_malformed"}
    epoch_text, actual_id, actual_phase, actual_device, actual_nav, actual_tab = match.groups()
    epoch = float(epoch_text)
    if (actual_id, actual_phase, actual_device, actual_nav, actual_tab) != (
            marker_id, phase, device_fp, nav_fp, tab_fp):
        return {**unknown, "reason": "marker_context_mismatch"}
    if expected_phase is not None and actual_phase != expected_phase:
        return {**unknown, "reason": "marker_context_mismatch"}
    # A page start with no timestamp or tab ID could be newer than the marker.
    # Do not discard it and silently keep an older route binding.
    if any(timestamp is None or tab_id is None for timestamp, tab_id in page_starts):
        return {**unknown, "reason": "route_start_timestamp_or_tab_missing"}
    before = [item for item in page_starts if item[0] <= epoch]
    if not before:
        return {**unknown, "reason": "route_context_missing_before_marker"}
    route_epoch, route_tab = before[-1]
    if (abs(float(route_epoch) - float(context_route_epoch)) > 0.000001
            or navigation_fingerprint(route_epoch, route_tab) != nav_fp
            or fingerprint(route_tab) != tab_fp):
        return {**unknown, "reason": "route_context_mismatch"}
    age = epoch - route_epoch
    if age < 0 or age > MAX_BOUNDARY_AGE_SECONDS:
        return {**unknown, "reason": "marker_stale_for_current_navigation"}
    return {"status": "verified", "reason": "exact_marker_matches_phase_device_navigation_and_tab",
            "epoch": epoch, "phase": phase, "navigation_fingerprint": nav_fp,
            "tab_fingerprint": tab_fp, "route_epoch": float(route_epoch),
            "_route_tab_id": route_tab}


def sanitize(text, capture_status="complete", boundary_context=None, marker_log="",
             current_device_serial=None, expected_phase=None, marker_log_status="command_succeeded"):
    phases = []
    player_state = None
    media_state = None
    media_events = set()
    autoplay_permissions = []
    audio_state_changes = []
    player_state_events = []
    media_state_events = []
    media_event_records = []
    browser_media_session_events = []
    media_positions = []
    helper_initial_state = None
    video_discovery_events = []
    observed = set()
    lifecycle = set()
    route_page_starts = []
    route_page_stops = []
    route_page_failures = []
    phase_events = []
    launch_event_times = {}

    def record_launch_event(name, timestamp):
        if timestamp is not None and (name not in launch_event_times or launch_event_times[name] is None):
            launch_event_times[name] = timestamp

    for line in text.splitlines():
        timestamp_match = EPOCH_PATTERN.match(line)
        wall_match = WALL_PATTERN.match(line)
        try:
            if timestamp_match:
                timestamp = float(timestamp_match.group(1))
            elif wall_match:
                timestamp = datetime.strptime("2000-" + wall_match.group(1), "%Y-%m-%d %H:%M:%S.%f").replace(tzinfo=timezone.utc).timestamp()
            else:
                timestamp = None
        except ValueError:
            timestamp = None
        tag_match = APP_LOG_TAG.search(line) or LEGACY_APP_LOG_TAG.search(line)
        if not tag_match:
            continue
        tag, message = tag_match.groups()
        tab_match = TAB_ID_PATTERN.search(message)
        tab_id = tab_match.group(1) if tab_match else None
        if tag == "GvMedia":
            phase_match = PHASE_PATTERN.match(message)
            if phase_match:
                phase = phase_match.group(1)
                if phase in PHASE_SET and phase not in phases:
                    phases.append(phase)
                if phase in PHASE_SET:
                    phase_events.append((timestamp, phase, tab_id))
                if phase in LIFECYCLE_PHASES:
                    lifecycle.add(LIFECYCLE_PHASES[phase])
            helper_active_match = HELPER_ACTIVE_PATTERN.match(message)
            if helper_active_match:
                helper_initial_state = {
                    "video_count": int(helper_active_match.group(1)),
                    "visible_video_count": int(helper_active_match.group(2)),
                }
            video_discovery_match = VIDEO_DISCOVERY_PATTERN.match(message)
            if video_discovery_match and len(video_discovery_events) < 16:
                phase, age_ms, video_count, visible_count, trigger, reason, video_ever_observed = video_discovery_match.groups()
                event = {
                    "phase": phase,
                    "helper_age_ms": int(age_ms),
                    "video_count": int(video_count),
                    "visible_video_count": int(visible_count),
                    "trigger": trigger,
                    "reason": reason,
                    "video_ever_observed": video_ever_observed == "true",
                }
                if event not in video_discovery_events:
                    video_discovery_events.append(event)
            state_match = STATE_PATTERN.match(message)
            if state_match:
                phases.append("zns-embedded-observed") if "zns-embedded-observed" not in phases else None
                phase_events.append((timestamp, "zns-embedded-observed", tab_id))
            player_state_match = PLAYER_STATE_PATTERN.search(message) if (
                state_match or "zns helper phase=zns-embedded-playing" in message
                or "zns helper phase=zns-audio-state" in message
                or phase_match is not None
                or MEDIA_SNAPSHOT_PREFIX.match(message)
            ) else None
            if player_state_match:
                ready_text, paused_text, muted_text, volume_text = player_state_match.groups()
                player_state = {
                    "ready": int(ready_text),
                    "paused": paused_text == "true",
                    "muted": muted_text == "true",
                    "volume": float(volume_text),
                }
                player_state_events.append((timestamp, player_state.copy(), tab_id))
            audio_change_match = AUDIO_STATE_CHANGE_PATTERN.search(message)
            if audio_change_match and len(audio_state_changes) < 8:
                muted_before, muted_after, volume_before, volume_after, input_kind, input_age = audio_change_match.groups()
                audio_state_changes.append({
                    "epoch": timestamp,
                    "tab_id": tab_id,
                    "muted_before": muted_before == "true",
                    "muted_after": muted_after == "true",
                    "volume_before": float(volume_before),
                    "volume_after": float(volume_after),
                    "recent_trusted_input": input_kind,
                    "recent_trusted_input_age_ms": int(input_age),
                })
            media_match = MEDIA_STATE_PATTERN.search(message) if MEDIA_SNAPSHOT_PREFIX.match(message) else None
            if media_match:
                network_state, error_code, source_present, rendered, autoplay, controls = media_match.groups()
                media_error_code = int(error_code)
                media_state = {
                    "network_state": int(network_state),
                    "media_error_code": media_error_code if media_error_code in (1, 2, 3, 4) else None,
                    "error_observed": "yes" if media_error_code in (1, 2, 3, 4) else "no" if media_error_code == 0 else "unknown",
                    "source_present": source_present == "true",
                    "rendered": rendered,
                    "autoplay": autoplay == "true",
                    "controls": controls == "true",
                }
                media_state_events.append((timestamp, media_state.copy(), tab_id))
            event_match = MEDIA_EVENT_PATTERN.match(message)
            if event_match and event_match.group(1) in MEDIA_EVENTS:
                event_name = event_match.group(1)
                media_events.add(event_name)
                media_event_records.append((timestamp, event_name, tab_id))
            permission_match = AUTOPLAY_PERMISSION_PATTERN.match(message)
            if permission_match:
                permission_type, requested, decision, origin, scope_matched = permission_match.groups()
                permission = {"type": permission_type, "requested": requested, "decision": decision}
                if origin is not None and scope_matched is not None:
                    permission["origin"] = origin
                    permission["scope_matched"] = scope_matched == "true"
                if permission not in autoplay_permissions and len(autoplay_permissions) < 8:
                    autoplay_permissions.append(permission)
        if tag == "GvTabs":
            if "session configured " in message:
                observed.add("browser_session_configured")
                record_launch_event("browser_session_configured", timestamp)
            if "tab activated " in message:
                observed.add("browser_view_attached")
                record_launch_event("browser_view_attached", timestamp)
            if "tab created " in message and zns_root_url_in(message):
                observed.add("zns_navigation_requested")
                record_launch_event("zns_navigation_requested", timestamp)
        if tag == "GvBrowserMedia":
            if "browser media session activated" in message:
                browser_media_session_events.append((timestamp, "activated", tab_id))
            elif "browser media session deactivated" in message:
                browser_media_session_events.append((timestamp, "deactivated", tab_id))
            position_match = POSITION_PATTERN.match(message)
            if position_match:
                try:
                    position, duration, rate = map(float, position_match.groups())
                except ValueError:
                    position = duration = rate = -1
                if (0 <= position <= 86400 and 0 <= duration <= 86400
                        and -16 <= rate <= 16):
                    media_positions.append((timestamp, position, rate, tab_id))
        if tag == "GvNav":
            if "launch url loaded " in message and zns_root_url_in(message):
                observed.add("zns_navigation_requested")
                record_launch_event("zns_navigation_requested", timestamp)
            if "page start " in message and zns_root_url_in(message):
                observed.add("zns_navigation_requested")
                observed.add("zns_navigation_started")
                route_page_starts.append((timestamp, tab_id))
                record_launch_event("zns_navigation_started", timestamp)
            if "page stop " in message and zns_root_url_in(message):
                if re.search(r"\bsuccess=true\b", message):
                    observed.add("zns_navigation_completed")
                    route_page_stops.append((timestamp, tab_id))
                    record_launch_event("zns_navigation_completed", timestamp)
                elif re.search(r"\bsuccess=false\b", message):
                    observed.add("zns_navigation_failed")
                    route_page_failures.append((timestamp, tab_id))
                    record_launch_event("zns_navigation_failed", timestamp)
            if "load error " in message and zns_root_url_in(message):
                observed.add("zns_navigation_failed")
    capture_complete = capture_status == "complete"
    current_route_start, current_route_tab = route_page_starts[-1] if route_page_starts else (None, None)
    current_phase_events = [
        (timestamp, phase, tab_id) for timestamp, phase, tab_id in phase_events
        if current_route_start is not None and timestamp is not None and timestamp >= current_route_start
        and current_route_tab is not None and tab_id == current_route_tab
    ]
    current_phase_set = {phase for _, phase, _ in current_phase_events}
    # A helper/media marker is current-phase evidence only when it follows the
    # exact official top-level route's page-start event in this log capture.
    phases = [phase for phase in PHASES if phase in current_phase_set]
    navigation_started = "yes" if route_page_starts else "no" if capture_complete else "unknown"
    route_state_events = [
        item for item in player_state_events
        if current_route_start is not None and current_route_tab is not None
        and item[0] is not None and item[0] >= current_route_start and item[2] == current_route_tab
    ]
    route_media_state_events = [
        item for item in media_state_events
        if current_route_start is not None and current_route_tab is not None
        and item[0] is not None and item[0] >= current_route_start and item[2] == current_route_tab
    ]
    player_state = route_state_events[-1][1] if route_state_events else None
    media_state = route_media_state_events[-1][1] if route_media_state_events else None
    route_media_events = [
        item for item in media_event_records
        if current_route_start is not None and current_route_tab is not None
        and item[0] is not None and item[0] >= current_route_start and item[2] == current_route_tab
    ]
    media_events = {event for _, event, _ in route_media_events}
    timed_stops = [timestamp for timestamp, tab in route_page_stops
                   if timestamp is not None and current_route_start is not None and timestamp >= current_route_start
                   and current_route_tab is not None and tab == current_route_tab]
    timed_failures = [timestamp for timestamp, tab in route_page_failures
                      if timestamp is not None and current_route_start is not None and timestamp >= current_route_start
                      and current_route_tab is not None and tab == current_route_tab]
    route_start_associated = current_route_start is not None and current_route_tab is not None and capture_complete
    navigation_completed = "yes" if timed_stops else "no" if capture_complete and route_start_associated else "unknown"
    navigation_failed = "yes" if timed_failures else "no" if capture_complete and route_start_associated else "unknown"
    lifecycle_observations = {
        name: ("yes" if name in lifecycle else "no") if capture_complete else ("yes" if name in lifecycle else "unknown")
        for name in LIFECYCLE_PHASES.values()
    }
    media_observed = "yes" if media_state is not None else "unknown" if route_page_starts else "no" if capture_complete else "unknown"
    events_observed = "yes" if media_events else "no" if media_state is not None and capture_complete else "unknown"
    media_diagnostics = {
        "observed": media_observed,
        "network_state": media_state["network_state"] if media_state else None,
        "media_error_code": media_state["media_error_code"] if media_state else None,
        "error_observed": media_state["error_observed"] if media_state else "unknown",
        "source_present": media_state["source_present"] if media_state else None,
        "rendered": media_state["rendered"] if media_state else "unknown",
        "autoplay": media_state["autoplay"] if media_state else None,
        "controls": media_state["controls"] if media_state else None,
        "events_observed": events_observed,
        "events": [event for event in MEDIA_EVENTS if event in media_events],
        "autoplay_permission_observed": "yes" if autoplay_permissions else "no" if media_state is not None and capture_complete else "unknown",
        "autoplay_permission_events": autoplay_permissions,
    }
    launch_observations = {
        name: ("yes" if name in observed else "no")
        if capture_status == "complete" else ("yes" if name in observed else "unknown")
        for name in (
            "browser_session_configured",
            "browser_view_attached",
            "zns_navigation_requested",
            "zns_navigation_started",
            "zns_navigation_completed",
            "zns_navigation_failed",
        )
    }
    navigation_observations = {
        "top_level_page_started": navigation_started,
        "top_level_page_completed": navigation_completed,
        "top_level_page_failed": navigation_failed,
        "top_level_page_start_count": len(route_page_starts) if capture_complete else None,
        "top_level_page_start_timestamp_count": sum(1 for timestamp, _ in route_page_starts if timestamp is not None) if capture_complete else None,
        "route_start_timestamp_association": "yes" if route_start_associated else "unknown" if route_page_starts and (not capture_complete or current_route_start is None or current_route_tab is None) else "no" if capture_complete else "unknown",
        "helper_phase_bound_to_current_navigation": "yes" if route_start_associated and current_phase_set else "no" if capture_complete and route_start_associated else "unknown",
    }

    def delta_ms(start, end):
        if not capture_complete or not isinstance(start, (int, float)) or not isinstance(end, (int, float)):
            return None
        delta = round((end - start) * 1000)
        return delta if 0 <= delta <= 600000 else None

    phase_times = {}
    if route_start_associated:
        for timestamp, phase, _ in current_phase_events:
            if timestamp is not None and phase not in phase_times:
                phase_times[phase] = timestamp
    media_event_times = {}
    for timestamp, event, _ in route_media_events:
        media_event_times.setdefault(event, timestamp)
    nav_request_time = launch_event_times.get("zns_navigation_requested")
    browser_session_time = launch_event_times.get("browser_session_configured")
    browser_view_time = launch_event_times.get("browser_view_attached")
    timing_breakdown = {
        "status": "partial",
        "browser_session_configured_to_view_attached_ms": delta_ms(browser_session_time, browser_view_time),
        "browser_view_attached_to_navigation_request_ms": delta_ms(browser_view_time, nav_request_time),
        "browser_session_configured_to_navigation_request_ms": delta_ms(browser_session_time, nav_request_time),
        "navigation_request_to_page_start_ms": delta_ms(nav_request_time, current_route_start),
        "page_start_to_page_stop_ms": delta_ms(current_route_start, timed_stops[-1] if timed_stops else None),
        "page_start_to_outer_player_ms": delta_ms(current_route_start, phase_times.get("zns-outer-player-first")),
        "outer_player_to_embedded_helper_ms": delta_ms(phase_times.get("zns-outer-player-first"), phase_times.get("zns-embedded-observed")),
        "page_start_to_embedded_helper_ms": delta_ms(current_route_start, phase_times.get("zns-embedded-observed")),
        "embedded_helper_to_loadedmetadata_ms": delta_ms(phase_times.get("zns-embedded-observed"), media_event_times.get("loadedmetadata")),
        "embedded_helper_to_canplay_ms": delta_ms(phase_times.get("zns-embedded-observed"), media_event_times.get("canplay")),
        "page_start_to_first_media_time_progression_ms": delta_ms(current_route_start, phase_times.get("zns-video-time-advanced")),
        "timing_notes": ["Configured event timestamps only; missing or unassociated events remain unknown.",
                         "A single video-time-advanced helper event is not a repeated post-input sample."],
    }
    timing_breakdown["status"] = "observed" if any(
        timing_breakdown[key] is not None for key in timing_breakdown if key.endswith("_ms")
    ) else "unknown"

    anchor_requested = boundary_context is not None
    boundary = validate_boundary_marker(marker_log, boundary_context, capture_status,
                                        current_device_serial, expected_phase, route_page_starts,
                                        marker_log_status) if anchor_requested else {
        "status": "not_requested", "reason": "not_applicable", "epoch": None
    }
    anchor_valid = boundary.get("status") == "verified"
    anchor_epoch = boundary.get("epoch") if anchor_valid else None
    anchor_route_epoch = boundary.get("route_epoch") if anchor_valid else None
    anchor_tab_id = boundary.get("_route_tab_id") if anchor_valid else None
    later_same_tab_starts = [
        (timestamp, tab_id) for timestamp, tab_id in route_page_starts
        if anchor_valid and timestamp is not None and timestamp > anchor_epoch and tab_id == anchor_tab_id
    ]
    later_other_tab_starts = [
        (timestamp, tab_id) for timestamp, tab_id in route_page_starts
        if anchor_valid and timestamp is not None and timestamp > anchor_epoch and tab_id != anchor_tab_id
    ]
    route_window_end = min((timestamp for timestamp, _ in later_same_tab_starts), default=None)

    def belongs_to_anchor_navigation(timestamp, tab_id, after_boundary=False):
        if (not anchor_valid or timestamp is None or tab_id is None or tab_id != anchor_tab_id
                or anchor_route_epoch is None or timestamp < anchor_route_epoch):
            return False
        if after_boundary and timestamp <= anchor_epoch:
            return False
        if not after_boundary and timestamp > anchor_epoch:
            return False
        return route_window_end is None or timestamp < route_window_end

    baseline_state = None
    after_boundary_state = None
    if anchor_valid and anchor_tab_id is not None:
        before_states = [item for item in player_state_events
                         if belongs_to_anchor_navigation(item[0], item[2])]
        after_states = [item for item in player_state_events
                        if belongs_to_anchor_navigation(item[0], item[2], after_boundary=True)]
        baseline_state = before_states[-1][1] if before_states else None
        after_boundary_state = after_states[-1][1] if after_states else None
    elif not anchor_requested:
        baseline_state = player_state

    after_positions = [item for item in media_positions
                       if belongs_to_anchor_navigation(item[0], item[3], after_boundary=True)]
    pre_positions = [item for item in media_positions
                     if belongs_to_anchor_navigation(item[0], item[3])]
    post_position_advanced = "unknown"
    post_position_reset = "unknown"
    if capture_complete and anchor_valid and len(after_positions) >= 2:
        reset = any(right[1] + 0.25 < left[1] for left, right in zip(after_positions, after_positions[1:]))
        advanced = any(right[1] > left[1] + 0.25 for left, right in zip(after_positions, after_positions[1:]))
        post_position_reset = "yes" if reset else "no"
        post_position_advanced = "unknown" if reset else "yes" if advanced else "no"
    if capture_complete and anchor_valid and pre_positions and after_positions:
        if after_positions[0][1] + 0.25 < pre_positions[-1][1]:
            post_position_reset = "yes"
            post_position_advanced = "unknown"

    post_route_helper_events = [
        (timestamp, phase) for timestamp, phase, tab_id in phase_events
        if belongs_to_anchor_navigation(timestamp, tab_id, after_boundary=True)
    ]
    post_helper_events = [
        (timestamp, phase) for timestamp, phase, tab_id in phase_events
        if phase == "zns-video-time-advanced" and belongs_to_anchor_navigation(
            timestamp, tab_id, after_boundary=True)
    ]
    post_helper_progression = (
        "yes" if post_helper_events else
        "no" if post_route_helper_events and capture_complete and anchor_valid else "unknown"
    )
    audio_changes_after_boundary = [
        {key: value for key, value in event.items() if key not in {"epoch", "tab_id"}}
        for event in audio_state_changes
        if belongs_to_anchor_navigation(event.get("epoch"), event.get("tab_id"), after_boundary=True)
    ]
    after_session_events = [
        (timestamp, event) for timestamp, event, tab_id in browser_media_session_events
        if belongs_to_anchor_navigation(timestamp, tab_id, after_boundary=True)
    ]
    session_counts = {
        event: sum(1 for _, observed in after_session_events if observed == event)
        for event in ("activated", "deactivated")
    }
    if not capture_complete or not anchor_valid:
        session_counts = {event: None for event in session_counts}
    unassociated_session_event_after_boundary = anchor_valid and any(
        (timestamp is None or timestamp > anchor_epoch) and (tab_id is None or tab_id == anchor_tab_id)
        for timestamp, _, tab_id in browser_media_session_events
    )
    session_telemetry_status = (
        "observed" if after_session_events else
        "unknown" if unassociated_session_event_after_boundary or not capture_complete or not anchor_valid else "missing"
    )
    session_reactivation = (
        "yes" if session_counts.get("activated", 0) else
        "no" if session_telemetry_status == "observed" else "unknown"
    )
    session_cycle = (
        "yes" if session_counts.get("activated", 0) and session_counts.get("deactivated", 0) else
        "no" if session_telemetry_status == "observed" else "unknown"
    )
    route_reload = (
        "yes" if later_same_tab_starts else "no" if capture_complete and anchor_valid else "unknown"
    )
    baseline_state_status = (
        "observed" if baseline_state is not None else
        "unknown" if any((item[0] is None or (anchor_valid and item[0] <= anchor_epoch)) and item[2] is None
                         for item in player_state_events) else
        "missing" if capture_complete and anchor_valid else "unknown"
    )
    after_state_status = (
        "observed" if after_boundary_state is not None else
        "unknown" if any((item[0] is None or (anchor_valid and item[0] > anchor_epoch)) and item[2] is None
                         for item in player_state_events) else
        "missing" if capture_complete and anchor_valid else "unknown"
    )
    unassociated_positions_after_boundary = anchor_valid and any(
        (timestamp is None or timestamp > anchor_epoch) and (tab_id is None or tab_id == anchor_tab_id)
        for timestamp, _, _, tab_id in media_positions
    )
    unassociated_helper_progress_after_boundary = anchor_valid and any(
        phase == "zns-video-time-advanced"
        and (timestamp is None or timestamp > anchor_epoch)
        and (tab_id is None or tab_id == anchor_tab_id)
        for timestamp, phase, tab_id in phase_events
    )
    unassociated_audio_after_boundary = anchor_valid and any(
        (event.get("epoch") is None or event["epoch"] > anchor_epoch)
        and (event.get("tab_id") is None or event.get("tab_id") == anchor_tab_id)
        for event in audio_state_changes
    )
    helper_progress_telemetry_status = (
        "observed" if post_route_helper_events else
        "unknown" if unassociated_helper_progress_after_boundary or not capture_complete or not anchor_valid else "missing"
    )
    return {
        "capture_status": capture_status if capture_status in ("complete", "truncated", "incomplete") else "incomplete",
        "observation_phases": phases,
        "official_frame_observed": "yes" if "zns-outer-player-first" in phases else "no" if capture_complete else "unknown",
        "embed_observed": "yes" if "zns-embedded-observed" in phases else "no" if capture_complete else "unknown",
        "iframe_load_watch_attached": lifecycle_observations["iframe_load_watch_attached"],
        "iframe_load_event_after_watch": lifecycle_observations["iframe_load_event_after_watch"],
        "embedded_helper_active_observed": lifecycle_observations["embedded_helper_active_observed"],
        "helper_initial_state": helper_initial_state,
        "video_discovery_events": video_discovery_events,
        "player_state": player_state,
        "player_state_sample_epoch": route_state_events[-1][0] if route_state_events else None,
        "current_route_binding": {
            "status": "associated" if capture_complete and current_route_start is not None and current_route_tab is not None else "ambiguous" if capture_complete and route_page_starts else "unknown",
            "navigation_fingerprint": navigation_fingerprint(current_route_start, current_route_tab) if current_route_start is not None and current_route_tab else None,
            "tab_fingerprint": fingerprint(current_route_tab) if current_route_tab else None,
            "page_start_epoch": current_route_start,
        },
        "timing_breakdown": timing_breakdown,
        "media_diagnostics": media_diagnostics,
        "video_time_advanced_observed": "yes" if capture_complete and "zns-video-time-advanced" in phases and "zns-embedded-observed" in phases else "no" if capture_complete and current_route_start is not None else "unknown",
        "transport_observation": {
            "boundary_kind": "pre_dispatch_timestamp_boundary" if anchor_requested else "not_requested",
            "boundary_status": "verified" if anchor_valid else "unknown" if anchor_requested else "not_applicable",
            "boundary_validation_reason": boundary.get("reason", "not_applicable"),
            "marker_log_capture_status": marker_log_status if anchor_requested else "not_requested",
            "boundary_phase": boundary.get("phase", "unknown"),
            "device_navigation_tab_binding": "verified" if anchor_valid else "unknown" if anchor_requested else "not_applicable",
            "navigation_fingerprint": boundary.get("navigation_fingerprint") if anchor_valid else None,
            "tab_fingerprint": boundary.get("tab_fingerprint") if anchor_valid else None,
            "exact_input_delivery_time_observed": False if anchor_requested else None,
            "boundary_description": "timestamped immediately before the adb input command; input delivery time is not measured" if anchor_requested else "not_applicable",
            "passive_player_state": baseline_state,
            "passive_player_state_status": baseline_state_status if anchor_requested else "unknown",
            "passive_player_state_observed": "yes" if baseline_state is not None else "unknown",
            "after_wake_player_state": after_boundary_state,
            "after_wake_player_state_status": after_state_status if anchor_requested else "unknown",
            "after_wake_player_state_observed": "yes" if after_boundary_state is not None else "unknown",
            "after_wake_player_state_tab_association": "yes" if after_boundary_state is not None else "unknown",
            "top_level_route_reload_observed_same_tab": route_reload,
            "subsequent_same_tab_route_start_count": len(later_same_tab_starts) if capture_complete and anchor_valid else None,
            "subsequent_other_tab_route_start_count": len(later_other_tab_starts) if capture_complete and anchor_valid else None,
            "browser_media_session_events_after_boundary": session_counts,
            "browser_media_session_reactivation_after_boundary": session_reactivation,
            "browser_media_session_cycle_after_boundary": session_cycle,
            "browser_media_session_telemetry_status_after_boundary": (
                session_telemetry_status
            ),
            "media_time_samples_after_boundary": len(after_positions) if capture_complete and anchor_valid else None,
            "media_time_advanced_after_boundary": post_position_advanced,
            "media_time_counter_reset_after_boundary": post_position_reset,
            "media_time_sample_association_status_after_boundary": (
                "observed" if after_positions else
                "unknown" if unassociated_positions_after_boundary or not capture_complete or not anchor_valid else "missing"
            ),
            "single_helper_progression_event_after_boundary": (
                "unknown" if unassociated_helper_progress_after_boundary and not post_helper_events else post_helper_progression
            ),
            "helper_progress_telemetry_status_after_boundary": helper_progress_telemetry_status,
            "audio_state_changes_after_boundary": audio_changes_after_boundary,
            "audio_state_change_telemetry_status_after_boundary": (
                "observed" if audio_changes_after_boundary else
                "unknown" if unassociated_audio_after_boundary or not capture_complete or not anchor_valid else "missing"
            ),
            "audio_output": "not_tested",
        },
        "provider_navigation": navigation_observations,
        "launch_observations": launch_observations,
    }


def capture_marker_log():
    try:
        result = subprocess.run(["adb", "logcat", "-d", "-v", "epoch", "-s", "KfTvTestInput"],
                                check=False, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                timeout=3, text=True)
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
        result = subprocess.run(["adb", "get-serialno"], check=False, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, timeout=3, text=True)
    except (OSError, subprocess.TimeoutExpired):
        return None
    serial = result.stdout.strip()
    return serial if result.returncode == 0 and re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", serial) else None


def capture_logcat(boundary_context=None, expected_phase=None):
    try:
        pid_result = subprocess.run(
            ["adb", "shell", "pidof", "com.kulchaflo.tv.mk2.gv"],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=3,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return sanitize("", "incomplete", boundary_context=boundary_context, expected_phase=expected_phase,
                        marker_log_status="not_attempted")
    pid_text = pid_result.stdout.decode("ascii", errors="ignore").strip().split()
    if pid_result.returncode != 0 or not pid_text or not re.fullmatch(r"\d{1,10}", pid_text[0]):
        return sanitize("", "incomplete", boundary_context=boundary_context, expected_phase=expected_phase,
                        marker_log_status="not_attempted")
    try:
        process = subprocess.Popen(
            # Read the retained app log from the earlier logcat clear. A
            # fixed tail count could silently discard the initial navigation
            # lines while still looking like a complete capture.
            ["adb", "logcat", "-d", "-v", "epoch", "--pid", pid_text[0]],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
    except OSError:
        return sanitize("", "incomplete", boundary_context=boundary_context, expected_phase=expected_phase,
                        marker_log_status="not_attempted")

    deadline = time.monotonic() + LOG_CAPTURE_TIMEOUT_SECONDS
    truncated = False
    scanned_bytes = 0
    pending = bytearray()
    discarding_long_line = False
    selected_lines = []
    selected_bytes = 0

    def retain_selected_line(line):
        nonlocal selected_bytes, truncated
        encoded_size = len(line.encode("utf-8", errors="replace")) + 1
        if selected_bytes + encoded_size > MAX_LOG_BYTES:
            truncated = True
            return
        selected_lines.append(line)
        selected_bytes += encoded_size

    with selectors.DefaultSelector() as selector:
        selector.register(process.stdout, selectors.EVENT_READ)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not selector.select(remaining):
                process.kill()
                process.wait()
                process.stdout.close()
                return sanitize("\n".join(selected_lines), "incomplete", boundary_context=boundary_context,
                                expected_phase=expected_phase, marker_log_status="not_attempted")
            chunk = os.read(process.stdout.fileno(), 8192)
            if not chunk:
                break
            scanned_bytes += len(chunk)
            if scanned_bytes > MAX_LOG_SCAN_BYTES:
                truncated = True
                process.kill()
                process.wait()
                break
            for byte in chunk:
                if byte == 10:
                    if not discarding_long_line:
                        line = bytes(pending).decode("utf-8", errors="replace")
                        if APP_LOG_TAG.search(line) or LEGACY_APP_LOG_TAG.search(line):
                            retain_selected_line(line)
                    pending.clear()
                    discarding_long_line = False
                    continue
                if discarding_long_line:
                    continue
                pending.append(byte)
                if len(pending) > MAX_LOG_LINE_BYTES:
                    truncated = True
                    pending.clear()
                    discarding_long_line = True
    if pending and not discarding_long_line:
        line = bytes(pending).decode("utf-8", errors="replace")
        if APP_LOG_TAG.search(line) or LEGACY_APP_LOG_TAG.search(line):
            retain_selected_line(line)
    process.stdout.close()
    if truncated:
        return sanitize("\n".join(selected_lines), "truncated", boundary_context=boundary_context,
                        expected_phase=expected_phase, marker_log_status="not_attempted")
    try:
        return_code = process.wait(timeout=max(0.1, deadline - time.monotonic()))
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()
        return sanitize("\n".join(selected_lines), "incomplete", boundary_context=boundary_context,
                        expected_phase=expected_phase, marker_log_status="not_attempted")
    status = "complete" if return_code == 0 else "incomplete"
    marker_log = ""
    marker_log_status = "command_succeeded"
    serial = None
    if boundary_context is not None:
        marker_log, marker_log_status = capture_marker_log()
        serial = capture_device_serial()
    return sanitize("\n".join(selected_lines), status, boundary_context, marker_log,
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
    if args.parse and args.command is None:
        raw = sys.stdin.buffer.read(MAX_LOG_BYTES + 1)
        too_large = len(raw) > MAX_LOG_BYTES
        report = sanitize(raw[:MAX_LOG_BYTES].decode("utf-8", errors="replace"),
                          "truncated" if too_large else "complete", boundary_context,
                          args.marker_log_json, args.device_serial, args.expected_phase,
                          args.marker_log_status)
    elif not args.parse and args.command == "capture":
        report = capture_logcat(boundary_context, args.expected_phase)
    else:
        print("usage: tv-zns-log-snapshot.py capture|--parse", file=sys.stderr)
        return 2
    print(json.dumps(report, separators=(",", ":"), sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
