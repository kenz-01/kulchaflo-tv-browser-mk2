#!/usr/bin/env bash
set -u

REPORT_DIR="${TV_REPORT_DIR:-${RUNNER_TEMP:-/tmp}/tv-emulator-qualification}"
TARGET="${TV_SYSTEM_TARGET:-android-tv}"
EVIDENCE_MODE="${TV_EVIDENCE_MODE:-summary-only}"
EXPECTED_APK_SHA256="${TV_EXPECTED_APK_SHA256:-}"
APK="${TV_UNIVERSAL_APK_PATH:-app-gv/build/outputs/apk/universal/debug/app-gv-universal-debug.apk}"
MAX_SCREENSHOT_BYTES=$((512 * 1024))
if [[ "$EVIDENCE_MODE" == summary-only ]]; then
  export TV_MAX_SCREENSHOT_BYTES="$MAX_SCREENSHOT_BYTES"
elif [[ "$EVIDENCE_MODE" == bounded-artifacts ]]; then
  export TV_MAX_SCREENSHOT_BYTES="$MAX_SCREENSHOT_BYTES"
else
  echo "Unknown evidence mode" >&2
  exit 2
fi
mkdir -p "$REPORT_DIR"
export TV_REPORT_DIR="$REPORT_DIR" TV_EXPECTED_APK_SHA256="$EXPECTED_APK_SHA256" TV_EVIDENCE_MODE="$EVIDENCE_MODE"

