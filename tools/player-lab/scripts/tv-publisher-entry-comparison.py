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
from tv_publisher_entry import PUBLISHERS, _events, classify_entry, observe_entry, sweep

PROVIDERS = ("zns-tv", "telemicro-canal-5", "rht-radio-haute-tension-tv", "bizz-tv")
DIRECT_SECONDS = POST_SECONDS = 60
CATALOG_SECONDS = 15
DIAGNOSTIC_SECONDS = 1200
MAX_FOCUS_MOVES = 8
FOCUS_LINE = re.compile(r"KfMkIIGV:GvInput:\s+publisher entry focus tabId=([\w-]+) "
                        r"nonce=([a-f0-9]{32}) status=(verified|unavailable|confirmed|selection_changed) "
                        r"action=(up|down|left|right|activate) next=(up|down|left|right|none)$")


class Blocked(Exception):
    pass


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

    def capture(self, pid):
        return capture_pid_logcat(
            pid, lambda line: sweep.TAG.match(line) or "KfMkIIGV:GvInput: publisher entry focus " in line,
            timeout=min(6, self.remaining()), scan_limit=sweep.MAX_LOG_BYTES,
            byte_limit=sweep.MAX_LOG_BYTES, line_limit=sweep.MAX_LOG_LINES, threadtime=True,
        )

    def continuity(self, pid):
        used = self.pid()
        return used["state"] == "running" and used["diagnostic_status"] == "success" and used["pid"] == pid

    def launch(self, url):
        return self.adb("shell", "am", "start", "-W", "-n", sweep.ACTIVITY, "-e", "url", url, timeout=12)

    def cold(self, provider, mode, url, seconds):
        stopped = self.adb("shell", "am", "force-stop", sweep.PACKAGE)
        absent = self.pid()
        if stopped["status"] != "success" or absent["state"] != "absent" or absent["diagnostic_status"] != "success":
            raise Blocked("cold_process_absence_unverified")
        if self.adb("logcat", "-c")["status"] != "success":
            raise Blocked("log_clear_failed")
        started = self.clock()
        launch = self.launch(url)
        first = self.pid()
        pid = first["pid"] if first["state"] == "running" and first["diagnostic_status"] == "success" else None
        window = self.wait(started, seconds)
        status, log = self.capture(pid)
        continuous = pid and self.continuity(pid)
        observation = observe_entry(
            log, provider, mode, expected_pid=pid, capture_status=status,
            observation_window_status=window, command_status=launch["status"],
            process_continuity="cold_process_launched" if continuous else "unknown",
        )
        observation.update({"cold_baseline": "confirmed_absent", "browser_data": "retained",
                            "command_status": launch["status"], "window_target_seconds": seconds,
                            "elapsed_through_capture_seconds": round(self.clock() - started, 3)})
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
            return {"status": "catalog_pid_changed"}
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
        if not self.continuity(pid):
            return {"status": "catalog_pid_changed", "directional_moves": moves}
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
        observation = observe_entry(
            log, provider, "official_link", expected_pid=pid, capture_status=status,
            observation_window_status=window, command_status=dispatch["status"],
            process_continuity="yes" if self.continuity(pid) else "unknown",
            pre_dispatch_epoch=boundary if confirmed else None,
            catalog_tab=reference["tab"], catalog_navigation_epoch=reference["navigation_epoch"],
        )
        status = ("observed" if observation["route_event_association"] == "associated"
                  and observation["measurement_status"] == "measured"
                  else "publisher_observation_unqualified")
        return {**row["official_link"], **observation, "status": status,
                "activation_recheck": ("confirmed" if confirmed else "selection_changed"
                                       if status == "complete" and activation and activation[1] == "selection_changed"
                                       else "unverified"),
                "window_target_seconds": POST_SECONDS,
                "elapsed_through_capture_seconds": round(self.clock() - started, 3)}


def control_qualified(observation):
    return (observation["navigation_status"] == "completed"
            and observation["measurement_status"] == "measured"
            and observation["media_telemetry_presence_status"] == "observed")


def execute(apk, out, expected_hash, *, factory=Comparison):
    started = time.monotonic()
    comparison = factory(started + DIAGNOSTIC_SECONDS)
    receipt = {
        "schema_version": 1, "receipt_finalized": False, "status": "incomplete",
        "selected_profile": "publisher-entry", "source_commit": os.getenv("GITHUB_SHA", "unknown"),
        "workflow_run_id": os.getenv("GITHUB_RUN_ID", "unknown"),
        "workflow_run_attempt": os.getenv("GITHUB_RUN_ATTEMPT", "unknown"),
        "diagnostic_cap_seconds": DIAGNOSTIC_SECONDS, "automatic_retries": 0,
        "physical_bravia_acceptance": "not_tested", "picture": "not_tested", "audio": "not_tested",
        "providers": {provider: {"status": "not_attempted"} for provider in PROVIDERS},
    }
    path = out / "publisher-entry.json"
    try:
        with apk.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        receipt["universal_apk_sha256"] = digest
        if digest != expected_hash:
            raise Blocked("apk_hash_mismatch")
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
            row["status"] = "started"
            direct = comparison.cold(provider, "direct", PUBLISHERS[provider], DIRECT_SECONDS)
            row["direct"] = direct
            # Finish the control's catalog/link experiment even if its direct
            # receipt lacks media, then stop before spending other providers' windows.
            catalog = comparison.cold(provider, "catalog",
                                      f"https://kulchaflo.com/channels/{provider}/", CATALOG_SECONDS)
            row["catalog"] = catalog
            row["official_link"] = comparison.activate(provider, catalog, row)
            row["status"] = "observed" if row["official_link"]["status"] == "observed" else "partial"
            sweep.write_json(path, receipt)
            if provider == "zns-tv" and not control_qualified(direct):
                raise Blocked("zns_direct_measurement_control_unqualified")
        receipt["status"] = ("completed" if all(row["status"] == "observed"
                             for row in receipt["providers"].values()) else "incomplete")
    except Blocked as exc:
        receipt["blocker"] = str(exc)
    except (OSError, ValueError):
        receipt["blocker"] = "diagnostic_io_or_invalid_environment_receipt"
    finally:
        receipt["receipt_finalized"] = True
        receipt["elapsed_seconds"] = round(time.monotonic() - started, 3)
        sweep.write_json(path, receipt)
    return receipt


def main():
    apk = Path(os.environ["TV_UNIVERSAL_APK_PATH"])
    out = Path(os.environ["TV_REPORT_DIR"])
    receipt = execute(apk, out, os.environ.get("TV_EXPECTED_APK_SHA256", ""))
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
