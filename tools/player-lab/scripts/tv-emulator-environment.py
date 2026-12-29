#!/usr/bin/env python3
"""Capture bounded image, boot, package-service, and launcher diagnostics."""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ElementTree
from pathlib import Path

TARGETS = {"android-tv", "google-tv"}
COMMAND_STATUSES = {
    "success", "command_unavailable", "transport_failure", "command_failed",
    "timeout", "output_truncated", "malformed_output", "unknown",
}
RESOLVER_STATUSES = {"resolved", "absent", "unavailable", "malformed", "ambiguous"}
COMPONENT_RE = re.compile(
    r"(?<![A-Za-z0-9_.])"
    r"(?P<package>[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)*)/"
    r"(?P<class>\.?[A-Za-z][A-Za-z0-9_.$]*)"
    r"(?=$|[\s,\]\)}])"
)
NO_ACTIVITY_RE = re.compile(
    r"^\s*no (?:activities|activity) found(?: for .*)?\s*$|"
    r"^\s*no (?:activities|activity) matched(?: .*)?\s*$",
    re.IGNORECASE,
)
PACKAGE_PATH_RE = re.compile(r"(?m)^package:/[^\s]+\s*$")
SAFE_VALUE_RE = re.compile(r"[A-Za-z0-9._/-]{1,120}")
FINGERPRINT_RE = re.compile(r"[A-Za-z0-9._:+/-]{1,180}")
DEVICE_RE = re.compile(r"[A-Za-z0-9._-]{1,80}")
AVD_FAILURE_REASONS = {
    "parsed", "parsed_consistent_duplicates", "avd_home_unset", "avd_home_unreadable",
    "config_not_found", "multiple_avd_configs", "selected_config_not_found",
    "config_too_large", "config_read_failed", "image_sysdir_missing",
    "image_sysdir_malformed", "unknown_system_image_path", "multiple_config_values",
    "conflicting_config_targets", "invalid_fixture_status", "invalid_fixture_target",
    "invalid_fixture_reason", "fixture_input_unavailable",
}
FINGERPRINT_PRODUCTS = {
    "sdk_google_atv64_x86_64": "android-tv",
    "sdk_google_atv64_amati_x86_64": "google-tv",
}
PACKAGE_SERVICE_POLL_LIMIT = 4
PACKAGE_SERVICE_POLL_INTERVAL_SECONDS = 1.0
ADB_COMMAND_TIMEOUT_SECONDS = 3
MAX_COMMAND_OUTPUT_CHARS = 32 * 1024


def safe_text(value, pattern=SAFE_VALUE_RE, limit=120):
    value = str(value or "").strip()
    return value[:limit] if pattern.fullmatch(value[:limit]) else "unknown"


def normalize_command_result(value):
    """Normalize fixture input without ever accepting arbitrary outcomes."""
    if isinstance(value, str):
        return {"status": "success", "stdout": value}
    if not isinstance(value, dict):
        return {"status": "unknown", "stdout": ""}
    raw_status = value.get("status")
    status = raw_status if isinstance(raw_status, str) and raw_status in COMMAND_STATUSES else "unknown"
    stdout = value.get("stdout") if isinstance(value.get("stdout"), str) else ""
    if len(stdout) > MAX_COMMAND_OUTPUT_CHARS:
        return {"status": "output_truncated", "stdout": ""}
    return {"status": status, "stdout": stdout}


def command_output(value):
    result = normalize_command_result(value)
    return result["stdout"] if result["status"] == "success" else ""


