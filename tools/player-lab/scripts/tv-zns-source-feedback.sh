#!/usr/bin/env bash
set -euo pipefail

# Explicitly selected, on-demand observation of the official ZNS browser route.
# It never starts, unmutes, or raises the volume of a video element.
PACKAGE="com.kulchaflo.tv.mk2.gv"
ACTIVITY="$PACKAGE/.app.GeckoBrowserActivity"
APK="app-gv/build/outputs/apk/universal/debug/app-gv-universal-debug.apk"
REPORT_DIR="${TV_REPORT_DIR:-${RUNNER_TEMP:-/tmp}/tv-emulator-qualification}"
RECEIPT="$REPORT_DIR/zns-diagnostic-receipt.json"
ATTEMPT_SCREENSHOT_DIR="$REPORT_DIR/navigation-attempts"
SOURCE_URL="https://znsbahamas.com/"
STAGE="preflight"
MAX_SCREENSHOT_BYTES=$((4 * 1024 * 1024))
MAX_NAVIGATION_POLLS=15
POLL_INTERVAL_SECONDS=2
MIN_POST_EMBED_POLLS=5
MAX_NAVIGATION_SECONDS_PER_ATTEMPT=45
MAX_LOG_SNAPSHOT_SECONDS=6
COMPARISON_PHASE="${TV_COMPARISON_PHASE:-standalone}"
TV_PROCESS_BEFORE=unknown TV_PROCESS_AFTER=unknown TV_PROCESS_ID_STABLE=unknown TV_PROCESS_PID_BEFORE=
TV_PROCESS_PID_EXPECTED= TV_PROCESS_CONTINUITY_STATUS=yes TV_PROCESS_SAMPLE_COUNT=0 TV_PROCESS_DIAGNOSTIC_STATUS=success TV_PROCESS_MONITOR_ENABLED=no
TV_TIME_TO_FIRST_ADVANCEMENT_OBSERVED_SECONDS=unknown TV_NAV_REQUEST_STARTED_SECONDS=0
export TV_PROCESS_BEFORE TV_PROCESS_AFTER TV_PROCESS_ID_STABLE TV_TIME_TO_FIRST_ADVANCEMENT_OBSERVED_SECONDS
export TV_PROCESS_CONTINUITY_STATUS TV_PROCESS_SAMPLE_COUNT TV_PROCESS_DIAGNOSTIC_STATUS
if [[ "${TV_MAX_SCREENSHOT_BYTES:-}" =~ ^[0-9]+$ ]]; then MAX_SCREENSHOT_BYTES=$TV_MAX_SCREENSHOT_BYTES; fi

mkdir -p "$REPORT_DIR"
mkdir -p "$ATTEMPT_SCREENSHOT_DIR"
SCREENSHOT_METADATA_DIR="$REPORT_DIR/screenshot-metadata"
mkdir -p "$SCREENSHOT_METADATA_DIR"
export TV_SCREENSHOT_METADATA_DIR
export TV_TEST_PROFILE=zns TV_ZNS_SOURCE_URL="$SOURCE_URL"
export TV_EMULATOR_BOOT=no TV_APK_INSTALL=unknown TV_APP_LAUNCH=unknown
export TV_LAUNCH_STATUS=unknown TV_FAILURE_STAGE=
export TV_LOG_CAPTURE=incomplete TV_ZNS_PHASES= TV_TIME_ADVANCED=no
export TV_PLAYER_READY=unknown TV_PLAYER_PAUSED=unknown TV_PLAYER_MUTED=unknown TV_PLAYER_VOLUME=unknown
export TV_ZNS_MEDIA_DIAGNOSTICS='{}'
export TV_BROWSER_SESSION_CONFIGURED=unknown TV_BROWSER_VIEW_ATTACHED=unknown
export TV_ZNS_NAVIGATION_REQUESTED=unknown TV_ZNS_NAVIGATION_STARTED=unknown
export TV_ZNS_NAVIGATION_COMPLETED=unknown TV_ZNS_NAVIGATION_FAILED=unknown
export TV_CONTINUATION_MODE=not_used TV_CONTINUATION_WAIT=no TV_CONTINUATION_KEYS_WITHHELD=no
export TV_FAILURE_CAPTURED=no
export TV_IFRAME_LOAD_WATCH_ATTACHED=unknown TV_IFRAME_LOAD_EVENT_AFTER_WATCH=unknown
export TV_EMBEDDED_HELPER_ACTIVE=unknown TV_CURRENT_ZNS_SNAPSHOT='{}'
export TV_TRANSPORT_BEFORE_SNAPSHOT='{}' TV_TRANSPORT_AFTER_SNAPSHOT='{}'
export TV_TRANSPORT_WAKE_DISPATCH=unknown TV_TRANSPORT_BOUNDARY_CONTEXT_FILE="$REPORT_DIR/zns-transport-boundary-context.json"
TV_TRANSPORT_MARKER_CONTEXT_STATUS=unavailable TV_TRANSPORT_MARKER_CONTEXT_REASON=not_prepared TV_TRANSPORT_MARKER_WRITE_STATUS=not_attempted
export TV_NAVIGATION_ATTEMPTS_JSON='[]'
for checkpoint in LAUNCH DPAD BACK FAILURE; do
  printf -v "TV_${checkpoint}_PROCESS" '%s' unknown
  printf -v "TV_${checkpoint}_FOREGROUND" '%s' unknown
  printf -v "TV_${checkpoint}_FOCUS" '%s' unknown
  printf -v "TV_${checkpoint}_PIDOF_DIAGNOSTIC" '%s' unavailable
  printf -v "TV_${checkpoint}_ACTIVITY_DIAGNOSTIC" '%s' command_unavailable
  printf -v "TV_${checkpoint}_FOCUS_DIAGNOSTIC" '%s' command_unavailable
  printf -v "TV_${checkpoint}_WINDOW_MANAGER_FOCUS_DIAGNOSTIC" '%s' command_unavailable
  printf -v "TV_${checkpoint}_INPUT_FOCUS_DIAGNOSTIC" '%s' command_unavailable
  printf -v "TV_${checkpoint}_FOCUS_SOURCE" '%s' unknown
  export "TV_${checkpoint}_PROCESS" "TV_${checkpoint}_FOREGROUND" "TV_${checkpoint}_FOCUS"
  export "TV_${checkpoint}_PIDOF_DIAGNOSTIC" "TV_${checkpoint}_ACTIVITY_DIAGNOSTIC" "TV_${checkpoint}_FOCUS_DIAGNOSTIC"
  export "TV_${checkpoint}_WINDOW_MANAGER_FOCUS_DIAGNOSTIC" "TV_${checkpoint}_INPUT_FOCUS_DIAGNOSTIC" "TV_${checkpoint}_FOCUS_SOURCE"
done
export TV_SCREENSHOT_LAUNCH=missing TV_SCREENSHOT_DPAD=missing
export TV_SCREENSHOT_BACK=missing TV_SCREENSHOT_FAILURE=missing
export TV_SCREENSHOT_TRANSPORT_BEFORE=missing TV_SCREENSHOT_TRANSPORT_AFTER=missing TV_SCREENSHOT_TRANSPORT_SETTLED=missing
export TV_ATTEMPT1_BEFORE_SCREENSHOT=missing TV_ATTEMPT1_AFTER_SCREENSHOT=missing
export TV_ATTEMPT2_BEFORE_SCREENSHOT=missing TV_ATTEMPT2_AFTER_SCREENSHOT=missing
export TV_DPAD_DISPATCH=no TV_BACK_DISPATCH=no
export TV_FORCE_STOP_STATUS=unknown

