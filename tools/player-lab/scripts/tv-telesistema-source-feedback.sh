#!/usr/bin/env bash
set -euo pipefail

PACKAGE="com.kulchaflo.tv.mk2.gv"
ACTIVITY="$PACKAGE/.app.GeckoBrowserActivity"
APK="app-gv/build/outputs/apk/universal/debug/app-gv-universal-debug.apk"
SOURCE_URL="https://telesistema11.com.do/en-vivo/"
REPORT_DIR="${TV_REPORT_DIR:-${RUNNER_TEMP:-/tmp}/tv-emulator-qualification/telesistema}"
export TV_REPORT_DIR="$REPORT_DIR"
COMPARISON_PHASE="${TV_COMPARISON_PHASE:-standalone}"
MAX_STARTUP_SECONDS=45
MAX_POST_DPAD_SECONDS=16
POLL_SECONDS=2
MAX_SCREENSHOT_BYTES=$((1024 * 1024))
if [[ "${TV_MAX_SCREENSHOT_BYTES:-}" =~ ^[0-9]+$ ]]; then MAX_SCREENSHOT_BYTES=$TV_MAX_SCREENSHOT_BYTES; fi

mkdir -p "$REPORT_DIR"
SCREENSHOT_METADATA_DIR="$REPORT_DIR/screenshot-metadata"
mkdir -p "$SCREENSHOT_METADATA_DIR"
export TV_TEST_PROFILE=telesistema
BOOT=unknown ABI=unknown LEANBACK=unknown INSTALL=unknown LAUNCH=unknown
DPAD_ACTION=not_sent BACK_ACTION=not_sent
MARKER_CONTEXT_STATUS=unavailable MARKER_CONTEXT_REASON=not_prepared MARKER_WRITE_STATUS=not_attempted
INITIAL_SCREENSHOT=missing BEFORE_DPAD_SCREENSHOT=missing AFTER_DPAD_IMMEDIATE_SCREENSHOT=missing
AFTER_DPAD_SCREENSHOT=missing AFTER_BACK_SCREENSHOT=missing
PASSIVE_SNAPSHOT='{}' AFTER_DPAD_SNAPSHOT='{}' AFTER_BACK_SNAPSHOT='{}'
STARTUP_WAIT_SECONDS=0 POST_DPAD_WAIT_SECONDS=0
FAILURE_STAGE=preflight
PROCESS_BEFORE=unknown PROCESS_AFTER=unknown PROCESS_ID_STABLE=unknown PROCESS_PID_BEFORE=
PROCESS_PID_EXPECTED= PROCESS_CONTINUITY_STATUS=yes PROCESS_SAMPLE_COUNT=0 PROCESS_DIAGNOSTIC_STATUS=success PROCESS_MONITOR_ENABLED=no FORCE_STOP_STATUS=unknown
BOUNDARY_CONTEXT_FILE="$REPORT_DIR/telesistema-boundary-context.json"

read_process_state() {
  local decoded
  decoded=$(python3 tools/player-lab/scripts/tv-provider-process.py probe --package "$PACKAGE" --tsv 2>/dev/null || printf 'unknown\t-\tcommand_unavailable')
  IFS=$'\t' read -r CURRENT_PROCESS_STATE CURRENT_PROCESS_PID CURRENT_PROCESS_DIAGNOSTIC <<< "$decoded"
}

observe_process() {
  [[ "$PROCESS_MONITOR_ENABLED" == yes ]] || return 0
  read_process_state
  ((PROCESS_SAMPLE_COUNT += 1))
  if [[ "$CURRENT_PROCESS_DIAGNOSTIC" != success ]]; then PROCESS_DIAGNOSTIC_STATUS=unknown; fi
  if [[ "$CURRENT_PROCESS_STATE" == absent ]]; then
    PROCESS_CONTINUITY_STATUS=no
  elif [[ "$CURRENT_PROCESS_STATE" != running || -z "$CURRENT_PROCESS_PID" ]]; then
    [[ "$PROCESS_CONTINUITY_STATUS" == no ]] || PROCESS_CONTINUITY_STATUS=unknown
  elif [[ -z "$PROCESS_PID_EXPECTED" || "$CURRENT_PROCESS_PID" != "$PROCESS_PID_EXPECTED" ]]; then
    PROCESS_CONTINUITY_STATUS=no
  fi
}