def parse_component_output(output):
    """Classify package-manager output and canonicalize Android component names."""
    if not isinstance(output, str):
        return {"status": "malformed", "package": "unknown", "component": "unknown"}
    lines = output.splitlines()
    nonempty_lines = [line for line in lines if line.strip()]
    absent_lines = [line for line in nonempty_lines if NO_ACTIVITY_RE.fullmatch(line)]
    if absent_lines and len(absent_lines) == len(nonempty_lines):
        return {"status": "absent", "package": "unknown", "component": "unknown"}
    if absent_lines:
        return {"status": "malformed", "package": "unknown", "component": "unknown"}

    components = set()
    for match in COMPONENT_RE.finditer(output):
        package = match.group("package")
        activity = match.group("class")
        if activity.startswith("."):
            activity_name = f"{package}{activity}"
        elif "." in activity:
            activity_name = activity
        else:
            activity_name = f"{package}.{activity}"
        components.add((package, activity_name))

    if len(components) > 1:
        return {"status": "ambiguous", "package": "unknown", "component": "unknown"}
    if not components:
        return {"status": "malformed", "package": "unknown", "component": "unknown"}
    package, activity = next(iter(components))
    return {"status": "resolved", "package": package, "component": f"{package}/{activity}"}


def resolver_observation(value):
    result = normalize_command_result(value)
    if result["status"] != "success":
        return {
            "status": "unavailable",
            "command_status": result["status"],
            "package": "unknown",
            "component": "unknown",
        }
    parsed = parse_component_output(result["stdout"])
    return {**parsed, "command_status": "success"}


def launcher_qualification(home, leanback):
    if home["status"] == "resolved" and leanback["status"] == "resolved":
        if home["package"] == leanback["package"]:
            return "INCOMPLETE", "resolver_candidates_do_not_confirm_default_launcher"
        return "INCOMPLETE", "home_leanback_package_mismatch"
    return "INCOMPLETE", "home_or_leanback_not_resolved"


def parse_revision(revision):
    """Accept major-only SDK revisions while rejecting malformed partial tuples."""
    if not isinstance(revision, dict):
        return "unknown"
    values = [revision.get("major"), revision.get("minor"), revision.get("micro")]
    present = [value is not None and str(value).strip() != "" for value in values]
    if not present[0] or any(present[index] and not re.fullmatch(r"\d+", str(values[index]).strip()) for index in range(3)):
        return "unknown"
    if not present[1] and not present[2]:
        return str(int(str(values[0]).strip()))
    if present[1] and not present[2]:
        return f"{int(str(values[0]).strip())}.{int(str(values[1]).strip())}"
    if present[1] and present[2]:
        return ".".join(str(int(str(value).strip())) for value in values)
    return "unknown"


def _avd_result(status, target="unknown", avd_name="unknown", reason="fixture_input_unavailable", candidates=None):
    if status not in {"resolved", "unavailable", "malformed", "ambiguous"}:
        status, reason = "unavailable", "invalid_fixture_status"
    if reason not in AVD_FAILURE_REASONS:
        reason = "invalid_fixture_reason"
    if not isinstance(target, str) or target not in TARGETS:
        target = "unknown"
    if status != "resolved":
        target = "unknown"
    safe_candidates = sorted({item for item in (candidates or []) if isinstance(item, str) and item in TARGETS})
    return {
        "status": status,
        "target": target,
        "avd_name": safe_text(avd_name, DEVICE_RE, 80),
        "reason": reason,
        "target_candidates": safe_candidates,
    }


def _avd_target_from_path(value):
    normalized = str(value or "").strip().replace("\\", "/").rstrip("/")
    parts = [part for part in normalized.split("/") if part]
    if len(parts) < 4 or parts[-4] != "system-images" or parts[-3] != "android-36":
        return "unknown"
    target = parts[-2]
    if target not in TARGETS or parts[-1] != "x86_64":
        return "unknown"
    return target