observe_process() {
  [[ "$TV_PROCESS_MONITOR_ENABLED" == yes ]] || return 0
  local state pid diagnostic
  read_process_state
  state="$CURRENT_PROCESS_STATE" pid="$CURRENT_PROCESS_PID" diagnostic="$CURRENT_PROCESS_DIAGNOSTIC"
  ((TV_PROCESS_SAMPLE_COUNT += 1))
  if [[ "$diagnostic" != success ]]; then TV_PROCESS_DIAGNOSTIC_STATUS=unknown; fi
  if [[ "$state" == absent ]]; then
    TV_PROCESS_CONTINUITY_STATUS=no
  elif [[ "$state" != running || -z "$pid" ]]; then
    [[ "$TV_PROCESS_CONTINUITY_STATUS" == no ]] || TV_PROCESS_CONTINUITY_STATUS=unknown
  elif [[ -z "$TV_PROCESS_PID_EXPECTED" || "$pid" != "$TV_PROCESS_PID_EXPECTED" ]]; then
    TV_PROCESS_CONTINUITY_STATUS=no
  fi
  export TV_PROCESS_CONTINUITY_STATUS TV_PROCESS_SAMPLE_COUNT TV_PROCESS_DIAGNOSTIC_STATUS
}

read_process_state() {
  local decoded
  decoded=$(python3 tools/player-lab/scripts/tv-provider-process.py probe --package "$PACKAGE" --tsv 2>/dev/null || printf 'unknown\t-\tcommand_unavailable')
  IFS=$'\t' read -r CURRENT_PROCESS_STATE CURRENT_PROCESS_PID CURRENT_PROCESS_DIAGNOSTIC <<< "$decoded"
}

capture_screenshot() {
  local phase="$1" label="$1" remote local_path raw metadata status=missing attempt_status_name=
  case "$phase" in
    launch) remote=/sdcard/kf-zns-after-launch.png; local_path="$REPORT_DIR/zns-after-launch.png" ;;
    dpad) remote=/sdcard/kf-zns-after-dpad.png; local_path="$REPORT_DIR/zns-after-dpad.png" ;;
    back) remote=/sdcard/kf-zns-after-back.png; local_path="$REPORT_DIR/zns-after-back.png" ;;
    failure) remote=/sdcard/kf-zns-after-failure.png; local_path="$REPORT_DIR/zns-after-failure.png" ;;
    transport-before) remote=/sdcard/kf-zns-transport-before-wake.png; local_path="$REPORT_DIR/zns-transport-before-wake.png" ;;
    transport-after) remote=/sdcard/kf-zns-transport-after-wake.png; local_path="$REPORT_DIR/zns-transport-after-wake.png" ;;
    transport-settled) remote=/sdcard/kf-zns-transport-settled.png; local_path="$REPORT_DIR/zns-transport-settled.png" ;;
    attempt-1-before) remote=/sdcard/kf-zns-attempt-1-before.png; local_path="$ATTEMPT_SCREENSHOT_DIR/zns-attempt-1-before.png"; attempt_status_name=TV_ATTEMPT1_BEFORE_SCREENSHOT ;;
    attempt-1-after) remote=/sdcard/kf-zns-attempt-1-after.png; local_path="$ATTEMPT_SCREENSHOT_DIR/zns-attempt-1-after.png"; attempt_status_name=TV_ATTEMPT1_AFTER_SCREENSHOT ;;
    attempt-2-before) remote=/sdcard/kf-zns-attempt-2-before.png; local_path="$ATTEMPT_SCREENSHOT_DIR/zns-attempt-2-before.png"; attempt_status_name=TV_ATTEMPT2_BEFORE_SCREENSHOT ;;
    attempt-2-after) remote=/sdcard/kf-zns-attempt-2-after.png; local_path="$ATTEMPT_SCREENSHOT_DIR/zns-attempt-2-after.png"; attempt_status_name=TV_ATTEMPT2_AFTER_SCREENSHOT ;;
    *) return 0 ;;
  esac
  raw="$REPORT_DIR/.zns-$phase-capture.png"
  metadata="$SCREENSHOT_METADATA_DIR/zns-$phase.json"
  if [[ "${TV_CAPTURE_SCREENSHOTS:-yes}" == no ]]; then
    status=not_requested
    if [[ -n "$attempt_status_name" ]]; then
      printf -v "$attempt_status_name" '%s' "$status"
      export "$attempt_status_name"
    else
      label=${label^^}
      label=${label//-/_}
      printf -v "TV_SCREENSHOT_${label}" '%s' "$status"
      export "TV_SCREENSHOT_${label}"
    fi
    printf '{"status":"not_requested","format":"PNG","input_bytes":null,"stored_bytes":null,"original_width":null,"original_height":null,"stored_width":null,"stored_height":null,"downscaled":false}\n' > "$metadata"
    return 0
  fi
  if timeout 8 adb shell screencap -p "$remote" >/dev/null 2>&1 \
    && timeout 8 adb pull "$remote" "$raw" >/dev/null 2>&1 \
    && [[ -s "$raw" ]]; then
    if java tools/player-lab/scripts/tv-screenshot-bound.java "$raw" "$local_path" "$MAX_SCREENSHOT_BYTES" "$metadata" >/dev/null 2>&1; then
      status=captured
    else
      status=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("status","oversize"))' "$metadata" 2>/dev/null || printf 'missing')
      [[ "$status" == oversize || "$status" == invalid ]] || status=missing
    fi
  else
    rm -f "$local_path"
    printf '{"status":"missing","format":"PNG","input_bytes":null,"stored_bytes":null,"original_width":null,"original_height":null,"stored_width":null,"stored_height":null,"downscaled":false}\n' > "$metadata"
  fi
  rm -f "$raw"
  if [[ -n "$attempt_status_name" ]]; then
    printf -v "$attempt_status_name" '%s' "$status"
    export "$attempt_status_name"
  else
    label=${label^^}
    label=${label//-/_}
    printf -v "TV_SCREENSHOT_${label}" '%s' "$status"
    export "TV_SCREENSHOT_${label}"
  fi
}

