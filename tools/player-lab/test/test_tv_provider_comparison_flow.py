"""End-to-end comparison gate tests using a fake ADB and mocked provider phases."""

import hashlib
import json
import os
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path


REPOSITORY = Path(__file__).resolve().parents[3]
COMPARISON = REPOSITORY / "tools/player-lab/scripts/tv-provider-comparison.sh"


class ProviderComparisonFlowTests(unittest.TestCase):
    def test_verified_runtime_identity_reaches_mocked_install_launch_and_all_phases(self):
        for target, fingerprint_product in (
            ("android-tv", "sdk_google_atv64_x86_64"),
            ("google-tv", "sdk_google_atv64_amati_x86_64"),
        ):
            with self.subTest(target=target), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                bin_dir = root / "bin"
                bin_dir.mkdir()
                sdk = root / "sdk"
                package_dir = sdk / "system-images/android-36" / target / "x86_64"
                package_dir.mkdir(parents=True)
                (package_dir / "package.xml").write_text(
                    '<sdk-repository><localPackage path="system-images;android-36;'
                    f'{target};x86_64"><revision><major>4</major></revision>'
                    '<uses-license ref="android-sdk-license"/></localPackage></sdk-repository>',
                    encoding="utf-8",
                )
                licenses = sdk / "licenses"
                licenses.mkdir()
                (licenses / "android-sdk-license").write_text("accepted\n", encoding="utf-8")
                avd_home = root / "avd"
                avd_home.mkdir()
                apk = root / "universal-debug.apk"
                apk.write_bytes(b"mocked universal APK identity for flow test")
                apk_hash = hashlib.sha256(apk.read_bytes()).hexdigest()
                events = root / "mock-events.jsonl"
                report_dir = root / "report"

                adb = bin_dir / "adb"
                adb.write_text(textwrap.dedent(f"""\
                    #!/usr/bin/env python3
                    import sys
                    args = sys.argv[1:]
                    values = {{
                        ("shell", "cmd", "package", "path", "android"): "package:/system/framework/framework-res.apk\\n",
                        ("shell", "getprop", "ro.build.version.sdk"): "36\\n",
                        ("shell", "getprop", "ro.product.cpu.abi"): "x86_64\\n",
                        ("shell", "getprop", "ro.product.device"): "emu64xa\\n",
                        ("shell", "getprop", "ro.build.fingerprint"): "google/{fingerprint_product}/emu64xa:16/BT2A.260319.001/15058170:user/dev-keys\\n",
                        ("shell", "getprop", "sys.boot_completed"): "1\\n",
                        ("shell", "pm", "list", "features"): "feature:android.software.leanback\\n",
                    }}
                    key = tuple(args)
                    if key in values:
                        sys.stdout.write(values[key])
                        raise SystemExit(0)
                    if key[:4] == ("shell", "cmd", "package", "query-activities"):
                        sys.stdout.write("com.google.launcher/.Home\\ncom.android.launcher/.Home\\n")
                        raise SystemExit(0)
                    raise SystemExit(2)
                """), encoding="utf-8")
                adb.chmod(0o755)

                mock_bash = bin_dir / "bash"
                mock_bash.write_text(textwrap.dedent("""\
                    #!/usr/bin/env python3
                    import json, os, sys
                    from pathlib import Path
                    args=sys.argv[1:]
                    script=args[0] if args else ""
                    name=Path(script).name
                    phase=os.environ.get("TV_COMPARISON_PHASE", "none")
                    report=Path(os.environ["TV_REPORT_DIR"])
                    report.mkdir(parents=True, exist_ok=True)
                    def event(value):
                        with open(os.environ["TV_MOCK_EVENTS"], "a", encoding="utf-8") as f:
                            f.write(json.dumps({"phase":value,"report_dir":str(report)})+"\\n")
                    if name == "tv-cloud-emulator-qualification.sh":
                        event("neutral_mock_install_launch")
                        (report/"qualification.json").write_text(json.dumps({"virtual_harness_status":"PASS","failure_observation":"none"}), encoding="utf-8")
                        raise SystemExit(0)
                    if name in ("tv-zns-source-feedback.sh", "tv-telesistema-source-feedback.sh"):
                        provider="zns" if name.startswith("tv-zns") else "telesistema"
                        event(provider+"_"+phase+"_mock_install_launch")
                        baseline={
                            "phase":phase,"process_continuity_during_observation":"yes",
                            "provider_navigation_started":"yes","provider_navigation_completed":"yes",
                            "process_probe_diagnostic_status":"yes","process_observation_sample_count":1,
                            "force_stop_command_succeeded":"yes" if phase=="cold_process" else "not_applicable",
                            "process_stopped_before_navigation":"yes" if phase=="cold_process" else "not_applicable",
                            "process_running_after_navigation":"yes",
                            "process_running_before_navigation":"yes" if phase=="warm_navigation" else "not_applicable",
                            "same_process_after_navigation":"yes" if phase=="warm_navigation" else "not_applicable",
                            "post_navigation_media_association":"yes",
                        }
                        if provider=="zns":
                            receipt={"receipt_finalized":True,"harness_completed":True,"classification":"INCONCLUSIVE","diagnostic_success":False,"log_capture":"complete","playback_progression":"unknown","measurement_time_to_first_progress_status":"unknown","process_and_data_baseline":baseline,"moving_picture":"not_tested","audio_output":"not_tested","physical_bravia_acceptance":"not_tested"}
                            path=report/"zns-diagnostic-receipt.json"
                        else:
                            receipt={"receipt_finalized":True,"harness_status":"PASS","process_and_data_baseline":baseline,"passive_before_test_dpad":{"capture_status":"complete","browser_media_position_advanced":"unknown"},"after_test_dpad":{"capture_status":"complete","position_advanced_after_boundary":"unknown"},"moving_picture":"not_tested","audio_output":"not_tested","physical_bravia_acceptance":"not_tested"}
                            path=report/"telesistema-diagnostic-receipt.json"
                        path.write_text(json.dumps(receipt), encoding="utf-8")
                        raise SystemExit(0)
                    os.execv("/bin/bash", ["bash", *args])
                """), encoding="utf-8")
                mock_bash.chmod(0o755)

                environment = os.environ.copy()
                environment.update({
                    "PATH": f"{bin_dir}:{environment.get('PATH','')}",
                    "ANDROID_SDK_ROOT": str(sdk),
                    "ANDROID_AVD_HOME": str(avd_home),
                    "TV_SYSTEM_TARGET": target,
                    "TV_UNIVERSAL_APK_PATH": str(apk),
                    "TV_EXPECTED_APK_SHA256": apk_hash,
                    "TV_REPORT_DIR": str(report_dir),
                    "TV_EVIDENCE_MODE": "summary-only",
                    "TV_CAPTURE_SCREENSHOTS": "no",
                    "TV_MOCK_EVENTS": str(events),
                    "TV_AVD_NAME": "test",
                    "GITHUB_SHA": "0123456789abcdef0123456789abcdef01234567",
                    "GITHUB_RUN_ID": "47854086937",
                    "GITHUB_RUN_ATTEMPT": "1",
                })
                result = subprocess.run(
                    ["/bin/bash", str(COMPARISON)], cwd=REPOSITORY,
                    env=environment, text=True, capture_output=True, timeout=30,
                )
                # Diagnostics are exercised, while the overall qualification remains incomplete
                # because HOME/Leanback candidate enumeration does not establish the default launcher.
                self.assertEqual(result.returncode, 1, result.stderr)
                environment_receipt = json.loads((report_dir / "environment.json").read_text())
                self.assertEqual(environment_receipt["avd_image_status"], "unavailable")
                self.assertEqual(environment_receipt["avd_image_reason"], "config_not_found")
                self.assertEqual(environment_receipt["runtime_image_identity_status"], "yes")
                self.assertEqual(environment_receipt["essential_prerequisites_status"], "PASS")
                self.assertEqual(environment_receipt["workflow_build_apk_match"], "yes")
                self.assertEqual(environment_receipt["launcher_qualification_status"], "INCOMPLETE")
                summary = json.loads((report_dir / "source-comparison-summary.json").read_text())
                self.assertEqual(summary["diagnostic_execution_status"], "PASS")
                self.assertEqual(summary["harness_status"], "INCOMPLETE")
                self.assertEqual(summary["sources"]["zns"]["cold_process"]["moving_picture"], "not_tested")
                observed_events = [json.loads(line)["phase"] for line in events.read_text().splitlines()]
                self.assertEqual(observed_events, [
                    "neutral_mock_install_launch",
                    "zns_cold_process_mock_install_launch",
                    "zns_warm_navigation_mock_install_launch",
                    "telesistema_cold_process_mock_install_launch",
                    "telesistema_warm_navigation_mock_install_launch",
                ])


if __name__ == "__main__":
    unittest.main()