def sanitize_avd_image(value):
    if isinstance(value, dict):
        raw_status = value.get("status")
        status_valid = isinstance(raw_status, str) and raw_status in {"resolved", "unavailable", "malformed", "ambiguous"}
        status = raw_status if status_valid else "unavailable"
        raw_target = value.get("target")
        target = raw_target if isinstance(raw_target, str) and raw_target in TARGETS else "unknown"
        reason = value.get("reason", "fixture_input_unavailable" if status_valid else "invalid_fixture_status")
        reason = reason if isinstance(reason, str) and reason in AVD_FAILURE_REASONS else "invalid_fixture_reason"
        raw_candidates = value.get("target_candidates", [])
        candidates = raw_candidates if isinstance(raw_candidates, list) else []
        if status != "resolved" or target == "unknown":
            target = "unknown"
        if status == "resolved" and reason == "fixture_input_unavailable":
            reason = "parsed"
        return _avd_result(status, target, value.get("avd_name"), reason, candidates)
    if not isinstance(value, str):
        return _avd_result("unavailable", reason="fixture_input_unavailable")
    image_lines = [line.strip() for line in value.splitlines() if line.strip()]
    if not image_lines:
        return _avd_result("malformed", reason="image_sysdir_missing")
    targets = [_avd_target_from_path(line) for line in image_lines]
    known_targets = sorted({target for target in targets if target in TARGETS})
    if len(known_targets) > 1:
        return _avd_result("ambiguous", reason="conflicting_config_targets", candidates=known_targets)
    if len(known_targets) == 1 and all(target == known_targets[0] for target in targets):
        reason = "parsed" if len(image_lines) == 1 else "parsed_consistent_duplicates"
        return _avd_result("resolved", known_targets[0], reason=reason, candidates=known_targets)
    if len(image_lines) > 1:
        return _avd_result("ambiguous", reason="multiple_config_values", candidates=known_targets)
    reason = "unknown_system_image_path" if image_lines else "image_sysdir_missing"
    return _avd_result("malformed", reason=reason)


def fingerprint_product_identity(fingerprint, device):
    """Return the exact allowlisted emulator product identity, without substring matches."""
    if not isinstance(fingerprint, str) or fingerprint == "unknown":
        return "unknown", "unknown"
    parts = fingerprint.split("/")
    if len(parts) != 6 or not parts[2] or ":" not in parts[2]:
        return "unknown", "unknown"
    brand, product, device_release, build_id, incremental_type, tags = parts
    fingerprint_device = device_release.split(":", 1)[0]
    if not build_id or not incremental_type or not tags:
        return "unknown", "unknown"
    target = FINGERPRINT_PRODUCTS.get(product)
    if brand != "google" or fingerprint_device != "emu64xa" or device != "emu64xa" or tags != "dev-keys":
        return "no", target or "unknown"
    if target is None:
        return "no", "unknown"
    return "yes", target


def runtime_image_identity(target, api, abi, device, fingerprint, boot_completed,
                           leanback_feature, sdk_installed, license_ok, package_service_status):
    """Require all independent runtime observations before using the fingerprint fallback."""
    target_valid = isinstance(target, str) and target in TARGETS
    fingerprint_status, fingerprint_target = fingerprint_product_identity(fingerprint, device)
    if fingerprint_status == "yes" and (not target_valid or fingerprint_target != target):
        fingerprint_status = "no"
    checks = {
        "fingerprint_product": fingerprint_status,
        "sdk_package_installed": sdk_installed,
        "sdk_license_accepted": license_ok,
        "package_service_ready": "yes" if package_service_status == "ready" else "unknown",
        "boot_completed": boot_completed,
        "api_36": "yes" if api == "36" else "no" if api != "unknown" else "unknown",
        "abi_x86_64": "yes" if abi == "x86_64" else "no" if abi != "unknown" else "unknown",
        "boot_device_emu64xa": "yes" if device == "emu64xa" else "no" if device != "unknown" else "unknown",
        "leanback_feature": leanback_feature,
    }
    status = (
        "no" if not target_valid or any(value == "no" for value in checks.values())
        else "yes" if all(value == "yes" for value in checks.values())
        else "unknown"
    )
    fingerprint_product = (
        fingerprint.split("/")[1]
        if isinstance(fingerprint, str) and fingerprint != "unknown" and len(fingerprint.split("/")) == 6
        and fingerprint.split("/")[1] in FINGERPRINT_PRODUCTS
        else "unknown"
    )
    return {
        "status": status,
        "fingerprint_status": fingerprint_status,
        "fingerprint_target": fingerprint_target,
        "fingerprint_product": fingerprint_product,
        "support_checks": checks,
    }