capture_app_state() {
  local label="$1" state_json decoded
  state_json=$(python3 tools/player-lab/scripts/tv-emulator-state.py capture 2>/dev/null || true)
  decoded=$(printf '%s' "$state_json" | python3 -c '
import json,re,sys
try:
 d=json.load(sys.stdin)
 state=[d.get("process","unknown"),d.get("activity_foreground","unknown"),d.get("window_focus","unknown")]
 diag=d.get("diagnostics",{})
 details=[diag.get("pidof","unavailable"),diag.get("activity_foreground","command_unavailable"),diag.get("window_focus","command_unavailable"),diag.get("window_manager_focus","command_unavailable"),diag.get("input_focus","command_unavailable")]
 source=diag.get("focus_source","unknown")
 statuses={"yes","no","unknown"}
 allowed={"target_process","process_absent","unavailable","unparseable","output_truncated","too_many_entries","target_component","other_component","input_target_window","input_other_window","focus_signal_conflict","entry_missing","entry_unparsed","ambiguous_components","command_timeout","command_unavailable"}
 sources={"window_manager","input_dispatcher","both","conflict","unknown"}
 values=[value if isinstance(value,str) and value in statuses else "unknown" for value in state]
 values += [value if isinstance(value,str) and value in allowed else "unavailable" for value in details]
 values.append(source if isinstance(source,str) and source in sources else "unknown")
 print("\t".join(values))
except Exception:
 print("unknown\tunknown\tunknown\tunavailable\tcommand_unavailable\tcommand_unavailable\tcommand_unavailable\tcommand_unavailable\tunknown")
' 2>/dev/null || printf 'unknown\tunknown\tunknown\tunavailable\tcommand_unavailable\tcommand_unavailable\tcommand_unavailable\tcommand_unavailable\tunknown')
  local process foreground focus pidof_diag activity_diag focus_diag window_manager_diag input_diag focus_source
  IFS=$'\t' read -r process foreground focus pidof_diag activity_diag focus_diag window_manager_diag input_diag focus_source <<< "$decoded"
  printf -v "TV_${label}_PROCESS" '%s' "${process:-unknown}"
  printf -v "TV_${label}_FOREGROUND" '%s' "${foreground:-unknown}"
  printf -v "TV_${label}_FOCUS" '%s' "${focus:-unknown}"
  printf -v "TV_${label}_PIDOF_DIAGNOSTIC" '%s' "${pidof_diag:-unavailable}"
  printf -v "TV_${label}_ACTIVITY_DIAGNOSTIC" '%s' "${activity_diag:-command_unavailable}"
  printf -v "TV_${label}_FOCUS_DIAGNOSTIC" '%s' "${focus_diag:-command_unavailable}"
  printf -v "TV_${label}_WINDOW_MANAGER_FOCUS_DIAGNOSTIC" '%s' "${window_manager_diag:-command_unavailable}"
  printf -v "TV_${label}_INPUT_FOCUS_DIAGNOSTIC" '%s' "${input_diag:-command_unavailable}"
  printf -v "TV_${label}_FOCUS_SOURCE" '%s' "${focus_source:-unknown}"
  export "TV_${label}_PROCESS" "TV_${label}_FOREGROUND" "TV_${label}_FOCUS"
  export "TV_${label}_PIDOF_DIAGNOSTIC" "TV_${label}_ACTIVITY_DIAGNOSTIC" "TV_${label}_FOCUS_DIAGNOSTIC"
  export "TV_${label}_WINDOW_MANAGER_FOCUS_DIAGNOSTIC" "TV_${label}_INPUT_FOCUS_DIAGNOSTIC" "TV_${label}_FOCUS_SOURCE"
  [[ "$process" == yes && "$foreground" == yes && "$focus" == yes ]]
}

check_app_state() {
  capture_app_state "$1"
}

capture_player_observations() {
  local snapshot decoded boundary_file="${1:-}"
  observe_process
  if [[ -n "$boundary_file" && -s "$boundary_file" ]]; then
    snapshot=$(timeout "${MAX_LOG_SNAPSHOT_SECONDS}s" python3 tools/player-lab/scripts/tv-zns-log-snapshot.py capture \
      --boundary-context-file "$boundary_file" --expected-phase "$COMPARISON_PHASE" 2>/dev/null || true)
  else
    snapshot=$(timeout "${MAX_LOG_SNAPSHOT_SECONDS}s" python3 tools/player-lab/scripts/tv-zns-log-snapshot.py capture 2>/dev/null || true)
  fi
  observe_process
  [[ "$snapshot" == \{*\} ]] || snapshot='{}'
  TV_CURRENT_ZNS_SNAPSHOT="$snapshot"
  export TV_CURRENT_ZNS_SNAPSHOT
  decoded=$(printf '%s' "$snapshot" | python3 -c '
import json,re,sys
try:
 d=json.load(sys.stdin)
 phases=d.get("observation_phases",[])
 if not isinstance(phases,list): phases=[]
 phases=[p for p in phases if isinstance(p,str) and p in {"zns-outer-player-first","zns-embedded-observed","zns-embedded-playing","zns-video-time-advanced"}]
 state=d.get("player_state") or {}
 capture=d.get("capture_status","incomplete")
 capture=capture if capture in {"complete","incomplete","truncated"} else "incomplete"
 ready=str(state.get("ready","unknown"))
 ready=ready if ready in {"0","1","2","3","4"} else "unknown"
 def boolean(value):
  if value is True or value == "true": return "true"
  if value is False or value == "false": return "false"
  return "unknown"
 volume=str(state.get("volume","unknown"))
 volume=volume if re.fullmatch(r"(?:0(?:\.[0-9]+)?|1(?:\.0+)?)",volume) else "unknown"
 advanced=d.get("video_time_advanced_observed","unknown")
 advanced=advanced if advanced in {"yes","no","unknown"} else "unknown"
 launch=d.get("launch_observations") or {}
 keys=("browser_session_configured","browser_view_attached","zns_navigation_requested","zns_navigation_started","zns_navigation_completed","zns_navigation_failed")
 launch_values=[launch.get(key,"unknown") for key in keys]
 launch_values=[value if value in {"yes","no","unknown"} else "unknown" for value in launch_values]
 lifecycle_keys=("iframe_load_watch_attached","iframe_load_event_after_watch","embedded_helper_active_observed")
 lifecycle_values=[d.get(key,"unknown") for key in lifecycle_keys]
 lifecycle_values=[value if value in {"yes","no","unknown"} else "unknown" for value in lifecycle_values]
 official=d.get("official_frame_observed","unknown")
 official=official if official in {"yes","no","unknown"} else "unknown"
 values=[capture,",".join(phases) or "none",ready,boolean(state.get("paused")),boolean(state.get("muted")),volume,advanced,*launch_values,*lifecycle_values,official]
 allowed=set(values)
 print("\t".join(value if value in allowed else "unknown" for value in values))
except Exception:
 print("\t".join(["incomplete","none","unknown","unknown","unknown","unknown","no"]+["unknown"]*10))
' 2>/dev/null || printf 'incomplete\tnone\tunknown\tunknown\tunknown\tunknown\tno\tunknown\tunknown\tunknown\tunknown\tunknown\tunknown\tunknown\tunknown\tunknown')
  IFS=$'\t' read -r TV_LOG_CAPTURE TV_ZNS_PHASES TV_PLAYER_READY TV_PLAYER_PAUSED TV_PLAYER_MUTED TV_PLAYER_VOLUME TV_TIME_ADVANCED \
    TV_BROWSER_SESSION_CONFIGURED TV_BROWSER_VIEW_ATTACHED TV_ZNS_NAVIGATION_REQUESTED \
    TV_ZNS_NAVIGATION_STARTED TV_ZNS_NAVIGATION_COMPLETED TV_ZNS_NAVIGATION_FAILED \
    TV_IFRAME_LOAD_WATCH_ATTACHED TV_IFRAME_LOAD_EVENT_AFTER_WATCH TV_EMBEDDED_HELPER_ACTIVE TV_OFFICIAL_FRAME_OBSERVED <<< "$decoded"
  TV_LOG_CAPTURE=${TV_LOG_CAPTURE:-incomplete}
  [[ "$TV_ZNS_PHASES" == none ]] && TV_ZNS_PHASES=
  TV_PLAYER_READY=${TV_PLAYER_READY:-unknown}
  TV_PLAYER_PAUSED=${TV_PLAYER_PAUSED:-unknown}
  TV_PLAYER_MUTED=${TV_PLAYER_MUTED:-unknown}
  TV_PLAYER_VOLUME=${TV_PLAYER_VOLUME:-unknown}
  TV_TIME_ADVANCED=${TV_TIME_ADVANCED:-no}
  for name in TV_BROWSER_SESSION_CONFIGURED TV_BROWSER_VIEW_ATTACHED TV_ZNS_NAVIGATION_REQUESTED TV_ZNS_NAVIGATION_STARTED TV_ZNS_NAVIGATION_COMPLETED TV_ZNS_NAVIGATION_FAILED TV_IFRAME_LOAD_WATCH_ATTACHED TV_IFRAME_LOAD_EVENT_AFTER_WATCH TV_EMBEDDED_HELPER_ACTIVE TV_OFFICIAL_FRAME_OBSERVED; do
    [[ "${!name:-}" =~ ^(yes|no|unknown)$ ]] || printf -v "$name" '%s' unknown
  done
  TV_ZNS_MEDIA_DIAGNOSTICS=$(printf '%s' "$snapshot" | python3 -c '
import json,sys
events={"loadstart","loadedmetadata","loadeddata","canplay","play","playing","pause","waiting","stalled","error","abort","emptied"}
statuses={"yes","no","unknown"}
try:
 d=json.load(sys.stdin)
 raw=d.get("media_diagnostics") or {}
 def status(value): return value if isinstance(value,str) and value in statuses else "unknown"
 def boolean(value): return value if isinstance(value,bool) else None
 def integer(value,allowed): return value if isinstance(value,int) and not isinstance(value,bool) and value in allowed else None
 rendered=raw.get("rendered")
 rendered=rendered if rendered in {"yes","no","unknown"} else "unknown"
 safe_events=[value for value in raw.get("events",[]) if isinstance(value,str) and value in events] if isinstance(raw.get("events"),list) else []
 permissions=[]
 for item in raw.get("autoplay_permission_events",[])[:8] if isinstance(raw.get("autoplay_permission_events"),list) else []:
  if not isinstance(item,dict) or item.get("type") not in {"audible","inaudible"}: continue
  label=lambda value: value if value in {"allow","deny","other"} else "unknown"
  permission={"type":item["type"],"requested":label(item.get("requested")),"decision":label(item.get("decision"))}
  if item.get("origin") in {"publisher","streamcomedia","other"} and isinstance(item.get("scope_matched"),bool):
   permission["origin"]=item["origin"]
   permission["scope_matched"]=item["scope_matched"]
  permissions.append(permission)
 report={
  "observed":status(raw.get("observed")),
  "network_state":integer(raw.get("network_state"),{0,1,2,3}),
  "media_error_code":integer(raw.get("media_error_code"),{1,2,3,4}),
  "error_observed":status(raw.get("error_observed")),
  "source_present":boolean(raw.get("source_present")),
  "rendered":rendered,
  "autoplay":boolean(raw.get("autoplay")),
  "controls":boolean(raw.get("controls")),
  "events_observed":status(raw.get("events_observed")),
  "events":list(dict.fromkeys(safe_events))[:12],
  "autoplay_permission_observed":status(raw.get("autoplay_permission_observed")),
  "autoplay_permission_events":permissions,
 }
 print(json.dumps(report,separators=(",",":"),sort_keys=True))
except Exception:
 print("{}")
' 2>/dev/null || printf '{}')
  [[ "$TV_ZNS_MEDIA_DIAGNOSTICS" == \{*\} ]] || TV_ZNS_MEDIA_DIAGNOSTICS='{}'
  export TV_LOG_CAPTURE TV_ZNS_PHASES TV_PLAYER_READY TV_PLAYER_PAUSED TV_PLAYER_MUTED TV_PLAYER_VOLUME TV_TIME_ADVANCED
  export TV_BROWSER_SESSION_CONFIGURED TV_BROWSER_VIEW_ATTACHED TV_ZNS_NAVIGATION_REQUESTED TV_ZNS_NAVIGATION_STARTED
  export TV_ZNS_NAVIGATION_COMPLETED TV_ZNS_NAVIGATION_FAILED
  export TV_IFRAME_LOAD_WATCH_ATTACHED TV_IFRAME_LOAD_EVENT_AFTER_WATCH TV_EMBEDDED_HELPER_ACTIVE TV_OFFICIAL_FRAME_OBSERVED
  export TV_ZNS_MEDIA_DIAGNOSTICS
}

wait_for_navigation_phase() {
  local polls=0 embed_first_poll=0 stop_observation= started_at=$SECONDS
  while (( polls < MAX_NAVIGATION_POLLS && SECONDS - started_at < MAX_NAVIGATION_SECONDS_PER_ATTEMPT )); do
    capture_player_observations
    ((polls += 1))
    if [[ "$TV_TIME_ADVANCED" == yes ]]; then
      TV_TIME_TO_FIRST_ADVANCEMENT_OBSERVED_SECONDS=$((SECONDS - TV_NAV_REQUEST_STARTED_SECONDS))
      stop_observation=embedded_video_time_advanced
      break
    fi
    if [[ "$TV_ZNS_NAVIGATION_FAILED" == yes ]]; then
      stop_observation=top_level_navigation_failed
      break
    fi
    if [[ ",$TV_ZNS_PHASES," == *,zns-embedded-observed,* ]]; then
      (( embed_first_poll == 0 )) && embed_first_poll=$polls
      if (( polls - embed_first_poll >= MIN_POST_EMBED_POLLS )); then
        stop_observation=embedded_state_window_elapsed_without_time_advancement
        break
      fi
    fi
    if (( polls < MAX_NAVIGATION_POLLS )); then
      sleep "$POLL_INTERVAL_SECONDS"
    fi
  done
  if [[ -z "$stop_observation" ]]; then
    if [[ ",$TV_ZNS_PHASES," == *,zns-embedded-observed,* ]]; then
      stop_observation=embedded_state_poll_limit_without_time_advancement
    elif [[ "$TV_EMBEDDED_HELPER_ACTIVE" == yes ]]; then
      stop_observation=embedded_helper_active_without_video_state
    elif [[ "$TV_OFFICIAL_FRAME_OBSERVED" == yes ]]; then
      stop_observation=official_frame_seen_without_embedded_helper
    elif [[ "$TV_ZNS_NAVIGATION_COMPLETED" == yes ]]; then
      stop_observation=top_level_navigation_completed_without_player_state
    elif [[ "$TV_ZNS_NAVIGATION_STARTED" == yes ]]; then
      stop_observation=top_level_navigation_pending_at_poll_limit
    else
      stop_observation=navigation_start_not_observed_at_poll_limit
    fi
  fi
  TV_ATTEMPT_POLL_COUNT="$polls"
  TV_ATTEMPT_STOP_OBSERVATION="$stop_observation"
}

retry_reason_for_current_observation() {
  [[ "$TV_EMBEDDED_HELPER_ACTIVE" != yes && ",$TV_ZNS_PHASES," != *,zns-embedded-observed,* ]] || return 0
  if [[ "$TV_OFFICIAL_FRAME_OBSERVED" == yes ]]; then
    printf '%s\n' 'official_frame_without_embedded_helper'
  elif [[ "$TV_ZNS_NAVIGATION_STARTED" == yes && "$TV_ZNS_NAVIGATION_FAILED" == yes ]]; then
    printf '%s\n' 'navigation_failed_after_start'
  elif [[ "$TV_ZNS_NAVIGATION_STARTED" == yes && "$TV_ZNS_NAVIGATION_COMPLETED" == yes ]]; then
    printf '%s\n' 'navigation_completed_without_player_state'
  elif [[ "$TV_ZNS_NAVIGATION_STARTED" == yes ]]; then
    printf '%s\n' 'navigation_pending_after_bounded_wait'
  fi
}

record_navigation_attempt() {
  local attempt_number="$1" recovery_reason="$2" stop_observation="$3" polls="$4"
  local before_snapshot="$5" after_snapshot="$6" before_status="$7" after_status="$8"
  export TV_RECORD_ATTEMPTS="$TV_NAVIGATION_ATTEMPTS_JSON"
  export TV_RECORD_BEFORE="$before_snapshot" TV_RECORD_AFTER="$after_snapshot"
  export TV_RECORD_ATTEMPT_NUMBER="$attempt_number" TV_RECORD_RECOVERY_REASON="$recovery_reason"
  export TV_RECORD_STOP_OBSERVATION="$stop_observation" TV_RECORD_POLLS="$polls"
  export TV_RECORD_BEFORE_SCREENSHOT="$before_status" TV_RECORD_AFTER_SCREENSHOT="$after_status"
  TV_NAVIGATION_ATTEMPTS_JSON=$(python3 -c '
import json,os
allowed_reasons={"initial_navigation","official_frame_without_embedded_helper","navigation_failed_after_start","navigation_completed_without_player_state","navigation_pending_after_bounded_wait"}
allowed_stops={"embedded_video_time_advanced","top_level_navigation_failed","embedded_state_window_elapsed_without_time_advancement","embedded_state_poll_limit_without_time_advancement","embedded_helper_active_without_video_state","official_frame_seen_without_embedded_helper","top_level_navigation_completed_without_player_state","top_level_navigation_pending_at_poll_limit","navigation_start_not_observed_at_poll_limit","recovery_launch_not_confirmed"}
try:
 records=json.loads(os.environ.get("TV_RECORD_ATTEMPTS","[]"))
 if not isinstance(records,list): records=[]
 number=int(os.environ.get("TV_RECORD_ATTEMPT_NUMBER","0"))
 polls=int(os.environ.get("TV_RECORD_POLLS","0"))
 reason=os.environ.get("TV_RECORD_RECOVERY_REASON","")
 stop=os.environ.get("TV_RECORD_STOP_OBSERVATION","")
 before=json.loads(os.environ.get("TV_RECORD_BEFORE","{}"))
 after=json.loads(os.environ.get("TV_RECORD_AFTER","{}"))
 if number not in (1,2) or not 0 <= polls <= 15 or reason not in allowed_reasons or stop not in allowed_stops: raise ValueError()
 status=lambda value: value if value in {"captured","missing","oversize"} else "missing"
 entry={"attempt_number":number,"recovery_reason":reason,"poll_count":polls,"stop_observation":stop,
        "before":before,"after":after,
        "screenshots":{"before":status(os.environ.get("TV_RECORD_BEFORE_SCREENSHOT")),"after":status(os.environ.get("TV_RECORD_AFTER_SCREENSHOT"))}}
 records=[item for item in records if isinstance(item,dict) and item.get("attempt_number") in (1,2)]
 records.append(entry)
 records=sorted(records,key=lambda item:item["attempt_number"])[:2]
 print(json.dumps(records,separators=(",",":")))
except Exception:
 print("[]")
')
  export TV_NAVIGATION_ATTEMPTS_JSON
}

finish() {
  local original_status=$? classification final_status
  trap - EXIT
  set +e
  if (( original_status != 0 )); then
    export TV_FAILURE_STAGE="$STAGE"
    if [[ "$TV_EMULATOR_BOOT" == yes && "$TV_FAILURE_CAPTURED" != yes ]]; then
      capture_app_state FAILURE
      capture_screenshot failure
    fi
  fi
  capture_player_observations
  TV_SCREENSHOT_METADATA_JSON=$(python3 - "$SCREENSHOT_METADATA_DIR" <<'PY'
import json,os,sys
root=sys.argv[1]
names={"launch":"zns-launch.json","dpad":"zns-dpad.json","back":"zns-back.json","failure":"zns-failure.json","transport_before":"zns-transport-before.json","transport_after":"zns-transport-after.json","transport_settled":"zns-transport-settled.json"}
out={}
for key,name in names.items():
 try:
  value=json.load(open(os.path.join(root,name),encoding="utf-8"))
  out[key]={k:value.get(k) for k in ("status","format","input_bytes","stored_bytes","original_width","original_height","stored_width","stored_height","downscaled")}
 except (OSError,ValueError): pass
print(json.dumps(out,separators=(",",":"),sort_keys=True))
PY
  )
  export TV_SCREENSHOT_METADATA_JSON
  node tools/player-lab/src/zns-feedback-outcome.mjs --from-env > "$RECEIPT"
  local classifier_status=$?
  if (( classifier_status != 0 )); then
    original_status=1
    printf '{"schema_version":1,"receipt_finalized":false,"classification":"INCONCLUSIVE","reason":"Receipt classifier failed.","live_stream_verified":false,"moving_picture_verified":false,"audio_output_verified":false,"physical_bravia_verified":false}\n' > "$RECEIPT"
  fi
  python3 - "$RECEIPT" <<'PY'
import json,os,sys
path=sys.argv[1]
try:
    with open(path,encoding="utf-8") as stream: receipt=json.load(stream)
except (OSError,ValueError):
    receipt={}
phase=os.environ.get("TV_COMPARISON_PHASE","standalone")
phase=phase if phase in {"standalone","cold_process","warm_navigation"} else "unknown"
receipt["process_and_data_baseline"]={
    "phase":phase,
    "force_stop_command_succeeded":"yes" if phase=="cold_process" and os.environ.get("TV_FORCE_STOP_STATUS")=="yes" else "no" if phase=="cold_process" and os.environ.get("TV_FORCE_STOP_STATUS")=="no" else "unknown" if phase=="cold_process" else "not_applicable",
    "process_stopped_before_navigation":"yes" if phase=="cold_process" and os.environ.get("TV_PROCESS_BEFORE")=="stopped" else "no" if phase=="cold_process" and os.environ.get("TV_PROCESS_BEFORE")=="running" else "unknown" if phase=="cold_process" else "not_applicable",
    "process_running_before_navigation":"yes" if phase=="warm_navigation" and os.environ.get("TV_PROCESS_BEFORE")=="running" else "no" if phase=="warm_navigation" else "not_applicable",
    "process_running_after_navigation":"yes" if os.environ.get("TV_PROCESS_AFTER")=="running" else "no" if os.environ.get("TV_PROCESS_AFTER")=="stopped" else "unknown",
    "same_process_after_navigation":os.environ.get("TV_PROCESS_ID_STABLE","unknown") if phase=="warm_navigation" else "not_applicable",
    "process_continuity_during_observation":os.environ.get("TV_PROCESS_CONTINUITY_STATUS","unknown") if os.environ.get("TV_PROCESS_CONTINUITY_STATUS") in {"yes","no","unknown"} else "unknown",
    "process_observation_sample_count":int(os.environ.get("TV_PROCESS_SAMPLE_COUNT","0")) if os.environ.get("TV_PROCESS_SAMPLE_COUNT","0").isdigit() else 0,
    "process_probe_diagnostic_status":"yes" if os.environ.get("TV_PROCESS_DIAGNOSTIC_STATUS")=="success" else "unknown",
    "provider_navigation_started":os.environ.get("TV_ZNS_NAVIGATION_STARTED","unknown") if os.environ.get("TV_ZNS_NAVIGATION_STARTED") in {"yes","no","unknown"} else "unknown",
    "provider_navigation_completed":os.environ.get("TV_ZNS_NAVIGATION_COMPLETED","unknown") if os.environ.get("TV_ZNS_NAVIGATION_COMPLETED") in {"yes","no","unknown"} else "unknown",
    "provider_navigation":{
        "requested":os.environ.get("TV_ZNS_NAVIGATION_REQUESTED","unknown"),
        "top_level_started":os.environ.get("TV_ZNS_NAVIGATION_STARTED","unknown"),
        "top_level_completed":os.environ.get("TV_ZNS_NAVIGATION_COMPLETED","unknown"),
        "top_level_failed":os.environ.get("TV_ZNS_NAVIGATION_FAILED","unknown"),
    },
    "post_navigation_media_association":"yes" if os.environ.get("TV_ZNS_NAVIGATION_STARTED")=="yes" and os.environ.get("TV_TIME_ADVANCED")=="yes" else "no" if os.environ.get("TV_ZNS_NAVIGATION_STARTED")=="yes" and os.environ.get("TV_LOG_CAPTURE")=="complete" else "unknown",
    "process_sampling_limit":"periodic adb pidof probes; a process exit and restart between polls may not be observed",
    "app_data_clear_command_dispatched":False,
    "browser_storage_policy":"retained_not_cleared",
}
elapsed=os.environ.get("TV_TIME_TO_FIRST_ADVANCEMENT_OBSERVED_SECONDS","unknown")
receipt["measurement_time_to_first_progress_observed_seconds"]=int(elapsed) if elapsed.isdigit() else None
receipt["measurement_time_to_first_progress_status"]="observed" if elapsed.isdigit() else "unknown"
receipt["measurement_time_origin"]="activity_launch_command_start"
receipt["measurement_time_origin_description"]="Monotonic seconds from immediately before adb am start -W; this is not an exact provider navigation timestamp. Use the log-derived page_start_to_first_media_time_progression_ms when available."
try:
    snapshot=json.loads(os.environ.get("TV_CURRENT_ZNS_SNAPSHOT","{}"))
except (TypeError,ValueError): snapshot={}
timing=snapshot.get("timing_breakdown",{}) if isinstance(snapshot,dict) else {}
allowed_timing=("browser_session_configured_to_view_attached_ms","browser_view_attached_to_navigation_request_ms","browser_session_configured_to_navigation_request_ms","navigation_request_to_page_start_ms","page_start_to_page_stop_ms","page_start_to_outer_player_ms","outer_player_to_embedded_helper_ms","page_start_to_embedded_helper_ms","embedded_helper_to_loadedmetadata_ms","embedded_helper_to_canplay_ms","page_start_to_first_media_time_progression_ms")
receipt["startup_timing_breakdown"]={"status":timing.get("status") if timing.get("status") in {"observed","partial","unknown"} else "unknown",
    **{key:(timing.get(key) if isinstance(timing.get(key),int) and not isinstance(timing.get(key),bool) and 0 <= timing[key] <= 600000 else None) for key in allowed_timing},
    "measurement_notes":["Event intervals are emitted only when timestamps are present and associated.","Browser/media state progression does not establish visible picture or audible sound."]}
receipt["transport_wake_dispatch"]="yes" if os.environ.get("TV_TRANSPORT_WAKE_DISPATCH")=="yes" else "no" if os.environ.get("TV_TRANSPORT_WAKE_DISPATCH")=="no" else "unknown"
receipt["transport_wake_dispatch_command_status"]="success" if os.environ.get("TV_TRANSPORT_WAKE_DISPATCH")=="yes" else "failure" if os.environ.get("TV_TRANSPORT_WAKE_DISPATCH")=="no" else "not_attempted"
receipt["transport_wake_marker_context_status"]=os.environ.get("TV_TRANSPORT_MARKER_CONTEXT_STATUS","unknown")
receipt["transport_wake_marker_context_reason"]=os.environ.get("TV_TRANSPORT_MARKER_CONTEXT_REASON","unknown")
receipt["transport_wake_marker_write_command_status"]=os.environ.get("TV_TRANSPORT_MARKER_WRITE_STATUS","not_attempted")
try:
    transport_after=json.loads(os.environ.get("TV_TRANSPORT_AFTER_SNAPSHOT","{}"))
except (TypeError,ValueError):
    transport_after={}
transport_observation=transport_after.get("transport_observation",{}) if isinstance(transport_after,dict) else {}
receipt["transport_wake_marker_log_capture_status"]=transport_observation.get("marker_log_capture_status","unknown")
with open(path,"w",encoding="utf-8") as stream:
    json.dump(receipt,stream,indent=2)
    stream.write("\n")
PY
  classification=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("classification", "INCONCLUSIVE"))' "$RECEIPT" 2>/dev/null)
  {
    printf '%s\n' '## ZNS diagnostic harness report' ''
    printf -- '- Classification: `%s`\n' "${classification:-INCONCLUSIVE}"
    printf -- '- Commit: `%s`\n' "${GITHUB_SHA:-unknown}"
    printf '%s\n' '- Selected profile: `zns`'
    python3 - "$RECEIPT" <<'PY'
import json,sys
try:
    receipt=json.load(open(sys.argv[1],encoding="utf-8"))
except (OSError,json.JSONDecodeError):
    receipt={}
yes_no=lambda value: "yes" if value is True else "no" if value is False else "unknown"
print(f"- Harness success: `{yes_no(receipt.get('harness_completed'))}`")
print(f"- Virtual Android TV harness: `{receipt.get('virtual_harness_status','FAIL')}` (does not establish playback or physical acceptance)")
print(f"- Diagnostic success: `{yes_no(receipt.get('diagnostic_success'))}`; cause: `{receipt.get('diagnostic_cause','not_established')}`")
print(f"- Playback progression: `{receipt.get('playback_progression','unknown')}` (actual bounded media-time advancement)")
print(f"- Physical TV acceptance: `{receipt.get('device_acceptance','not_tested')}`")
limits=receipt.get("harness_limits",{})
baseline=receipt.get("process_and_data_baseline",{})
print(f"- Process/data: phase `{baseline.get('phase','unknown')}`, cold process stopped `{baseline.get('process_stopped_before_navigation','unknown')}`, same process throughout observation `{baseline.get('process_continuity_during_observation','unknown')}`, warm process retained `{baseline.get('same_process_after_navigation','unknown')}`, app/browser data clear `{baseline.get('app_data_clear_command_dispatched','unknown')}`")
navigation=baseline.get("provider_navigation",{})
print(f"- Provider route: requested `{navigation.get('requested','unknown')}`, top-level navigation started/completed `{navigation.get('top_level_started','unknown')}/{navigation.get('top_level_completed','unknown')}`; post-navigation media association `{baseline.get('post_navigation_media_association','unknown')}`")
print(f"- Time to first observed media-time progression: `{receipt.get('measurement_time_to_first_progress_status','unknown')}` after `{receipt.get('measurement_time_to_first_progress_observed_seconds','unknown')}` seconds from `adb am start -W` command start; this is not the exact page-request time")
timing=receipt.get("startup_timing_breakdown",{})
print(f"- ZNS timing stages (ms): browser setup→view `{timing.get('browser_session_configured_to_view_attached_ms','unknown')}`, view→navigation request `{timing.get('browser_view_attached_to_navigation_request_ms','unknown')}`, navigation→page start `{timing.get('navigation_request_to_page_start_ms','unknown')}`, page→outer player `{timing.get('page_start_to_outer_player_ms','unknown')}`, outer→embedded player `{timing.get('outer_player_to_embedded_helper_ms','unknown')}`, embedded→canplay `{timing.get('embedded_helper_to_canplay_ms','unknown')}`, page→first media progression `{timing.get('page_start_to_first_media_time_progression_ms','unknown')}`")
transport=receipt.get("transport_observation",{})
passive=transport.get("passive_player_state")
passive=passive if isinstance(passive,dict) else {}
after=transport.get("after_wake_player_state")
after=after if isinstance(after,dict) else {}
print(f"- Passive transport state: paused `{passive.get('paused','unknown')}`, mute `{passive.get('muted','unknown')}`, volume `{passive.get('reported_volume','unknown')}`, configured audio `{passive.get('audio_configuration','unknown')}`; after wake paused/mute/volume/configured audio `{after.get('paused','unknown')}/{after.get('muted','unknown')}/{after.get('reported_volume','unknown')}/{after.get('audio_configuration','unknown')}`; wake boundary `{transport.get('boundary_status','unknown')}`; audible output `{transport.get('audio_output','not_tested')}`)")
print(f"- Transport screenshots: passive `{receipt.get('screenshot_metadata',{}).get('transport_before',{}).get('status','missing')}`, immediate wake `{receipt.get('screenshot_metadata',{}).get('transport_after',{}).get('status','missing')}`, settled `{receipt.get('screenshot_metadata',{}).get('transport_settled',{}).get('status','missing')}`; visible control state requires screenshot review.")
print(f"- Wake command/marker context/write/log capture: `{receipt.get('transport_wake_dispatch_command_status','unknown')}` / `{receipt.get('transport_wake_marker_context_status','unknown')}` / `{receipt.get('transport_wake_marker_write_command_status','unknown')}` / `{receipt.get('transport_wake_marker_log_capture_status','unknown')}")
print(f"- Marker-bound route reload / media-session reactivation / cycle: `{transport.get('top_level_route_reload_observed_same_tab','unknown')}` / `{transport.get('browser_media_session_reactivation_after_boundary','unknown')}` / `{transport.get('browser_media_session_cycle_after_boundary','unknown')}`; player-state baseline/after status `{transport.get('passive_player_state_status','unknown')}/{transport.get('after_wake_player_state_status','unknown')}")
print(f"- Navigation limits: `{limits.get('max_navigation_attempts',2)}` attempts, `{limits.get('max_recovery_attempts',1)}` recovery, `{limits.get('max_navigation_window_seconds_per_attempt',45)}s` window per attempt, `{limits.get('max_polls_per_attempt',15)}` polls")
frame=receipt.get("frame_lifecycle",{})
print("- Frame/helper observations: " + ", ".join(
    f"{key}=`{frame.get(key,'unknown')}`" for key in (
        "iframe_load_watch_attached","iframe_load_event_after_watch","embedded_helper_active_observed")))
for attempt in receipt.get("navigation_attempts",[]):
    print(f"- Navigation attempt {attempt.get('attempt_number','?')}: stop=`{attempt.get('stop_observation','unknown')}`, recovery=`{attempt.get('recovery_reason','unknown')}`, polls=`{attempt.get('poll_count','unknown')}`")
if not receipt.get("navigation_attempts"):
    print("- Navigation attempts: no attempt completed")
PY
    printf '%s\n' '- A green job means the bounded harness completed. It does not establish moving picture, audio output, or physical Bravia acceptance.'
    printf '%s\n' '- Machine-readable receipt: `zns-diagnostic-receipt.json`'
  } >> "${GITHUB_STEP_SUMMARY:-/dev/null}"
  cat "$RECEIPT"
  final_status=$original_status
  if (( final_status == 0 )); then
    case "$classification" in
      SOURCE_NOT_OBSERVED|PLAYER_OBSERVED_NO_PROGRESS|PROGRESSION_OBSERVED) ;;
      *) final_status=1 ;;
    esac
  fi
  exit "$final_status"
}
trap finish EXIT

test -s "$APK" || { echo "Universal debug APK missing" >&2; exit 1; }

STAGE=emulator_boot
adb wait-for-device
BOOT=$(adb shell getprop sys.boot_completed | tr -d '\r')
ABI=$(adb shell getprop ro.product.cpu.abi | tr -d '\r')
FEATURES=$(adb shell pm list features)
[[ "$BOOT" == "1" && "$ABI" == "x86_64" ]] || { echo "Android TV emulator boot or ABI check failed" >&2; exit 1; }
grep -Fq "android.software.leanback" <<<"$FEATURES" || {
  echo "Android TV leanback feature check failed" >&2
  exit 1
}
export TV_EMULATOR_BOOT=yes

STAGE=apk_install
case "$COMPARISON_PHASE" in
  cold_process)
    adb install -r "$APK" >/dev/null
    if adb shell am force-stop "$PACKAGE" >/dev/null 2>&1; then TV_FORCE_STOP_STATUS=yes; else TV_FORCE_STOP_STATUS=no; fi
    read_process_state
    if [[ "$CURRENT_PROCESS_DIAGNOSTIC" != success ]]; then
      TV_PROCESS_BEFORE=unknown
      TV_PROCESS_DIAGNOSTIC_STATUS=unknown
      echo "Cold-process baseline unknown: process probe did not complete" >&2
      exit 1
    elif [[ "$CURRENT_PROCESS_STATE" == running ]]; then
      TV_PROCESS_BEFORE=running
      echo "Cold-process baseline failed: process remained after force-stop" >&2
      exit 1
    elif [[ "$CURRENT_PROCESS_STATE" == absent ]]; then
      TV_PROCESS_BEFORE=stopped
    else
      TV_PROCESS_BEFORE=unknown
      echo "Cold-process baseline unknown: absence was not confirmed" >&2
      exit 1
    fi
    ;;
  warm_navigation)
    read_process_state
    if [[ "$CURRENT_PROCESS_DIAGNOSTIC" != success ]]; then
      TV_PROCESS_BEFORE=unknown
      TV_PROCESS_DIAGNOSTIC_STATUS=unknown
      echo "Warm-navigation baseline unknown: process probe did not complete" >&2
      exit 1
    elif [[ "$CURRENT_PROCESS_STATE" == absent ]]; then
      TV_PROCESS_BEFORE=stopped
      echo "Warm-navigation baseline unavailable: app process was not running" >&2
      exit 1
    elif [[ "$CURRENT_PROCESS_STATE" != running ]]; then
      TV_PROCESS_BEFORE=unknown
      echo "Warm-navigation baseline unknown: running process was not confirmed" >&2
      exit 1
    fi
    TV_PROCESS_BEFORE=running
    TV_PROCESS_PID_BEFORE="$CURRENT_PROCESS_PID"
    TV_PROCESS_PID_EXPECTED="$CURRENT_PROCESS_PID"
    ;;
  standalone) adb install -r "$APK" >/dev/null ;;
  *) echo "Unknown comparison phase" >&2; exit 2 ;;
