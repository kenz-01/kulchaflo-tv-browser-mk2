import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
SPEC = importlib.util.spec_from_file_location(
    "comparison", Path(sys.path[0]) / "tv-publisher-entry-comparison.py")
comparison = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(comparison)
sys.path.pop(0)

NONCE = "a" * 32
BASE = 1796800000
PROVIDER = "zns-tv"
CATALOG = "https://kulchaflo.com/channels/zns-tv/"
PUBLISHER = comparison.PUBLISHERS[PROVIDER]


def line(time, tag, message, pid="100"):
    return f"{BASE + time:.3f} {pid} 200 I KfMkIIGV:{tag}: {message}"


CATALOG_LOG = line(0, "GvNav", f"page start tabId=test-tab url={CATALOG}")


def focus(seconds, status, tab="test-tab", nonce=NONCE, pid="100", action=None, next_move="none"):
    action = action or ("activate" if status in {"confirmed", "selection_changed"} else "down")
    return line(seconds, "GvInput", f"publisher entry focus tabId={tab} nonce={nonce} status={status} action={action} next={next_move}", pid)


START = line(20, "GvNav", f"page start tabId=test-tab url={PUBLISHER}")
BROWSER = [
    line(21, "GvBrowserMedia", "browser media session activated tabId=test-tab"),
    line(55, "GvBrowserMedia", "browser media position tabId=test-tab position=2 duration=500 rate=1"),
    line(57, "GvBrowserMedia", "browser media position tabId=test-tab position=4 duration=500 rate=1"),
]
REFERENCE = {"tab": "test-tab", "pid": "100", "navigation_epoch": float(BASE)}


class ActivationTests(unittest.TestCase):
    def activate(self, selected, final, capture_status="complete", extra_moves=None):
        runner = comparison.Comparison(200, clock=lambda: 0, sleep=lambda seconds: None)
        catalog = {"navigation_reference": REFERENCE, "navigation_status": "completed",
                   "route_transition_status": "none_observed", "measurement_status": "measured"}
        dumps = [("complete", "\n".join([CATALOG_LOG, *selected]))]
        dumps += extra_moves or []
        dumps += [(capture_status, "\n".join([CATALOG_LOG, *selected, *final]))] if final else dumps * 4
        epochs = [BASE + 15] + ([BASE + 15 + i for i in range(1, 8)] if extra_moves else [BASE + 18.001])
        with (patch.object(runner, "continuity", return_value=True),
              patch.object(runner, "pid", return_value={"state": "running", "pid": "100",
                                                         "diagnostic_status": "success", "probe_method": "pidof"}),
              patch.object(runner, "capture", side_effect=dumps),
              patch.object(runner, "device_epoch", side_effect=epochs),
              patch.object(runner, "wait", return_value="complete"),
              patch.object(comparison.secrets, "token_hex", return_value=NONCE),
              patch.object(runner, "adb", return_value={"status": "success"}) as adb):
            result = runner.activate(PROVIDER, catalog, {})
        keys = [call.args for call in adb.call_args_list if "keyevent" in call.args]
        return result, keys

    def test_verified_anchor_gets_exactly_one_center_and_preserves_media_boundary(self):
        result, keys = self.activate([focus(16, "verified")], [focus(19, "confirmed"), START, *BROWSER])
        self.assertEqual([key[-1] for key in keys], ["KEYCODE_DPAD_DOWN", "KEYCODE_DPAD_CENTER"])
        self.assertEqual(result["media_time_progression"], "observed")
        self.assertEqual(result["activation_recheck"], "confirmed")

    def test_mismatched_stale_ambiguous_or_missing_focus_never_dispatches(self):
        for selected in ([focus(16, "unavailable")], [focus(16, "verified", tab="wrong")],
                         [focus(16, "verified", pid="999")], [focus(0, "verified")],
                         [focus(16, "verified", nonce="b" * 32)],
                         [focus(16, "verified"), focus(17, "verified")], []):
            with self.subTest(selected=selected):
                result, keys = self.activate(selected, [])
                self.assertEqual([key[-1] for key in keys], ["KEYCODE_DPAD_DOWN"])
                self.assertIn(result["status"], {"official_link_unreachable_via_normal_focus",
                                                "normal_site_focus_not_observed"})

    def test_key_success_and_publisher_navigation_without_recheck_do_not_qualify(self):
        for messages in ([focus(19, "selection_changed"), START, *BROWSER],
                         [START, focus(20, "confirmed"), *BROWSER]):
            result, keys = self.activate([focus(16, "verified")], messages)
            self.assertEqual(len(keys), 2)
            self.assertEqual(result["key_dispatch_status"], "success")
            self.assertIn(result["activation_recheck"], {"unverified", "selection_changed"})
            self.assertEqual(result["media_time_progression"], "unknown")

    def test_eight_move_budget_reports_unreachable_without_center(self):
        first = focus(15.5, "unavailable", next_move="down")
        rest = [("complete", "\n".join([CATALOG_LOG, focus(15.5 + i, "unavailable", next_move="down")]))
                for i in range(1, 8)]
        result, keys = self.activate([first], [], extra_moves=rest)
        self.assertEqual(result["status"], "official_link_unreachable_via_normal_focus")
        self.assertEqual([key[-1] for key in keys], ["KEYCODE_DPAD_DOWN"] * 8)

    def test_truncated_post_dispatch_capture_cannot_qualify(self):
        result, keys = self.activate([focus(16, "verified")],
                                     [focus(19, "confirmed"), START, *BROWSER], "truncated")
        self.assertEqual(len(keys), 2)
        self.assertEqual(result["status"], "publisher_observation_unqualified")