def essential_check(value):
    return value if value in {"yes", "no", "unknown"} else "unknown"


def sanitize_observations(
    target, commit, apk_sha256, props, features, home, leanback,
    package_service, avd_image, sdk_package_present, sdk_package_version,
    sdk_license_id, sdk_license_accepted,
):
    target_valid = isinstance(target, str) and target in TARGETS
    props = props if isinstance(props, dict) else {}
    property_results = {
        key: normalize_command_result(props.get(key))
        for key in ("api", "abi", "device", "build", "boot_completed")
    }
    values = {key: command_output(result).strip() for key, result in property_results.items()}
    api = values["api"] if re.fullmatch(r"\d{1,3}", values["api"]) else "unknown"
    abi = safe_text(values["abi"])
    device = safe_text(values["device"], DEVICE_RE, 80)
    fingerprint = safe_text(values["build"], FINGERPRINT_RE, 180)
    api_status = "yes" if api == "36" else "no" if api != "unknown" else "unknown"
    abi_status = "yes" if abi == "x86_64" else "no" if abi != "unknown" else "unknown"
    device_status = "yes" if device == "emu64xa" else "no" if device != "unknown" else "unknown"
    boot_completed = "yes" if values["boot_completed"] == "1" else "no" if values["boot_completed"] == "0" else "unknown"

    feature_result = normalize_command_result(features)
    feature_text = command_output(feature_result)
    leanback_feature = (
        "yes" if re.search(r"(?m)^feature:android\.software\.leanback\s*$", feature_text)
        else "no" if feature_result["status"] == "success"
        else "unknown"
    )
    home_result = resolver_observation(home)
    leanback_result = resolver_observation(leanback)
    launcher_status, launcher_reason = launcher_qualification(home_result, leanback_result)
    service = package_service if isinstance(package_service, dict) else {}
    raw_service_status = service.get("status")
    service_status = raw_service_status if isinstance(raw_service_status, str) and raw_service_status in {"ready", "unknown"} else "unknown"
    try:
        polls_used = int(service.get("polls_used", 0))
        poll_limit = int(service.get("poll_limit", PACKAGE_SERVICE_POLL_LIMIT))
    except (TypeError, ValueError):
        polls_used, poll_limit = 0, PACKAGE_SERVICE_POLL_LIMIT
    polls_used = max(0, min(polls_used, PACKAGE_SERVICE_POLL_LIMIT))
    poll_limit = max(1, min(poll_limit, PACKAGE_SERVICE_POLL_LIMIT))
    poll_statuses = service.get("poll_statuses", [])
    if not isinstance(poll_statuses, list):
        poll_statuses = []
    poll_statuses = [
        status for status in poll_statuses[:PACKAGE_SERVICE_POLL_LIMIT]
        if isinstance(status, str) and status in COMMAND_STATUSES
    ]

    avd = sanitize_avd_image(avd_image)
    avd_target_status = (
        "unknown" if avd["status"] != "resolved"
        else "yes" if target_valid and avd["target"] == target
        else "no"
    )
    avd_candidates = avd["target_candidates"]
    if (avd["reason"] == "conflicting_config_targets"
            or any(candidate != target for candidate in avd_candidates)):
        avd_target_status = "no"
    sdk_installed = "yes" if sdk_package_present is True else "no" if sdk_package_present is False else "unknown"
    license_ok = "yes" if sdk_license_accepted is True else "no" if sdk_license_accepted is False else "unknown"
    license_id = safe_text(sdk_license_id)
    revision = safe_text(sdk_package_version, re.compile(r"\d+(?:\.\d+){0,2}"), 32)
    apk_profile = os.environ.get("TV_APK_PROFILE", "unknown")
    if apk_profile not in {"universal", "emulator-x86"}:
        apk_profile = "unknown"
    apk_variant = os.environ.get("TV_APK_VARIANT", "unknown")
    if apk_variant not in {"universalDebug", "emulatorX86Debug"}:
        apk_variant = "unknown"
    apk_supported_abis = os.environ.get("TV_APK_SUPPORTED_ABIS", "")
    abi_allowlists = {"universal": "arm64-v8a,armeabi-v7a,x86_64", "emulator-x86": "x86_64"}
    if apk_supported_abis != abi_allowlists.get(apk_profile):
        apk_supported_abis = "unknown"
    commit = str(commit or "").lower() if re.fullmatch(r"[a-fA-F0-9]{40}", str(commit or "")) else "unknown"
    apk_sha256 = str(apk_sha256 or "").lower() if re.fullmatch(r"[a-fA-F0-9]{64}", str(apk_sha256 or "")) else "unknown"
    expected_apk_sha256 = os.environ.get("TV_EXPECTED_APK_SHA256", "").lower()
    expected_hash_status = (
        "yes" if re.fullmatch(r"[a-f0-9]{64}", expected_apk_sha256) and apk_sha256 == expected_apk_sha256
        else "no" if expected_apk_sha256
        else "not_checked"
    )
    runtime_identity = runtime_image_identity(
        target, api, abi, device, fingerprint, boot_completed, leanback_feature,
        sdk_installed, license_ok, service_status,
    )
    runtime_identity_status = runtime_identity["status"]
    fingerprint_status = runtime_identity["fingerprint_status"]
    fingerprint_target = runtime_identity["fingerprint_target"]
    identity_status = (
        "contradictory" if avd_target_status == "no" or fingerprint_status == "no"
        else "verified" if runtime_identity_status == "yes"
        else "unknown"
    )
    essential_checks = {
        "selected_image_target": "yes" if target_valid else "no",
        "avd_image_target": avd_target_status,
        "runtime_image_identity": runtime_identity_status,
        "sdk_package_installed": sdk_installed,
        "sdk_license_accepted": license_ok,
        "package_service_ready": "yes" if service_status == "ready" else "unknown",
        "boot_completed": boot_completed,
        "api_36": api_status,
        "abi_x86_64": abi_status,
        "boot_device_emu64xa": device_status,
        "boot_fingerprint_available": "yes" if fingerprint != "unknown" else "unknown",
        "leanback_feature": leanback_feature,
        "apk_hash_available": "yes" if apk_sha256 != "unknown" else "unknown",
        "commit_available": "yes" if commit != "unknown" else "unknown",
    }
    if not target_valid:
        essential_checks["selected_image_target"] = "no"
    if expected_hash_status != "not_checked":
        essential_checks["matches_workflow_build_apk"] = expected_hash_status
    essential_checks = {key: essential_check(value) for key, value in essential_checks.items()}
    essential_status = (
        "PASS" if all(
            value == "yes" for key, value in essential_checks.items()
            if key != "avd_image_target"
        ) and avd_target_status != "no"
        else "FAIL"
    )
    qualification_status = (
        "FAIL" if essential_status != "PASS"
        else "PASS" if launcher_status == "PASS"
        else "INCOMPLETE"
    )

    return {
        "schema_version": 2,
        "selected_system_image": f"system-images/android-36/{target}/x86_64" if target_valid else "unknown",
        "avd_image_target": avd["target"],
        "avd_image_status": avd["status"],
        "avd_image_reason": avd["reason"],
        "avd_image_target_candidates": avd["target_candidates"],
        "avd_name": avd["avd_name"],
        "sdk_package_id": f"system-images;android-36;{target};x86_64" if target_valid else "unknown",
        "system_image_source": "selected SDK package and verified runtime fingerprint/properties; AVD config corroborates when available",
        "image_identity_status": identity_status,
        "runtime_image_identity_status": runtime_identity_status,
        "runtime_fingerprint_product": runtime_identity["fingerprint_product"],
        "runtime_fingerprint_target": fingerprint_target,
        "runtime_boot_completed": boot_completed,
        "runtime_image_support_checks": runtime_identity["support_checks"],
        "system_image_license": license_id,
        "sdk_package_installed": sdk_installed,
        "sdk_package_version": revision,
        "sdk_license_accepted": license_ok,
        "package_service": {
            "status": service_status,
            "polls_used": polls_used,
            "poll_limit": poll_limit,
            "poll_statuses": poll_statuses,
            "last_command_status": poll_statuses[-1] if poll_statuses else "unknown",
        },
        "api": api,
        "abi": abi,
        "device": device,
        "build_fingerprint": fingerprint,
        "boot_property_command_status": {key: value["status"] for key, value in property_results.items()},
        "leanback_feature": leanback_feature,
        "leanback_feature_command_status": feature_result["status"],
        "home_resolver": home_result,
        "leanback_resolver": leanback_result,
        "launcher_qualification_status": launcher_status,
        "launcher_qualification_reason": launcher_reason,
        "home_launcher_package": home_result["package"],
        "home_launcher_component": home_result["component"],
        "source_commit": commit,
        "workflow_run_id": safe_text(os.environ.get("GITHUB_RUN_ID")),
        "workflow_run_attempt": safe_text(os.environ.get("GITHUB_RUN_ATTEMPT")),
        "apk_sha256": apk_sha256,
        "universal_apk_sha256": apk_sha256,
        "workflow_apk_profile": apk_profile,
        "workflow_apk_variant": apk_variant,
        "workflow_apk_supported_abis": apk_supported_abis,
        "workflow_build_apk_sha256": expected_apk_sha256 if re.fullmatch(r"[a-f0-9]{64}", expected_apk_sha256) else "unknown",
        "workflow_build_apk_match": expected_hash_status,
        "essential_checks": essential_checks,
        "essential_prerequisites_status": essential_status,
        "diagnostics_allowed": essential_status == "PASS",
        "qualification_status": qualification_status,
        "playback_acceptance": "not_tested",
        "physical_bravia_acceptance": "not_tested",
    }


