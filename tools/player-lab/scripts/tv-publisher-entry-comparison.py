#!/usr/bin/env python3
"""Run the focused publisher-entry comparison on the existing Android TV runner."""

import hashlib
import json
import os
import re
import secrets
import sys
import time
from pathlib import Path

from tv_pid_logcat import capture_pid_logcat
from tv_publisher_entry import (PUBLISHERS, _events, classify_entry, media_progression_after_boundary,
                                browser_media_session_state, media_session_events_after_boundary,
                                observe_entry, scoped_player_state,
                                sweep)

PROVIDERS = ("zns-tv", "telemicro-canal-5", "rht-radio-haute-tension-tv", "bizz-tv")
APK_PROFILES = {
    "universal": {"variant": "universalDebug", "supported_abis": ("arm64-v8a", "armeabi-v7a", "x86_64"),
                  "gradle_task": ":app-gv:assembleUniversalDebug"},
    "emulator-x86": {"variant": "emulatorX86Debug", "supported_abis": ("x86_64",),
                     "gradle_task": ":app-gv:assembleEmulatorX86Debug"},
}
DIRECT_SECONDS = POST_SECONDS = 60
CATALOG_SECONDS = 15
DIAGNOSTIC_SECONDS = 1200
MAX_FOCUS_MOVES = 8
MAX_SCREENSHOTS = 24
MAX_SCREENSHOT_TOTAL_BYTES = MAX_SCREENSHOTS * sweep.MAX_SCREENSHOT_BYTES
FOCUS_LINE = re.compile(r"KfMkIIGV:GvInput:\s+publisher entry focus tabId=([\w-]+) "
                        r"nonce=([a-f0-9]{32}) status=(verified|unavailable|confirmed|selection_changed) "
                        r"action=(up|down|left|right|activate) next=(up|down|left|right|none)$")


class Blocked(Exception):
    def __init__(self, code, details=None):
        super().__init__(code)
        self.details = details


def focus_receipt(log, reference, nonce, action, after, before=None):
    matches = []
    for index, line in enumerate(log.splitlines()):
        header = sweep.LOG_HEADER.match(line)
        focus = FOCUS_LINE.match(line, header.end()) if header else None
        if (focus and focus.group(1, 2, 4) == (reference["tab"], nonce, action)
                and header[2] == reference["pid"]):
            epoch = float(header[1])
            if epoch > after and (before is None or (epoch <= before["epoch"] and index < before["index"])):
                matches.append((epoch, focus[3], focus[5]))
    return matches[0] if len(matches) == 1 else None