write_summary() {
  local neutral_status="$1" zns_cold_status="$2" zns_warm_status="$3" telesistema_cold_status="$4" telesistema_warm_status="$5" failure_stage="$6"
  python3 - "$REPORT_DIR/source-comparison-summary.json" "$neutral_status" "$zns_cold_status" "$zns_warm_status" "$telesistema_cold_status" "$telesistema_warm_status" "$failure_stage" <<'PY'
import json, os, runpy, sys

def read_json(path):
    try:
        with open(path,encoding="utf-8") as stream:
            result=json.load(stream)
        return result if isinstance(result,dict) else {}
    except (OSError,ValueError):
        return {}

root=os.environ["TV_REPORT_DIR"]
process_comparable=runpy.run_path("tools/player-lab/scripts/tv-provider-comparison-pair.py")["process_comparable"]
phase=lambda source,name: read_json(os.path.join(root,source,name,"zns-diagnostic-receipt.json" if source=="zns" else "telesistema-diagnostic-receipt.json"))
zns={name:phase("zns",name) for name in ("cold_process","warm_navigation")}
telesistema={name:phase("telesistema",name) for name in ("cold_process","warm_navigation")}
environment=read_json(os.path.join(root,"environment.json"))
neutral=read_json(os.path.join(root,"neutral","qualification.json"))
commit=os.environ.get("GITHUB_SHA","")
if len(commit)!=40: commit="unknown"
phase_receipts=[*zns.values(),*telesistema.values()]
receipts_complete=all(bool(item.get("receipt_finalized")) for item in phase_receipts)
image_ready=environment.get("essential_prerequisites_status")=="PASS" and environment.get("workflow_build_apk_match")=="yes"
image_qualification=environment.get("qualification_status","FAIL")
launcher_qualification=environment.get("launcher_qualification_status","INCOMPLETE")
neutral_ready=neutral.get("virtual_harness_status")=="PASS"
harness_execution_pass=receipts_complete and image_ready and neutral_ready and all(
    zns[name].get("harness_completed") is True for name in zns
) and all(telesistema[name].get("harness_status")=="PASS" for name in telesistema)
harness_pass=harness_execution_pass and image_qualification=="PASS"
if not harness_execution_pass:
    harness_status="FAIL"
elif not harness_pass:
    harness_status="INCOMPLETE"
else:
    harness_status="PASS"

def zns_observation(receipt):
    baseline=receipt.get("process_and_data_baseline",{})
    comparable=process_comparable(baseline)
    progression_eligible=comparable=="yes" and baseline.get("post_navigation_media_association")=="yes"
    return {
        "harness_completed":receipt.get("harness_completed",False),
        "classification":receipt.get("classification","INCONCLUSIVE"),
        "diagnostic_success":receipt.get("diagnostic_success",False),
        "log_capture":receipt.get("log_capture","incomplete"),
        "measurement_comparable":comparable,
        "playback_progression":receipt.get("playback_progression","unknown") if progression_eligible else "unknown",
        "post_navigation_media_association":baseline.get("post_navigation_media_association","unknown"),
        "provider_navigation_started":baseline.get("provider_navigation_started","unknown"),
        "provider_navigation_completed":baseline.get("provider_navigation_completed","unknown"),
        "process_continuity_during_observation":baseline.get("process_continuity_during_observation","unknown"),
        "raw_harness_playback_progression":receipt.get("playback_progression","unknown"),
        "time_to_first_progress_observed_seconds":receipt.get("measurement_time_to_first_progress_observed_seconds") if progression_eligible and receipt.get("measurement_time_to_first_progress_status")=="observed" else None,
        "time_to_first_progress_status":receipt.get("measurement_time_to_first_progress_status","unknown") if progression_eligible else "unknown",
        "measurement_time_origin":receipt.get("measurement_time_origin","unknown"),
        "process_and_data_baseline":receipt.get("process_and_data_baseline",{}),
        "startup_timing_breakdown":receipt.get("startup_timing_breakdown",{}),
        "transport_observation":receipt.get("transport_observation",{}),
        "screenshot_metadata":receipt.get("screenshot_metadata",{}),
        "moving_picture":"not_tested","audio_output":"not_tested","physical_bravia_acceptance":"not_tested",
    }

def telesistema_observation(receipt):
    baseline=receipt.get("process_and_data_baseline",{})
    comparable=process_comparable(baseline)
    return {
        "harness_status":receipt.get("harness_status","FAIL"),
        "measurement_comparable":comparable,
        "process_and_data_baseline":receipt.get("process_and_data_baseline",{}),
        "provider_navigation_started":baseline.get("provider_navigation_started","unknown"),
        "provider_navigation_completed":baseline.get("provider_navigation_completed","unknown"),
        "process_continuity_during_observation":baseline.get("process_continuity_during_observation","unknown"),
        "post_navigation_media_association":baseline.get("post_navigation_media_association","unknown"),
        "passive_before_test_dpad":receipt.get("passive_before_test_dpad",{}),
        "after_test_dpad":receipt.get("after_test_dpad",{}),
        "telesistema_transport_state":receipt.get("telesistema_transport_state",{}),
        "screenshot_metadata":receipt.get("screenshot_metadata",{}),
        "moving_picture":"not_tested","audio_output":"not_tested","physical_bravia_acceptance":"not_tested",
    }

report={
  "schema_version":1,
  "receipt_finalized":True,
  "commit":commit,
  "selected_profile":"provider-comparison",
  "system_image":environment,
  "apk_sha256":environment.get("universal_apk_sha256","unknown"),
  "workflow_build_apk_match":environment.get("workflow_build_apk_match","unknown"),
  "workflow_run_id":environment.get("workflow_run_id","unknown"),
  "workflow_run_attempt":environment.get("workflow_run_attempt","unknown"),
  "failure_stage":"complete" if harness_pass else "launcher_qualification" if harness_execution_pass else sys.argv[7],
  "harness_status":harness_status,
  "diagnostic_execution_status":"PASS" if harness_execution_pass else "FAIL",
  "image_qualification_status":image_qualification,
  "essential_prerequisites_status":environment.get("essential_prerequisites_status","unknown"),
  "launcher_qualification_status":launcher_qualification,
  "failure_observations":{
    "system_image":"none" if image_ready else "essential_image_or_expected_apk_identity_failed_or_unknown",
    "launcher_qualification":"none" if image_qualification=="PASS" else launcher_qualification,
    "neutral":neutral.get("failure_observation","none") if not neutral_ready else "none",
    "sources":"none" if receipts_complete else "one_or_more_source_phase_receipts_missing_or_unfinalized",
  },
  "neutral_qualification":{"virtual_harness_status":neutral.get("virtual_harness_status","FAIL"),"failure_observation":neutral.get("failure_observation","unknown")},
  "sources":{
    "zns":{"cold_process":zns_observation(zns["cold_process"]),"warm_navigation":zns_observation(zns["warm_navigation"])},
    "telesistema":{"cold_process":telesistema_observation(telesistema["cold_process"]),"warm_navigation":telesistema_observation(telesistema["warm_navigation"])},
  },
  "automatic_test_retries":0,
  "comparison_scope":"one universal APK; per provider and image, force-stop-verified cold process with retained app data followed by one same-process warm navigation; Telesistema records one explicit D-pad dispatch per phase",
  "evidence_mode":os.environ.get("TV_EVIDENCE_MODE","summary-only"),
  "uploaded_artifacts":"none" if os.environ.get("TV_EVIDENCE_MODE")=="summary-only" else "bounded_screenshots_and_receipts_retained_1_day",
  "artifact_limits":{"retention_days":1,"maximum_screenshot_bytes_each":524288,"maximum_uncompressed_bytes_per_image":10485760,"maximum_uncompressed_evidence_bytes_for_api36_pair_including_relay_duplicate":25165824},
  "comparison_caveats":["app/browser data is not cleared; retained storage contents are not inspected","provider uptime and content differ by time and network","browser media-time progression does not prove visible moving picture or audible sound","Telesistema warm progression is associated only when same-tab media metadata follows the current route start; this does not prove iframe or media-instance reload","Telesistema helper hover dispatch and embedded-frame navigation remain unobservable; temporal order does not establish causation","process polling cannot exclude exit/restart between samples","physical Bravia acceptance is not tested"],
}
destination=sys.argv[1]
with open(destination,"w",encoding="utf-8") as stream:
    json.dump(report,stream,indent=2)
    stream.write("\n")
summary=os.environ.get("GITHUB_STEP_SUMMARY")
if summary:
    with open(summary,"a",encoding="utf-8") as stream:
        stream.write("## TV provider comparison summary\n\n")
        stream.write(f"- Image: `{environment.get('selected_system_image','unknown')}`; identity `{environment.get('image_identity_status','unknown')}` / runtime `{environment.get('runtime_image_identity_status','unknown')}`; AVD config `{environment.get('avd_image_status','unknown')}/{environment.get('avd_image_reason','unknown')}`; API `{environment.get('api','unknown')}`; ABI `{environment.get('abi','unknown')}`; boot completed `{environment.get('runtime_boot_completed','unknown')}`; Leanback `{environment.get('leanback_feature','unknown')}`\n")
        stream.write(f"- Launcher: `{environment.get('home_launcher_component','unknown')}`; SDK image `{environment.get('sdk_package_id','unknown')}` revision `{environment.get('sdk_package_version','unknown')}`\n")
        stream.write(f"- Exact commit/APK SHA-256: `{commit}` / `{report['apk_sha256']}`; matches workflow build `{report['workflow_build_apk_match']}`\n")
        stream.write(f"- Cold app process: stopped before provider navigation; app/browser data cleared: `no`; storage contents: `not inspected`; warm phase requires same process\n")
        for name in ("cold_process","warm_navigation"):
            z=zns_observation(zns[name]); t=telesistema_observation(telesistema[name])
            stream.write(f"- ZNS `{name}`: harness `{z['harness_completed']}`, comparable `{z['measurement_comparable']}`, route navigation started/completed `{z['provider_navigation_started']}/{z['provider_navigation_completed']}`, process continuity `{z['process_continuity_during_observation']}`, post-navigation media association `{z['post_navigation_media_association']}`, log capture `{z['log_capture']}`, classification `{z['classification']}`, media-time progression `{z['playback_progression']}`, first progression observation `{z['time_to_first_progress_status']}/{z['time_to_first_progress_observed_seconds']}s from `{z.get('measurement_time_origin','unknown')}`; page-start-to-progression `{z['startup_timing_breakdown'].get('page_start_to_first_media_time_progression_ms','unknown')}ms\n")
            timing=z["startup_timing_breakdown"]; transport=z["transport_observation"]
            passive=transport.get("passive_player_state") or {}; after_state=transport.get("after_wake_player_state") or {}
            stream.write(f"  ZNS timing browser setup-to-view `{timing.get('browser_session_configured_to_view_attached_ms','unknown')}ms`, view-to-navigation `{timing.get('browser_view_attached_to_navigation_request_ms','unknown')}ms`, nav-to-page `{timing.get('navigation_request_to_page_start_ms','unknown')}ms`, page-to-outer player `{timing.get('page_start_to_outer_player_ms','unknown')}ms`, outer-to-embedded `{timing.get('outer_player_to_embedded_helper_ms','unknown')}ms`, embedded-to-canplay `{timing.get('embedded_helper_to_canplay_ms','unknown')}ms`, page-to-first media progression `{timing.get('page_start_to_first_media_time_progression_ms','unknown')}ms`. Transport passive paused/muted/reported volume `{passive.get('paused','unknown')}/{passive.get('muted','unknown')}/{passive.get('reported_volume','unknown')}`, after wake `{after_state.get('paused','unknown')}/{after_state.get('muted','unknown')}/{after_state.get('reported_volume','unknown')}`, boundary `{transport.get('boundary_status','unknown')}`, audio output `{transport.get('audio_output','not_tested')}.\n")
            before=t['passive_before_test_dpad']; after=t['after_test_dpad']
            transport_state=t['telesistema_transport_state']
            stream.write(f"  Telesistema wake same-tab page reload `{after.get('top_level_route_reload_observed_same_tab','unknown')}`, player-instance reload `{after.get('player_instance_reload_observed','unknown')}`, media-session cycle `{after.get('same_tab_media_session_cycle_observed','unknown')}`, counter reset `{after.get('position_reset_same_tab_after_boundary','unknown')}`, transport screenshots before/after `{transport_state.get('passive_baseline_screenshot','missing')}/{transport_state.get('immediate_after_wake_screenshot','missing')}`, player mute/volume/play-pause `{transport_state.get('muted','unknown')}/{transport_state.get('reported_volume','unknown')}/{transport_state.get('play_pause_state','unknown')}`.\n")
            stream.write(f"- Telesistema `{name}`: harness `{t['harness_status']}`, comparable `{t['measurement_comparable']}`, route navigation started/completed `{t['provider_navigation_started']}/{t['provider_navigation_completed']}`, process continuity `{t['process_continuity_during_observation']}`, post-navigation media association `{t['post_navigation_media_association']}`, capture before/after `{before.get('capture_status','unknown')}/{after.get('capture_status','unknown')}`, progression before/after pre-dispatch boundary `{before.get('browser_media_position_advanced','unknown')}/{after.get('position_advanced_after_boundary','unknown')}`, counter reset before/after boundary `{before.get('position_counter_reset','unknown')}/{after.get('position_counter_reset_after_boundary','unknown')}`\n")
        stream.write(f"- Diagnostic execution: `{report['diagnostic_execution_status']}`; overall harness: `{report['harness_status']}`; image qualification: `{image_qualification}`; launcher qualification: `{launcher_qualification}`\n")
        stream.write(f"- Artifacts: `{report['uploaded_artifacts']}`; retries: `0`\n")
        stream.write("- Browser media-time observations do not verify rendered picture, sound, or physical TV acceptance. No embedded-frame reload or helper-hover cause is inferred.\n")
PY
}

