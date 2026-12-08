import hashlib
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "tv-live-directory-sweep.py"
SPEC = importlib.util.spec_from_file_location("tv_live_directory_sweep", SCRIPT)
sweep = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(sweep)


class LiveDirectorySweepTests(unittest.TestCase):
    def setUp(self):
        self.channel = sweep.load_catalog()["channels"][-1]
        self.start = "1796720000.000"
        self.log = "\n".join([
            f"{self.start} 100 200 I KfMkIIGV:GvNav: page start tabId=tab-a url={self.channel['catalogRoute']}",
            "1796720001.000 100 200 I KfMkIIGV:GvExt: media observer message tabId=tab-a type=media-evidence phase=load pageUrl=https://player.example/redacted candidateCount=1 source=listener",
            "1796720002.000 100 200 I KfMkIIGV:GvBrowserMedia: browser media session activated tabId=tab-a",
            "1796720002.100 100 200 I KfMkIIGV:GvBrowserMedia: browser media play tabId=tab-a",
            "1796720003.000 100 200 D KfMkIIGV:GvBrowserMedia: browser media position tabId=tab-a position=10.0 duration=500.0 rate=1.0",
            "1796720005.000 100 200 D KfMkIIGV:GvBrowserMedia: browser media position tabId=tab-a position=12.0 duration=500.0 rate=1.0",
            f"1796720006.000 100 200 I KfMkIIGV:GvNav: page stop tabId=tab-a success=true url={self.channel['catalogRoute']}",
        ])

    def test_sanitized_route_player_and_progression_observation_is_tab_bound(self):
        result = sweep.parse_observation(self.log, self.channel, "complete")
        self.assertEqual(result["navigation_status"], "completed")
        self.assertEqual(result["route_event_association"], "associated")
        self.assertEqual(result["candidate_signal"], "observed")
        self.assertEqual(result["media_time_progression"], "observed")
        self.assertEqual(result["page_start_to_confirmed_progression_ms"], 5000.0)
        self.assertEqual(result["browser_media_session_events"], ["browser media session activated", "browser media play"])
        self.assertNotIn("player.example", json.dumps(result))
        self.assertNotIn("500.0", json.dumps(result))
        self.assertEqual(result["physical_bravia_acceptance"], "not_tested")

    def test_other_tab_player_events_do_not_count_for_route(self):
        lines = []
        for line in self.log.splitlines():
            if ":GvExt:" in line or ":GvBrowserMedia:" in line:
                line = line.replace("tabId=tab-a", "tabId=tab-other")
            lines.append(line)
        text = "\n".join(lines)
        result = sweep.parse_observation(text, self.channel, "complete")
        self.assertEqual(result["candidate_signal"], "not_observed_within_window")
        self.assertEqual(result["media_time_progression"], "not_observed_within_window")

    def test_incomplete_or_truncated_capture_keeps_missing_evidence_unknown(self):
        for status in ("incomplete", "truncated"):
            with self.subTest(status=status):
                result = sweep.parse_observation(self.log, self.channel, status)
                self.assertEqual(result["navigation_status"], "unknown")
                self.assertEqual(result["candidate_signal"], "unknown")
                self.assertEqual(result["media_time_progression"], "unknown")

    def test_missing_route_is_not_inferred_from_media_activity_in_same_process(self):
        unrelated = self.log.replace(self.channel["catalogRoute"], "https://kulchaflo.com/channels/another-channel/")
        result = sweep.parse_observation(unrelated, self.channel, "complete")
        self.assertEqual(result["route_event_association"], "not_observed")
        self.assertEqual(result["candidate_signal"], "unknown")
        self.assertEqual(result["media_time_progression"], "unknown")

    def test_all_routes_attempt_in_one_install_with_a_mocked_android_flow(self):
        catalog = sweep.load_catalog()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            apk = root / "universal.apk"
            apk.write_bytes(b"same universal apk")
            digest = hashlib.sha256(apk.read_bytes()).hexdigest()
            output = root / "out"
            current_id = [None]
            process_calls = [0]
            route_log = lambda item: "\n".join([
                f"1796720000.000 100 200 I KfMkIIGV:GvNav: page start tabId=tab-a url={item['catalogRoute']}",
                f"1796720002.000 100 200 I KfMkIIGV:GvNav: page stop tabId=tab-a success=true url={item['catalogRoute']}",
            ])

            def fake_runner(args, timeout=8, max_bytes=sweep.MAX_LOG_BYTES):
                if "tv-emulator-environment.py" in " ".join(map(str, args)):
                    output_json = Path(args[args.index("--output") + 1])
                    output_json.write_text(json.dumps({
                        "essential_prerequisites_status": "PASS",
                        "workflow_build_apk_match": "yes",
                        "image_identity_status": "PASS",
                        "runtime_image_identity_status": "PASS",
                        "api": "36", "abi": "x86_64", "leanback_feature": "yes",
                        "sdk_package_id": "system-images;android-36;android-tv;x86_64",
                        "build_fingerprint": "verified",
                        "launcher_qualification_status": "INCOMPLETE",
                    }), encoding="utf-8")
                    return {"status": "success", "stdout": "{}"}
                if args[:2] == ["adb", "install"]:
                    return {"status": "success", "stdout": ""}
                if args[:3] == ["adb", "shell", "am"] and "force-stop" in args:
                    return {"status": "success", "stdout": ""}
                if args[:2] == ["adb", "logcat"] and "-c" in args:
                    return {"status": "success", "stdout": ""}
                if "am" in args and "start" in args:
                    route = args[args.index("url") + 1]
                    current_id[0] = next(item for item in catalog["channels"] if item["catalogRoute"] == route)
                    return {"status": "success", "stdout": ""}
                if args[:2] == ["adb", "logcat"] and "-d" in args:
                    return {"status": "success", "stdout": route_log(current_id[0])}
                raise AssertionError(f"unexpected command: {args}")

            def process_probe(*_args, **_kwargs):
                call = process_calls[0]
                process_calls[0] += 1
                state = "absent" if call < 2 else "running"
                return {"state": state, "pid": None if state == "absent" else "123", "diagnostic_status": "success"}

            with patch.object(sweep, "devices_ready", return_value={"status": "success", "device_count": 1}), \
                 patch.object(sweep, "app_pid", side_effect=process_probe), \
                 patch.object(sweep, "bounded_screenshot", return_value={"status": "not_requested", "file": None}):
                receipt = sweep.execute(apk, output, digest, capture_screenshots=False,
                                        observe_seconds=1, total_budget=1500,
                                        sleeper=lambda _delay: None, runner=fake_runner)

            self.assertEqual(receipt["harness_status"], "PASS")
            self.assertEqual(receipt["attempted_channel_count"], 71)
            self.assertEqual(receipt["environment"]["launcher_qualification_status"], "INCOMPLETE")
            self.assertEqual(receipt["cold_process_baseline"]["status"], "confirmed_absent")
            self.assertEqual(receipt["cold_process_baseline"]["browser_profile_data_cleared"], False)
            self.assertEqual(receipt["channels"][0]["observation_phase"], "cold_process_launch")
            self.assertEqual(receipt["channels"][0]["channel_switching"], "first_route_after_cold_process_baseline")
            self.assertEqual(receipt["channels"][1]["channel_switching"], "app_intent_route_request_only")
            self.assertEqual(receipt["channels"][1]["observation_phase"], "warm_navigation_same_process")
            self.assertTrue(all(row["navigation_status"] == "completed" for row in receipt["channels"]))
            self.assertTrue(all(row["remote_navigation"] == "not_tested" for row in receipt["channels"]))
            self.assertFalse(receipt["test_actions"]["synthetic_remote_input"])

    def test_apk_mismatch_stops_before_environment_or_install(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            apk = root / "universal.apk"
            apk.write_bytes(b"wrong apk")
            receipt = sweep.execute(apk, root / "out", "0" * 64, capture_screenshots=False,
                                    observe_seconds=1, sleeper=lambda _delay: None,
                                    runner=lambda *_args, **_kwargs: self.fail("must stop before ADB"))
            self.assertEqual(receipt["harness_status"], "FAIL")
            self.assertEqual(receipt["failure_stage"], "apk_identity")
            self.assertEqual(receipt["attempted_channel_count"], 0)

    def test_overall_observation_budget_stops_before_starting_the_next_route(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            apk = root / "universal.apk"
            apk.write_bytes(b"same universal apk")
            digest = hashlib.sha256(apk.read_bytes()).hexdigest()
            output = root / "out"
            clock = [0.0]
            navigation_requests = []

            def fake_runner(args, timeout=8, max_bytes=sweep.MAX_LOG_BYTES):
                if "tv-emulator-environment.py" in " ".join(map(str, args)):
                    output_json = Path(args[args.index("--output") + 1])
                    output_json.write_text(json.dumps({
                        "essential_prerequisites_status": "PASS",
                        "workflow_build_apk_match": "yes",
                    }), encoding="utf-8")
                    return {"status": "success", "stdout": "{}"}
                if args[:2] == ["adb", "install"]:
                    return {"status": "success", "stdout": ""}
                if args[:3] == ["adb", "shell", "am"] and "force-stop" in args:
                    return {"status": "success", "stdout": ""}
                if args[:2] == ["adb", "logcat"] and "-c" in args:
                    return {"status": "success", "stdout": ""}
                if "am" in args and "start" in args:
                    navigation_requests.append(args[args.index("url") + 1])
                    return {"status": "success", "stdout": ""}
                raise AssertionError(f"unexpected command: {args}")

            def sleep_and_advance(seconds):
                clock[0] += seconds

            with patch.object(sweep, "devices_ready", return_value={"status": "success", "device_count": 1}), \
                 patch.object(sweep, "app_pid", return_value={"state": "absent", "pid": None, "diagnostic_status": "success"}), \
                 patch.object(sweep.time, "monotonic", side_effect=lambda: clock[0]):
                receipt = sweep.execute(apk, output, digest, capture_screenshots=False,
                                        observe_seconds=15, total_budget=1,
                                        sleeper=sleep_and_advance, runner=fake_runner)

            self.assertEqual(receipt["harness_status"], "INCOMPLETE")
            self.assertEqual(receipt["attempted_channel_count"], 1)
            self.assertEqual(navigation_requests, [sweep.load_catalog()["channels"][0]["catalogRoute"]])
            self.assertEqual(receipt["channel_sweep_duration_seconds"], 1.0)
            self.assertFalse(receipt["overall_observation_budget_exceeded"])


if __name__ == "__main__":
    unittest.main()