esac
adb logcat -c
export TV_APK_INSTALL=yes

STAGE=launch
TV_NAV_REQUEST_STARTED_SECONDS=$SECONDS
if launch_output=$(adb shell am start -W -n "$ACTIVITY" -e url "$SOURCE_URL" 2>&1); then
  if grep -Eq '^Status:[[:space:]]*ok[[:space:]]*$' <<< "$launch_output"; then
    export TV_LAUNCH_STATUS=confirmed TV_APP_LAUNCH=yes
  else
    export TV_LAUNCH_STATUS=unconfirmed TV_APP_LAUNCH=unknown
  fi
else
  export TV_LAUNCH_STATUS=failed TV_APP_LAUNCH=no
fi
unset launch_output
[[ "$TV_LAUNCH_STATUS" == confirmed ]] || { echo "Activity launch outcome was not confirmed by am start -W" >&2; exit 1; }
read_process_state
if [[ "$CURRENT_PROCESS_DIAGNOSTIC" != success ]]; then
  TV_PROCESS_AFTER=unknown
  TV_PROCESS_DIAGNOSTIC_STATUS=unknown
elif [[ "$CURRENT_PROCESS_STATE" == running ]]; then
  TV_PROCESS_AFTER=running
  if [[ -z "$TV_PROCESS_PID_EXPECTED" ]]; then TV_PROCESS_PID_EXPECTED="$CURRENT_PROCESS_PID"; fi
  if [[ "$COMPARISON_PHASE" == warm_navigation ]]; then
    [[ "$CURRENT_PROCESS_PID" == "$TV_PROCESS_PID_BEFORE" ]] && TV_PROCESS_ID_STABLE=yes || TV_PROCESS_ID_STABLE=no
  fi
