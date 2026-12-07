import importlib.util
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "tv-emulator-environment.py"
FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "tv-emulator-environment-fixtures.json"
with FIXTURES.open(encoding="utf-8") as stream:
    fixtures = json.load(stream)
SPEC = importlib.util.spec_from_file_location("tv_emulator_environment", SCRIPT)
environment = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(environment)


class SequenceCommand:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0

    def __call__(self, *_args, **_kwargs):
        self.calls += 1
        response = self.responses.pop(0)
        if isinstance(response, BaseException):
            raise response
        return response


class TvEmulatorEnvironmentTests(unittest.TestCase):
    def test_package_service_readiness_retries_transient_transport_failure_with_a_bound(self):
        command = SequenceCommand([
            {"status": "transport_failure", "stdout": ""},
            {"status": "success", "stdout": "package:/system/framework/framework-res.apk\n"},
        ])
        sleeps = []
        result = environment.wait_for_package_service(command, sleeps.append, attempts=4, interval=1)
        self.assertEqual(result, {
            "status": "ready",
            "polls_used": 2,
            "poll_limit": 4,
            "poll_statuses": ["transport_failure", "success"],
        })
        self.assertEqual(command.calls, 2)
        self.assertEqual(sleeps, [1])

    def test_package_service_failure_stops_at_the_configured_poll_limit(self):
        command = SequenceCommand([{"status": "timeout", "stdout": ""}] * 4)
        sleeps = []
        result = environment.wait_for_package_service(command, sleeps.append, attempts=4, interval=1)
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["polls_used"], 4)
        self.assertEqual(result["poll_statuses"], ["timeout"] * 4)
        self.assertEqual(command.calls, 4)
        self.assertEqual(len(sleeps), 3)

    def test_adb_outcomes_keep_command_transport_timeout_and_truncation_distinct(self):
        self.assertEqual(environment.run_adb("shell", runner=lambda *_a, **_k: (_ for _ in ()).throw(FileNotFoundError()))["status"], "command_unavailable")
        self.assertEqual(environment.run_adb("shell", runner=lambda *_a, **_k: (_ for _ in ()).throw(subprocess.TimeoutExpired("adb", 1)))["status"], "timeout")

        transport = environment.run_adb(
            "shell", runner=lambda *_a, **_k: SimpleNamespace(returncode=1, stdout="", stderr="adb: device offline"),
        )
        generic_failure = environment.run_adb(
            "shell", runner=lambda *_a, **_k: SimpleNamespace(returncode=1, stdout="", stderr="invalid package command"),
        )
        truncated = environment.run_adb(
            "shell", runner=lambda *_a, **_k: SimpleNamespace(returncode=0, stdout="x" * (environment.MAX_COMMAND_OUTPUT_CHARS + 1), stderr=""),
        )
        self.assertEqual(transport["status"], "transport_failure")
        self.assertEqual(generic_failure["status"], "command_failed")
        self.assertEqual(truncated["status"], "output_truncated")

    def test_sdk_metadata_accepts_a_major_only_revision(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            package = root / "system-images/android-36/google-tv/x86_64"
            package.mkdir(parents=True)
            (package / "package.xml").write_text(
                '<sdk-repository><localPackage path="system-images;android-36;google-tv;x86_64">'
                '<revision><major>36</major></revision><uses-license ref="android-sdk-license"/>'
                '</localPackage></sdk-repository>',
                encoding="utf-8",
            )
            license_path = root / "licenses/android-sdk-license"
            license_path.parent.mkdir(parents=True)
            license_path.write_text("accepted\n", encoding="utf-8")
            result = environment.sdk_metadata("google-tv", root)
        self.assertEqual(result, (True, "36", "android-sdk-license", True))
        revisions = fixtures["sdk_revisions"]
        self.assertEqual(environment.parse_revision(revisions["major_only"]), "36")
        self.assertEqual(environment.parse_revision(revisions["major_and_minor"]), "36.2")
        self.assertEqual(environment.parse_revision(revisions["full"]), "36.2.1")
        self.assertEqual(environment.parse_revision(revisions["invalid_missing_major"]), "unknown")
        self.assertEqual(environment.parse_revision(revisions["invalid_micro_without_minor"]), "unknown")

    def test_sanitizer_keeps_malformed_fixture_shapes_safe_and_reports_avd_identity(self):
        fixture = fixtures["valid_google_tv"]
        receipt = environment.sanitize_observations(**fixture)
        self.assertEqual(receipt["avd_name"], "test")
        malformed_avd = environment.sanitize_avd_image({"status": [], "target": [], "avd_name": "safe"})
        self.assertEqual(malformed_avd, {
            "status": "unavailable", "target": "unknown", "avd_name": "safe",
            "reason": "invalid_fixture_status", "target_candidates": [],
        })
        self.assertEqual(receipt["runtime_image_identity_status"], "yes")
        self.assertEqual(receipt["runtime_fingerprint_product"], "sdk_google_atv64_amati_x86_64")
        self.assertEqual(receipt["runtime_boot_completed"], "yes")
        self.assertEqual(receipt["image_identity_status"], "verified")
        self.assertEqual(receipt["launcher_qualification_status"], "INCOMPLETE")

    def test_avd_config_reports_image_target_and_ambiguous_configs(self):
        with tempfile.TemporaryDirectory() as temporary:
            avd_home = Path(temporary)
            config = avd_home / "test.avd/config.ini"
            config.parent.mkdir()
            config.write_text("image.sysdir.1=system-images/android-36/android-tv/x86_64/\n", encoding="utf-8")
            with patch.dict("os.environ", {"ANDROID_AVD_HOME": str(avd_home)}):
                self.assertEqual(environment.read_avd_image(), {
                    "status": "resolved", "target": "android-tv", "avd_name": "test",
                    "reason": "parsed", "target_candidates": ["android-tv"],
                })
                second = avd_home / "other.avd/config.ini"
                second.parent.mkdir()
                second.write_text("image.sysdir.1=system-images/android-36/google-tv/x86_64/\n", encoding="utf-8")
                ambiguous = environment.read_avd_image()
                self.assertEqual(ambiguous["status"], "ambiguous")
                self.assertEqual(ambiguous["reason"], "multiple_avd_configs")

    def test_avd_config_parses_whitespace_crlf_absolute_paths_and_sanitizes_failures(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            config = home / "test.avd/config.ini"
            config.parent.mkdir()
            config.write_bytes(
                b"# generated\r\n  image.sysdir.1  =  /opt/android-sdk/system-images/android-36/google-tv/x86_64/  \r\n"
            )
            with patch.dict("os.environ", {"ANDROID_AVD_HOME": str(home), "TV_AVD_NAME": "test"}):
                parsed = environment.read_avd_image()
            self.assertEqual(parsed["status"], "resolved")
            self.assertEqual(parsed["target"], "google-tv")
            self.assertEqual(parsed["reason"], "parsed")

            config.write_text("image.sysdir.1 = /private/path/to/unrecognized-image\n", encoding="utf-8")
            with patch.dict("os.environ", {"ANDROID_AVD_HOME": str(home), "TV_AVD_NAME": "test"}):
                malformed = environment.read_avd_image()
            self.assertEqual(malformed["status"], "malformed")
            self.assertEqual(malformed["reason"], "unknown_system_image_path")
            self.assertNotIn("private", json.dumps(malformed))

            config.write_text(
                "image.sysdir.1=system-images/android-36/android-tv/x86_64\n"
                "image.sysdir.1 = system-images/android-36/google-tv/x86_64\n",
                encoding="utf-8",
            )
            with patch.dict("os.environ", {"ANDROID_AVD_HOME": str(home), "TV_AVD_NAME": "test"}):
                conflict = environment.read_avd_image()
            self.assertEqual(conflict["status"], "ambiguous")
            self.assertEqual(conflict["reason"], "conflicting_config_targets")
            self.assertEqual(conflict["target_candidates"], ["android-tv", "google-tv"])

    def test_exact_runtime_identity_allows_diagnostics_when_avd_config_is_unavailable(self):
        for target in ("android-tv", "google-tv"):
            with self.subTest(target=target):
                fixture = fixtures["runtime_verified_without_avd_config"][target]
                with patch.dict("os.environ", {"TV_EXPECTED_APK_SHA256": fixture["apk_sha256"]}):
                    receipt = environment.sanitize_observations(**fixture)
                self.assertEqual(receipt["avd_image_status"], "unavailable")
                self.assertEqual(receipt["avd_image_reason"], "config_not_found")
                self.assertEqual(receipt["avd_image_target"], "unknown")
                self.assertEqual(receipt["runtime_image_identity_status"], "yes")
                self.assertEqual(receipt["image_identity_status"], "verified")
                self.assertEqual(receipt["essential_prerequisites_status"], "PASS")
                self.assertTrue(receipt["diagnostics_allowed"])
                self.assertEqual(receipt["launcher_qualification_status"], "INCOMPLETE")

    def test_previous_comparison_receipts_replay_without_inventing_missing_boot_evidence(self):
        for target, receipt in fixtures["previous_comparison_actual_sanitized_receipts"].items():
            with self.subTest(target=target):
                fingerprint_status, fingerprint_target = environment.fingerprint_product_identity(
                    receipt["build_fingerprint"], receipt["device"],
                )
                self.assertEqual(fingerprint_status, "yes")
                self.assertEqual(fingerprint_target, target)
                runtime = environment.runtime_image_identity(
                    target=target,
                    api=receipt["api"],
                    abi=receipt["abi"],
                    device=receipt["device"],
                    fingerprint=receipt["build_fingerprint"],
                    boot_completed=receipt.get("runtime_boot_completed", "unknown"),
                    leanback_feature=receipt["leanback_feature"],
                    sdk_installed=receipt["sdk_package_installed"],
                    license_ok=receipt["sdk_license_accepted"],
                    package_service_status=receipt["package_service"]["status"],
                )
                self.assertEqual(receipt["avd_image_target"], "unknown")
                self.assertEqual(receipt["workflow_build_apk_match"], "yes")
                self.assertEqual(receipt["launcher_qualification_status"], "INCOMPLETE")
                self.assertEqual(runtime["status"], "unknown")
                self.assertEqual(runtime["support_checks"]["boot_completed"], "unknown")

    def test_wrong_fingerprint_or_explicit_avd_target_fails_closed(self):
        fixture = fixtures["runtime_verified_without_avd_config"]["google-tv"]
        with patch.dict("os.environ", {"TV_EXPECTED_APK_SHA256": fixture["apk_sha256"]}):
            wrong_fingerprint = environment.sanitize_observations(
                **{**fixture, "props": {**fixture["props"], "build": fixtures["valid_android_tv"]["props"]["build"]}},
            )
            wrong_avd = environment.sanitize_observations(
                **{**fixture, "avd_image": {"status": "resolved", "target": "android-tv", "avd_name": "test"}},
            )
        self.assertEqual(wrong_fingerprint["runtime_image_identity_status"], "no")
        self.assertEqual(wrong_fingerprint["image_identity_status"], "contradictory")
        self.assertEqual(wrong_fingerprint["diagnostics_allowed"], False)
        self.assertEqual(wrong_avd["avd_image_target"], "android-tv")
        self.assertEqual(wrong_avd["image_identity_status"], "contradictory")
        self.assertEqual(wrong_avd["diagnostics_allowed"], False)

        not_booted = environment.sanitize_observations(
            **{**fixture, "props": {**fixture["props"], "boot_completed": {"status": "success", "stdout": "0\n"}}},
        )
        unavailable_boot = environment.sanitize_observations(
            **{**fixture, "props": {**fixture["props"], "boot_completed": {"status": "timeout", "stdout": ""}}},
        )
        self.assertEqual(not_booted["runtime_image_identity_status"], "no")
        self.assertEqual(not_booted["diagnostics_allowed"], False)
        self.assertEqual(unavailable_boot["runtime_image_identity_status"], "unknown")
        self.assertEqual(unavailable_boot["diagnostics_allowed"], False)


if __name__ == "__main__":
    unittest.main()
