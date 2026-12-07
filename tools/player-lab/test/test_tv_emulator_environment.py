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
        self.assertEqual(malformed_avd, {"status": "unavailable", "target": "unknown", "avd_name": "safe"})

    def test_avd_config_reports_image_target_and_ambiguous_configs(self):
        with tempfile.TemporaryDirectory() as temporary:
            avd_home = Path(temporary)
            config = avd_home / "test.avd/config.ini"
            config.parent.mkdir()
            config.write_text("image.sysdir.1=system-images/android-36/android-tv/x86_64/\n", encoding="utf-8")
            with patch.dict("os.environ", {"ANDROID_AVD_HOME": str(avd_home)}):
                self.assertEqual(environment.read_avd_image(), {
                    "status": "resolved", "target": "android-tv", "avd_name": "test",
                })
                second = avd_home / "other.avd/config.ini"
                second.parent.mkdir()
                second.write_text("image.sysdir.1=system-images/android-36/google-tv/x86_64/\n", encoding="utf-8")
                self.assertEqual(environment.read_avd_image()["status"], "ambiguous")


if __name__ == "__main__":
    unittest.main()
