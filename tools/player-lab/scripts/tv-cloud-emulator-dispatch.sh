#!/usr/bin/env bash
set -euo pipefail

profile="${1:-}"
case "$profile" in
  qualification)
    exec bash tools/player-lab/scripts/tv-cloud-emulator-qualification.sh
    ;;
  zns)
    exec bash tools/player-lab/scripts/tv-zns-source-feedback.sh
    ;;
  provider-comparison)
    exec bash tools/player-lab/scripts/tv-provider-comparison.sh
    ;;
  publisher-entry)
    [[ "${TV_SYSTEM_TARGET:-android-tv}" == android-tv ]] || exit 2
    export TV_APK_PATH="${TV_APK_PATH:-${TV_UNIVERSAL_APK_PATH:-app-gv/build/outputs/apk/universal/debug/app-gv-universal-debug.apk}}"
    export TV_REPORT_DIR="${TV_REPORT_DIR:-${RUNNER_TEMP:-/tmp}/tv-emulator-qualification}"
    exec python3 tools/player-lab/scripts/tv-publisher-entry-comparison.py
    ;;
  live-directory)
    apk="${TV_UNIVERSAL_APK_PATH:-app-gv/build/outputs/apk/universal/debug/app-gv-universal-debug.apk}"
    report="${TV_REPORT_DIR:-${RUNNER_TEMP:-/tmp}/tv-emulator-qualification/live-directory}"
    exec python3 tools/player-lab/scripts/tv-live-directory-sweep.py \
      --apk "$apk" \
      --output-dir "$report" \
      --expected-sha256 "${TV_EXPECTED_APK_SHA256:-}" \
      --observe-seconds "${TV_DIRECTORY_OBSERVE_SECONDS:-15}" \
      --total-budget-seconds "${TV_DIRECTORY_TOTAL_BUDGET_SECONDS:-1500}" \
      --no-screenshots
    ;;
  *)
    printf 'Unsupported TV emulator profile: %s\n' "${profile:-<empty>}" >&2
    exit 2
    ;;
esac