if [[ "$TARGET" != android-tv && "$TARGET" != google-tv ]]; then
  echo "Unsupported TV system image target" >&2
  exit 2
fi
if [[ ! -s "$APK" ]]; then
  echo "Universal emulator APK missing" >&2
  exit 1
fi
actual_apk_sha256=$(sha256sum "$APK" | awk '{print $1}')
if [[ ! "$EXPECTED_APK_SHA256" =~ ^[a-f0-9]{64}$ || "$actual_apk_sha256" != "$EXPECTED_APK_SHA256" ]]; then
  echo "Universal APK identity did not match workflow build output" >&2
  write_summary 1 1 1 1 1 apk_identity
  exit 1
fi

FAILURE_STAGE=environment_capture
python3 tools/player-lab/scripts/tv-emulator-environment.py capture \
  --target "$TARGET" --apk "$APK" --output "$REPORT_DIR/environment.json" || {
    write_summary 1 1 1 1 1 environment_capture
    exit 1
  }

export TV_ZNS_SINGLE_ATTEMPT=yes
FAILURE_STAGE=neutral_qualification
set +e
TV_REPORT_DIR="$REPORT_DIR/neutral" bash tools/player-lab/scripts/tv-cloud-emulator-qualification.sh
neutral_status=$?
FAILURE_STAGE=zns_cold_process
TV_COMPARISON_PHASE=cold_process TV_REPORT_DIR="$REPORT_DIR/zns/cold_process" bash tools/player-lab/scripts/tv-zns-source-feedback.sh
zns_cold_status=$?
FAILURE_STAGE=zns_warm_navigation
TV_COMPARISON_PHASE=warm_navigation TV_REPORT_DIR="$REPORT_DIR/zns/warm_navigation" bash tools/player-lab/scripts/tv-zns-source-feedback.sh
zns_warm_status=$?
FAILURE_STAGE=telesistema_cold_process
TV_COMPARISON_PHASE=cold_process TV_REPORT_DIR="$REPORT_DIR/telesistema/cold_process" bash tools/player-lab/scripts/tv-telesistema-source-feedback.sh
telesistema_cold_status=$?
FAILURE_STAGE=telesistema_warm_navigation
TV_COMPARISON_PHASE=warm_navigation TV_REPORT_DIR="$REPORT_DIR/telesistema/warm_navigation" bash tools/player-lab/scripts/tv-telesistema-source-feedback.sh
telesistema_warm_status=$?
set -e
FAILURE_STAGE=complete
if (( neutral_status != 0 )); then FAILURE_STAGE=neutral_qualification; fi
write_summary "$neutral_status" "$zns_cold_status" "$zns_warm_status" "$telesistema_cold_status" "$telesistema_warm_status" "$FAILURE_STAGE"
harness_status=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("harness_status","FAIL"))' "$REPORT_DIR/source-comparison-summary.json" 2>/dev/null || printf 'FAIL')
if [[ "$harness_status" != PASS ]]; then exit 1; fi