elif [[ "$CURRENT_PROCESS_STATE" == absent ]]; then
  TV_PROCESS_AFTER=stopped
else
  TV_PROCESS_AFTER=unknown
fi
if [[ "$COMPARISON_PHASE" != standalone && "$TV_PROCESS_AFTER" != running ]]; then
  echo "App process was not observed after provider navigation" >&2
  exit 1
fi
if [[ "$COMPARISON_PHASE" != standalone ]]; then
  TV_PROCESS_MONITOR_ENABLED=yes
  observe_process
fi
export TV_COMPARISON_PHASE="$COMPARISON_PHASE" TV_PROCESS_BEFORE TV_PROCESS_AFTER TV_PROCESS_ID_STABLE TV_TIME_TO_FIRST_ADVANCEMENT_OBSERVED_SECONDS

STAGE=required_app_state
# Keep the initial launch frame, then checkpoint each bounded navigation attempt.
capture_screenshot launch
capture_screenshot attempt-1-before
if ! check_app_state LAUNCH; then
  if [[ "$TV_LAUNCH_PROCESS" == yes && "$TV_LAUNCH_FOREGROUND" == yes && "$TV_LAUNCH_FOCUS" == unknown ]]; then
    # Missing focus evidence is not evidence of lost focus. Collect one extra
    # passive observation, withhold remote keys, and retain an inconclusive result.
    TV_CONTINUATION_MODE=passive_focus_unknown
    STAGE=diagnostic_continuation
    sleep 8
    TV_CONTINUATION_WAIT=yes
    TV_CONTINUATION_KEYS_WITHHELD=yes
    capture_screenshot failure
    capture_app_state FAILURE
    TV_FAILURE_CAPTURED=yes
    export TV_CONTINUATION_MODE TV_CONTINUATION_WAIT TV_CONTINUATION_KEYS_WITHHELD TV_FAILURE_CAPTURED
    echo "Focus is unknown; captured one passive follow-up and withheld remote keys" >&2
    exit 1
  fi
  echo "Required app process/foreground/focus check failed after launch" >&2
  exit 1