def run_adb(*args, timeout=ADB_COMMAND_TIMEOUT_SECONDS, runner=subprocess.run):
    try:
        result = runner(
            ["adb", *args], check=False, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, timeout=timeout, text=True,
        )
    except FileNotFoundError:
        return {"status": "command_unavailable", "stdout": "", "exit_code": None}
    except subprocess.TimeoutExpired:
        return {"status": "timeout", "stdout": "", "exit_code": None}
    except OSError:
        return {"status": "command_unavailable", "stdout": "", "exit_code": None}

    stdout = result.stdout if isinstance(result.stdout, str) else ""
    stderr = result.stderr if isinstance(result.stderr, str) else ""
    if max(len(stdout), len(stderr)) > MAX_COMMAND_OUTPUT_CHARS:
        return {"status": "output_truncated", "stdout": "", "exit_code": result.returncode}
    if result.returncode != 0:
        diagnostic = f"{stdout}\n{stderr}".lower()
        transport_markers = (
            "device offline", "device not found", "no devices/emulators found",
            "more than one device", "device unauthorized", "failed to connect",
            "connection refused", "protocol fault", "closed",
        )
        status = "transport_failure" if any(marker in diagnostic for marker in transport_markers) else "command_failed"
        return {"status": status, "stdout": "", "exit_code": result.returncode}
    return {"status": "success", "stdout": stdout, "exit_code": result.returncode}


