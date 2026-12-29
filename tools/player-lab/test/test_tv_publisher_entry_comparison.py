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
        with (patch.object(runner, "screenshot", side_effect=lambda provider, phase, label, **_kwargs:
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

    def test_cold_screenshots_are_recorded_even_when_route_attribution_is_missing(self):
        runner = comparison.Comparison(200, clock=lambda: 0, sleep=lambda _seconds: None)
        runner.evidence_mode = "bounded-artifacts"
        runner.output_dir = Path("/tmp/player-lab-cold-screenshots")
        screenshots = []
        absent = {"state": "absent", "pid": None, "diagnostic_status": "success"}
        probe = {"state": "running", "pid": "100", "diagnostic_status": "success"}
        with (patch.object(runner, "adb", return_value={"status": "success"}),
              patch.object(runner, "launch", return_value={"status": "success"}),
              patch.object(runner, "pid", side_effect=[absent, probe, probe]),
              patch.object(runner, "capture", return_value=("missing_app_telemetry", "")),
              patch.object(runner, "wait", return_value="complete"),
              patch.object(runner, "screenshot", side_effect=lambda provider, phase, label, **kwargs:
                           screenshots.append((provider, phase, label, kwargs.get("group_id")))
                           or {"status": "captured", "file": label + ".png"})):
            observation = runner.cold(PROVIDER, "direct", PUBLISHER, 60)
        self.assertEqual(observation["route_event_association"], "unknown")
        self.assertEqual(observation["process_integrity_status"], "verified")
        self.assertEqual([item[2] for item in screenshots], ["launch", "observation-end"])
        self.assertEqual(screenshots[0][3], "app-launch")
        self.assertEqual(screenshots[1][3], f"{PROVIDER}:direct:observation-end")

    def test_screenshot_inventory_reports_expected_and_actual_capture_outcomes(self):
        with tempfile.TemporaryDirectory() as tmp:
            runner = comparison.Comparison(200, clock=lambda: 0, sleep=lambda _seconds: None)
            runner.evidence_mode = "bounded-artifacts"
            runner.output_dir = Path(tmp)
            group = f"{PROVIDER}:official-link:result"
            runner.expect_screenshot_group(group, PROVIDER, "official-link", [],
                                           alternatives=[["passive", "after-wake", "settled"],
                                                          ["failure-state"]])

            def capture(name, output_dir, **_kwargs):
                path = Path(output_dir) / "screenshots" / f"{name}.png"
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"bounded fixture png")
                return {"status": "captured", "file": str(path.relative_to(output_dir))}

            with patch.object(comparison.sweep, "bounded_screenshot", side_effect=capture):
                for label in ("passive", "after-wake", "settled"):
                    runner.screenshot(PROVIDER, "official-link", label, group_id=group)
            inventory = runner.screenshot_inventory()
        self.assertTrue(inventory["limits_respected"])
        self.assertEqual(inventory["captured_count"], 3)
        self.assertEqual(inventory["groups"][0]["outcome"], "captured")
        self.assertEqual(inventory["groups"][0]["captured_variants"],
                         ["after-wake", "passive", "settled"])

    def test_screenshot_io_failure_is_supplementary_and_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            runner = comparison.Comparison(200, clock=lambda: 0, sleep=lambda _seconds: None)
            runner.evidence_mode = "bounded-artifacts"
            runner.output_dir = Path(tmp)
            with patch.object(comparison.sweep, "bounded_screenshot", side_effect=OSError("fixture")):
                result = runner.screenshot(PROVIDER, "direct", "observation-end")
            inventory = runner.screenshot_inventory()
        self.assertEqual(result["status"], "capture_error")
        self.assertEqual(inventory["groups"][0]["outcome"], "missing")
        self.assertTrue(inventory["limits_respected"])


class ComparisonFlowTests(unittest.TestCase):
    def run_comparison(self, *, control=True, match=True, capture=True, progression=True,
                       process_integrity="verified", apk_profile="universal", apk_variant=None,
                       apk_supported_abis=None, runtime_abi="x86_64"):
        trace = []

        class Fake:
            def __init__(self, deadline):
                self.budget = deadline - comparison.time.monotonic()
                self.screenshot_groups = {}

            def expect_screenshot_group(self, group_id, provider, phase, variants, *, alternatives=None):
                self.screenshot_groups[group_id] = {"provider": provider, "phase": phase,
                                                    "expected_variants": list(variants),
                                                    "alternative_variant_sets": alternatives or []}

            def screenshot_inventory(self):
                return {"mode": "summary-only", "maximum_images": comparison.MAX_SCREENSHOTS,
                        "maximum_bytes_each": comparison.sweep.MAX_SCREENSHOT_BYTES,
                        "maximum_total_bytes": comparison.MAX_SCREENSHOT_TOTAL_BYTES,
                        "attempted_count": 0, "captured_count": 0, "captured_bytes": 0,
                        "limits_respected": True, "groups": [
                            {"group_id": group_id, **group, "outcome": "not_requested",
                             "attempted_variants": [], "captured_variants": [], "attempts": []}
                            for group_id, group in self.screenshot_groups.items()]}

            def device(self):
                return "emulator-5554"

            def command(self, args, **kwargs):
                apk_path = Path(args[args.index("--apk") + 1])
                digest = hashlib.sha256(apk_path.read_bytes()).hexdigest()
                Path(args[-1]).write_text(json.dumps({
                    "essential_prerequisites_status": "PASS", "workflow_build_apk_match": "yes",
                    "apk_sha256": digest, "universal_apk_sha256": digest, "abi": runtime_abi,
                    "workflow_apk_profile": apk_profile,
                    "workflow_apk_variant": apk_variant or "universalDebug",
                    "workflow_apk_supported_abis": ",".join(apk_supported_abis or
                                                               ("arm64-v8a", "armeabi-v7a", "x86_64"))}))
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
                        "process_integrity_status": process_integrity,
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
            receipt = comparison.execute(apk, root / "out", expected_hash, factory=Fake,
                                         apk_profile=apk_profile, apk_variant=apk_variant,
                                         apk_supported_abis=apk_supported_abis,
                                         require_build_metadata=apk_profile != "universal")
            self.assertEqual(json.loads((root / "out/publisher-entry.json").read_text()), receipt)
        return receipt, trace

    def test_one_install_and_four_providers_in_order(self):
        receipt, trace = self.run_comparison()
        self.assertEqual(receipt["status"], "completed")
        self.assertEqual(receipt["apk_identity"]["status"], "verified")
        self.assertEqual(receipt["apk_identity"]["profile"], "universal")
        self.assertEqual(receipt["apk_identity"]["variant"], "universalDebug")
        self.assertEqual(receipt["apk_identity"]["supported_abis"],
                         ["arm64-v8a", "armeabi-v7a", "x86_64"])
        self.assertEqual(receipt["apk_identity"]["runtime_abi_match"], "yes")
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

    def test_unqualified_zns_capture_keeps_provider_observations_independent(self):
        receipt, trace = self.run_comparison(capture=False)
        self.assertNotIn("blocker", receipt)
        self.assertEqual(trace[2:], [event for provider in comparison.PROVIDERS for event in
                                     [(provider, "direct", 60), (provider, "catalog", 15), (provider, "activate")]])
        self.assertEqual(receipt["comparison_qualification"], "independent_observations_only")
        self.assertEqual(receipt["providers"]["telemicro-canal-5"]["status"], "observed")
        self.assertEqual(receipt["providers"]["zns-tv"]["direct"]["measurement_status"], "incomplete")
        self.assertEqual(receipt["screenshot_inventory"]["limits_respected"], True)

    def test_shared_process_integrity_failure_still_stops_all_provider_work(self):
        receipt, trace = self.run_comparison(process_integrity="diagnostic_unavailable")
        self.assertEqual(receipt["blocker"], "application_process_integrity_unverified")
        self.assertEqual(receipt["harness_status"], "blocked")
        self.assertEqual(trace[2:], [("zns-tv", "direct", 60)])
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

    def test_opt_in_x86_profile_records_exact_variant_abi_and_provenance(self):
        receipt, trace = self.run_comparison(
            apk_profile="emulator-x86", apk_variant="emulatorX86Debug", apk_supported_abis=("x86_64",))
        self.assertEqual(receipt["status"], "completed")
        self.assertEqual(receipt["apk_identity"]["profile"], "emulator-x86")
        self.assertEqual(receipt["apk_identity"]["variant"], "emulatorX86Debug")
        self.assertEqual(receipt["apk_identity"]["supported_abis"], ["x86_64"])
        self.assertEqual(receipt["apk_identity"]["runtime_abi"], "x86_64")
        self.assertEqual(receipt["apk_identity"]["status"], "verified")
        self.assertEqual(receipt["build_provenance"]["source_commit"], "unknown")
        self.assertNotIn("universal_apk_sha256", receipt)
        self.assertIn(("adb", "install"), trace)

    def test_wrong_variant_or_runtime_abi_fails_closed_before_install(self):
        wrong_variant, _ = self.run_comparison(
            apk_profile="emulator-x86", apk_variant="universalDebug", apk_supported_abis=("x86_64",))
        self.assertEqual(wrong_variant["blocker"], "apk_variant_does_not_match_selected_profile")

        wrong_runtime, trace = self.run_comparison(
            apk_profile="emulator-x86", apk_variant="emulatorX86Debug",
            apk_supported_abis=("x86_64",), runtime_abi="arm64-v8a")
        self.assertEqual(wrong_runtime["blocker"], "apk_not_compatible_with_verified_runtime_abi")
        self.assertEqual(wrong_runtime["apk_identity"]["runtime_abi_match"], "no")
        self.assertEqual(wrong_runtime["apk_identity"]["status"], "runtime_abi_mismatch")
        self.assertNotIn(("adb", "install"), trace)

    def test_x86_identity_cannot_claim_universal_abi_inventory(self):
        receipt, trace = self.run_comparison(
            apk_profile="emulator-x86", apk_variant="emulatorX86Debug",
            apk_supported_abis=("arm64-v8a", "armeabi-v7a", "x86_64"))
        self.assertEqual(receipt["blocker"], "apk_abi_inventory_does_not_match_selected_profile")
        self.assertEqual(trace, [])