class Comparison:
    def __init__(self, deadline, *, clock=time.monotonic, sleep=time.sleep):
        self.deadline = deadline
        self.clock = clock
        self.sleep = sleep
        self.screenshot_plan = {}
        self.screenshot_attempts = []

    def remaining(self):
        remaining = self.deadline - self.clock()
        if remaining <= 0:
            raise Blocked("diagnostic_budget_exhausted")
        return remaining

    def command(self, args, timeout=8, max_bytes=8192):
        return sweep.command(args, timeout=min(timeout, self.remaining()), max_bytes=max_bytes)

    def adb(self, *args, timeout=8):
        return self.command(["adb", *args], timeout=timeout)

    def wait(self, started, seconds):
        delay = max(0, started + seconds - self.clock())
        self.sleep(min(delay, self.remaining()))
        return "complete" if self.clock() >= started + seconds else "short"

    def device(self):
        report = self.adb("devices")
        devices = [line for line in report["stdout"].splitlines()[1:] if line.strip()]
        if report["status"] != "success" or len(devices) != 1 or not re.fullmatch(
                r"emulator-\d+\s+device", devices[0].strip()):
            raise Blocked("single_online_emulator_unverified")
        return devices[0].split()[0]

    def pid(self):
        return sweep.app_pid(runner=self.command)

    @staticmethod
    def process_receipt(value):
        return {key: value.get(key, fallback) for key, fallback in (
            ("state", "unknown"), ("pid", None), ("diagnostic_status", "unknown"),
            ("probe_method", "unknown"), ("pidof_diagnostic_status", "unknown"),
            ("fallback_status", "not_used"),
        )}

    def capture(self, pid):
        return capture_pid_logcat(
            pid, lambda line: sweep.TAG.match(line) or "KfMkIIGV:GvInput: publisher entry focus " in line,
            timeout=min(6, self.remaining()), scan_limit=sweep.MAX_LOG_BYTES,
            byte_limit=sweep.MAX_LOG_BYTES, line_limit=sweep.MAX_LOG_LINES, threadtime=True,
        )

    def continuity(self, pid):
        used = self.pid()
        return used["state"] == "running" and used["diagnostic_status"] == "success" and used["pid"] == pid

    @staticmethod
    def process_integrity(probe, expected_pid=None):
        if probe.get("diagnostic_status") != "success":
            return "diagnostic_unavailable"
        if probe.get("state") == "absent":
            return "confirmed_absent"
        if (probe.get("state") == "running" and isinstance(probe.get("pid"), str)
                and (expected_pid is None or probe.get("pid") == expected_pid)):
            return "verified"
        return "identity_mismatch_or_unknown"

    def expect_screenshot_group(self, group_id, provider, phase, variants, *, alternatives=None):
        self.screenshot_plan[group_id] = {
            "group_id": group_id, "provider": provider, "phase": phase,
            "expected_variants": list(variants), "alternative_variant_sets": alternatives or [],
        }

    def screenshot(self, provider, phase, label, *, group_id=None):
        group_id = group_id or f"{provider}:{phase}:{label}"
        if group_id not in self.screenshot_plan:
            self.expect_screenshot_group(group_id, provider, phase, [label])
        if getattr(self, "evidence_mode", "summary-only") != "bounded-artifacts":
            result = {"status": "not_requested", "file": None}
        elif len(self.screenshot_attempts) >= MAX_SCREENSHOTS:
            result = {"status": "screenshot_count_limit", "file": None}
        elif not re.fullmatch(r"[a-z0-9-]+", f"{provider}-{phase}-{label}"):
            result = {"status": "invalid_label", "file": None}
        elif getattr(self, "output_dir", None) is None:
            result = {"status": "output_directory_unavailable", "file": None}
        else:
            try:
                result = sweep.bounded_screenshot(f"publisher-entry-{provider}-{phase}-{label}",
                                                   self.output_dir, runner=self.command, fast=True)
            except Blocked:
                result = {"status": "budget_exhausted", "file": None}
            except (OSError, ValueError):
                result = {"status": "capture_error", "file": None}
        size = None
        if result.get("status") == "captured" and result.get("file"):
            try:
                size = (self.output_dir / result["file"]).stat().st_size
            except OSError:
                size = None
        record = {"group_id": group_id, "provider": provider, "phase": phase,
                  "label": label, "status": result.get("status", "unknown"),
                  "file": result.get("file"), "bytes": size}
        self.screenshot_attempts.append(record)
        return result

    def screenshot_inventory(self):
        groups = []
        for expected in self.screenshot_plan.values():
            attempts = [item for item in self.screenshot_attempts if item["group_id"] == expected["group_id"]]
            variants = {item["label"] for item in attempts}
            successful = {item["label"] for item in attempts if item["status"] == "captured"}
            alternatives = expected["alternative_variant_sets"]
            matched_alternative = next((options for options in alternatives if set(options) <= successful), None)
            if getattr(self, "evidence_mode", "summary-only") != "bounded-artifacts":
                outcome = "not_requested"
            elif not attempts:
                outcome = "not_reached"
            elif matched_alternative is not None:
                outcome = "captured"
            elif set(expected["expected_variants"]) <= successful:
                outcome = "captured"
            elif successful:
                outcome = "partial"
            else:
                outcome = "missing"
            groups.append({**expected, "outcome": outcome, "attempted_variants": sorted(variants),
                           "captured_variants": sorted(successful), "attempts": attempts})
        captured = [item for item in self.screenshot_attempts if item["status"] == "captured"]
        capture_attempts = [item for item in self.screenshot_attempts
                            if item["status"] not in {"not_requested", "screenshot_count_limit",
                                                       "invalid_label", "output_directory_unavailable"}]
        total_bytes = sum(item["bytes"] or 0 for item in captured)
        return {"mode": getattr(self, "evidence_mode", "summary-only"),
                "maximum_images": MAX_SCREENSHOTS,
                "maximum_bytes_each": sweep.MAX_SCREENSHOT_BYTES,
                "maximum_total_bytes": MAX_SCREENSHOT_TOTAL_BYTES,
                "requested_count": len(self.screenshot_attempts), "capture_attempt_count": len(capture_attempts),
                "captured_count": len(captured),
                "captured_bytes": total_bytes,
                "limits_respected": (len(capture_attempts) <= MAX_SCREENSHOTS
                                     and total_bytes <= MAX_SCREENSHOT_TOTAL_BYTES
                                     and all((item["bytes"] or 0) <= sweep.MAX_SCREENSHOT_BYTES
                                             for item in captured)),
                "groups": groups}

    def capture_transport(self, provider, phase, observation, pid, reobserve):
        """Capture a passive UI, one ordinary UP wake, and a settled UI sample.

        The key is a diagnostic input, not proof of player-control delivery. It
        never targets Play, mute, volume, seek, or fullscreen explicitly.
        """
        reference = observation.get("navigation_reference")
        group_id = (f"{provider}:official-link:result" if phase == "official-link"
                    else f"{provider}:{phase}:transport")
        if group_id not in self.screenshot_plan:
            self.expect_screenshot_group(group_id, provider, phase, [],
                                         alternatives=[["passive", "after-wake", "settled"], ["failure-state"]])
        passive_screen = self.screenshot(provider, phase, "passive", group_id=group_id)
        passive_capture_status, passive_log = self.capture(pid)
        passive_state = scoped_player_state(passive_log, provider, reference,
                                            capture_status=passive_capture_status)
        passive_media_session = browser_media_session_state(
            passive_log, provider, reference, capture_status=passive_capture_status)
        before_probe = self.process_receipt(self.pid())
        before_continuity = (before_probe["state"] == "running" and before_probe["diagnostic_status"] == "success"
                             and before_probe["pid"] == pid)
        if not reference or not before_continuity:
            self.screenshot(provider, phase, "failure-state", group_id=group_id)
            raise Blocked("process_continuity_unverified_before_transport", {
                "process_probe": before_probe, "navigation_reference_status": "available" if reference else "missing"})
        marker = self.device_epoch() if reference and before_continuity else None
        dispatch = self.adb("shell", "input", "keyevent", "KEYCODE_DPAD_UP")
        immediate_screen = self.screenshot(provider, phase, "after-wake", group_id=group_id)
        immediate_capture_status, immediate_log = self.capture(pid)
        immediate_probe = self.process_receipt(self.pid())
        if self.process_integrity(immediate_probe, pid) != "verified":
            raise Blocked("process_continuity_lost_after_transport_input", {"process_probe": immediate_probe})
        immediate_state = (scoped_player_state(immediate_log, provider, reference,
                                               capture_status=immediate_capture_status,
                                               after_epoch=marker)
                           if marker is not None and dispatch["status"] == "success"
                           else {"status": "unknown", "reason": "marker_unavailable_or_key_dispatch_failed",
                                 "muted": None, "volume": None, "volume_state": "unknown",
                                 "paused": None, "autoplay": None, "actual_audible_output": "not_tested"})
        immediate_media_session = (browser_media_session_state(
            immediate_log, provider, reference, capture_status=immediate_capture_status, after_epoch=marker)
            if marker is not None and dispatch["status"] == "success"
            else {"status": "unknown", "playback_state": "unknown", "session_state": "unknown",
                  "reason": "marker_unavailable_or_key_dispatch_failed", "actual_audible_output": "not_tested"})
        settled_started = self.clock()
        settled_window = self.wait(settled_started, 4)
        settled_screen = self.screenshot(provider, phase, "settled", group_id=group_id)
        settled_capture_status, settled_log = self.capture(pid)
        settled_probe = self.process_receipt(self.pid())
        if self.process_integrity(settled_probe, pid) != "verified":
            raise Blocked("process_continuity_lost_after_transport_settle", {"process_probe": settled_probe})
        settled_state = (scoped_player_state(settled_log, provider, reference,
                                             capture_status=settled_capture_status,
                                             after_epoch=marker)
                         if marker is not None and dispatch["status"] == "success"
                         else {"status": "unknown", "reason": "marker_unavailable_or_key_dispatch_failed",
                               "muted": None, "volume": None, "volume_state": "unknown",
                               "paused": None, "autoplay": None, "actual_audible_output": "not_tested"})
        settled_media_session = (browser_media_session_state(
            settled_log, provider, reference, capture_status=settled_capture_status, after_epoch=marker)
            if marker is not None and dispatch["status"] == "success"
            else {"status": "unknown", "playback_state": "unknown", "session_state": "unknown",
                  "reason": "marker_unavailable_or_key_dispatch_failed", "actual_audible_output": "not_tested"})
        final_observation = reobserve(settled_log, settled_capture_status,
                                      "yes" if (settled_probe["state"] == "running"
                                                and settled_probe["diagnostic_status"] == "success"
                                                and settled_probe["pid"] == pid) else "unknown")
        post_progression = (media_progression_after_boundary(
            settled_log, provider, reference, marker, capture_status=settled_capture_status)
            if marker is not None and dispatch["status"] == "success"
            else {"status": "unknown", "reason": "marker_unavailable_or_key_dispatch_failed",
                  "sample_count": 0, "counter_reset": "unknown", "actual_picture": "not_tested"})
        return {
            "passive_screenshot": passive_screen,
            "passive_capture_status": passive_capture_status,
            "passive_accessible_player_state": passive_state,
            "passive_browser_media_session_state": passive_media_session,
            "wake_input": {"key": "KEYCODE_DPAD_UP", "command_status": dispatch["status"],
                           "input_delivery_time": "unknown", "input_causation": "not_established",
                           "pre_dispatch_marker_status": "captured" if marker is not None else "unavailable",
                           "pre_dispatch_epoch": marker},
            "immediate_after_wake_screenshot": immediate_screen,
            "immediate_after_wake_player_state": immediate_state,
            "immediate_after_wake_browser_media_session_state": immediate_media_session,
            "settled_after_four_seconds_screenshot": settled_screen,
            "settled_window_status": settled_window,
            "settled_player_state": settled_state,
            "settled_browser_media_session_state": settled_media_session,
            "post_input_media_time_progression": post_progression,
            "player_repeated_same_route_page_start": final_observation.get("repeated_same_route_page_start", "unknown"),
            "media_session_events_after_marker": media_session_events_after_boundary(
                settled_log, reference, marker, capture_status=settled_capture_status),
            "media_time_counter_reset_after_marker": post_progression.get("counter_reset", "unknown"),
            "process_probes": {"before_wake": before_probe, "after_immediate_sample": immediate_probe,
                               "after_settled_sample": settled_probe},
            "transport_controls_visual_assessment": "requires_screenshot_review",
            "actual_audible_output": "not_tested",
        }

    def launch(self, url):
        return self.adb("shell", "am", "start", "-W", "-n", sweep.ACTIVITY, "-e", "url", url, timeout=12)

    def cold(self, provider, mode, url, seconds):
        stopped = self.adb("shell", "am", "force-stop", sweep.PACKAGE)
        absent = self.pid()
        if stopped["status"] != "success" or absent["state"] != "absent" or absent["diagnostic_status"] != "success":
            raise Blocked("cold_process_absence_unverified", {
                "force_stop_command_status": stopped["status"],
                "process_probe_before_launch": self.process_receipt(absent),
            })
        if self.adb("logcat", "-c")["status"] != "success":
            raise Blocked("log_clear_failed")
        started = self.clock()
        launch = self.launch(url)
        if provider == "zns-tv" and mode == "direct":
            self.screenshot("zns-tv", "direct", "launch", group_id="app-launch")
        first = self.pid()
        pid = first["pid"] if first["state"] == "running" and first["diagnostic_status"] == "success" else None
        window = self.wait(started, seconds)
        status, log = self.capture(pid)
        continuity_probe = self.process_receipt(self.pid()) if pid else {"state": "unknown", "pid": None,
                                                                         "diagnostic_status": "launch_pid_unavailable",
                                                                         "probe_method": "unknown"}
        continuous = (pid and continuity_probe["state"] == "running"
                      and continuity_probe["diagnostic_status"] == "success"
                      and continuity_probe["pid"] == pid)
        observation = observe_entry(
            log, provider, mode, expected_pid=pid, capture_status=status,
            observation_window_status=window, command_status=launch["status"],
            process_continuity="cold_process_launched" if continuous else "unknown",
        )
        screenshot_group = f"{provider}:{mode}:observation-end"
        self.screenshot(provider, mode, "observation-end", group_id=screenshot_group)
        if observation.get("navigation_reference"):
            observation["browser_media_session_state"] = browser_media_session_state(
                log, provider, observation["navigation_reference"], entry=mode, capture_status=status)
        observation.update({"cold_baseline": "confirmed_absent", "browser_data": "retained",
                            "command_status": launch["status"], "window_target_seconds": seconds,
                            "process_probe_before_launch": self.process_receipt(absent),
                            "process_probe_status_at_launch": first["diagnostic_status"],
                            "process_state_at_launch": first["state"],
                            "process_probe_method_at_launch": first.get("probe_method", "unknown"),
                            "pidof_diagnostic_status_at_launch": first.get("pidof_diagnostic_status", "unknown"),
                            "process_probe_at_observation_end": continuity_probe,
                            "process_integrity_status": ("verified" if continuous else
                                                         self.process_integrity(continuity_probe, pid)
                                                         if pid else self.process_integrity(first)),
                            "process_continuity_status": "cold_process_launched" if continuous else "unknown",
                            "elapsed_through_capture_seconds": round(self.clock() - started, 3)})
        if (mode == "direct" and provider == "zns-tv" and pid
                and observation.get("navigation_status") == "completed"
                and observation.get("route_event_association") == "associated"):
            def reobserve(log, capture_status, process_continuity):
                return observe_entry(log, provider, "direct", expected_pid=pid,
                                     capture_status=capture_status,
                                     observation_window_status=window,
                                     command_status=launch["status"],
                                     process_continuity=process_continuity)
            observation["transport_wake_evidence"] = self.capture_transport(
                provider, "direct", observation, pid, reobserve)
        if mode == "catalog":
            reference = observation["navigation_reference"]
            observation["passive_same_tab_publisher_start"] = "unknown"
            if reference and status == "complete" and window == "complete":
                starts = [event for event in _events(log)
                          if event["message"].startswith("page start ")
                          and event["pid"] == pid and event["tab"] == reference["tab"]
                          and event["epoch"] is not None
                          and event["epoch"] > reference["navigation_epoch"]]
                if any(classify_entry(provider, event["url"]) == "publisher" for event in starts):
                    observation["passive_same_tab_publisher_start"] = "observed"
                elif observation["route_transition_status"] == "none_observed":
                    observation["passive_same_tab_publisher_start"] = "not_observed"
        return observation

    def device_epoch(self):
        result = self.adb("shell", "date", "+%s.%N")
        value = result["stdout"].strip()
        if result["status"] == "success" and re.fullmatch(r"\d{10}\.\d{3,9}", value):
            return float(value)
        return None

    def activate(self, provider, catalog, row):
        reference = catalog["navigation_reference"]
        if (catalog["navigation_status"] != "completed"
                or catalog["route_transition_status"] != "none_observed"
                or catalog["measurement_status"] != "measured" or not reference):
            return {"status": "catalog_navigation_unverified"}
        pid = reference["pid"]
        if self.remaining() < POST_SECONDS + 15:
            raise Blocked("insufficient_budget_for_activation")
        if not self.continuity(pid):
            probe = self.process_receipt(self.pid())
            return {"status": "catalog_pid_changed",
                    "process_integrity_status": self.process_integrity(probe, pid),
                    "process_probe_before_focus": probe}
        nonce = secrets.token_hex(16)
        probe = self.adb("shell", "am", "start", "-W", "-n", sweep.ACTIVITY,
                         "--es", "tv_publisher_entry_probe", nonce)
        if probe["status"] != "success":
            return {"status": "focus_probe_command_failed"}
        direction = "down"
        moves = []
        selected = None
        for _ in range(MAX_FOCUS_MOVES):
            if self.remaining() < POST_SECONDS + 15:
                raise Blocked("insufficient_budget_for_activation")
            process_probe = self.process_receipt(self.pid())
            if not (process_probe["state"] == "running" and process_probe["diagnostic_status"] == "success"
                    and process_probe["pid"] == pid):
                return {"status": "catalog_pid_changed", "directional_moves": moves,
                        "process_integrity_status": self.process_integrity(process_probe, pid),
                        "process_probe_before_directional_key": process_probe}
            boundary = self.device_epoch()
            if boundary is None or boundary <= reference["navigation_epoch"]:
                return {"status": "focus_timestamp_unavailable", "directional_moves": moves}
            moves.append(direction)
            result = self.adb("shell", "input", "keyevent", "KEYCODE_DPAD_" + direction.upper())
            if result["status"] != "success":
                return {"status": "directional_dispatch_failed", "directional_moves": moves}
            receipt = None
            for _ in range(4):
                status, log = self.capture(pid)
                if status != "complete":
                    return {"status": "focus_capture_" + status, "directional_moves": moves}
                starts = [event for event in _events(log) if event["message"].startswith("page start ")]
                if len(starts) != 1 or starts[0]["epoch"] != reference["navigation_epoch"]:
                    return {"status": "catalog_navigation_changed", "directional_moves": moves}
                receipt = focus_receipt(log, reference, nonce, direction, boundary)
                if receipt:
                    break
                self.sleep(min(0.5, self.remaining()))
            if not receipt:
                return {"status": "normal_site_focus_not_observed", "directional_moves": moves}
            if receipt[1] == "verified":
                selected = receipt[0]
                break
            if receipt[2] == "none":
                break
            direction = receipt[2]
        if selected is None:
            return {"status": "official_link_unreachable_via_normal_focus", "directional_moves": moves}
        catalog_process_probe = self.process_receipt(self.pid())
        if not (catalog_process_probe["state"] == "running"
                and catalog_process_probe["diagnostic_status"] == "success"
                and catalog_process_probe["pid"] == pid):
            return {"status": "catalog_pid_changed", "directional_moves": moves,
                    "process_integrity_status": self.process_integrity(catalog_process_probe, pid),
                    "process_probe_before_center": catalog_process_probe}
        boundary = self.device_epoch()
        if boundary is None or boundary <= selected:
            return {"status": "pre_dispatch_timestamp_unavailable_or_unordered", "directional_moves": moves}

        started = self.clock()
        dispatch = self.adb("shell", "input", "keyevent", "KEYCODE_DPAD_CENTER")
        row["official_link"] = {"status": "observation_pending", "key_dispatch_status": dispatch["status"],
                                "selected_anchor": "verified", "pre_dispatch_epoch": boundary,
                                "directional_moves": moves}
        if dispatch["status"] != "success":
            return {**row["official_link"], "status": "key_dispatch_failed"}
        window = self.wait(started, POST_SECONDS)
        status, log = self.capture(pid)
        starts = [event for event in _events(log) if event["message"].startswith("page start ")
                  and event["epoch"] is not None and event["epoch"] > boundary]
        first_start = starts[0] if starts else None
        activation = focus_receipt(log, reference, nonce, "activate", boundary)
        bounded_activation = (focus_receipt(log, reference, nonce, "activate", boundary, first_start)
                              if first_start else None)
        confirmed = status == "complete" and bounded_activation == activation and activation and activation[1] == "confirmed"
        continuity_probe = self.process_receipt(self.pid())
        continuity_after = (continuity_probe["state"] == "running"
                            and continuity_probe["diagnostic_status"] == "success"
                            and continuity_probe["pid"] == pid)
        if not continuity_after:
            result = {"status": "catalog_pid_changed", "directional_moves": moves,
                      "process_integrity_status": self.process_integrity(continuity_probe, pid),
                      "process_probe_after_publisher_window": continuity_probe}
            self.screenshot(provider, "official-link", "failure-state",
                            group_id=f"{provider}:official-link:result")
            return result
        observation = observe_entry(
            log, provider, "official_link", expected_pid=pid, capture_status=status,
            observation_window_status=window, command_status=dispatch["status"],
            process_continuity="yes" if continuity_after else "unknown",
            pre_dispatch_epoch=boundary if confirmed else None,
            catalog_tab=reference["tab"], catalog_navigation_epoch=reference["navigation_epoch"],
        )
        status = ("observed" if observation["route_event_association"] == "associated"
                  and observation["measurement_status"] == "measured"
                  else "publisher_observation_unqualified")
        result = {**row["official_link"], **observation, "status": status,
                "activation_recheck": ("confirmed" if confirmed else "selection_changed"
                                       if status == "complete" and activation and activation[1] == "selection_changed"
                                       else "unverified"),
                "window_target_seconds": POST_SECONDS,
                "elapsed_through_capture_seconds": round(self.clock() - started, 3)}
        result["process_probe_at_publisher_window_end"] = continuity_probe
        if (pid and observation.get("navigation_status") == "completed"
                and observation.get("route_event_association") == "associated"
                and observation.get("navigation_reference")):
            context = {"pre_dispatch_epoch": boundary if confirmed else None,
                       "catalog_tab": reference["tab"],
                       "catalog_navigation_epoch": reference["navigation_epoch"]}
            def reobserve(log, capture_status, process_continuity):
                return observe_entry(log, provider, "official_link", expected_pid=pid,
                                     capture_status=capture_status,
                                     observation_window_status=window,
                                     command_status=dispatch["status"],
                                     process_continuity=process_continuity,
                                     **context)
            result["transport_wake_evidence"] = self.capture_transport(
                provider, "official-link", result, pid, reobserve)
        return result


