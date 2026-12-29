import hashlib
import importlib.util
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "tv-live-directory-sweep.py"
SPEC = importlib.util.spec_from_file_location("tv_live_directory_sweep", SCRIPT)
sweep = importlib.util.module_from_spec(SPEC)
with patch.object(sys, "path", [str(SCRIPT.parent), *sys.path]):
    SPEC.loader.exec_module(sweep)


class LiveDirectorySweepTests(unittest.TestCase):
    def setUp(self):
        self.channel = sweep.load_catalog()["channels"][-1]
        self.start = "1796720000.000"
        self.route_start = f"{self.start} 100 200 I KfMkIIGV:GvNav: page start tabId=tab-a url={self.channel['catalogRoute']}"
        self.log = "\n".join([
            self.route_start,
            "1796720001.000 100 200 I KfMkIIGV:GvExt: media observer message tabId=tab-a type=media-evidence phase=load pageUrl=https://player.example/redacted candidateCount=1 source=listener",
            "1796720002.000 100 200 I KfMkIIGV:GvBrowserMedia: browser media session activated tabId=tab-a",
            "1796720002.100 100 200 I KfMkIIGV:GvBrowserMedia: browser media play tabId=tab-a",
            "1796720003.000 100 200 D KfMkIIGV:GvBrowserMedia: browser media position tabId=tab-a position=10.0 duration=500.0 rate=1.0",
            "1796720005.000 100 200 D KfMkIIGV:GvBrowserMedia: browser media position tabId=tab-a position=12.0 duration=500.0 rate=1.0",
            f"1796720006.000 100 200 I KfMkIIGV:GvNav: page stop tabId=tab-a success=true url={self.channel['catalogRoute']}",
        ])

    def parse(self, text=None, *, capture="complete", window="complete", continuity="cold_process_launched", pid="100"):
        return sweep.parse_observation(text if text is not None else self.log, self.channel, capture,
                                       observation_window_status=window,
                                       process_continuity=continuity, expected_pid=pid)

    def test_route_player_and_position_progression_are_bound_to_pid_and_tab(self):
        result = self.parse()
        self.assertEqual(result["navigation_status"], "completed")
        self.assertEqual(result["route_event_association"], "associated")
        self.assertEqual(result["telemetry_attribution_status"], "associated")
        self.assertEqual(result["candidate_signal"], "observed")
        self.assertEqual(result["media_time_progression"], "observed")
        self.assertEqual(result["page_start_to_confirmed_progression_ms"], 5000.0)
        self.assertEqual(result["browser_media_session_events"], ["browser media session activated", "browser media play"])
        self.assertNotIn("player.example", json.dumps(result))
        self.assertNotIn("500.0", json.dumps(result))
        self.assertEqual(result["physical_bravia_acceptance"], "not_tested")

    def test_first_route_start_without_epoch_timestamp_is_unknown(self):
        text = self.log.replace(self.route_start, self.route_start.split(" ", 1)[1])
        result = self.parse(text)
        self.assertEqual(result["route_event_association"], "unknown")
        self.assertEqual(result["navigation_status"], "unknown")
        self.assertEqual(result["telemetry_attribution_status"], "unknown")
        self.assertEqual(result["media_time_progression"], "unknown")

    def test_unknown_or_missing_route_tab_id_is_not_associated(self):
        for replacement in ("tabId=unknown", "without-tab-id"):
            with self.subTest(replacement=replacement):
                route = self.route_start.replace("tabId=tab-a", replacement)
                text = self.log.replace(self.route_start, route)
                result = self.parse(text)
                self.assertEqual(result["route_event_association"], "unknown")
                self.assertEqual(result["telemetry_attribution_status"], "unknown")
                self.assertEqual(result["media_time_progression"], "unknown")

    def test_route_start_failure_receipt_explains_missing_fields_without_route_or_id_data(self):
        first = self.route_start.replace("tabId=tab-a", "tabId=unknown")
        second = self.route_start.replace(self.start, "1796720001.000")
        text = "\n".join([first, second])
        result = self.parse(text)
        self.assertEqual(result["route_event_association"], "unknown")
        self.assertEqual(result["route_start_boundary_events"], [
            {"ordinal": 1, "timestamp": "available", "process": "available",
             "tab": "missing", "route": "requested"},
            {"ordinal": 2, "timestamp": "available", "process": "available",
             "tab": "available", "route": "requested"},
        ])
        self.assertEqual(result["route_start_boundary_events_omitted_count"], 0)
        rendered = json.dumps(result)
        self.assertNotIn("tab-a", rendered)
        self.assertNotIn(self.channel["catalogRoute"], rendered)

        missing_route = self.route_start.removesuffix(f" url={self.channel['catalogRoute']}")
        text = "\n".join([missing_route, second])
        result = self.parse(text)
        self.assertEqual(result["route_start_boundary_events"][0]["route"], "unavailable")
        self.assertEqual(result["route_start_boundary_events"][1]["route"], "requested")

    def test_unclassified_first_page_start_is_not_promoted_by_later_requested_start(self):
        initial = self.route_start.replace(
            f"url={self.channel['catalogRoute']}", "url=about:blank")
        later = self.route_start.replace(self.start, "1796720001.000")
        result = self.parse("\n".join([initial, later]))
        self.assertEqual(result["route_start_events_observed"], 2)
        self.assertEqual(result["route_event_association"], "unknown")
        self.assertEqual(result["route_event_association_reason"], "route_start_route_identity_unavailable")
        self.assertEqual(result["navigation_status"], "unknown")
        self.assertEqual(result["route_transition_status"],
                         "unclassified_initial_start_then_requested_route_start")
        self.assertEqual(result["media_time_progression"], "unknown")

    def test_tab_is_registered_before_open_or_delegate_configuration(self):
        source = (sweep.ROOT / "app-gv/src/main/java/com/kulchaflo/tv/mk2/gv/tabs/GvTabController.kt").read_text()
        create = source.split("fun createTab(", 1)[1].split("fun createUnopenedTab(", 1)[0]
        self.assertLess(create.index("tabs += tab"), create.index("session.open(runtime)"))
        self.assertLess(create.index("tabs += tab"), create.index("sessionInitializer(tab)"))
        self.assertLess(create.index("sessionInitializer(tab)"), create.index("session.loadUri(initialUrl)"))

    def test_mobile_flavor_is_additive_arm64_launcher_without_touch_requirement(self):
        gradle = (sweep.ROOT / "app-gv/build.gradle.kts").read_text()
        manifest = (sweep.ROOT / "app-gv/src/mobile/AndroidManifest.xml").read_text()
        base_manifest = (sweep.ROOT / "app-gv/src/main/AndroidManifest.xml").read_text()
        self.assertIn('create("mobile")', gradle)
        self.assertIn('abiFilters += "arm64-v8a"', gradle)
        self.assertIn('android:required="false"', manifest)
        self.assertIn("android.intent.category.LAUNCHER", manifest)
        self.assertIn('android:name="android.hardware.touchscreen"', base_manifest)
        self.assertIn('android:required="false"', base_manifest)
        self.assertIn("149.0.20260403140140", gradle)
        self.assertIn('signingConfig = signingConfigs.getByName("debug")', gradle)
        self.assertIn('android:screenOrientation="landscape"', base_manifest)

    def test_wrong_pid_or_lost_process_continuity_invalidates_telemetry(self):
        for continuity, pid in (("yes", "999"), ("no_or_changed", "100"), ("unknown", "100")):
            with self.subTest(continuity=continuity, pid=pid):
                result = self.parse(continuity=continuity, pid=pid)
                self.assertEqual(result["telemetry_attribution_status"], "unknown")
                self.assertEqual(result["navigation_status"], "unknown")
                self.assertEqual(result["candidate_signal"], "unknown")
                self.assertEqual(result["media_time_progression"], "unknown")

    def test_other_tab_telemetry_cannot_fill_the_requested_route(self):
        lines = [line.replace("tabId=tab-a", "tabId=tab-other")
                 if ":GvExt:" in line or ":GvBrowserMedia:" in line else line
                 for line in self.log.splitlines()]
        result = self.parse("\n".join(lines))
        self.assertEqual(result["telemetry_attribution_status"], "associated")
        self.assertEqual(result["candidate_signal"], "unknown_missing_candidate_telemetry")
        self.assertEqual(result["media_time_progression"], "unknown_missing_or_insufficient_position_telemetry")
        self.assertEqual(result["telemetry_presence_status"], "unknown")
        self.assertEqual(result["media_telemetry_presence_status"], "unknown")

    def test_missing_player_telemetry_is_unknown_not_a_failure_or_source_outage(self):
        text = "\n".join([self.route_start,
                          f"1796720006.000 100 200 I KfMkIIGV:GvNav: page stop tabId=tab-a success=true url={self.channel['catalogRoute']}"])
        result = self.parse(text)
        self.assertEqual(result["telemetry_presence_status"], "unknown")
        self.assertEqual(result["candidate_signal"], "unknown_missing_candidate_telemetry")
        self.assertEqual(result["media_time_progression"], "unknown_missing_or_insufficient_position_telemetry")
        self.assertEqual(result["source_availability_assessment"], "not_assessed_by_browser_media_telemetry")
        self.assertEqual(result["application_failure_assessment"], "not_classified_by_initial_triage")

    def test_position_increments_without_post_navigation_session_activation_are_not_fresh_progression(self):
        text = "\n".join([self.route_start,
                          "1796720001.000 100 200 D KfMkIIGV:GvBrowserMedia: browser media position tabId=tab-a position=10.0 duration=500.0 rate=1.0",
                          "1796720003.000 100 200 D KfMkIIGV:GvBrowserMedia: browser media position tabId=tab-a position=12.0 duration=500.0 rate=1.0"])
        result = self.parse(text)
        self.assertEqual(result["media_telemetry_presence_status"], "observed")
        self.assertEqual(result["media_session_activation_after_route"], "no")
        self.assertEqual(result["media_time_progression"], "unknown_no_media_session_activation_after_route")
        self.assertEqual(result["triage_interpretation"], "unknown_warm_or_stale_media_session_association")

    def test_failed_navigation_command_does_not_associate_a_stale_route_event(self):
        result = sweep.parse_observation(self.log, self.channel, "complete",
                                         observation_window_status="complete",
                                         process_continuity="cold_process_launched",
                                         expected_pid="100", route_command_status="command_failed")
        self.assertEqual(result["route_event_association"], "unknown")
        self.assertEqual(result["navigation_status"], "unknown")
        self.assertEqual(result["media_time_progression"], "unknown")

    def test_load_error_is_reported_without_guessing_source_or_app_fault(self):
        text = "\n".join([self.route_start,
                          f"1796720002.000 100 200 I KfMkIIGV:GvNav: load error tabId=tab-a uri={self.channel['catalogRoute']}"])
        result = self.parse(text)
        self.assertEqual(result["navigation_status"], "failed")
        self.assertEqual(result["source_availability_assessment"], "not_assessed_by_browser_media_telemetry")
        self.assertEqual(result["application_failure_assessment"], "not_classified_by_initial_triage")
        self.assertEqual(result["media_time_progression"], "unknown_missing_or_insufficient_position_telemetry")

    def test_short_fifteen_second_triage_does_not_call_a_channel_slow_or_failed(self):
        short = self.log.replace("position=12.0", "position=10.0")
        result = self.parse(short, window="short")
        self.assertEqual(result["measurement_status"], "short_window")
        self.assertEqual(result["route_transition_status"], "unknown")
        self.assertEqual(result["media_time_progression"], "unknown_short_triage_window")
        self.assertIn("triage_window_incomplete", result["triage_interpretation"])
        self.assertEqual(result["source_availability_assessment"], "not_assessed_by_browser_media_telemetry")
        self.assertEqual(result["application_failure_assessment"], "not_classified_by_initial_triage")

        positive = self.parse(self.log, window="short")
        self.assertEqual(positive["media_time_progression"], "observed")
        self.assertEqual(positive["measurement_status"], "short_window")

    def test_two_flat_position_samples_mean_only_no_progression_observed_in_window(self):
        text = self.log.replace("position=12.0", "position=10.0")
        result = self.parse(text)
        self.assertEqual(result["media_time_progression"], "not_observed_within_window")
        self.assertEqual(result["triage_interpretation"], "no_progression_signal_in_window_source_and_app_health_unclassified")

    def test_pre_route_media_sample_is_excluded_and_same_timestamp_boundary_is_unknown(self):
        stale = "1796719999.900 100 200 D KfMkIIGV:GvBrowserMedia: browser media position tabId=tab-a position=100.0 duration=500.0 rate=1.0"
        text = self.route_start + "\n" + stale + "\n" + "\n".join(self.log.splitlines()[1:])
        result = self.parse(text)
        self.assertEqual(result["pre_route_telemetry_excluded_count"], 1)
        self.assertEqual(result["media_time_progression"], "observed")

        equal = self.log.replace("1796720003.000", self.start)
        result = self.parse(equal)
        self.assertEqual(result["telemetry_attribution_status"], "unknown")
        self.assertEqual(result["media_time_progression"], "unknown")

    def test_repeated_same_route_page_start_is_not_proof_of_reload(self):
        repeated_start = f"1796720007.000 100 200 I KfMkIIGV:GvNav: page start tabId=tab-a url={self.channel['catalogRoute']}"
        result = self.parse(self.log + "\n" + repeated_start)
        self.assertEqual(result["route_transition_status"], "repeated_same_route_page_start")
        self.assertEqual(result["same_tab_route_reload_observed"], "unknown")
        self.assertEqual(result["telemetry_attribution_status"], "associated")
        self.assertEqual(result["media_time_progression"], "observed")
        self.assertEqual(result["measurement_status"], "measured_with_repeated_same_route_page_start")

    def test_progression_samples_cannot_be_paired_across_repeated_page_start(self):
        repeated_start = f"1796720007.000 100 200 I KfMkIIGV:GvNav: page start tabId=tab-a url={self.channel['catalogRoute']}"
        lines = [self.route_start,
                 "1796720000.500 100 200 I KfMkIIGV:GvBrowserMedia: browser media session activated tabId=tab-a",
                 "1796720001.000 100 200 D KfMkIIGV:GvBrowserMedia: browser media position tabId=tab-a position=10.0 duration=500.0 rate=1.0",
                 repeated_start,
                 "1796720008.000 100 200 D KfMkIIGV:GvBrowserMedia: browser media position tabId=tab-a position=11.0 duration=500.0 rate=1.0"]
        result = self.parse("\n".join(lines))
        self.assertEqual(result["route_event_association"], "associated")
        self.assertEqual(result["route_transition_status"], "repeated_same_route_page_start")
        self.assertEqual(result["media_time_progression"], "unknown_after_observation_boundary")
        self.assertEqual(result["session_bound_position_samples"], 1)
        self.assertIsNone(result["media_progression_page_start_epoch"])

    def test_new_activation_and_progression_are_attributed_to_later_same_route_start(self):
        repeated_start = f"1796720007.000 100 200 I KfMkIIGV:GvNav: page start tabId=tab-a url={self.channel['catalogRoute']}"
        lines = [self.route_start,
                 "1796720001.000 100 200 I KfMkIIGV:GvBrowserMedia: browser media session activated tabId=tab-a",
                 "1796720002.000 100 200 D KfMkIIGV:GvBrowserMedia: browser media position tabId=tab-a position=30.0 duration=500.0 rate=1.0",
                 repeated_start,
                 "1796720008.000 100 200 I KfMkIIGV:GvBrowserMedia: browser media session activated tabId=tab-a",
                 "1796720009.000 100 200 D KfMkIIGV:GvBrowserMedia: browser media position tabId=tab-a position=0.0 duration=500.0 rate=1.0",
                 "1796720011.000 100 200 D KfMkIIGV:GvBrowserMedia: browser media position tabId=tab-a position=2.0 duration=500.0 rate=1.0"]
        result = self.parse("\n".join(lines))
        self.assertEqual(result["media_time_progression"], "observed")
        self.assertEqual(result["media_progression_page_start_epoch"], 1796720007.0)
        self.assertEqual(result["page_start_to_confirmed_progression_ms"], 4000.0)
        self.assertEqual(result["same_tab_route_reload_observed"], "unknown")

    def test_different_pid_start_is_not_reported_as_same_process_reload(self):
        later = f"1796720007.000 999 200 I KfMkIIGV:GvNav: page start tabId=tab-a url={self.channel['catalogRoute']}"
        result = self.parse(self.log + "\n" + later)
        self.assertEqual(result["route_transition_status"], "different_process_route_start")
        self.assertEqual(result["same_tab_route_reload_observed"], "unknown")
        self.assertEqual(result["telemetry_attribution_status"], "unknown")

    def test_route_association_reports_process_boundary_reason(self):
        unknown_process = self.parse(self.log, continuity="unknown")
        self.assertEqual(unknown_process["route_event_association"], "unknown")
        self.assertEqual(unknown_process["route_event_association_reason"], "process_continuity_unverified")
        self.assertEqual(unknown_process["process_continuity_status"], "unknown")
        wrong_pid = self.parse(self.log, pid="999")
        self.assertEqual(wrong_pid["route_event_association_reason"], "route_start_process_identity_mismatch")

    def test_same_tab_route_change_remains_unattributable(self):
        later = "1796720007.000 100 200 I KfMkIIGV:GvNav: page start tabId=tab-a url=https://kulchaflo.com/channels/another-channel/"
        result = self.parse(self.log + "\n" + later)
        self.assertEqual(result["route_transition_status"], "same_tab_route_change")
        self.assertEqual(result["same_tab_route_change_observed"], "yes")
        self.assertEqual(result["telemetry_attribution_status"], "unknown")
        self.assertEqual(result["media_time_progression"], "unknown")

    def test_malformed_or_non_monotonic_later_route_boundary_is_unknown(self):
        later_start = f"{self.start} 100 200 I KfMkIIGV:GvNav: page start tabId=tab-a url={self.channel['catalogRoute']}"
        result = self.parse(self.log + "\n" + later_start)
        self.assertEqual(result["route_transition_status"], "unknown")
        self.assertEqual(result["telemetry_attribution_status"], "unknown")

    def test_counter_reset_and_media_session_cycle_are_never_cross_paired(self):
        lines = [self.route_start,
                 "1796720000.500 100 200 I KfMkIIGV:GvBrowserMedia: browser media session activated tabId=tab-a",
                 "1796720001.000 100 200 D KfMkIIGV:GvBrowserMedia: browser media position tabId=tab-a position=10.0 duration=500.0 rate=1.0",
                 "1796720002.000 100 200 I KfMkIIGV:GvBrowserMedia: browser media session deactivated tabId=tab-a",
                 "1796720003.000 100 200 I KfMkIIGV:GvBrowserMedia: browser media session activated tabId=tab-a",
                 "1796720004.000 100 200 D KfMkIIGV:GvBrowserMedia: browser media position tabId=tab-a position=10.1 duration=500.0 rate=1.0"]
        result = self.parse("\n".join(lines))
        self.assertEqual(result["media_session_cycle"], "observed")
        self.assertEqual(result["media_time_progression"], "unknown_after_observation_boundary")

        reset = "\n".join([self.route_start,
                            "1796720000.500 100 200 I KfMkIIGV:GvBrowserMedia: browser media session activated tabId=tab-a",
                            "1796720001.000 100 200 D KfMkIIGV:GvBrowserMedia: browser media position tabId=tab-a position=10.0 duration=500.0 rate=1.0",
                            "1796720002.000 100 200 D KfMkIIGV:GvBrowserMedia: browser media position tabId=tab-a position=0.0 duration=500.0 rate=1.0",
                            "1796720004.000 100 200 D KfMkIIGV:GvBrowserMedia: browser media position tabId=tab-a position=0.1 duration=500.0 rate=1.0"])
        result = self.parse(reset)
        self.assertEqual(result["media_time_counter_reset"], "observed")
        self.assertEqual(result["media_time_progression"], "unknown_after_observation_boundary")

    def test_capture_command_and_kotlin_logger_formats_reach_parser(self):
        logger = (sweep.ROOT / "app-gv/src/main/java/com/kulchaflo/tv/mk2/gv/util/GvLogger.kt").read_text()
        activity = (sweep.ROOT / "app-gv/src/main/java/com/kulchaflo/tv/mk2/gv/app/GeckoBrowserActivity.kt").read_text()
        prefix = re.search(r'APP_TAG = "([^"]+)"', logger)[1]
        self.assertIn('Log.i("$APP_TAG:$tag", message)', logger)
        self.assertIn('GvLogger.i("GvNav", "page start tabId=${tab?.id ?: "unknown"} url=$url")', activity)
        self.assertIn('GvLogger.i("GvNav", "page stop tabId=${tab?.id ?: "unknown"} success=$success url=$pageUrl")', activity)
        log = self.log.replace("KfMkIIGV", prefix)
        foreign = log.replace(f"I {prefix}:", f"I OtherTag: {prefix}:")
        foreign = foreign.replace(f"D {prefix}:", f"D OtherTag: {prefix}:")
        with tempfile.TemporaryDirectory() as temporary:
            adb = Path(temporary) / "adb"
            adb.write_text(
                "#!/usr/bin/env python3\nimport os, sys\nfrom pathlib import Path\n"
                "expected = ['logcat', '-d', '-v', 'threadtime', '-v', 'epoch', '--pid', '100']\n"
                "if sys.argv[1:] != expected: sys.exit(2)\n"
                "sys.stdout.buffer.write(Path(os.environ['TV_CAPTURE_FIXTURE']).read_bytes())\n"
                "sys.exit(int(os.environ.get('TV_CAPTURE_EXIT', '0')))\n"
            )
            adb.chmod(0o755)
            for output, status, measured in (
                ("--------- beginning of main\n" + foreign + "\n" + log, "complete", "measured"),
                ("", "missing_app_telemetry", "incomplete"),
                ("--------- beginning of main\n", "missing_app_telemetry", "incomplete"),
                (foreign, "missing_app_telemetry", "incomplete"),
                (log.replace(" 100 200 ", " 101 200 "), "complete", "incomplete"),
                (log.replace(self.start + " ", "", 1), "complete", "incomplete"),
                (log.replace("tabId=tab-a url=", "tabId=unknown url=", 1), "complete", "incomplete"),
                ((log + "\n") * 500, "truncated", "incomplete"),
                ("noise\n" * 200000, "truncated", "incomplete"),
            ):
                with self.subTest(status=status, measured=measured), patch.dict(os.environ, {
                    "PATH": temporary + os.pathsep + os.environ["PATH"],
                }):
                    fixture = Path(temporary) / "fixture.txt"
                    fixture.write_text(output)
                    with patch.dict(os.environ, {"TV_CAPTURE_FIXTURE": str(fixture)}):
                        capture_status, captured = sweep.capture_observation("100", 3)
                    self.assertEqual(capture_status, status)
                    result = self.parse(captured, capture=capture_status)
                    self.assertEqual(result["measurement_status"], measured)
                    self.assertEqual(result["route_start_events_observed"], 1 if status == "complete" else 0)
                    self.assertEqual(result["media_time_progression"], "observed" if measured == "measured" else "unknown")
                    self.assertNotIn("player.example", json.dumps(result))

            fixture.write_text(log)
            first_unclassified = self.route_start.replace(
                f"url={self.channel['catalogRoute']}", "url=about:blank")
            later_requested = self.route_start.replace(self.start, "1796720001.000")
            fixture.write_text("\n".join([first_unclassified, later_requested]))
            with patch.dict(os.environ, {"PATH": temporary + os.pathsep + os.environ["PATH"],
                                        "TV_CAPTURE_FIXTURE": str(fixture)}):
                capture_status, captured = sweep.capture_observation("100", 3)
            result = self.parse(captured, capture=capture_status)
            self.assertEqual(result["route_event_association"], "unknown")
            self.assertEqual(result["route_event_association_reason"], "route_start_route_identity_unavailable")
            self.assertEqual(result["route_transition_status"],
                             "unclassified_initial_start_then_requested_route_start")

            fixture.write_text(log)
            with patch.dict(os.environ, {
                "PATH": temporary + os.pathsep + os.environ["PATH"],
                "TV_CAPTURE_FIXTURE": str(fixture), "TV_CAPTURE_EXIT": "1",
            }):
                self.assertEqual(sweep.capture_observation("100", 3), ("command_failed", ""))

    def test_incomplete_or_truncated_capture_is_unknown(self):
        for status in ("incomplete", "truncated"):
            with self.subTest(status=status):
                result = self.parse(capture=status)
                self.assertEqual(result["route_event_association"], "unknown")
                self.assertEqual(result["route_transition_status"], "unknown")
                self.assertEqual(result["candidate_signal"], "unknown")
                self.assertEqual(result["media_time_progression"], "unknown")

    def test_absent_route_marker_does_not_imply_no_reload_or_no_player_activity(self):
        result = self.parse("", capture="complete")
        self.assertEqual(result["route_event_association"], "not_observed")
        self.assertEqual(result["navigation_status"], "not_observed")
        self.assertEqual(result["route_transition_status"], "unknown")
        self.assertEqual(result["same_tab_route_reload_observed"], "unknown")
        self.assertEqual(result["media_time_progression"], "unknown")

        short = self.parse("", capture="complete", window="short")
        self.assertEqual(short["route_event_association"], "unknown")
        self.assertEqual(short["navigation_status"], "unknown")

    def test_requested_route_mismatch_is_not_reported_as_missing_or_success(self):
        other = self.log.replace(self.channel["catalogRoute"], "https://kulchaflo.com/channels/another-channel/")
        result = self.parse(other)
        self.assertEqual(result["route_event_association"], "requested_route_mismatch")
        self.assertEqual(result["navigation_status"], "requested_route_mismatch")
        self.assertEqual(result["media_time_progression"], "unknown")

    def run_mock_sweep(self, mode):
        catalog = sweep.load_catalog()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            apk = root / "universal.apk"
            apk.write_bytes(b"same universal apk")
            digest = hashlib.sha256(apk.read_bytes()).hexdigest()
            output = root / "out"
            current_channel = [None]
            attempted = []
            install_calls = []
            process_calls = [0]
            clock = [0.0]

            def route_log(item):
                if mode == "empty" or (mode == "partial" and item["id"] in {"telemicro-canal-5", "bizz-tv"}):
                    return "missing_app_telemetry", ""
                logs = [
                    f"1796720000.000 123 200 I KfMkIIGV:GvNav: page start tabId=tab-a url={item['catalogRoute']}",
                    "1796720001.000 123 200 I KfMkIIGV:GvExt: media observer message tabId=tab-a type=media-evidence phase=load pageUrl=https://player.example/redacted candidateCount=1 source=listener",
                    "1796720002.000 123 200 I KfMkIIGV:GvBrowserMedia: browser media session activated tabId=tab-a",
                    "1796720003.000 123 200 D KfMkIIGV:GvBrowserMedia: browser media position tabId=tab-a position=10.0 duration=500.0 rate=1.0",
                    "1796720005.000 123 200 D KfMkIIGV:GvBrowserMedia: browser media position tabId=tab-a position=12.0 duration=500.0 rate=1.0",
                    f"1796720006.000 123 200 I KfMkIIGV:GvNav: page stop tabId=tab-a success=true url={item['catalogRoute']}",
                ]
                if mode == "partial":
                    logs = [logs[0]]  # Matched page start alone qualifies capture.
                return "complete", "\n".join(logs)

            def fake_runner(args, timeout=8, max_bytes=sweep.MAX_LOG_BYTES):
                if "tv-emulator-environment.py" in " ".join(map(str, args)):
                    output_json = Path(args[args.index("--output") + 1])
                    output_json.write_text(json.dumps({
                        "essential_prerequisites_status": "PASS", "workflow_build_apk_match": "yes",
                        "image_identity_status": "PASS", "runtime_image_identity_status": "PASS",
                        "api": "36", "abi": "x86_64", "leanback_feature": "yes",
                        "sdk_package_id": "system-images;android-36;android-tv;x86_64",
                        "build_fingerprint": "verified", "launcher_qualification_status": "INCOMPLETE",
                    }), encoding="utf-8")
                    return {"status": "success", "stdout": "{}"}
                if args[:2] == ["adb", "install"]:
                    install_calls.append(args)
                    return {"status": "success", "stdout": ""}
                if args[:3] == ["adb", "shell", "am"] and "force-stop" in args:
                    return {"status": "success", "stdout": ""}
                if args[:2] == ["adb", "logcat"] and "-c" in args:
                    return {"status": "success", "stdout": ""}
                if "am" in args and "start" in args:
                    route = args[args.index("url") + 1]
                    attempted.append(route)
                    current_channel[0] = next(item for item in catalog["channels"] if item["catalogRoute"] == route)
                    return {"status": "success", "stdout": ""}
                raise AssertionError(f"unexpected command: {args}")

            def process_probe(*_args, **_kwargs):
                call = process_calls[0]
                process_calls[0] += 1
                state = "absent" if call < 2 else "running"
                return {"state": state, "pid": None if state == "absent" else "123", "diagnostic_status": "success"}

            def sleep_and_advance(seconds):
                clock[0] += seconds

            with patch.object(sweep, "devices_ready", return_value={"status": "success", "device_count": 1}), \
                 patch.object(sweep, "app_pid", side_effect=process_probe), \
                 patch.object(sweep, "capture_observation", side_effect=lambda pid, timeout: route_log(current_channel[0])), \
                 patch.object(sweep, "bounded_screenshot", return_value={"status": "not_requested", "file": None}), \
                 patch.object(sweep.time, "monotonic", side_effect=lambda: clock[0]):
                receipt = sweep.execute(apk, output, digest, capture_screenshots=False,
                                        observe_seconds=15, total_budget=1500,
                                        sleeper=sleep_and_advance, runner=fake_runner)

            self.assertEqual(len(install_calls), 1)
            ids = [item["id"] for item in catalog["channels"]]
            routes = {item["id"]: item["catalogRoute"] for item in catalog["channels"]}
            self.assertEqual(attempted[:3], [routes[id_] for id_ in sweep.CAPTURE_CONTROLS])
            if mode == "empty":
                self.assertEqual(len(attempted), 3)
            else:
                expected = [*sweep.CAPTURE_CONTROLS, *(id_ for id_ in ids if id_ not in sweep.CAPTURE_CONTROLS)]
                self.assertEqual(attempted, [routes[id_] for id_ in expected])
            return receipt

    def test_all_seventy_one_routes_use_one_install_and_have_separate_measured_coverage(self):
        receipt = self.run_mock_sweep("full")
        self.assertEqual(receipt["capture_qualification"]["status"], "verified")
        self.assertEqual(receipt["harness_status"], "PASS")
        self.assertEqual(receipt["attempted_channel_count"], 71)
        self.assertEqual(receipt["measured_channel_count"], 71)
        self.assertEqual(receipt["not_attempted_channel_count"], 0)
        self.assertEqual(receipt["environment"]["launcher_qualification_status"], "INCOMPLETE")
        self.assertEqual(receipt["cold_process_baseline"]["status"], "confirmed_absent")
        self.assertFalse(receipt["cold_process_baseline"]["browser_profile_data_cleared"])
        self.assertEqual(receipt["channels"][0]["observation_phase"], "cold_process_launch")
        self.assertEqual(receipt["channels"][0]["channel_switching"], "first_route_after_cold_process_baseline")
        self.assertEqual(receipt["channels"][1]["channel_switching"], "app_intent_route_request_only")
        self.assertEqual(receipt["channels"][1]["observation_phase"], "warm_navigation_same_process")
        self.assertTrue(all(row["navigation_status"] == "completed" for row in receipt["channels"]))
        self.assertTrue(all(row["media_time_progression"] == "observed" for row in receipt["channels"]))
        self.assertTrue(all(row["media_session_activation_after_route"] == "yes" for row in receipt["channels"]))
        self.assertTrue(all(row["actual_observation_seconds"] == 15.0 for row in receipt["channels"]))
        self.assertTrue(all(row["remote_navigation"] == "not_tested" for row in receipt["channels"]))
        self.assertFalse(receipt["test_actions"]["synthetic_remote_input"])

    def test_representative_gate_stops_after_three_empty_dumps(self):
        receipt = self.run_mock_sweep("empty")
        self.assertEqual(receipt["harness_status"], "INCOMPLETE")
        self.assertEqual(receipt["failure_stage"], "capture_qualification")
        self.assertEqual(receipt["attempted_channel_count"], 3)
        self.assertEqual(receipt["measured_channel_count"], 0)
        self.assertEqual(receipt["not_attempted_channel_count"], 68)
        self.assertEqual(set(receipt["capture_qualification"]["results"].values()), {"missing_app_telemetry"})
        self.assertEqual(receipt["capture_qualification"]["status"], "unverified")
        self.assertTrue(all(row["route_attempt_observation"] ==
                            "no_representative_route_with_attributed_application_telemetry"
                            for row in receipt["channels"][3:]))

    def test_verified_route_start_without_playback_unlocks_remaining_routes(self):
        receipt = self.run_mock_sweep("partial")
        self.assertEqual(receipt["capture_qualification"]["results"]["zns-tv"], "verified")
        self.assertEqual(receipt["capture_qualification"]["status"], "verified")
        self.assertEqual(receipt["attempted_channel_count"], 71)
        self.assertEqual(receipt["measured_channel_count"], 69)
        self.assertEqual(receipt["harness_status"], "INCOMPLETE")
        self.assertTrue(all(row["media_time_progression"] != "observed" for row in receipt["channels"]))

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

    def test_budget_stops_before_next_route_and_marks_remainder_not_attempted(self):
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
                    output_json.write_text(json.dumps({"essential_prerequisites_status": "PASS", "workflow_build_apk_match": "yes"}), encoding="utf-8")
                    return {"status": "success", "stdout": "{}"}
                if args[:2] == ["adb", "install"] or args[:3] == ["adb", "shell", "am"] and "force-stop" in args:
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
            self.assertEqual(receipt["not_attempted_channel_count"], 70)
            self.assertEqual(navigation_requests, ["https://kulchaflo.com/channels/telemicro-canal-5/"])
            self.assertEqual(receipt["channel_sweep_duration_seconds"], 1.0)
            self.assertFalse(receipt["overall_observation_budget_exceeded"])
            self.assertEqual(receipt["channels"][0]["observation_window_status"], "short")
            self.assertEqual(receipt["channels"][0]["route_measurement_status"], "incomplete")


if __name__ == "__main__":
    unittest.main()