capture_screenshot() {
  local label="$1" remote="/sdcard/kf-telesistema-$1.png" path="$REPORT_DIR/telesistema-$1.png"
  local raw="$REPORT_DIR/.telesistema-$1-capture.png" metadata="$SCREENSHOT_METADATA_DIR/telesistema-$1.json" status=missing
  if [[ "${TV_CAPTURE_SCREENSHOTS:-yes}" == no ]]; then
    status=not_requested
    printf '{"status":"not_requested","format":"PNG","input_bytes":null,"stored_bytes":null,"original_width":null,"original_height":null,"stored_width":null,"stored_height":null,"downscaled":false}\n' > "$metadata"
    case "$label" in
      initial) INITIAL_SCREENSHOT=$status ;;
      before-dpad) BEFORE_DPAD_SCREENSHOT=$status ;;
      after-dpad-immediate) AFTER_DPAD_IMMEDIATE_SCREENSHOT=$status ;;
      after-dpad) AFTER_DPAD_SCREENSHOT=$status ;;
      after-back) AFTER_BACK_SCREENSHOT=$status ;;
      *) return 1 ;;
    esac
    return 0
  fi
  if timeout 8 adb shell screencap -p "$remote" >/dev/null 2>&1 \
    && timeout 8 adb pull "$remote" "$raw" >/dev/null 2>&1 && [[ -s "$raw" ]]; then
    if java tools/player-lab/scripts/tv-screenshot-bound.java "$raw" "$path" "$MAX_SCREENSHOT_BYTES" "$metadata" >/dev/null 2>&1; then
      status=captured
    else
      status=$(python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print(d.get("status","oversize"))' "$metadata" 2>/dev/null || printf 'missing')
      [[ "$status" == oversize || "$status" == invalid ]] || status=missing
    fi
  else
    printf '{"status":"missing","format":"PNG","input_bytes":null,"stored_bytes":null,"original_width":null,"original_height":null,"stored_width":null,"stored_height":null,"downscaled":false}\n' > "$metadata"
  fi
  rm -f "$raw"
  case "$label" in
    initial) INITIAL_SCREENSHOT=$status ;;
    before-dpad) BEFORE_DPAD_SCREENSHOT=$status ;;
    after-dpad-immediate) AFTER_DPAD_IMMEDIATE_SCREENSHOT=$status ;;
    after-dpad) AFTER_DPAD_SCREENSHOT=$status ;;
    after-back) AFTER_BACK_SCREENSHOT=$status ;;
    *) return 1 ;;
  esac
}

capture_state() {
  local label="$1" file="$REPORT_DIR/app-state-$1.json"
  timeout 15 python3 tools/player-lab/scripts/tv-emulator-state.py capture > "$file" 2>/dev/null || true
  if [[ ! -s "$file" ]]; then printf '{}\n' > "$file"; fi
}

capture_snapshot() {
  local label="$1" destination="$REPORT_DIR/telesistema-$1.json" snapshot='{}' anchor="${2:-}"
  observe_process
  if [[ -n "$anchor" ]]; then
    snapshot=$(timeout 9 python3 tools/player-lab/scripts/tv-telesistema-log-snapshot.py capture \
      --boundary-context-file "$anchor" --expected-phase "$COMPARISON_PHASE" 2>/dev/null || true)
  else
    snapshot=$(timeout 9 python3 tools/player-lab/scripts/tv-telesistema-log-snapshot.py capture 2>/dev/null || true)
  fi
  [[ "$snapshot" == \{*\} ]] || snapshot='{}'
  printf '%s\n' "$snapshot" > "$destination"
  observe_process
  case "$label" in
    passive) PASSIVE_SNAPSHOT="$snapshot" ;;
    after-dpad) AFTER_DPAD_SNAPSHOT="$snapshot" ;;
    after-back) AFTER_BACK_SNAPSHOT="$snapshot" ;;
  esac
}

read_snapshot() {
  printf '%s' "$1" | python3 -c '
import json,sys
try:
 d=json.load(sys.stdin)
 b=d.get("browser_media",{})
 count=b.get("position_sample_count")
 count=count if isinstance(count,int) and not isinstance(count,bool) and count >= 0 else 0
 values=[d.get("capture_status","incomplete"),d.get("official_top_level_page_start_count",0),d.get("official_top_level_page_stop_count",0),b.get("session_activated_count",0),b.get("session_deactivated_count",0),b.get("play_count",0),count,b.get("position_advanced","unknown"),b.get("time_to_first_position_ms"),b.get("last_position_bucket_seconds")]
 print("\t".join(str(x if x is not None else "unknown") for x in values))
except Exception:
 print("incomplete\t0\t0\t0\t0\t0\t0\tunknown\tunknown\tunknown")
' 2>/dev/null
}

write_receipt() {
  local original_status="$1"
  python3 - "$REPORT_DIR/telesistema-diagnostic-receipt.json" <<'PY'
import json, os, sys

def safe_status(value):
    return value if value in {"yes", "no", "unknown"} else "unknown"

def read_json(path):
    try:
        with open(path, encoding="utf-8") as stream:
            value = json.load(stream)
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}