fi

capture_player_observations
attempt1_before="$TV_CURRENT_ZNS_SNAPSHOT"
wait_for_navigation_phase
if [[ "$COMPARISON_PHASE" != standalone ]]; then TV_PROCESS_MONITOR_ENABLED=no; fi
attempt1_polls="$TV_ATTEMPT_POLL_COUNT"
attempt1_stop="$TV_ATTEMPT_STOP_OBSERVATION"
capture_screenshot attempt-1-after
attempt1_after="$TV_CURRENT_ZNS_SNAPSHOT"
record_navigation_attempt 1 initial_navigation "$attempt1_stop" "$attempt1_polls" \
  "$attempt1_before" "$attempt1_after" "$TV_ATTEMPT1_BEFORE_SCREENSHOT" "$TV_ATTEMPT1_AFTER_SCREENSHOT"

retry_reason=$(retry_reason_for_current_observation)
if [[ "${TV_ZNS_SINGLE_ATTEMPT:-no}" == yes ]]; then retry_reason=; fi
if [[ -n "$retry_reason" ]]; then
  # onNewIntent loads this same explicitly selected official URL into the active GeckoSession.
  capture_screenshot attempt-2-before
  attempt2_before="$TV_CURRENT_ZNS_SNAPSHOT"
  adb logcat -c
  retry_started=no
  if retry_output=$(adb shell am start -W -n "$ACTIVITY" -e url "$SOURCE_URL" 2>&1) \
    && grep -Eq '^Status:[[:space:]]*ok[[:space:]]*$' <<< "$retry_output"; then
    retry_started=yes
  fi
  unset retry_output
  if [[ "$retry_started" == yes ]]; then
    wait_for_navigation_phase
    attempt2_polls="$TV_ATTEMPT_POLL_COUNT"
    attempt2_stop="$TV_ATTEMPT_STOP_OBSERVATION"
  else
    capture_player_observations
    attempt2_polls=0
    attempt2_stop=recovery_launch_not_confirmed
  fi
  capture_screenshot attempt-2-after
  attempt2_after="$TV_CURRENT_ZNS_SNAPSHOT"
  record_navigation_attempt 2 "$retry_reason" "$attempt2_stop" "$attempt2_polls" \
    "$attempt2_before" "$attempt2_after" "$TV_ATTEMPT2_BEFORE_SCREENSHOT" "$TV_ATTEMPT2_AFTER_SCREENSHOT"