def capture_qualified(observation):
    return (observation["navigation_status"] == "completed"
            and observation["measurement_status"] in {
                "measured", "measured_with_repeated_same_route_page_start"}
            and observation["route_event_association"] == "associated"
            and observation["process_continuity_status"] in {"yes", "cold_process_launched"})


def control_qualified(observation):
    """Require attributable ZNS media telemetry, not successful playback."""
    return (capture_qualified(observation)
            and observation.get("media_telemetry_presence_status") == "observed")


def apk_selection(profile, variant, supported_abis, *, require_build_metadata=False):
    if profile not in APK_PROFILES:
        raise Blocked("apk_profile_unrecognized")
    expected = APK_PROFILES[profile]
    if variant is None and not require_build_metadata and profile == "universal":
        variant = expected["variant"]
    if supported_abis is None and not require_build_metadata and profile == "universal":
        supported_abis = expected["supported_abis"]
    if not isinstance(variant, str) or variant != expected["variant"]:
        raise Blocked("apk_variant_does_not_match_selected_profile")
    if isinstance(supported_abis, str):
        supported_abis = tuple(item for item in supported_abis.split(",") if item)
    if not isinstance(supported_abis, (tuple, list)) or tuple(supported_abis) != expected["supported_abis"]:
        raise Blocked("apk_abi_inventory_does_not_match_selected_profile")
    return {"profile": profile, "variant": variant, "supported_abis": list(supported_abis),
            "gradle_task": expected["gradle_task"]}