def screenshot_metadata():
    result={}
    directory=os.path.join(report_dir,"screenshot-metadata")
    for label in ("initial","before-dpad","after-dpad-immediate","after-dpad","after-back"):
        value=read_json(os.path.join(directory,"telesistema-"+label+".json"))
        if not value: continue
        clean={"status":value.get("status") if value.get("status") in {"captured","missing","oversize","invalid","not_requested"} else "unknown",
               "format":"PNG","downscaled":value.get("downscaled") is True}
        for key in ("input_bytes","stored_bytes","original_width","original_height","stored_width","stored_height"):
            number=value.get(key)
            clean[key]=number if isinstance(number,int) and not isinstance(number,bool) and 0 <= number <= 100000000 else None
        result[label]=clean
    return result

report_dir=os.environ["TV_REPORT_DIR"]
passive=read_json(os.path.join(report_dir,"telesistema-passive.json"))
after_dpad=read_json(os.path.join(report_dir,"telesistema-after-dpad.json"))
after_back=read_json(os.path.join(report_dir,"telesistema-after-back.json"))
before_media=passive.get("browser_media",{})
after_media=after_dpad.get("browser_media",{})
def count(value):
    return value if isinstance(value,int) and not isinstance(value,bool) and 0 <= value <= 10000 else None
def observed(value, capture_status):
    value=count(value)
    return "unknown" if value is None or capture_status != "complete" else "yes" if value > 0 else "no"
def phase_status(value):
    return value if value in {"yes","no","unknown"} else "unknown"
