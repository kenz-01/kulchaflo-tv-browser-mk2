import test from 'node:test';
import assert from 'node:assert/strict';
import {mkdtempSync, readFileSync, rmSync, writeFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {spawnSync} from 'node:child_process';
import {join, resolve} from 'node:path';

const workflow = readFileSync(resolve(process.cwd(), '../../.github/workflows/tv-cloud-emulator-qualification.yml'), 'utf8');
const environment = readFileSync(resolve(process.cwd(), 'scripts/tv-emulator-environment.py'), 'utf8');
const comparison = readFileSync(resolve(process.cwd(), 'scripts/tv-provider-comparison.sh'), 'utf8');
const telesistemaScript = readFileSync(resolve(process.cwd(), 'scripts/tv-telesistema-source-feedback.sh'), 'utf8');
const telesistemaParser = resolve(process.cwd(), 'scripts/tv-telesistema-log-snapshot.py');
const pairParser = resolve(process.cwd(), 'scripts/tv-provider-comparison-pair.py');

test('API 36 Google TV identity is separately selected and checked against runtime evidence', () => {
  const fixture = {
    target: 'google-tv',
    commit: '0123456789abcdef0123456789abcdef01234567',
    apk_sha256: 'abcdef0123456789abcdef0123456789abcdef0123456789abcdef0123456789',
    props: {
      api: '36',
      abi: 'x86_64',
      device: 'sdk_gphone64_x86_64',
      build: 'google/sdk_gphone64_x86_64/aosp:36/ABCD/userdebug',
    },
    features: 'feature:android.software.leanback\n',
    home: 'com.google.android.apps.tv.launcherx/com.google.android.apps.tv.launcherx.MainActivity',
    sdk_package_present: true,
    sdk_package_version: '4.0.0',
    sdk_license_id: 'android-sdk-license',
    sdk_license_accepted: true,
  };
  const parsed = spawnSync('python3', [resolve(process.cwd(), 'scripts/tv-emulator-environment.py'), '--parse'], {
    input: JSON.stringify(fixture), encoding: 'utf8', env: {...process.env, TV_EXPECTED_APK_SHA256: fixture.apk_sha256},
  });
  assert.equal(parsed.status, 0, parsed.stderr);
  const receipt = JSON.parse(parsed.stdout);
  assert.equal(receipt.qualification_status, 'PASS');
  assert.equal(receipt.sdk_package_installed, 'yes');
  assert.equal(receipt.sdk_package_version, '4.0.0');
  assert.equal(receipt.system_image_license, 'android-sdk-license');
  assert.equal(receipt.sdk_license_accepted, 'yes');
  assert.equal(receipt.selected_system_image, 'system-images/android-36/google-tv/x86_64');
  assert.equal(receipt.sdk_package_id, 'system-images;android-36;google-tv;x86_64');
  assert.equal(receipt.home_launcher_package, 'com.google.android.apps.tv.launcherx');
  assert.equal(receipt.api, '36');
  assert.equal(receipt.abi, 'x86_64');
  assert.equal(receipt.leanback_feature, 'yes');
  assert.equal(receipt.universal_apk_sha256, fixture.apk_sha256);
  assert.equal(receipt.workflow_build_apk_sha256, fixture.apk_sha256);
  assert.equal(receipt.workflow_build_apk_match, 'yes');
  assert.equal(receipt.playback_acceptance, 'not_tested');

  const invalid = spawnSync('python3', [resolve(process.cwd(), 'scripts/tv-emulator-environment.py'), '--parse'], {
    input: JSON.stringify({...fixture, props: {...fixture.props, api: '35'}}), encoding: 'utf8',
  });
  assert.equal(invalid.status, 0);
  assert.equal(JSON.parse(invalid.stdout).qualification_status, 'FAIL');
  const missingPackage = spawnSync('python3', [resolve(process.cwd(), 'scripts/tv-emulator-environment.py'), '--parse'], {
    input: JSON.stringify({...fixture, sdk_package_present: false, sdk_license_accepted: false}), encoding: 'utf8',
  });
  assert.equal(missingPackage.status, 0);
  assert.equal(JSON.parse(missingPackage.stdout).qualification_status, 'FAIL');

  const apkMismatch = spawnSync('python3', [resolve(process.cwd(), 'scripts/tv-emulator-environment.py'), '--parse'], {
    input: JSON.stringify(fixture), encoding: 'utf8', env: {...process.env, TV_EXPECTED_APK_SHA256: 'd'.repeat(64)},
  });
  assert.equal(apkMismatch.status, 0);
  assert.equal(JSON.parse(apkMismatch.stdout).workflow_build_apk_match, 'no');
  assert.equal(JSON.parse(apkMismatch.stdout).qualification_status, 'FAIL');
});

test('Telesistema log parsing reports only route-scoped counts and playback-time progression', () => {
  const raw = [
    '1764000000.000 123 123 I KfMkIIGV:GvNav: page start tabId=abc url=https://telesistema11.com.do/en-vivo/?token=private',
    '1764000000.001 123 123 I KfMkIIGV:GvMedia: telesistema viewport alignment visibleBefore=false scrollChanged=true',
    '1764000000.010 123 123 I KfMkIIGV:GvBrowserMedia: browser media session activated tabId=abc',
    '1764000001.000 123 123 I KfMkIIGV:GvBrowserMedia: browser media metadata tabId=abc title=private-title artist=private-artist',
    '1764000001.100 123 123 I KfMkIIGV:GvBrowserMedia: browser media position tabId=abc position=0.0 duration=900.0 rate=1.0',
    '1764000003.100 123 123 I KfMkIIGV:GvBrowserMedia: browser media position tabId=abc position=2.0 duration=900.0 rate=1.0',
    '1764000004.000 123 123 I KfMkIIGV:GvNav: page start tabId=abc url=https://www.dailymotion.com/video/x123?secret=private',
  ].join('\n');
  const parsed = spawnSync('python3', [telesistemaParser, '--parse'], {input: raw, encoding: 'utf8'});
  assert.equal(parsed.status, 0, parsed.stderr);
  const receipt = JSON.parse(parsed.stdout);
  assert.equal(receipt.official_top_level_page_start_count, 1);
  assert.equal(receipt.browser_media.session_activated_count, 1);
  assert.equal(receipt.browser_media.position_sample_count, 2);
  assert.equal(receipt.browser_media.position_advanced, 'yes');
  assert.equal(receipt.browser_media.time_to_first_position_ms, 1100);
  assert.equal(receipt.app_generated_telesistema_hover.viewport_alignment_event_count, 1);
  assert.equal(receipt.app_generated_telesistema_hover.startup_hover_dispatch, 'not_logged_by_current_app_build');
  assert.equal(receipt.app_generated_telesistema_hover.visible_before, 'false');
  assert.equal(receipt.app_generated_telesistema_hover.scroll_changed, 'true');
  assert.equal(receipt.embedded_frame_navigation, 'not_observable_in_top_level_navigation_events');
  assert.doesNotMatch(parsed.stdout, /token=private|secret=private|private-title|private-artist|telesistema11\.com\.do/);
  assert.doesNotMatch(parsed.stdout, /pointer_hover_event_count/);
});

test('Telesistema post-input progression excludes media samples recorded before the test D-pad anchor', () => {
  const raw = [
    '1764000000.000 123 123 I KfMkIIGV:GvNav: page start tabId=abc url=https://telesistema11.com.do/en-vivo/',
    '1764000001.000 123 123 I KfMkIIGV:GvBrowserMedia: browser media position tabId=abc position=0.0 duration=900.0 rate=1.0',
    '1764000003.000 123 123 I KfMkIIGV:GvBrowserMedia: browser media position tabId=abc position=2.0 duration=900.0 rate=1.0',
  ].join('\n');
  const parsed = spawnSync('python3', [telesistemaParser, '--parse', '--anchor-epoch', '1764000004.000'], {input: raw, encoding: 'utf8'});
  assert.equal(parsed.status, 0, parsed.stderr);
  const receipt = JSON.parse(parsed.stdout);
  assert.equal(receipt.input_phase.before_test_dpad.position_advanced, 'yes');
  assert.equal(receipt.input_phase.after_test_dpad.position_sample_count, 0);
  assert.equal(receipt.input_phase.after_test_dpad.position_advanced, 'unknown');
  assert.equal(receipt.browser_media.position_advanced, 'unknown');
  assert.equal(receipt.observation_anchor.kind, 'test_dpad_dispatch_begin');
  assert.equal(receipt.observation_anchor.post_input_boundary_exclusive, true);

  const postInput = [
    ...raw.split('\n'),
    '1764000005.000 123 123 I KfMkIIGV:GvBrowserMedia: browser media position tabId=abc position=2.1 duration=900.0 rate=1.0',
    '1764000007.000 123 123 I KfMkIIGV:GvBrowserMedia: browser media position tabId=abc position=4.2 duration=900.0 rate=1.0',
  ].join('\n');
  const after = spawnSync('python3', [telesistemaParser, '--parse', '--anchor-epoch', '1764000004.000'], {input: postInput, encoding: 'utf8'});
  assert.equal(after.status, 0, after.stderr);
  const postReceipt = JSON.parse(after.stdout);
  assert.equal(postReceipt.input_phase.before_test_dpad.position_advanced, 'yes');
  assert.equal(postReceipt.input_phase.after_test_dpad.position_advanced, 'yes');
  assert.equal(postReceipt.input_phase.after_test_dpad.time_to_first_progression_ms_after_input, 3000);
});

test('Telesistema counter resets and incomplete captures remain unknown', () => {
  const lines = [
    '1764000000.000 123 123 I KfMkIIGV:GvNav: page start tabId=abc url=https://telesistema11.com.do/en-vivo/',
    '1764000002.000 123 123 I KfMkIIGV:GvBrowserMedia: browser media position tabId=abc position=3.0 duration=900.0 rate=1.0',
    '1764000004.000 123 123 I KfMkIIGV:GvBrowserMedia: browser media position tabId=abc position=4.0 duration=900.0 rate=1.0',
    '1764000006.000 123 123 I KfMkIIGV:GvBrowserMedia: browser media position tabId=abc position=0.1 duration=900.0 rate=1.0',
  ];
  const reset = spawnSync('python3', [telesistemaParser, '--parse', '--anchor-epoch', '1764000001.000'], {input: lines.join('\n'), encoding: 'utf8'});
  assert.equal(reset.status, 0, reset.stderr);
  const resetReceipt = JSON.parse(reset.stdout);
  assert.equal(resetReceipt.input_phase.after_test_dpad.position_counter_reset, 'yes');
  assert.equal(resetReceipt.input_phase.after_test_dpad.position_advanced, 'unknown');

  const oversized = `${lines.join('\n')}\n${'x'.repeat(100 * 1024)}`;
  const truncated = spawnSync('python3', [telesistemaParser, '--parse', '--anchor-epoch', '1764000001.000'], {input: oversized, encoding: 'utf8'});
  assert.equal(truncated.status, 0, truncated.stderr);
  const truncatedReceipt = JSON.parse(truncated.stdout);
  assert.equal(truncatedReceipt.capture_status, 'truncated');
  assert.equal(truncatedReceipt.browser_media.position_advanced, 'unknown');
  assert.equal(truncatedReceipt.input_phase.after_test_dpad.position_advanced, 'unknown');
  assert.equal(truncatedReceipt.browser_media.position_sample_count, null);
});

test('cross-image comparison requires both receipts to report the identical valid universal APK hash', () => {
  const root = mkdtempSync(join(tmpdir(), 'kf-tv-apk-pair-'));
  try {
    const android = join(root, 'android.json');
    const google = join(root, 'google.json');
    const hash = 'a'.repeat(64);
    const compare = (a, g) => {
      writeFileSync(android, JSON.stringify(a));
      writeFileSync(google, JSON.stringify(g));
      const result = spawnSync('python3', [pairParser, android, google], {encoding: 'utf8'});
      assert.equal(result.status, 0, result.stderr);
      return JSON.parse(result.stdout);
    };
    assert.deepEqual(compare({apk_sha256: hash}, {apk_sha256: hash}), {sha256: hash, status: 'yes'});
    assert.deepEqual(compare({apk_sha256: hash}, {apk_sha256: 'b'.repeat(64)}), {sha256: 'unknown', status: 'no'});
    assert.deepEqual(compare({apk_sha256: hash}, {}), {sha256: 'unknown', status: 'unknown'});
  } finally {
    rmSync(root, {recursive: true, force: true});
  }
});

test('cold-process and same-process warm navigation comparability fails closed on missing boundaries', () => {
  const compare = (baseline) => {
    const result = spawnSync('python3', [pairParser, '--process-baseline-json'], {
      input: JSON.stringify(baseline), encoding: 'utf8',
    });
    assert.equal(result.status, 0, result.stderr);
    return JSON.parse(result.stdout).status;
  };
  assert.equal(compare({phase: 'cold_process', process_stopped_before_navigation: 'yes', process_running_after_navigation: 'yes'}), 'yes');
  assert.equal(compare({phase: 'cold_process', process_stopped_before_navigation: 'no', process_running_after_navigation: 'yes'}), 'no');
  assert.equal(compare({phase: 'cold_process', process_stopped_before_navigation: 'yes', process_running_after_navigation: 'unknown'}), 'unknown');
  assert.equal(compare({phase: 'warm_navigation', process_running_before_navigation: 'yes', same_process_after_navigation: 'yes'}), 'yes');
  assert.equal(compare({phase: 'warm_navigation', process_running_before_navigation: 'no', same_process_after_navigation: 'unknown'}), 'no');
  assert.equal(compare({phase: 'warm_navigation', process_running_before_navigation: 'yes', same_process_after_navigation: 'no'}), 'no');
  assert.equal(compare({phase: 'warm_navigation', process_running_before_navigation: 'yes', same_process_after_navigation: 'unknown'}), 'unknown');
});

test('comparison uses the existing manual, bounded read-only runner and the same universal APK', () => {
  assert.match(workflow, /default:\s+qualification/);
  assert.match(workflow, /default:\s+android-tv/);
  assert.match(workflow, /- provider-comparison/);
  assert.match(workflow, /- google-tv/);
  assert.match(workflow, /- compare-api36/);
  assert.match(workflow, /target: android-tv/);
  assert.match(workflow, /target: google-tv/);
  assert.match(workflow, /api-level: 36/);
  assert.match(workflow, /arch: x86_64/);
  assert.match(workflow, /profile: tv_1080p/);
  assert.match(workflow, /:app-gv:assembleUniversalDebug/);
  assert.match(workflow, /run-name: TV cloud emulator qualification/);
  assert.match(workflow, /default: summary-only/);
  assert.match(workflow, /workflow_build_universal_apk_sha256/);
  assert.match(workflow, /cross_image_universal_apk_identity/);
  assert.match(workflow, /inputs\.evidence_mode == 'bounded-artifacts'/);
  assert.match(workflow, /contents: read/);
  assert.match(workflow, /timeout-minutes: 45/);
  assert.match(workflow, /retention-days: \$\{\{ inputs\.test_profile == 'provider-comparison' && 1 \|\| 7 \}\}/);
  assert.match(workflow, /!cancelled\(\).*steps\.kvm\.outcome == 'success'/);
  assert.doesNotMatch(workflow, /^\s*(pull_request|push|schedule):/m);
  assert.doesNotMatch(workflow, /matrix:/i);
  assert.match(environment, /system-images\/android-36\/{target}\/x86_64/);
  assert.match(comparison, /TV_ZNS_SINGLE_ATTEMPT=yes/);
  assert.match(comparison, /tv-zns-source-feedback\.sh/);
  assert.match(comparison, /tv-telesistema-source-feedback\.sh/);
  assert.match(comparison, /tv-cloud-emulator-qualification\.sh/);
  assert.match(comparison, /neutral_qualification/);
  assert.match(comparison, /universal_apk_sha256/);
  assert.match(comparison, /cold_process/);
  assert.match(comparison, /warm_navigation/);
  assert.match(comparison, /TV_EXPECTED_APK_SHA256/);
  assert.match(comparison, /force-stop-verified cold process with retained app data/);
  assert.doesNotMatch(comparison, /pm clear/);
  assert.match(telesistemaScript, /KEYCODE_DPAD_RIGHT/);
  assert.match(telesistemaScript, /adb shell 'log -t KfTvTestInput telesistema_test_dpad_dispatch_begin; input keyevent KEYCODE_DPAD_RIGHT'/);
  assert.ok(telesistemaScript.indexOf('KfTvTestInput telesistema_test_dpad_dispatch_begin') < telesistemaScript.indexOf('input keyevent KEYCODE_DPAD_RIGHT'));
  assert.match(telesistemaScript, /--anchor-epoch/);
  assert.doesNotMatch(telesistemaScript, /position_bucket_advanced_since_passive_snapshot|session_deactivation_delta/);
  assert.match(comparison, /automatic_test_retries/);
  assert.match(comparison, /maximum_uncompressed_evidence_bytes_for_api36_pair_including_relay_duplicate/);
  assert.match(comparison, /log_capture/);
  assert.match(comparison, /capture before\/after/);
  assert.match(telesistemaScript, /"capture_status":after_dpad\.get\("capture_status","incomplete"\)/);
  assert.match(telesistemaScript, /SOURCE_URL="https:\/\/telesistema11\.com\.do\/en-vivo\/"/);
  assert.match(telesistemaScript, /KEYCODE_DPAD_RIGHT/);
  assert.match(telesistemaScript, /TV_MAX_SCREENSHOT_BYTES/);
  assert.doesNotMatch(telesistemaScript, /KEYCODE_DPAD_CENTER|KEYCODE_MEDIA_PLAY|\.click\(|\.play\(|requestFullscreen|loadUri\("javascript:/i);
});