def execute(apk, out, expected_hash, *, factory=Comparison, apk_profile=None,
            apk_variant=None, apk_supported_abis=None, require_build_metadata=False):
    started = time.monotonic()
    comparison = factory(started + DIAGNOSTIC_SECONDS)
    comparison.output_dir = out
    comparison.evidence_mode = os.getenv("TV_EVIDENCE_MODE", "summary-only")
    receipt = {
        "schema_version": 1, "receipt_finalized": False, "status": "incomplete",
        "harness_status": "pending",
        "selected_profile": "publisher-entry", "source_commit": os.getenv("GITHUB_SHA", "unknown"),
        "workflow_run_id": os.getenv("GITHUB_RUN_ID", "unknown"),
        "workflow_run_attempt": os.getenv("GITHUB_RUN_ATTEMPT", "unknown"),
        "diagnostic_cap_seconds": DIAGNOSTIC_SECONDS, "automatic_retries": 0,
        "physical_bravia_acceptance": "not_tested", "picture": "not_tested", "audio": "not_tested",
        "comparison_qualification": "pending",
        "providers": {provider: {"status": "not_attempted", "qualification_scope": "not_assigned"}
                      for provider in PROVIDERS},
    }
    selected_profile = apk_profile if apk_profile is not None else os.getenv("TV_APK_PROFILE", "universal")
    selected_variant = apk_variant if apk_variant is not None else os.getenv("TV_APK_VARIANT")
    selected_abis = apk_supported_abis if apk_supported_abis is not None else os.getenv("TV_APK_SUPPORTED_ABIS")
    receipt["build_provenance"] = {
        "source_commit": receipt["source_commit"],
        "workflow_run_id": receipt["workflow_run_id"],
        "workflow_run_attempt": receipt["workflow_run_attempt"],
    }
    receipt["apk_identity"] = {
        "profile": selected_profile if selected_profile in APK_PROFILES else "unknown",
        "variant": selected_variant if isinstance(selected_variant, str) else "unknown",
        "supported_abis": ([item for item in selected_abis.split(",") if item]
                           if isinstance(selected_abis, str) else list(selected_abis)
                           if isinstance(selected_abis, (tuple, list)) else []),
        "sha256": "unknown", "workflow_build_sha256": "unknown",
        "workflow_build_match": "unknown", "runtime_abi": "unknown",
        "runtime_abi_match": "unknown", "status": "unverified",
    }
    comparison.expect_screenshot_group("app-launch", "zns-tv", "direct", ["launch"])
    for provider in PROVIDERS:
        comparison.expect_screenshot_group(f"{provider}:direct:observation-end", provider,
                                           "direct", ["observation-end"])
        comparison.expect_screenshot_group(f"{provider}:catalog:observation-end", provider,
                                           "catalog", ["observation-end"])
        comparison.expect_screenshot_group(
            f"{provider}:official-link:result", provider, "official-link", [],
            alternatives=[["passive", "after-wake", "settled"], ["failure-state"]])
    path = out / "publisher-entry.json"
    try:
        selection = apk_selection(selected_profile, selected_variant, selected_abis,
                                  require_build_metadata=require_build_metadata)
        receipt["apk_identity"] = {
            **selection, "sha256": "unknown", "workflow_build_sha256": "unknown",
            "workflow_build_match": "unknown", "runtime_abi": "unknown",
            "runtime_abi_match": "unknown", "status": "pending",
        }
        with apk.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        receipt["apk_sha256"] = digest
        receipt["apk_identity"]["sha256"] = digest
        receipt["apk_identity"]["workflow_build_sha256"] = (
            expected_hash if re.fullmatch(r"[a-fA-F0-9]{64}", str(expected_hash or "")) else "unknown")
        receipt["apk_identity"]["workflow_build_match"] = "yes" if digest == expected_hash else "no"
        if selected_profile == "universal":
            # Retain the legacy field for existing universal qualification consumers.
            receipt["universal_apk_sha256"] = digest
        if digest != expected_hash:
            raise Blocked("apk_hash_mismatch")
        receipt["apk_identity"]["status"] = "hash_verified"
        serial = comparison.device()
        receipt["device_serial"] = serial
        environment = out / "environment.json"
        environment.parent.mkdir(parents=True, exist_ok=True)
        result = comparison.command([sys.executable, str(Path(__file__).with_name("tv-emulator-environment.py")),
                                     "capture", "--target", "android-tv", "--apk", str(apk),
                                     "--output", str(environment)], timeout=60)
        if result["status"] != "success" or comparison.device() != serial:
            raise Blocked("environment_or_device_identity_unverified")
        identity = json.loads(environment.read_text())
        if identity.get("essential_prerequisites_status") != "PASS" or identity.get("workflow_build_apk_match") != "yes":
            raise Blocked("essential_image_or_apk_identity_unverified")
        if (identity.get("workflow_apk_profile") != selection["profile"]
                or identity.get("workflow_apk_variant") != selection["variant"]
                or identity.get("workflow_apk_supported_abis") != ",".join(selection["supported_abis"])):
            receipt["apk_identity"]["status"] = "selection_mismatch"
            raise Blocked("environment_apk_selection_mismatch")
        runtime_abi = identity.get("abi")
        abi_match = "yes" if runtime_abi in selection["supported_abis"] else "no" if isinstance(runtime_abi, str) and runtime_abi != "unknown" else "unknown"
        receipt["apk_identity"]["runtime_abi"] = runtime_abi if isinstance(runtime_abi, str) else "unknown"
        receipt["apk_identity"]["runtime_abi_match"] = abi_match
        environment_apk_hash = identity.get("apk_sha256", identity.get("universal_apk_sha256"))
        if environment_apk_hash != digest:
            receipt["apk_identity"]["status"] = "environment_hash_mismatch"
            raise Blocked("environment_apk_hash_mismatch")
        if abi_match != "yes":
            receipt["apk_identity"]["status"] = "runtime_abi_mismatch"
            raise Blocked("apk_not_compatible_with_verified_runtime_abi")
        receipt["apk_identity"]["status"] = "verified"
        receipt["build_provenance"]["workflow_build_sha256"] = digest
        receipt["environment"] = {key: identity.get(key, "unknown") for key in (
            "api", "abi", "leanback_feature", "build_fingerprint", "sdk_package_id",
            "runtime_image_identity_status", "launcher_qualification_status", "workflow_build_apk_match",
        )}
        install = comparison.adb("install", "-r", "-t", str(apk), timeout=90)
        receipt["install"] = install["status"]
        if install["status"] != "success":
            raise Blocked("apk_install_failed")

        for provider in PROVIDERS:
            if comparison.device() != serial:
                raise Blocked("emulator_identity_changed")
            row = receipt["providers"][provider]
            row["qualification_scope"] = ("zns_measurement_control" if provider == "zns-tv" else
                                           "paired_provider_comparison" if receipt.get("zns_control_qualified") is True else
                                           "independent_observation_only_zns_control_unqualified")
            row["status"] = "started"
            direct = comparison.cold(provider, "direct", PUBLISHERS[provider], DIRECT_SECONDS)
            row["direct"] = direct
            if direct.get("process_integrity_status") != "verified":
                raise Blocked("application_process_integrity_unverified", {
                    "provider": provider, "phase": "direct",
                    "process_integrity_status": direct.get("process_integrity_status", "unknown"),
                    "process_probe_at_launch": direct.get("process_probe_status_at_launch", "unknown"),
                    "process_probe_at_observation_end": direct.get("process_probe_at_observation_end", {})})
            # Finish the control's catalog/link experiment even if its direct
            # player telemetry is absent. Provider measurement gaps remain row-
            # local; only shared device, process, APK, and budget faults stop.
            catalog = comparison.cold(provider, "catalog",
                                      f"https://kulchaflo.com/channels/{provider}/", CATALOG_SECONDS)
            row["catalog"] = catalog
            if catalog.get("process_integrity_status") != "verified":
                raise Blocked("application_process_integrity_unverified", {
                    "provider": provider, "phase": "catalog",
                    "process_integrity_status": catalog.get("process_integrity_status", "unknown"),
                    "process_probe_at_observation_end": catalog.get("process_probe_at_observation_end", {})})
            row["official_link"] = comparison.activate(provider, catalog, row)
            if row["official_link"].get("process_integrity_status") not in (None, "verified"):
                raise Blocked("application_process_integrity_unverified", {
                    "provider": provider, "phase": "official-link",
                    "process_integrity_status": row["official_link"]["process_integrity_status"]})
            if not row["official_link"].get("transport_wake_evidence") and row["official_link"].get("status") != "observed":
                comparison.screenshot(provider, "official-link", "failure-state",
                                      group_id=f"{provider}:official-link:result")
            row["status"] = "observed" if row["official_link"]["status"] == "observed" else "partial"
            row["interpretation"] = "diagnostic_observation_only_no_playback_acceptance"
            sweep.write_json(path, receipt)
            if provider == "zns-tv":
                qualified = control_qualified(direct)
                receipt["zns_control_qualified"] = qualified
                receipt["zns_control"] = {
                    "capture_qualified": capture_qualified(direct),
                    "media_telemetry_presence_status": direct.get("media_telemetry_presence_status", "unknown"),
                    "media_time_progression": direct.get("media_time_progression", "unknown"),
                    "qualification": "measurement_control_qualified" if qualified else "player_telemetry_unqualified",
                }
                receipt["comparison_qualification"] = (
                    "paired_measurement_qualified" if qualified else "independent_observations_only")
                sweep.write_json(path, receipt)
        receipt["status"] = ("completed" if all(row["status"] == "observed"
                             for row in receipt["providers"].values()) else "incomplete")
        receipt["harness_status"] = "completed"
    except Blocked as exc:
        receipt["harness_status"] = "blocked"
        receipt["blocker"] = str(exc)
        if exc.details is not None:
            receipt["blocker_details"] = exc.details
    except (OSError, ValueError):
        receipt["harness_status"] = "failed"
        receipt["blocker"] = "diagnostic_io_or_invalid_environment_receipt"
    finally:
        receipt["receipt_finalized"] = True
        receipt["elapsed_seconds"] = round(time.monotonic() - started, 3)
        receipt["screenshot_inventory"] = comparison.screenshot_inventory()
        sweep.write_json(path, receipt)
    return receipt


def main():
    apk = Path(os.environ.get("TV_APK_PATH") or os.environ.get("TV_UNIVERSAL_APK_PATH") or
               "app-gv/build/outputs/apk/universal/debug/app-gv-universal-debug.apk")
    out = Path(os.environ["TV_REPORT_DIR"])
    receipt = execute(apk, out, os.environ.get("TV_EXPECTED_APK_SHA256", ""),
                      apk_profile=os.environ.get("TV_APK_PROFILE", "universal"),
                      apk_variant=os.environ.get("TV_APK_VARIANT"),
                      apk_supported_abis=os.environ.get("TV_APK_SUPPORTED_ABIS"),
                      require_build_metadata="TV_APK_PROFILE" in os.environ)
    print(json.dumps(receipt, indent=2))
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a") as stream:
            stream.write("## Publisher entry comparison\n\n```json\n")
            json.dump(receipt, stream, indent=2)
            stream.write("\n```\n")
    return 0 if receipt["status"] == "completed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