fi

# Preserve a passive player-state baseline before using one upward directional
# key to wake the provider's transport, avoiding a horizontal seek or Play/mute key.
capture_player_observations
TV_TRANSPORT_BEFORE_SNAPSHOT="$TV_CURRENT_ZNS_SNAPSHOT"
export TV_TRANSPORT_BEFORE_SNAPSHOT
capture_screenshot transport-before
marker_id=$(python3 -c 'import secrets; print(secrets.token_hex(16))')
device_serial=$(timeout 3 adb get-serialno 2>/dev/null || true)
if [[ "$device_serial" =~ ^[A-Za-z0-9._:-]{1,128}$ ]]; then
    printf '%s' "$TV_TRANSPORT_BEFORE_SNAPSHOT" | python3 tools/player-lab/scripts/tv-zns-log-snapshot.py prepare-boundary \
      --phase "$COMPARISON_PHASE" --device-serial "$device_serial" --marker-id "$marker_id" \
      > "$TV_TRANSPORT_BOUNDARY_CONTEXT_FILE"
    marker_fields=$(python3 - "$TV_TRANSPORT_BOUNDARY_CONTEXT_FILE" <<'PY'
import json,re,sys
try: value=json.load(open(sys.argv[1],encoding="utf-8"))
except (OSError,ValueError): value={}
fields=[value.get("marker_id"),value.get("phase"),value.get("device_fingerprint"),value.get("navigation_fingerprint"),value.get("tab_fingerprint")]
valid=(value.get("status")=="prepared" and fields[1] in {"standalone","cold_process","warm_navigation"}
       and re.fullmatch(r"[a-f0-9]{32}",str(fields[0]))
       and all(re.fullmatch(r"[a-f0-9]{16}",str(item)) for item in fields[2:]))
print("\t".join(("yes",*map(str,fields))) if valid else "no")
PY
    )
    IFS=$'\t' read -r marker_ready marker_nonce marker_phase device_fingerprint nav_fingerprint tab_fingerprint <<< "$marker_fields"
    if [[ "${marker_ready:-no}" == yes ]]; then
      TV_TRANSPORT_MARKER_CONTEXT_STATUS=prepared
      TV_TRANSPORT_MARKER_CONTEXT_REASON=prepared
      marker_message="boundary marker=$marker_nonce phase=$marker_phase device=$device_fingerprint nav=$nav_fingerprint tab=$tab_fingerprint"
      if adb shell "log -t KfTvTestInput '$marker_message'"; then TV_TRANSPORT_MARKER_WRITE_STATUS=written; else TV_TRANSPORT_MARKER_WRITE_STATUS=failed; fi
    else
      TV_TRANSPORT_MARKER_CONTEXT_REASON=$(python3 - "$TV_TRANSPORT_BOUNDARY_CONTEXT_FILE" <<'PY'
import json,re,sys
try: value=json.load(open(sys.argv[1],encoding="utf-8"))
except (OSError,ValueError): value={}
reason=value.get("reason","context_unavailable")
print(reason if re.fullmatch(r"[a-z_]{1,64}",str(reason)) else "context_unavailable")
PY
)
    fi