phase=os.environ.get("TV_COMPARISON_PHASE","standalone")
phase=phase if phase in {"standalone","cold_process","warm_navigation"} else "unknown"
phase_data={
    "phase":phase,
    "force_stop_command_succeeded":"yes" if phase=="cold_process" and os.environ.get("TV_FORCE_STOP_STATUS")=="yes" else "no" if phase=="cold_process" and os.environ.get("TV_FORCE_STOP_STATUS")=="no" else "unknown" if phase=="cold_process" else "not_applicable",
    "process_stopped_before_navigation":"yes" if phase=="cold_process" and os.environ.get("TV_PROCESS_BEFORE")=="stopped" else "no" if phase=="cold_process" and os.environ.get("TV_PROCESS_BEFORE")=="running" else "unknown" if phase=="cold_process" else "not_applicable",
    "process_running_before_navigation":"yes" if phase=="warm_navigation" and os.environ.get("TV_PROCESS_BEFORE")=="running" else "no" if phase=="warm_navigation" else "not_applicable",
    "process_running_after_navigation":"yes" if os.environ.get("TV_PROCESS_AFTER")=="running" else "no" if os.environ.get("TV_PROCESS_AFTER")=="stopped" else "unknown",
    "same_process_after_navigation":phase_status(os.environ.get("TV_PROCESS_ID_STABLE","unknown")) if phase=="warm_navigation" else "not_applicable",
    "process_continuity_during_observation":phase_status(os.environ.get("TV_PROCESS_CONTINUITY_STATUS","unknown")),
    "process_observation_sample_count":int(os.environ.get("TV_PROCESS_SAMPLE_COUNT","0")) if os.environ.get("TV_PROCESS_SAMPLE_COUNT","0").isdigit() else 0,
    "process_probe_diagnostic_status":"yes" if os.environ.get("TV_PROCESS_DIAGNOSTIC_STATUS")=="success" else "unknown",
    "provider_navigation":passive.get("provider_navigation",{}),
    "provider_navigation_started":passive.get("provider_navigation",{}).get("top_level_started","unknown"),
    "provider_navigation_completed":passive.get("provider_navigation",{}).get("top_level_completed","unknown"),
    "post_navigation_media_association":passive.get("provider_navigation",{}).get("post_navigation_media_association","unknown"),
    "process_sampling_limit":"periodic adb pidof probes; a process exit and restart between polls may not be observed",
    "app_data_clear_command_dispatched":False,
    "browser_storage_policy":"retained_not_cleared",
}
input_phase=after_dpad.get("input_phase",{})
input_before=input_phase.get("at_or_before_pre_dispatch_boundary",{}) if isinstance(input_phase,dict) else {}
input_after=input_phase.get("after_pre_dispatch_boundary",{}) if isinstance(input_phase,dict) else {}
after_dpad_media=after_dpad.get("browser_media",{})
after_boundary=after_dpad.get("after_pre_dispatch_boundary",{})
report={
  "schema_version":1,
  "receipt_finalized":True,
  "commit":os.environ.get("GITHUB_SHA","unknown") if len(os.environ.get("GITHUB_SHA",""))==40 else "unknown",
  "selected_profile":"telesistema",
  "source":{"official_route":"requested","route_id":"telesistema11-official-en-vivo","url_capture":"disabled"},
  "system_image_target":os.environ.get("TV_SYSTEM_TARGET","unknown") if os.environ.get("TV_SYSTEM_TARGET") in {"android-tv","google-tv"} else "unknown",
  "harness_status":"PASS" if os.environ.get("TV_HARNESS_COMPLETED")=="yes" else "FAIL",
  "failure_stage":os.environ.get("TV_FAILURE_STAGE","unknown"),
  "infrastructure":{"emulator_boot":safe_status(os.environ.get("TV_BOOT")),"abi_x86_64":safe_status(os.environ.get("TV_ABI")),"leanback_feature":safe_status(os.environ.get("TV_LEANBACK")),"apk_install":safe_status(os.environ.get("TV_INSTALL")),"app_launch":safe_status(os.environ.get("TV_LAUNCH"))},
  "process_and_data_baseline":phase_data,
  "app_state":{name:read_json(os.path.join(report_dir,"app-state-"+name+".json")) for name in ("launch","before-dpad","after-dpad","after-back")},
  "actions":{"test_input":"adb KEYCODE_DPAD_RIGHT","test_input_sent":os.environ.get("TV_DPAD_ACTION","not_sent"),"test_input_dispatch_command_status":"success" if os.environ.get("TV_DPAD_ACTION")=="sent" else "failure" if os.environ.get("TV_DPAD_ACTION")=="failed" else "not_sent","marker_context_status":os.environ.get("TV_MARKER_CONTEXT_STATUS","unknown"),"marker_context_reason":os.environ.get("TV_MARKER_CONTEXT_REASON","unknown"),"marker_write_command_status":os.environ.get("TV_MARKER_WRITE_STATUS","not_attempted"),"back_sent":os.environ.get("TV_BACK_ACTION","not_sent"),"app_generated_hover_is_separate":True},
  "time_limits":{"passive_startup_seconds":45,"passive_startup_observed_seconds":int(os.environ.get("TV_STARTUP_WAIT_SECONDS","0")),"post_dpad_observation_seconds":16,"immediate_post_dpad_screenshot":"captured directly after adb input command returns; exact key delivery time is not observed","post_dpad_observed_seconds":int(os.environ.get("TV_POST_DPAD_WAIT_SECONDS","0")),"poll_interval_seconds":2,"maximum_screenshots_bytes_each":int(os.environ.get("TV_MAX_SCREENSHOT_BYTES","1048576")) if os.environ.get("TV_MAX_SCREENSHOT_BYTES","1048576").isdigit() else 1048576,"automatic_navigation_retries":0},
  "screenshots":{name:os.environ.get("TV_"+key,"missing") for name,key in (("after_launch","INITIAL_SCREENSHOT"),("before_test_dpad","BEFORE_DPAD_SCREENSHOT"),("immediately_after_test_dpad","AFTER_DPAD_IMMEDIATE_SCREENSHOT"),("after_test_dpad_observation","AFTER_DPAD_SCREENSHOT"),("after_back","AFTER_BACK_SCREENSHOT"))},
  "screenshot_metadata":screenshot_metadata(),
  "passive_before_test_dpad":{
    "capture_status":passive.get("capture_status","incomplete"),
    "official_page_started":observed(passive.get("official_top_level_page_start_count"),passive.get("capture_status")),
    "official_page_completed":observed(passive.get("official_top_level_page_stop_count"),passive.get("capture_status")),
    "browser_media_session_activated":observed(before_media.get("session_activated_count"),passive.get("capture_status")),
    "browser_media_play_observed":observed(before_media.get("play_count"),passive.get("capture_status")),
    "browser_media_position_advanced":safe_status(before_media.get("position_advanced")),
    "position_counter_reset":safe_status(before_media.get("position_counter_reset")),
    "position_sample_count":count(before_media.get("position_sample_count")),
    "time_to_first_position_ms":before_media.get("time_to_first_position_ms"),
    "time_to_first_progression_ms":before_media.get("time_to_first_progression_ms"),
    "app_generated_hover":passive.get("app_generated_telesistema_hover",{}),
  },
  "after_test_dpad":{"capture_status":after_dpad.get("capture_status","incomplete"),"anchor":after_dpad.get("observation_anchor",{}),"top_level_page_start_count_after_boundary":input_after.get("top_level_page_start_count"),"top_level_page_stop_count_after_boundary":input_after.get("top_level_page_stop_count"),"top_level_route_reload_observed_same_tab":phase_status(after_boundary.get("top_level_route_reload_observed_same_tab")),"player_instance_reload_observed":after_boundary.get("player_instance_reload_observed","unknown"),"embedded_frame_reload_observed":after_boundary.get("embedded_frame_reload_observed","unknown"),"same_tab_media_session_reactivation_observed":phase_status(after_boundary.get("same_tab_media_session_reactivation_observed")),"same_tab_media_session_cycle_observed":phase_status(after_boundary.get("same_tab_media_session_cycle_observed")),"media_session_event_association_status_same_tab":phase_status(after_boundary.get("media_session_event_association_status_same_tab")),"top_level_route_start_count_same_tab":count(after_boundary.get("top_level_route_start_count_same_tab")),"top_level_route_start_count_other_tab":count(after_boundary.get("top_level_route_start_count_other_tab")),"position_sample_count_after_boundary":input_after.get("position_sample_count"),"position_advanced_after_boundary":phase_status(input_after.get("position_advanced")),"position_counter_reset_after_boundary":phase_status(input_after.get("position_counter_reset")),"position_reset_same_tab_after_boundary":phase_status(after_boundary.get("position_reset_same_tab")),"position_sample_count_before_boundary_same_tab":count(after_boundary.get("position_samples_before_boundary_same_tab")),"position_sample_count_after_boundary_same_tab":count(after_boundary.get("position_samples_after_boundary_same_tab")),"position_sample_association_status_same_tab":phase_status(after_boundary.get("position_sample_association_status_same_tab")),"time_to_first_position_ms_after_boundary":input_after.get("time_to_first_position_ms_after_boundary"),"time_to_first_progression_ms_after_boundary":input_after.get("time_to_first_progression_ms_after_boundary"),"position_advanced_at_or_before_boundary_in_same_capture":phase_status(input_before.get("position_advanced")),"media_session_event_counts_after_boundary":after_boundary.get("media_session_events_same_tab",{}),"viewport_alignment_event_count_after_boundary":count(after_boundary.get("viewport_alignment_event_count")),"app_generated_hover":after_dpad.get("app_generated_telesistema_hover",{})},
  "telesistema_transport_state":{"status":"visual_evidence_captured" if os.environ.get("TV_BEFORE_DPAD_SCREENSHOT")=="captured" or os.environ.get("TV_AFTER_DPAD_IMMEDIATE_SCREENSHOT")=="captured" else "visual_evidence_unavailable","passive_baseline_screenshot":os.environ.get("TV_BEFORE_DPAD_SCREENSHOT","missing"),"immediate_after_wake_screenshot":os.environ.get("TV_AFTER_DPAD_IMMEDIATE_SCREENSHOT","missing"),"muted":None,"reported_volume":None,"play_pause_state":None,"current_player_mute_volume_and_transport_state":"not_exposed_by_current_app_instrumentation; visual indicator is preserved in bounded screenshots for review","browser_media_events_after_boundary":after_boundary.get("media_session_events_same_tab",{}),"media_time_advanced_after_boundary":phase_status(input_after.get("position_advanced")),"media_time_counter_reset_after_boundary":phase_status(after_boundary.get("position_reset_same_tab")),"audio_output":"not_tested","interpretation":"captured screenshots and browser media telemetry do not establish audible output or visible moving picture"},
  "association_limit":"the log marker is a pre-dispatch timestamp boundary, not the exact input delivery time; temporal order does not establish causation; embedded-frame navigation is not observed by the app-level logger",
  "moving_picture":"not_tested","audio_output":"not_tested","physical_bravia_acceptance":"not_tested",
  "source_cause":"not_established",
}
destination=os.path.join(report_dir,"telesistema-diagnostic-receipt.json")
with open(destination,"w",encoding="utf-8") as stream:
    json.dump(report,stream,indent=2)
    stream.write("\n")