def wait_for_package_service(run_command=run_adb, sleep_fn=time.sleep, attempts=PACKAGE_SERVICE_POLL_LIMIT, interval=PACKAGE_SERVICE_POLL_INTERVAL_SECONDS):
    poll_limit = max(1, min(int(attempts), PACKAGE_SERVICE_POLL_LIMIT))
    poll_statuses = []
    for poll in range(poll_limit):
        result = normalize_command_result(run_command("shell", "cmd", "package", "path", "android", timeout=ADB_COMMAND_TIMEOUT_SECONDS))
        status = result["status"]
        if status == "success" and PACKAGE_PATH_RE.search(result["stdout"]):
            poll_statuses.append("success")
            return {
                "status": "ready",
                "polls_used": poll + 1,
                "poll_limit": poll_limit,
                "poll_statuses": poll_statuses,
            }
        if status == "success":
            status = "malformed_output"
        poll_statuses.append(status)
        if poll + 1 < poll_limit:
            sleep_fn(max(0.0, min(float(interval), 2.0)))
    return {
        "status": "unknown",
        "polls_used": poll_limit,
        "poll_limit": poll_limit,
        "poll_statuses": poll_statuses,
    }


def sdk_metadata(target, sdk_root):
    package_path = Path(sdk_root) / "system-images" / "android-36" / target / "x86_64" / "package.xml"
    package_id = ""
    package_version = "unknown"
    license_id = "unknown"
    try:
        metadata = ElementTree.parse(package_path).getroot()
        local_package = next((element for element in metadata.iter() if element.tag.endswith("localPackage")), None)
        if local_package is not None:
            package_id = local_package.attrib.get("path", "")
            revision = next((element for element in local_package if element.tag.endswith("revision")), None)
            if revision is not None:
                parts = {
                    child.tag.split("}")[-1]: child.text
                    for child in revision
                    if child.tag.split("}")[-1] in {"major", "minor", "micro"}
                }
                package_version = parse_revision(parts)
            use = next((element for element in local_package.iter() if element.tag.endswith("uses-license")), None)
            if use is not None:
                license_id = use.attrib.get("ref", "unknown")
    except (OSError, ElementTree.ParseError):
        pass
    expected_id = f"system-images;android-36;{target};x86_64" if target in TARGETS else ""
    installed = package_path.is_file() and package_id == expected_id
    license_path = Path(sdk_root) / "licenses" / license_id if license_id != "unknown" else Path("/") / "nonexistent-license"
    try:
        license_accepted = license_path.is_file() and license_path.stat().st_size > 0
    except OSError:
        license_accepted = False
    return installed, package_version, license_id, license_accepted