else
    TV_TRANSPORT_MARKER_CONTEXT_REASON=device_identity_unavailable
fi
if adb shell input keyevent KEYCODE_DPAD_UP; then TV_TRANSPORT_WAKE_DISPATCH=yes; else TV_TRANSPORT_WAKE_DISPATCH=no; fi
export TV_TRANSPORT_WAKE_DISPATCH TV_TRANSPORT_MARKER_CONTEXT_STATUS TV_TRANSPORT_MARKER_CONTEXT_REASON TV_TRANSPORT_MARKER_WRITE_STATUS
sleep 1
capture_screenshot transport-after
  sleep 5
  capture_player_observations "$TV_TRANSPORT_BOUNDARY_CONTEXT_FILE"
capture_screenshot transport-settled
TV_TRANSPORT_AFTER_SNAPSHOT="$TV_CURRENT_ZNS_SNAPSHOT"
export TV_TRANSPORT_AFTER_SNAPSHOT

# Keep the existing bounded directional-navigation check separate from the
# single transport-wake observation above.
STAGE=interaction_capture
adb shell input keyevent KEYCODE_DPAD_DOWN
adb shell input keyevent KEYCODE_DPAD_UP
export TV_DPAD_DISPATCH=yes
sleep 1
STAGE=evidence_capture
capture_screenshot dpad
STAGE=required_app_state
check_app_state DPAD || { echo "Required app process/foreground/focus check failed after D-pad" >&2; exit 1; }

STAGE=interaction_capture
adb shell input keyevent KEYCODE_BACK
export TV_BACK_DISPATCH=yes
sleep 2
STAGE=evidence_capture
capture_screenshot back
STAGE=required_app_state
check_app_state BACK || { echo "Required app process/foreground/focus check failed after Back" >&2; exit 1; }

STAGE=complete