summary=os.environ.get("GITHUB_STEP_SUMMARY")
if summary:
    with open(summary,"a",encoding="utf-8") as stream:
        stream.write("## Telesistema bounded virtual observation\n\n")
        stream.write(f"- Harness: `{report['harness_status']}`; selected image: `{report['system_image_target']}`\n")
        stream.write(f"- Process/data: `{phase_data['phase']}`; stopped before cold launch `{phase_data['process_stopped_before_navigation']}`; same process on warm nav `{phase_data['same_process_after_navigation']}`; app/browser data clear `{phase_data['app_data_clear_command_dispatched']}`\n")
        stream.write(f"- Before test D-pad: page completed `{report['passive_before_test_dpad']['official_page_completed']}`, media time advanced `{report['passive_before_test_dpad']['browser_media_position_advanced']}`; passive transport screenshot `{report['telesistema_transport_state']['passive_baseline_screenshot']}`\n")
        stream.write(f"- Official route page starts observed/time-associated `{phase_data['provider_navigation'].get('route_page_start_count','unknown')}/{phase_data['provider_navigation'].get('route_page_start_timestamp_count','unknown')}`; requested-navigation association `{phase_data['provider_navigation'].get('requested_navigation_association','unknown')}`\n")
        stream.write(f"- Test D-pad dispatch command `{report['actions']['test_input_dispatch_command_status']}`; marker context/write `{report['actions']['marker_context_status']}/{report['actions']['marker_write_command_status']}`; marker capture `{report['after_test_dpad']['anchor'].get('marker_log_capture_status','unknown')}`; immediate transport screenshot `{report['telesistema_transport_state']['immediate_after_wake_screenshot']}`; mute/volume/play-pause state `{report['telesistema_transport_state']['muted']}/{report['telesistema_transport_state']['reported_volume']}/{report['telesistema_transport_state']['play_pause_state']}` (not exposed by app logs); validated boundary `{report['after_test_dpad']['anchor'].get('status','unknown')}/{report['after_test_dpad']['anchor'].get('validation_reason','unknown')}`; post-boundary progression/reset `{report['after_test_dpad']['position_advanced_after_boundary']}/{report['after_test_dpad']['position_reset_same_tab_after_boundary']}`; same-tab top-level route reload `{report['after_test_dpad']['top_level_route_reload_observed_same_tab']}`; media reactivation/cycle `{report['after_test_dpad']['same_tab_media_session_reactivation_observed']}/{report['after_test_dpad']['same_tab_media_session_cycle_observed']}`\n")
        stream.write("- These are browser media/session observations, not verified moving picture, audio, or physical TV acceptance. Sequence alone does not establish cause.\n")