def read_avd_image():
    avd_home = os.environ.get("ANDROID_AVD_HOME", "")
    if not avd_home:
        return _avd_result("unavailable", reason="avd_home_unset")
    try:
        configs = sorted(Path(avd_home).glob("*.avd/config.ini"))
    except OSError:
        return _avd_result("unavailable", reason="avd_home_unreadable")
    if not configs:
        return _avd_result("unavailable", reason="config_not_found")
    selected_name = safe_text(os.environ.get("TV_AVD_NAME") or os.environ.get("ANDROID_AVD_NAME"), DEVICE_RE, 80)
    if selected_name != "unknown":
        configs = [path for path in configs if path.parent.name == f"{selected_name}.avd"]
        if not configs:
            return _avd_result("unavailable", avd_name=selected_name, reason="selected_config_not_found")
    if len(configs) != 1:
        return _avd_result("ambiguous", avd_name=selected_name, reason="multiple_avd_configs")
    config_path = configs[0]
    try:
        if config_path.stat().st_size > MAX_COMMAND_OUTPUT_CHARS:
            return _avd_result("unavailable", reason="config_too_large")
        lines = config_path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        return _avd_result("unavailable", reason="config_read_failed")
    values = []
    malformed_key = False
    for line in lines:
        candidate = line.strip()
        if not candidate or candidate.startswith(("#", ";")):
            continue
        if re.match(r"^image\.sysdir\.1\b", candidate):
            match = re.fullmatch(r"image\.sysdir\.1\s*=\s*(.*?)\s*", candidate)
            if match and match.group(1):
                values.append(match.group(1))
            else:
                malformed_key = True
    avd_name = safe_text(config_path.parent.name.removesuffix(".avd"), DEVICE_RE, 80)
    if malformed_key:
        return _avd_result("malformed", avd_name=avd_name, reason="image_sysdir_malformed")
    if len(values) != 1:
        status = "ambiguous" if len(values) > 1 else "malformed"
        reason = "multiple_config_values" if len(values) > 1 else "image_sysdir_missing"
        observation = sanitize_avd_image("\n".join(values)) if values else _avd_result(status, reason=reason)
        observation["avd_name"] = avd_name
        if len(values) > 1 and observation["reason"] != "conflicting_config_targets":
            observation["status"] = "ambiguous"
            observation["target"] = "unknown"
            observation["reason"] = "multiple_config_values"
        return observation
    observation = sanitize_avd_image(values[0])
    observation["avd_name"] = avd_name
    return observation