class TransportEvidenceTests(unittest.TestCase):
    def test_passive_wake_and_settled_evidence_are_separate_and_bounded(self):
        runner = comparison.Comparison(200, clock=lambda: 0, sleep=lambda _seconds: None)
        runner.evidence_mode = "bounded-artifacts"
        runner.output_dir = Path("/tmp/player-lab-transport-fixture")
        reference = {"pid": "100", "tab": "test-tab", "navigation_epoch": float(BASE)}
        state_before = line(1, "GvMedia", "zns helper phase=zns-embedded-observed mode=browser-first tabId=test-tab ready=4 paused=false muted=true volume=1.0 networkState=2 mediaError=0 sourcePresent=true rendered=yes autoplay=false controls=true")
        state_after = line(3, "GvMedia", "zns media event=playing tabId=test-tab ready=4 paused=false muted=true volume=1.0 networkState=2 mediaError=0 sourcePresent=true rendered=yes autoplay=false controls=true")
        media_play = line(3.5, "GvBrowserMedia", "browser media play tabId=test-tab")
        positions = [line(4, "GvBrowserMedia", "browser media position tabId=test-tab position=5 duration=500 rate=1"),
                     line(8, "GvBrowserMedia", "browser media position tabId=test-tab position=9 duration=500 rate=1")]
        initial_log = "\n".join([line(0, "GvNav", f"page start tabId=test-tab url={PUBLISHER}"), state_before])
        after_log = "\n".join([initial_log, state_after, media_play, *positions])
        probe = {"state": "running", "pid": "100", "diagnostic_status": "success", "probe_method": "ps_fallback",
                 "pidof_diagnostic_status": "command_unavailable", "fallback_status": "success"}
        screens = []
        with (patch.object(runner, "screenshot", side_effect=lambda provider, phase, label:
                           screens.append(label) or {"status": "captured", "file": label + ".png"}),
              patch.object(runner, "pid", return_value=probe),
              patch.object(runner, "device_epoch", return_value=BASE + 2.0),
              patch.object(runner, "adb", return_value={"status": "success"}) as adb,
              patch.object(runner, "capture", side_effect=[("complete", initial_log),
                                                             ("complete", after_log),
                                                             ("complete", after_log)]),
              patch.object(runner, "wait", return_value="complete")):
            result = runner.capture_transport(
                PROVIDER, "direct", {"navigation_reference": reference}, "100",
                lambda log, status, continuity: {"repeated_same_route_page_start": "no",
                                                 "media_session_cycle": "not_observed"})
        self.assertEqual(screens, ["passive", "after-wake", "settled"])
        self.assertEqual(result["passive_accessible_player_state"]["muted"], True)
        self.assertEqual(result["passive_browser_media_session_state"]["playback_state"], "unknown")
        self.assertEqual(result["immediate_after_wake_player_state"]["status"], "observed")
        self.assertEqual(result["immediate_after_wake_browser_media_session_state"]["playback_state"], "playing")
        self.assertEqual(result["settled_browser_media_session_state"]["playback_state"], "playing")
        self.assertEqual(result["post_input_media_time_progression"]["status"], "observed")
        self.assertEqual(result["actual_audible_output"], "not_tested")
        self.assertEqual(result["process_probes"]["before_wake"]["probe_method"], "ps_fallback")
        self.assertIn("KEYCODE_DPAD_UP", adb.call_args.args)

    def test_missing_marker_or_provider_state_does_not_reuse_stale_properties(self):
        runner = comparison.Comparison(200, clock=lambda: 0, sleep=lambda _seconds: None)
        runner.evidence_mode = "summary-only"
        reference = {"pid": "100", "tab": "test-tab", "navigation_epoch": float(BASE)}
        initial_log = line(0, "GvNav", f"page start tabId=test-tab url={PUBLISHER}")
        probe = {"state": "running", "pid": "100", "diagnostic_status": "success"}
        with (patch.object(runner, "screenshot", return_value={"status": "not_requested", "file": None}),
              patch.object(runner, "pid", return_value=probe),
              patch.object(runner, "device_epoch", return_value=None),
              patch.object(runner, "adb", return_value={"status": "success"}),
              patch.object(runner, "capture", return_value=("complete", initial_log)),
              patch.object(runner, "wait", return_value="complete")):
            result = runner.capture_transport(
                "telemicro-canal-5", "direct", {"navigation_reference": reference}, "100",
                lambda log, status, continuity: {"repeated_same_route_page_start": "no"})
        self.assertEqual(result["wake_input"]["command_status"], "success")
        self.assertEqual(result["wake_input"]["pre_dispatch_marker_status"], "unavailable")
        self.assertEqual(result["immediate_after_wake_player_state"]["status"], "unknown")
        self.assertEqual(result["settled_player_state"]["status"], "unknown")
        self.assertEqual(result["post_input_media_time_progression"]["status"], "unknown")
        self.assertEqual(result["passive_accessible_player_state"]["status"], "not_instrumented_for_provider")
        self.assertEqual(result["passive_browser_media_session_state"]["status"], "unknown")
        self.assertEqual(result["immediate_after_wake_browser_media_session_state"]["status"], "unknown")