PY
}

finish() {
  local original_status=$?
  trap - EXIT
  if [[ "$original_status" == 0 && "$DPAD_ACTION" == sent && "$BACK_ACTION" == sent ]]; then
    TV_HARNESS_COMPLETED=yes
  else
    TV_HARNESS_COMPLETED=no
    if [[ "$FAILURE_STAGE" == preflight && "$BOOT" == yes ]]; then FAILURE_STAGE=diagnostic; fi
  fi
  export TV_HARNESS_COMPLETED TV_FAILURE_STAGE="$FAILURE_STAGE" TV_BOOT="$BOOT" TV_ABI="$ABI" TV_LEANBACK="$LEANBACK"
  export TV_INSTALL="$INSTALL" TV_LAUNCH="$LAUNCH" TV_DPAD_ACTION="$DPAD_ACTION" TV_BACK_ACTION="$BACK_ACTION"
  export TV_MARKER_CONTEXT_STATUS="$MARKER_CONTEXT_STATUS" TV_MARKER_CONTEXT_REASON="$MARKER_CONTEXT_REASON" TV_MARKER_WRITE_STATUS="$MARKER_WRITE_STATUS"
  export TV_COMPARISON_PHASE="$COMPARISON_PHASE" TV_PROCESS_BEFORE="$PROCESS_BEFORE" TV_PROCESS_AFTER="$PROCESS_AFTER" TV_PROCESS_ID_STABLE="$PROCESS_ID_STABLE"
  export TV_FORCE_STOP_STATUS="$FORCE_STOP_STATUS" TV_PROCESS_CONTINUITY_STATUS="$PROCESS_CONTINUITY_STATUS" TV_PROCESS_SAMPLE_COUNT="$PROCESS_SAMPLE_COUNT" TV_PROCESS_DIAGNOSTIC_STATUS="$PROCESS_DIAGNOSTIC_STATUS"
  export TV_STARTUP_WAIT_SECONDS="$STARTUP_WAIT_SECONDS" TV_POST_DPAD_WAIT_SECONDS="$POST_DPAD_WAIT_SECONDS"
  export TV_INITIAL_SCREENSHOT="$INITIAL_SCREENSHOT" TV_BEFORE_DPAD_SCREENSHOT="$BEFORE_DPAD_SCREENSHOT"
  export TV_AFTER_DPAD_IMMEDIATE_SCREENSHOT="$AFTER_DPAD_IMMEDIATE_SCREENSHOT"
  export TV_AFTER_DPAD_SCREENSHOT="$AFTER_DPAD_SCREENSHOT" TV_AFTER_BACK_SCREENSHOT="$AFTER_BACK_SCREENSHOT"
  write_receipt "$original_status"
  cat "$REPORT_DIR/telesistema-diagnostic-receipt.json"
}
trap finish EXIT

test -s "$APK" || { echo "Universal debug APK missing" >&2; exit 1; }