def capture(target, apk_path, output):
    try:
        digest = hashlib.sha256(Path(apk_path).read_bytes()).hexdigest()
    except OSError:
        digest = "unknown"
    sdk_root = os.environ.get("ANDROID_SDK_ROOT") or os.environ.get("ANDROID_HOME") or ""
    installed, revision, license_id, license_accepted = sdk_metadata(target, sdk_root)
    package_service = wait_for_package_service()
    props = {}
    for key, prop in (
        ("api", "ro.build.version.sdk"),
        ("abi", "ro.product.cpu.abi"),
        ("device", "ro.product.device"),
        ("build", "ro.build.fingerprint"),
        ("boot_completed", "sys.boot_completed"),
    ):
        props[key] = run_adb("shell", "getprop", prop)
    features = run_adb("shell", "pm", "list", "features")
    if package_service["status"] == "ready":
        home = run_adb(
            "shell", "cmd", "package", "query-activities", "--brief", "--components",
            "-a", "android.intent.action.MAIN", "-c", "android.intent.category.HOME",
        )
        leanback = run_adb(
            "shell", "cmd", "package", "query-activities", "--brief", "--components",
            "-a", "android.intent.action.MAIN", "-c", "android.intent.category.LEANBACK_LAUNCHER",
        )
    else:
        home = {"status": "unknown", "stdout": ""}
        leanback = {"status": "unknown", "stdout": ""}
    report = sanitize_observations(
        target=target,
        commit=os.environ.get("GITHUB_SHA", "unknown"),
        apk_sha256=digest,
        props=props,
        features=features,
        home=home,
        leanback=leanback,
        package_service=package_service,
        avd_image=read_avd_image(),
        sdk_package_present=installed,
        sdk_package_version=revision,
        sdk_license_id=license_id,
        sdk_license_accepted=license_accepted,
    )
    destination = Path(output)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, sort_keys=True))
    return 0 if report["essential_prerequisites_status"] == "PASS" else 1


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--parse", action="store_true")
    parser.add_argument("command", nargs="?", choices=("capture",))
    parser.add_argument("--target")
    parser.add_argument("--apk")
    parser.add_argument("--output")
    args = parser.parse_args()
    if args.command == "capture" and not args.parse and args.target and args.apk and args.output:
        return capture(args.target, args.apk, args.output)
    if not args.parse:
        parser.error("use capture --target TARGET --apk APK --output PATH, or --parse")
    try:
        fixture = json.load(sys.stdin)
        report = sanitize_observations(**fixture)
    except (ValueError, TypeError, json.JSONDecodeError):
        print("invalid_fixture", file=sys.stderr)
        return 2
    print(json.dumps(report, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