class ComparisonFlowTests(unittest.TestCase):
    def run_comparison(self, *, control=True, match=True, capture=True, progression=True):
        trace = []

        class Fake:
            def __init__(self, deadline):
                self.budget = deadline - comparison.time.monotonic()

            def device(self):
                return "emulator-5554"

            def command(self, args, **kwargs):
                Path(args[-1]).write_text(json.dumps({
                    "essential_prerequisites_status": "PASS", "workflow_build_apk_match": "yes"}))
                self.assert_budget()
                return {"status": "success"}

            def assert_budget(self):
                trace.append(("budget", round(self.budget)))

            def adb(self, *args, **kwargs):
                trace.append(("adb", args[0]))
                return {"status": "success"}

            def cold(self, provider, mode, url, seconds):
                trace.append((provider, mode, seconds))
                return {"navigation_status": "completed", "measurement_status": "measured" if capture else "incomplete",
                        "route_event_association": "associated",
                        "process_continuity_status": "cold_process_launched",
                        "media_telemetry_presence_status": "observed" if control else "unknown",
                        "media_time_progression": "observed" if progression else "not_observed_in_window"}

            def activate(self, provider, catalog, row):
                trace.append((provider, "activate"))
                return {"status": "observed"}

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            apk = root / "app.apk"
            apk.write_bytes(b"apk")
            expected_hash = hashlib.sha256(b"apk").hexdigest() if match else "bad"
            receipt = comparison.execute(apk, root / "out", expected_hash, factory=Fake)
            self.assertEqual(json.loads((root / "out/publisher-entry.json").read_text()), receipt)
        return receipt, trace

    def test_one_install_and_four_providers_in_order(self):
        receipt, trace = self.run_comparison()
        self.assertEqual(receipt["status"], "completed")
        self.assertEqual(trace[:2], [("budget", 1200), ("adb", "install")])
        self.assertEqual(trace[2:], [event for provider in comparison.PROVIDERS for event in
                                     [(provider, "direct", 60), (provider, "catalog", 15), (provider, "activate")]])
        self.assertEqual(comparison.POST_SECONDS, 60)

    def test_missing_zns_player_telemetry_keeps_other_providers_independent(self):
        receipt, trace = self.run_comparison(control=False)
        self.assertEqual(trace[2:], [event for provider in comparison.PROVIDERS for event in
                                     [(provider, "direct", 60), (provider, "catalog", 15), (provider, "activate")]])
        self.assertEqual(receipt["comparison_qualification"], "independent_observations_only")
        self.assertEqual(receipt["providers"]["telemicro-canal-5"]["qualification_scope"],
                         "independent_observation_only_zns_control_unqualified")
        self.assertEqual(receipt["providers"]["bizz-tv"]["status"], "observed")

    def test_nonprogressing_but_measured_zns_control_qualifies_measurement_only(self):
        receipt, _ = self.run_comparison(control=True, progression=False)
        self.assertTrue(receipt["zns_control_qualified"])
        self.assertEqual(receipt["zns_control"]["media_time_progression"], "not_observed_in_window")
        self.assertEqual(receipt["comparison_qualification"], "paired_measurement_qualified")

    def test_unqualified_zns_capture_stops_dependent_route_work(self):
        receipt, trace = self.run_comparison(capture=False)
        self.assertEqual(receipt["blocker"], "zns_direct_capture_control_unqualified")
        self.assertEqual(trace[2:], [("zns-tv", "direct", 60)])
        self.assertEqual(receipt["comparison_qualification"], "capture_unqualified")
        self.assertEqual(receipt["providers"]["telemicro-canal-5"]["status"], "not_attempted")

    def test_preserved_run_484_receipt_stays_inconclusive_and_records_unattempted_routes(self):
        fixture = Path(__file__).with_name("fixtures") / "publisher-entry-48446181555.json"
        receipt = json.loads(fixture.read_text())
        self.assertEqual(receipt["workflow_job_id"], 148810303308)
        self.assertEqual(receipt["source_commit"], "f6002051c07ea650b254bfb03ae1ee1535673f40")
        self.assertEqual(receipt["universal_apk_sha256"], "27450814a310eb86f3a39eeabe5b7e5835b83766b19408942a3cab351a265e7a")
        self.assertEqual(receipt["application_process_diagnostic"]["pidof_result_in_job_log"], "unavailable")
        self.assertFalse(receipt["application_process_diagnostic"]["process_absence_confirmed"])
        self.assertEqual(receipt["zns"]["direct"]["page_start_event_count"], 2)
        self.assertEqual(receipt["zns"]["direct"]["route_event_association"], "unknown")
        self.assertEqual(receipt["zns"]["direct"]["media_time_progression"], "unknown")
        self.assertEqual(receipt["zns"]["direct"]["player_instance_reload"], "unknown")
        self.assertEqual(receipt["zns"]["catalog"]["official_link"], "catalog_navigation_unverified")
        self.assertEqual(receipt["zns"]["catalog"]["center_key_dispatched"], "no")
        self.assertEqual(receipt["remaining_providers"]["telemicro_5"], "not_attempted")
        self.assertEqual(receipt["remaining_providers"]["rht"], "not_attempted")
        self.assertEqual(receipt["remaining_providers"]["bizz"], "not_attempted")
        self.assertIn("No provider playback failure was established.", receipt["interpretation_limits"])

    def test_apk_mismatch_stops_before_device_work(self):
        receipt, trace = self.run_comparison(match=False)
        self.assertEqual(receipt["blocker"], "apk_hash_mismatch")
        self.assertEqual(trace, [])