FAILURE_STAGE=emulator_boot
adb wait-for-device
[[ "$(adb shell getprop sys.boot_completed | tr -d '\r')" == "1" ]] || exit 1
BOOT=yes
[[ "$(adb shell getprop ro.product.cpu.abi | tr -d '\r')" == "x86_64" ]] || exit 1
ABI=yes
FEATURES=$(adb shell pm list features)
grep -Fq "android.software.leanback" <<< "$FEATURES" || exit 1
LEANBACK=yes

FAILURE_STAGE=apk_install
case "$COMPARISON_PHASE" in
  cold_process)
    adb install -r "$APK" >/dev/null
    if adb shell am force-stop "$PACKAGE" >/dev/null 2>&1; then FORCE_STOP_STATUS=yes; else FORCE_STOP_STATUS=no; fi
    read_process_state
    if [[ "$CURRENT_PROCESS_DIAGNOSTIC" != success ]]; then
      PROCESS_BEFORE=unknown PROCESS_DIAGNOSTIC_STATUS=unknown
      echo "Cold-process baseline unknown: process probe did not complete" >&2
      exit 1
    elif [[ "$CURRENT_PROCESS_STATE" == running ]]; then
      PROCESS_BEFORE=running
      echo "Cold-process baseline failed: process remained after force-stop" >&2
      exit 1
    elif [[ "$CURRENT_PROCESS_STATE" == absent ]]; then
      PROCESS_BEFORE=stopped
    else
      PROCESS_BEFORE=unknown
      echo "Cold-process baseline unknown: absence was not confirmed" >&2
      exit 1
    fi
    INSTALL=yes
    ;;
  warm_navigation)
    read_process_state
    if [[ "$CURRENT_PROCESS_DIAGNOSTIC" != success ]]; then
      PROCESS_BEFORE=unknown PROCESS_DIAGNOSTIC_STATUS=unknown
      echo "Warm-navigation baseline unknown: process probe did not complete" >&2
      exit 1
    elif [[ "$CURRENT_PROCESS_STATE" == absent ]]; then
      PROCESS_BEFORE=stopped
      echo "Warm-navigation baseline unavailable: app process was not running" >&2
      exit 1
    elif [[ "$CURRENT_PROCESS_STATE" != running ]]; then
      PROCESS_BEFORE=unknown
      echo "Warm-navigation baseline unknown: running process was not confirmed" >&2
      exit 1
    fi
    PROCESS_BEFORE=running
    PROCESS_PID_BEFORE="$CURRENT_PROCESS_PID"
    PROCESS_PID_EXPECTED="$CURRENT_PROCESS_PID"
    INSTALL=yes
    ;;
  standalone)
    adb install -r "$APK" >/dev/null
    INSTALL=yes
    ;;
  *) echo "Unknown comparison phase" >&2; exit 2 ;;
esac
adb logcat -c

FAILURE_STAGE=launch
launch_output=$(adb shell am start -W -n "$ACTIVITY" -e url "$SOURCE_URL" 2>&1) || exit 1
if grep -Eq '^Status:[[:space:]]*ok[[:space:]]*$' <<< "$launch_output"; then LAUNCH=yes; else exit 1; fi
unset launch_output
read_process_state
if [[ "$CURRENT_PROCESS_DIAGNOSTIC" != success ]]; then
  PROCESS_AFTER=unknown PROCESS_DIAGNOSTIC_STATUS=unknown
elif [[ "$CURRENT_PROCESS_STATE" == running ]]; then
  PROCESS_AFTER=running
  if [[ -z "$PROCESS_PID_EXPECTED" ]]; then PROCESS_PID_EXPECTED="$CURRENT_PROCESS_PID"; fi
  if [[ "$COMPARISON_PHASE" == warm_navigation ]]; then
    [[ "$CURRENT_PROCESS_PID" == "$PROCESS_PID_BEFORE" ]] && PROCESS_ID_STABLE=yes || PROCESS_ID_STABLE=no
  fi
elif [[ "$CURRENT_PROCESS_STATE" == absent ]]; then
  PROCESS_AFTER=stopped
else
  PROCESS_AFTER=unknown
fi
if [[ "$COMPARISON_PHASE" != standalone && "$PROCESS_AFTER" != running ]]; then
  echo "App process was not observed after provider navigation" >&2
  exit 1
fi
if [[ "$COMPARISON_PHASE" != standalone ]]; then PROCESS_MONITOR_ENABLED=yes; observe_process; fi
capture_screenshot initial
capture_state launch

FAILURE_STAGE=passive_observation
started_at=$SECONDS
progress_at=0
while (( SECONDS - started_at < MAX_STARTUP_SECONDS )); do
  capture_snapshot passive
  fields=$(read_snapshot "$PASSIVE_SNAPSHOT")
  IFS=$'\t' read -r capture_status page_starts page_stops activated deactivated play_count position_samples position_advanced time_to_position last_position <<< "$fields"
  if [[ "$position_advanced" == yes ]]; then
    (( progress_at == 0 )) && progress_at=$SECONDS
    if (( position_samples >= 2 && SECONDS - progress_at >= 6 )); then break; fi
  fi
  if [[ "$position_advanced" != yes ]]; then progress_at=0; fi
  sleep "$POLL_SECONDS"
done
STARTUP_WAIT_SECONDS=$((SECONDS - started_at))
capture_snapshot passive
capture_screenshot before-dpad
capture_state before-dpad
[[ -s "$REPORT_DIR/telesistema-passive.json" ]] || exit 1

FAILURE_STAGE=test_dpad_observation
marker_id=$(python3 -c 'import secrets; print(secrets.token_hex(16))')
device_serial=$(timeout 3 adb get-serialno 2>/dev/null || true)
if [[ "$device_serial" =~ ^[A-Za-z0-9._:-]{1,128}$ ]]; then
  printf '%s' "$PASSIVE_SNAPSHOT" | python3 tools/player-lab/scripts/tv-telesistema-log-snapshot.py prepare-boundary \
    --phase "$COMPARISON_PHASE" --device-serial "$device_serial" --marker-id "$marker_id" \
    > "$BOUNDARY_CONTEXT_FILE"
else
  printf '{"status":"unknown","reason":"device_identity_unavailable"}\n' > "$BOUNDARY_CONTEXT_FILE"
fi
marker_fields=$(python3 - "$BOUNDARY_CONTEXT_FILE" <<'PY'
import json,re,sys
try:
    value=json.load(open(sys.argv[1],encoding="utf-8"))
except (OSError,ValueError):
    value={}
phase=value.get("phase")
marker=value.get("marker_id")
device=value.get("device_fingerprint")
nav=value.get("navigation_fingerprint")
tab=value.get("tab_fingerprint")
valid=(value.get("status")=="prepared" and phase in {"standalone","cold_process","warm_navigation"}
       and re.fullmatch(r"[a-f0-9]{32}",str(marker))
       and all(re.fullmatch(r"[a-f0-9]{16}",str(item)) for item in (device,nav,tab)))
print("\t".join(("yes",str(marker),str(phase),str(device),str(nav),str(tab))) if valid else "no")
PY
)
IFS=$'\t' read -r marker_ready marker_nonce marker_phase marker_device marker_nav marker_tab <<< "$marker_fields"
if [[ "$marker_ready" == yes ]]; then
  MARKER_CONTEXT_STATUS=prepared MARKER_CONTEXT_REASON=prepared
  marker_message="boundary marker=$marker_nonce phase=$marker_phase device=$marker_device nav=$marker_nav tab=$marker_tab"
  if adb shell "log -t KfTvTestInput '$marker_message'"; then MARKER_WRITE_STATUS=written; else MARKER_WRITE_STATUS=failed; fi
else
  MARKER_CONTEXT_REASON=$(python3 - "$BOUNDARY_CONTEXT_FILE" <<'PY'
import json,re,sys
try: value=json.load(open(sys.argv[1],encoding="utf-8"))
except (OSError,ValueError): value={}
reason=value.get("reason","context_unavailable")
print(reason if re.fullmatch(r"[a-z_]{1,64}",str(reason)) else "context_unavailable")
PY
)
  if adb shell input keyevent KEYCODE_DPAD_RIGHT; then DPAD_ACTION=sent; else DPAD_ACTION=failed; fi
fi
if [[ "$marker_ready" == yes ]]; then
  if adb shell input keyevent KEYCODE_DPAD_RIGHT; then DPAD_ACTION=sent; else DPAD_ACTION=failed; fi
fi
capture_screenshot after-dpad-immediate
dpad_started=$SECONDS
while (( SECONDS - dpad_started < MAX_POST_DPAD_SECONDS )); do
  capture_snapshot after-dpad "$BOUNDARY_CONTEXT_FILE"
  sleep "$POLL_SECONDS"
done
POST_DPAD_WAIT_SECONDS=$((SECONDS - dpad_started))
capture_snapshot after-dpad "$BOUNDARY_CONTEXT_FILE"
capture_screenshot after-dpad
capture_state after-dpad
if [[ "$COMPARISON_PHASE" != standalone ]]; then PROCESS_MONITOR_ENABLED=no; fi

FAILURE_STAGE=back_observation
adb shell input keyevent KEYCODE_BACK
BACK_ACTION=sent
sleep 2
capture_snapshot after-back
capture_screenshot after-back
capture_state after-back

FAILURE_STAGE=complete
