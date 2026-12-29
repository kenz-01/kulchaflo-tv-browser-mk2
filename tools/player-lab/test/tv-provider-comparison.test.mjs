import test from 'node:test';
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {mkdtempSync, readFileSync, rmSync, writeFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {spawnSync} from 'node:child_process';
import {join, resolve} from 'node:path';

const workflow = readFileSync(resolve(process.cwd(), '../../.github/workflows/tv-cloud-emulator-qualification.yml'), 'utf8');
const environmentFixtures = JSON.parse(readFileSync(resolve(process.cwd(), 'fixtures/tv-emulator-environment-fixtures.json'), 'utf8'));
const environment = readFileSync(resolve(process.cwd(), 'scripts/tv-emulator-environment.py'), 'utf8');
const comparison = readFileSync(resolve(process.cwd(), 'scripts/tv-provider-comparison.sh'), 'utf8');
const publisherComparison = readFileSync(resolve(process.cwd(), 'scripts/tv-publisher-entry-comparison.py'), 'utf8');
const telesistemaScript = readFileSync(resolve(process.cwd(), 'scripts/tv-telesistema-source-feedback.sh'), 'utf8');
const znsScript = readFileSync(resolve(process.cwd(), 'scripts/tv-zns-source-feedback.sh'), 'utf8');
const telesistemaParser = resolve(process.cwd(), 'scripts/tv-telesistema-log-snapshot.py');
const pairParser = resolve(process.cwd(), 'scripts/tv-provider-comparison-pair.py');
const processParser = resolve(process.cwd(), 'scripts/tv-provider-process.py');
const comparisonEvidence = resolve(process.cwd(), 'test/fixtures/provider-comparison-47868224688/evidence/16083241286/google-tv/telesistema/cold_process');

function fp(value) {
  return createHash('sha256').update(value).digest('hex').slice(0, 16);
}

function boundaryFor(timestamp = 1764000004, overrides = {}) {
  const marker = 'a'.repeat(32);
  const serial = 'emulator-5554';
  const tabId = 'abc';
  const phase = 'cold_process';
  const navigation = fp(`${Number(1764000000).toFixed(9)}\0${tabId}`);
  const tab = fp(tabId);
  const device = fp(serial);
  const context = {
    status: 'prepared', marker_id: marker, phase, device_fingerprint: device,
    navigation_fingerprint: navigation, tab_fingerprint: tab,
    page_start_epoch: 1764000000,
    ...overrides,
  };
  const markerLine = `  ${timestamp.toFixed(3)} 123 123 I KfTvTestInput: boundary marker=${marker} phase=${phase} device=${device} nav=${navigation} tab=${tab}`;
  return {context, markerLog: markerLine, serial, args: [
    '--parse', '--boundary-context-json', JSON.stringify(context), '--marker-log-json', markerLine,
    '--device-serial', serial, '--expected-phase', phase,
  ]};
}

test('API 36 image identity separates essential prerequisites from launcher qualification', () => {
  assert.match(comparison, /environment\.get\("essential_prerequisites_status"\)=="PASS"/);
  assert.match(comparison, /harness_status="INCOMPLETE"/);
  assert.match(workflow, /diagnostic_execution_status/);
  const fixture = environmentFixtures.valid_google_tv;
  const parsed = spawnSync('python3', [resolve(process.cwd(), 'scripts/tv-emulator-environment.py'), '--parse'], {
    input: JSON.stringify(fixture), encoding: 'utf8', env: {...process.env, TV_EXPECTED_APK_SHA256: fixture.apk_sha256},
  });
  assert.equal(parsed.status, 0, parsed.stderr);
  const receipt = JSON.parse(parsed.stdout);
  assert.equal(receipt.qualification_status, 'INCOMPLETE');
  assert.equal(receipt.essential_prerequisites_status, 'PASS');
  assert.equal(receipt.diagnostics_allowed, true);
  assert.equal(receipt.image_identity_status, 'verified');
  assert.equal(receipt.runtime_image_identity_status, 'yes');
  assert.equal(receipt.runtime_fingerprint_target, 'google-tv');
  assert.equal(receipt.runtime_boot_completed, 'yes');
  assert.equal(receipt.sdk_package_installed, 'yes');
  assert.equal(receipt.sdk_package_version, '36');
  assert.equal(receipt.system_image_license, 'android-sdk-license');
  assert.equal(receipt.sdk_license_accepted, 'yes');
  assert.equal(receipt.selected_system_image, 'system-images/android-36/google-tv/x86_64');
  assert.equal(receipt.avd_image_target, 'google-tv');
  assert.equal(receipt.avd_image_status, 'resolved');
  assert.equal(receipt.avd_image_reason, 'parsed');
  assert.equal(receipt.avd_name, 'test');
  assert.equal(receipt.sdk_package_id, 'system-images;android-36;google-tv;x86_64');
  assert.equal(receipt.home_launcher_package, 'com.google.android.apps.tv.launcherx');
  assert.equal(receipt.home_launcher_component, 'com.google.android.apps.tv.launcherx/com.google.android.apps.tv.launcherx.MainActivity');
  assert.equal(receipt.home_resolver.status, 'resolved');
  assert.equal(receipt.leanback_resolver.status, 'resolved');
  assert.equal(receipt.launcher_qualification_status, 'INCOMPLETE');
  assert.equal(receipt.launcher_qualification_reason, 'resolver_candidates_do_not_confirm_default_launcher');
  assert.equal(receipt.package_service.status, 'ready');
  assert.deepEqual(receipt.package_service.poll_statuses, ['transport_failure', 'success']);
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
  assert.equal(JSON.parse(invalid.stdout).diagnostics_allowed, false);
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

test('environment receipt records the selected APK profile and generic APK identity', () => {
  const fixture = environmentFixtures.valid_android_tv;
  const parsed = spawnSync('python3', [resolve(process.cwd(), 'scripts/tv-emulator-environment.py'), '--parse'], {
    input: JSON.stringify(fixture), encoding: 'utf8', env: {
      ...process.env, TV_EXPECTED_APK_SHA256: fixture.apk_sha256,
      TV_APK_PROFILE: 'emulator-x86', TV_APK_VARIANT: 'emulatorX86Debug', TV_APK_SUPPORTED_ABIS: 'x86_64',
    },
  });
  assert.equal(parsed.status, 0, parsed.stderr);
  const receipt = JSON.parse(parsed.stdout);
  assert.equal(receipt.apk_sha256, fixture.apk_sha256);
  assert.equal(receipt.workflow_apk_profile, 'emulator-x86');
  assert.equal(receipt.workflow_apk_variant, 'emulatorX86Debug');
  assert.equal(receipt.workflow_apk_supported_abis, 'x86_64');
  assert.equal(receipt.workflow_build_apk_match, 'yes');
});

test('runtime identity fallback requires exact fingerprint product and full boot evidence', () => {
  const parser = resolve(process.cwd(), 'scripts/tv-emulator-environment.py');
  for (const target of ['android-tv', 'google-tv']) {
    const fixture = environmentFixtures.runtime_verified_without_avd_config[target];
    const parsed = spawnSync('python3', [parser, '--parse'], {
      input: JSON.stringify(fixture), encoding: 'utf8',
      env: {...process.env, TV_EXPECTED_APK_SHA256: fixture.apk_sha256},
    });
    assert.equal(parsed.status, 0, parsed.stderr);
    const receipt = JSON.parse(parsed.stdout);
    assert.equal(receipt.avd_image_target, 'unknown');
    assert.equal(receipt.avd_image_status, 'unavailable');
    assert.equal(receipt.avd_image_reason, 'config_not_found');
    assert.equal(receipt.runtime_image_identity_status, 'yes');
    assert.equal(receipt.essential_prerequisites_status, 'PASS');
    assert.equal(receipt.diagnostics_allowed, true);
    assert.equal(receipt.launcher_qualification_status, 'INCOMPLETE');
  }
});

test('HOME and Leanback resolvers distinguish full, abbreviated, absent, unavailable, malformed, and ambiguous results', () => {
  const parser = resolve(process.cwd(), 'scripts/tv-emulator-environment.py');
  const cases = environmentFixtures.resolver_results;
  const parse = (home, leanback = cases.relative_class) => {
    const result = spawnSync('python3', [parser, '--parse'], {
      input: JSON.stringify({...environmentFixtures.valid_google_tv, home, leanback}), encoding: 'utf8',
      env: {...process.env, TV_EXPECTED_APK_SHA256: environmentFixtures.valid_google_tv.apk_sha256},
    });
    assert.equal(result.status, 0, result.stderr);
    return JSON.parse(result.stdout);
  };

  assert.equal(parse(cases.fully_qualified).home_resolver.component, 'com.example.launcher/com.example.launcher.StartActivity');
  assert.equal(parse(cases.relative_class).home_resolver.component, 'com.example.launcher/com.example.launcher.StartActivity');
  assert.equal(parse(cases.simple_class).home_resolver.component, 'com.example.launcher/com.example.launcher.StartActivity');
  assert.equal(parse(cases.absent).home_resolver.status, 'absent');
  assert.equal(parse(cases.absent_singular).home_resolver.status, 'absent');
  assert.equal(parse({...cases.absent, stdout: 'No activity found\ncom.example/.StartActivity'}).home_resolver.status, 'malformed');
  assert.equal(parse(cases.empty_success).home_resolver.status, 'malformed');
  assert.equal(parse(cases.command_unavailable).home_resolver.status, 'unavailable');
  assert.equal(parse(cases.command_unavailable).home_resolver.command_status, 'command_unavailable');
  assert.equal(parse(cases.transport_failure).home_resolver.command_status, 'transport_failure');
  assert.equal(parse(cases.timeout).home_resolver.command_status, 'timeout');
  assert.equal(parse(cases.malformed).home_resolver.status, 'malformed');
  assert.equal(parse(cases.ambiguous).home_resolver.status, 'ambiguous');
  assert.equal(parse(cases.relative_class, cases.command_unavailable).qualification_status, 'INCOMPLETE');
  assert.equal(parse(cases.relative_class, cases.command_unavailable).essential_prerequisites_status, 'PASS');
  assert.equal(parse(cases.relative_class, cases.command_unavailable).diagnostics_allowed, true);

  const noService = parse(cases.relative_class);
  noService.package_service.status = 'unknown';
  const blocked = spawnSync('python3', [parser, '--parse'], {
    input: JSON.stringify({...environmentFixtures.valid_google_tv, package_service: noService.package_service}),
    encoding: 'utf8', env: {...process.env, TV_EXPECTED_APK_SHA256: environmentFixtures.valid_google_tv.apk_sha256},
  });
  assert.equal(blocked.status, 0, blocked.stderr);
  assert.equal(JSON.parse(blocked.stdout).essential_prerequisites_status, 'FAIL');
  assert.equal(JSON.parse(blocked.stdout).diagnostics_allowed, false);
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
  assert.equal(receipt.provider_navigation.post_navigation_same_tab_metadata, 'yes');
  assert.equal(receipt.provider_navigation.post_navigation_same_tab_activation_or_play, 'yes');
  assert.equal(receipt.provider_navigation.post_navigation_media_association, 'yes');
  assert.equal(receipt.app_generated_telesistema_hover.viewport_alignment_event_count, 1);
  assert.equal(receipt.app_generated_telesistema_hover.startup_hover_dispatch, 'not_logged_by_current_app_build');
  assert.equal(receipt.app_generated_telesistema_hover.visible_before, 'false');
  assert.equal(receipt.app_generated_telesistema_hover.scroll_changed, 'true');
  assert.equal(receipt.embedded_frame_navigation, 'not_observable_in_top_level_navigation_events');
  assert.doesNotMatch(parsed.stdout, /token=private|secret=private|private-title|private-artist|telesistema11\.com\.do/);
  assert.doesNotMatch(parsed.stdout, /pointer_hover_event_count/);
});

test('actual third-comparison receipt contradiction is repaired without inventing timestamp association', () => {
  const legacy = JSON.parse(readFileSync(resolve(comparisonEvidence, 'telesistema-passive.json'), 'utf8'));
  assert.equal(legacy.official_top_level_page_start_count, 2);
  assert.equal(legacy.provider_navigation.top_level_started, 'no');
  assert.equal(legacy.provider_navigation.route_page_start_timestamp_count, undefined);

  const raw = [
    '  1764000000.000 123 123 I KfMkIIGV:GvNav: page start tabId=abc url=https://telesistema11.com.do/en-vivo/',
    '  1764000001.000 123 123 I KfMkIIGV:GvNav: page start tabId=abc url=https://telesistema11.com.do/en-vivo/',
  ].join('\n');
  const corrected = spawnSync('python3', [telesistemaParser, '--parse'], {input: raw, encoding: 'utf8'});
  assert.equal(corrected.status, 0, corrected.stderr);
  const receipt = JSON.parse(corrected.stdout);
  assert.equal(receipt.official_top_level_page_start_count, 2);
  assert.equal(receipt.provider_navigation.top_level_started, 'yes');
  assert.equal(receipt.provider_navigation.route_page_start_timestamp_count, 2);
  assert.equal(receipt.provider_navigation.requested_navigation_association, 'yes');
  assert.equal(receipt.provider_navigation.post_navigation_media_association, 'unknown');

  const untimed = spawnSync('python3', [telesistemaParser, '--parse'], {
    input: '  I KfMkIIGV:GvNav: page start tabId=abc url=https://telesistema11.com.do/en-vivo/', encoding: 'utf8',
  });
  const unknownAssociation = JSON.parse(untimed.stdout);
  assert.equal(unknownAssociation.provider_navigation.top_level_started, 'yes');
  assert.equal(unknownAssociation.provider_navigation.route_page_start_timestamp_count, 0);
  assert.equal(unknownAssociation.provider_navigation.requested_navigation_association, 'unknown');
});

test('Telesistema boundary rejects stale, mismatched, duplicated, and incomplete marker evidence', () => {
  const raw = [
    '1764000000.000 123 123 I KfMkIIGV:GvNav: page start tabId=abc url=https://telesistema11.com.do/en-vivo/',
    '1764000000.100 123 123 I KfMkIIGV:GvBrowserMedia: browser media session activated tabId=abc',
    '1764000000.200 123 123 I KfMkIIGV:GvBrowserMedia: browser media metadata tabId=abc title=private',
    '1764000001.000 123 123 I KfMkIIGV:GvBrowserMedia: browser media position tabId=abc position=1.0 duration=900.0 rate=1.0',
    '1764000003.000 123 123 I KfMkIIGV:GvBrowserMedia: browser media position tabId=abc position=3.0 duration=900.0 rate=1.0',
    '1764000005.000 123 123 I KfMkIIGV:GvBrowserMedia: browser media position tabId=abc position=5.0 duration=900.0 rate=1.0',
    '1764000007.000 123 123 I KfMkIIGV:GvBrowserMedia: browser media position tabId=abc position=7.0 duration=900.0 rate=1.0',
  ].join('\n');
  const boundary = boundaryFor();
  const parse = (args = boundary.args, input = raw) => {
    const result = spawnSync('python3', [telesistemaParser, ...args], {input, encoding: 'utf8'});
    assert.equal(result.status, 0, result.stderr);
    return JSON.parse(result.stdout);
  };
  const valid = parse();
  assert.equal(valid.observation_anchor.status, 'verified');
  assert.equal(valid.browser_media.position_advanced, 'yes');

  const wrongPhaseArgs = [...boundary.args];
  wrongPhaseArgs[wrongPhaseArgs.indexOf('cold_process')] = 'warm_navigation';
  assert.equal(parse(wrongPhaseArgs).observation_anchor.status, 'unknown');

  const wrongDeviceArgs = [...boundary.args];
  wrongDeviceArgs[wrongDeviceArgs.indexOf(boundary.serial)] = 'another-device';
  assert.equal(parse(wrongDeviceArgs).observation_anchor.validation_reason, 'device_context_mismatch');

  const duplicateArgs = [...boundary.args];
  const markerIndex = duplicateArgs.indexOf('--marker-log-json') + 1;
  duplicateArgs[markerIndex] += `\n${boundary.markerLog}`;
  assert.equal(parse(duplicateArgs).observation_anchor.validation_reason, 'marker_ambiguous');

  const stale = boundaryFor(1764000200);
  assert.equal(parse(stale.args).observation_anchor.validation_reason, 'marker_stale_for_current_navigation');

  const mismatchedRouteContext = boundaryFor(1764000004, {page_start_epoch: 1764000001});
  assert.equal(parse(mismatchedRouteContext.args).observation_anchor.validation_reason, 'route_context_mismatch');

  const truncated = spawnSync('python3', [telesistemaParser, ...boundary.args], {
    input: `${raw}\n${'x'.repeat(100 * 1024)}`, encoding: 'utf8',
  });
  const incomplete = JSON.parse(truncated.stdout);
  assert.equal(incomplete.capture_status, 'truncated');
  assert.equal(incomplete.observation_anchor.status, 'unknown');
  assert.equal(incomplete.browser_media.position_advanced, 'unknown');
});

test('Telesistema post-boundary progression excludes media samples recorded before the pre-dispatch marker', () => {
  const raw = [
    '1764000000.000 123 123 I KfMkIIGV:GvNav: page start tabId=abc url=https://telesistema11.com.do/en-vivo/',
    '1764000000.250 123 123 I KfMkIIGV:GvBrowserMedia: browser media session activated tabId=abc',
    '1764000000.400 123 123 I KfMkIIGV:GvBrowserMedia: browser media play tabId=abc',
    '1764000000.500 123 123 I KfMkIIGV:GvBrowserMedia: browser media metadata tabId=abc title=private',
    '1764000001.000 123 123 I KfMkIIGV:GvBrowserMedia: browser media position tabId=abc position=0.0 duration=900.0 rate=1.0',
    '1764000003.000 123 123 I KfMkIIGV:GvBrowserMedia: browser media position tabId=abc position=2.0 duration=900.0 rate=1.0',
  ].join('\n');
  const boundary = boundaryFor();
  const parsed = spawnSync('python3', [telesistemaParser, ...boundary.args], {input: raw, encoding: 'utf8'});
  assert.equal(parsed.status, 0, parsed.stderr);
  const receipt = JSON.parse(parsed.stdout);
  assert.equal(receipt.input_phase.at_or_before_pre_dispatch_boundary.position_advanced, 'yes');
  assert.equal(receipt.input_phase.after_pre_dispatch_boundary.position_sample_count, 0);
  assert.equal(receipt.input_phase.after_pre_dispatch_boundary.position_advanced, 'unknown');
  assert.equal(receipt.browser_media.position_advanced, 'unknown');
  assert.equal(receipt.observation_anchor.kind, 'pre_dispatch_timestamp_boundary');
  assert.equal(receipt.observation_anchor.after_boundary_is_exclusive, true);
  assert.equal(receipt.observation_anchor.exact_input_delivery_time_observed, false);
  assert.match(receipt.observation_anchor.boundary_description, /immediately before/);

  const afterBoundary = [
    ...raw.split('\n'),
    '1764000005.000 123 123 I KfMkIIGV:GvBrowserMedia: browser media position tabId=abc position=2.1 duration=900.0 rate=1.0',
    '1764000007.000 123 123 I KfMkIIGV:GvBrowserMedia: browser media position tabId=abc position=4.2 duration=900.0 rate=1.0',
  ].join('\n');
  const after = spawnSync('python3', [telesistemaParser, ...boundary.args], {input: afterBoundary, encoding: 'utf8'});
  assert.equal(after.status, 0, after.stderr);
  const postReceipt = JSON.parse(after.stdout);
  assert.equal(postReceipt.input_phase.at_or_before_pre_dispatch_boundary.position_advanced, 'yes');
  assert.equal(postReceipt.input_phase.after_pre_dispatch_boundary.position_advanced, 'yes');
  assert.equal(postReceipt.input_phase.after_pre_dispatch_boundary.time_to_first_progression_ms_after_boundary, 3000);
  assert.equal('position_advanced_after_input' in postReceipt.input_phase.after_pre_dispatch_boundary, false);
});

test('Telesistema counter resets and incomplete captures remain unknown', () => {
  const lines = [
    '1764000000.000 123 123 I KfMkIIGV:GvNav: page start tabId=abc url=https://telesistema11.com.do/en-vivo/',
    '1764000000.100 123 123 I KfMkIIGV:GvBrowserMedia: browser media session activated tabId=abc',
    '1764000000.500 123 123 I KfMkIIGV:GvBrowserMedia: browser media metadata tabId=abc title=private',
    '1764000002.000 123 123 I KfMkIIGV:GvBrowserMedia: browser media position tabId=abc position=3.0 duration=900.0 rate=1.0',
    '1764000004.000 123 123 I KfMkIIGV:GvBrowserMedia: browser media position tabId=abc position=4.0 duration=900.0 rate=1.0',
    '1764000006.000 123 123 I KfMkIIGV:GvBrowserMedia: browser media position tabId=abc position=0.1 duration=900.0 rate=1.0',
  ];
  const resetBoundary = boundaryFor(1764000001);
  const reset = spawnSync('python3', [telesistemaParser, ...resetBoundary.args], {input: lines.join('\n'), encoding: 'utf8'});
  assert.equal(reset.status, 0, reset.stderr);
  const resetReceipt = JSON.parse(reset.stdout);
  assert.equal(resetReceipt.input_phase.after_pre_dispatch_boundary.position_counter_reset, 'yes');
  assert.equal(resetReceipt.input_phase.after_pre_dispatch_boundary.position_advanced, 'unknown');

  const oversized = `${lines.join('\n')}\n${'x'.repeat(100 * 1024)}`;
  const truncated = spawnSync('python3', [telesistemaParser, ...resetBoundary.args], {input: oversized, encoding: 'utf8'});
  assert.equal(truncated.status, 0, truncated.stderr);
  const truncatedReceipt = JSON.parse(truncated.stdout);
  assert.equal(truncatedReceipt.capture_status, 'truncated');
  assert.equal(truncatedReceipt.browser_media.position_advanced, 'unknown');
  assert.equal(truncatedReceipt.input_phase.after_pre_dispatch_boundary.position_advanced, 'unknown');
  assert.equal(truncatedReceipt.browser_media.position_sample_count, null);
});

test('Telesistema transport remains bound to the marker navigation and excludes later same-tab reload data', () => {
  const boundary = boundaryFor();
  const base = [
    '1764000000.000 123 123 I KfMkIIGV:GvNav: page start tabId=abc url=https://telesistema11.com.do/en-vivo/',
    '1764000000.100 123 123 I KfMkIIGV:GvBrowserMedia: browser media session activated tabId=abc',
    '1764000000.200 123 123 I KfMkIIGV:GvBrowserMedia: browser media metadata tabId=abc title=private',
    '1764000001.000 123 123 I KfMkIIGV:GvBrowserMedia: browser media position tabId=abc position=1.0 duration=900.0 rate=1.0',
    '1764000003.000 123 123 I KfMkIIGV:GvBrowserMedia: browser media position tabId=abc position=3.0 duration=900.0 rate=1.0',
    '1764000005.000 123 123 I KfMkIIGV:GvBrowserMedia: browser media position tabId=abc position=5.0 duration=900.0 rate=1.0',
    '1764000005.200 123 123 I KfMkIIGV:GvBrowserMedia: browser media session deactivated tabId=abc',
    '1764000005.500 123 123 I KfMkIIGV:GvBrowserMedia: browser media session activated tabId=abc',
  ];
  const parse = (lines) => {
    const result = spawnSync('python3', [telesistemaParser, ...boundary.args], {input: lines.join('\n'), encoding: 'utf8'});
    assert.equal(result.status, 0, result.stderr);
    return JSON.parse(result.stdout);
  };

  const sameTabReload = parse([
    ...base,
    '1764000006.000 123 123 I KfMkIIGV:GvNav: page start tabId=abc url=https://telesistema11.com.do/en-vivo/',
    '1764000006.100 123 123 I KfMkIIGV:GvBrowserMedia: browser media session activated tabId=abc',
    '1764000007.000 123 123 I KfMkIIGV:GvBrowserMedia: browser media position tabId=abc position=0.1 duration=900.0 rate=1.0',
    '1764000009.000 123 123 I KfMkIIGV:GvBrowserMedia: browser media position tabId=abc position=2.1 duration=900.0 rate=1.0',
  ]);
  assert.equal(sameTabReload.after_pre_dispatch_boundary.top_level_route_reload_observed_same_tab, 'yes');
  assert.equal(sameTabReload.after_pre_dispatch_boundary.same_tab_media_session_reactivation_observed, 'yes');
  assert.equal(sameTabReload.after_pre_dispatch_boundary.same_tab_media_session_cycle_observed, 'yes');
  assert.equal(sameTabReload.after_pre_dispatch_boundary.position_samples_after_boundary_same_tab, 1);
  assert.equal(sameTabReload.after_pre_dispatch_boundary.position_reset_same_tab, 'no');
  assert.equal(sameTabReload.input_phase.after_pre_dispatch_boundary.position_advanced, 'unknown');

  const otherTab = parse([
    ...base,
    '1764000006.000 123 123 I KfMkIIGV:GvNav: page start tabId=other url=https://telesistema11.com.do/en-vivo/',
    '1764000006.100 123 123 I KfMkIIGV:GvBrowserMedia: browser media session deactivated tabId=other',
    '1764000006.200 123 123 I KfMkIIGV:GvBrowserMedia: browser media session activated tabId=other',
    '1764000007.000 123 123 I KfMkIIGV:GvBrowserMedia: browser media position tabId=abc position=6.0 duration=900.0 rate=1.0',
    '1764000009.000 123 123 I KfMkIIGV:GvBrowserMedia: browser media position tabId=abc position=8.0 duration=900.0 rate=1.0',
  ]);
  assert.equal(otherTab.after_pre_dispatch_boundary.top_level_route_reload_observed_same_tab, 'no');
  assert.equal(otherTab.after_pre_dispatch_boundary.top_level_route_start_count_other_tab, 1);
  assert.equal(otherTab.after_pre_dispatch_boundary.media_session_events_same_tab.activated, 1);
  assert.equal(otherTab.after_pre_dispatch_boundary.media_session_events_same_tab.deactivated, 1);
  assert.equal(otherTab.input_phase.after_pre_dispatch_boundary.position_advanced, 'yes');
  assert.equal(otherTab.after_pre_dispatch_boundary.position_reset_same_tab, 'no');
});

test('Telesistema rejects untimed or tabless route starts and exposes marker-log capture failure', () => {
  const boundary = boundaryFor();
  const raw = '1764000000.000 123 123 I KfMkIIGV:GvNav: page start tabId=abc url=https://telesistema11.com.do/en-vivo/';
  const parse = (args) => {
    const result = spawnSync('python3', [telesistemaParser, ...args], {input: raw, encoding: 'utf8'});
    assert.equal(result.status, 0, result.stderr);
    return JSON.parse(result.stdout);
  };
  const untimedRoute = `${raw}\nI KfMkIIGV:GvNav: page start tabId=abc url=https://telesistema11.com.do/en-vivo/`;
  const untimed = spawnSync('python3', [telesistemaParser, ...boundary.args], {input: untimedRoute, encoding: 'utf8'});
  assert.equal(untimed.status, 0, untimed.stderr);
  assert.equal(JSON.parse(untimed.stdout).observation_anchor.validation_reason, 'route_start_timestamp_or_tab_missing');

  const tablessRoute = `${raw}\n1764000005.000 123 123 I KfMkIIGV:GvNav: page start url=https://telesistema11.com.do/en-vivo/`;
  const tabless = spawnSync('python3', [telesistemaParser, ...boundary.args], {input: tablessRoute, encoding: 'utf8'});
  assert.equal(tabless.status, 0, tabless.stderr);
  assert.equal(JSON.parse(tabless.stdout).observation_anchor.validation_reason, 'route_start_timestamp_or_tab_missing');

  const failedMarkerCaptureArgs = [...boundary.args, '--marker-log-status', 'command_failed'];
  const failed = parse(failedMarkerCaptureArgs);
  assert.equal(failed.observation_anchor.status, 'unknown');
  assert.equal(failed.observation_anchor.marker_log_capture_status, 'command_failed');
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
  const verified = {process_continuity_during_observation: 'yes', process_observation_sample_count: 2, process_probe_diagnostic_status: 'yes', provider_navigation_started: 'yes'};
  assert.equal(compare({...verified, phase: 'cold_process', force_stop_command_succeeded: 'yes', process_stopped_before_navigation: 'yes', process_running_after_navigation: 'yes'}), 'yes');
  assert.equal(compare({...verified, phase: 'cold_process', force_stop_command_succeeded: 'yes', process_stopped_before_navigation: 'no', process_running_after_navigation: 'yes'}), 'no');
  assert.equal(compare({...verified, phase: 'cold_process', force_stop_command_succeeded: 'yes', process_stopped_before_navigation: 'yes', process_running_after_navigation: 'unknown'}), 'unknown');
  assert.equal(compare({...verified, phase: 'cold_process', force_stop_command_succeeded: 'no', process_stopped_before_navigation: 'yes', process_running_after_navigation: 'yes'}), 'no');
  assert.equal(compare({...verified, phase: 'warm_navigation', process_running_before_navigation: 'yes', same_process_after_navigation: 'yes'}), 'yes');
  assert.equal(compare({...verified, phase: 'warm_navigation', process_running_before_navigation: 'no', same_process_after_navigation: 'unknown'}), 'no');
  assert.equal(compare({...verified, phase: 'warm_navigation', process_running_before_navigation: 'yes', same_process_after_navigation: 'no'}), 'no');
  assert.equal(compare({...verified, phase: 'warm_navigation', process_running_before_navigation: 'yes', same_process_after_navigation: 'unknown'}), 'unknown');
  assert.equal(compare({...verified, phase: 'warm_navigation', process_running_before_navigation: 'yes', same_process_after_navigation: 'yes', process_continuity_during_observation: 'unknown'}), 'unknown');
  assert.equal(compare({...verified, phase: 'warm_navigation', process_running_before_navigation: 'yes', same_process_after_navigation: 'yes', provider_navigation_started: 'unknown'}), 'unknown');
});

test('pidof distinguishes explicit no-match from failed or malformed diagnostics', () => {
  const parse = (fixture) => {
    const result = spawnSync('python3', [processParser, 'parse-pidof'], {input: JSON.stringify(fixture), encoding: 'utf8'});
    assert.equal(result.status, 0, result.stderr);
    return JSON.parse(result.stdout);
  };
  assert.deepEqual(parse({returncode: 0, stdout: '__KF_PIDOF_STATUS=1\n'}), {
    state: 'absent', diagnostic_status: 'success', process_id: null,
    probe_method: 'pidof', pidof_diagnostic_status: 'success',
  });
  const absentTsv = spawnSync('python3', [processParser, 'parse-pidof', '--tsv'], {
    input: JSON.stringify({returncode: 0, stdout: '__KF_PIDOF_STATUS=1\n'}), encoding: 'utf8',
  });
  assert.equal(absentTsv.status, 0, absentTsv.stderr);
  const shellRead = spawnSync('bash', ['-c', 'IFS=$\'\\t\' read -r state pid diagnostic <<< "$1"; printf "%s|%s|%s" "$state" "$pid" "$diagnostic"', 'test', absentTsv.stdout.trim()], {encoding: 'utf8'});
  assert.equal(shellRead.status, 0, shellRead.stderr);
  assert.equal(shellRead.stdout, 'absent|-|success');
  assert.deepEqual(parse({returncode: 0, stdout: '4721\n__KF_PIDOF_STATUS=0\n'}), {
    state: 'running', diagnostic_status: 'success', process_id: '4721',
    probe_method: 'pidof', pidof_diagnostic_status: 'success',
  });
  assert.equal(parse({returncode: 1, stdout: ''}).state, 'unknown');
  assert.equal(parse({returncode: 0, stdout: 'error: device offline\n'}).state, 'unknown');
  const unavailable = parse({returncode: 0, stdout: 'pidof missing\n__KF_PIDOF_STATUS=127\n'});
  assert.equal(unavailable.state, 'unknown');
  assert.equal(unavailable.diagnostic_status, 'command_unavailable');
  assert.equal(unavailable.fallback_required, true);
  assert.equal(parse({returncode: 0, stdout: 'not-a-pid\n__KF_PIDOF_STATUS=0\n'}).diagnostic_status, 'malformed_output');
});

test('Telesistema progression excludes retained playback without post-navigation same-tab metadata and start event', () => {
  const raw = [
    '1764000000.000 123 123 I KfMkIIGV:GvBrowserMedia: browser media play tabId=abc',
    '1764000001.000 123 123 I KfMkIIGV:GvBrowserMedia: browser media position tabId=abc position=20.0 duration=900.0 rate=1.0',
    '1764000003.000 123 123 I KfMkIIGV:GvNav: page start tabId=abc url=https://telesistema11.com.do/en-vivo/',
    '1764000005.000 123 123 I KfMkIIGV:GvBrowserMedia: browser media position tabId=abc position=22.0 duration=900.0 rate=1.0',
    '1764000007.000 123 123 I KfMkIIGV:GvBrowserMedia: browser media position tabId=abc position=24.0 duration=900.0 rate=1.0',
  ].join('\n');
  const parsed = spawnSync('python3', [telesistemaParser, '--parse'], {input: raw, encoding: 'utf8'});
  assert.equal(parsed.status, 0, parsed.stderr);
  const receipt = JSON.parse(parsed.stdout);
  assert.equal(receipt.provider_navigation.top_level_started, 'yes');
  assert.equal(receipt.provider_navigation.post_navigation_same_tab_metadata, 'no');
  assert.equal(receipt.provider_navigation.post_navigation_same_tab_activation_or_play, 'no');
  assert.equal(receipt.provider_navigation.post_navigation_media_association, 'no');
  assert.equal(receipt.browser_media.position_advanced, 'unknown');
  assert.equal(receipt.browser_media.position_sample_count, 0);

  const metadataOnly = [
    '1764000000.000 123 123 I KfMkIIGV:GvBrowserMedia: browser media play tabId=abc',
    '1764000001.000 123 123 I KfMkIIGV:GvBrowserMedia: browser media position tabId=abc position=20.0 duration=900.0 rate=1.0',
    '1764000003.000 123 123 I KfMkIIGV:GvNav: page start tabId=abc url=https://telesistema11.com.do/en-vivo/',
    '1764000003.500 123 123 I KfMkIIGV:GvBrowserMedia: browser media metadata tabId=abc title=private',
    '1764000005.000 123 123 I KfMkIIGV:GvBrowserMedia: browser media position tabId=abc position=22.0 duration=900.0 rate=1.0',
    '1764000007.000 123 123 I KfMkIIGV:GvBrowserMedia: browser media position tabId=abc position=24.0 duration=900.0 rate=1.0',
  ].join('\n');
  const parsedMetadataOnly = spawnSync('python3', [telesistemaParser, '--parse'], {input: metadataOnly, encoding: 'utf8'});
  assert.equal(parsedMetadataOnly.status, 0, parsedMetadataOnly.stderr);
  const metadataReceipt = JSON.parse(parsedMetadataOnly.stdout);
  assert.equal(metadataReceipt.provider_navigation.post_navigation_same_tab_metadata, 'yes');
  assert.equal(metadataReceipt.provider_navigation.post_navigation_same_tab_activation_or_play, 'no');
  assert.equal(metadataReceipt.provider_navigation.post_navigation_media_association, 'no');
  assert.equal(metadataReceipt.browser_media.position_advanced, 'unknown');
  assert.equal(metadataReceipt.browser_media.position_sample_count, 0);
});

test('Telesistema does not claim media progression when the provider page start is missing', () => {
  const raw = [
    '1764000001.000 123 123 I KfMkIIGV:GvBrowserMedia: browser media metadata tabId=abc title=private',
    '1764000002.000 123 123 I KfMkIIGV:GvBrowserMedia: browser media position tabId=abc position=2.0 duration=900.0 rate=1.0',
    '1764000004.000 123 123 I KfMkIIGV:GvBrowserMedia: browser media position tabId=abc position=4.0 duration=900.0 rate=1.0',
  ].join('\n');
  const parsed = spawnSync('python3', [telesistemaParser, '--parse'], {input: raw, encoding: 'utf8'});
  assert.equal(parsed.status, 0, parsed.stderr);
  const receipt = JSON.parse(parsed.stdout);
  assert.equal(receipt.provider_navigation.top_level_started, 'no');
  assert.equal(receipt.provider_navigation.post_navigation_same_tab_metadata, 'unknown');
  assert.equal(receipt.provider_navigation.post_navigation_same_tab_activation_or_play, 'unknown');
  assert.equal(receipt.provider_navigation.post_navigation_media_association, 'unknown');
  assert.equal(receipt.browser_media.position_advanced, 'unknown');
  assert.equal(receipt.browser_media.position_sample_count, 0);
  assert.doesNotMatch(parsed.stdout, /private/);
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
  assert.match(workflow, /apk_profile:[\s\S]*?default: universal[\s\S]*?- emulator-x86/);
  assert.match(workflow, /:app-gv:assembleEmulatorX86Debug/);
  assert.match(workflow, /emulator-x86 && \( "\$TV_TEST_PROFILE" != publisher-entry \|\| "\$TV_SYSTEM_IMAGE" != android-tv \)/);
  assert.match(workflow, /actual_abis=\$\(unzip -Z1/);
  assert.match(workflow, /apk_supported_abis=\$actual_abis/);
  assert.match(workflow, /TV_APK_VARIANT: \$\{\{ steps\.apk_assembly\.outputs\.apk_variant \}\}/);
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
  assert.match(publisherComparison, /apk_identity/);
  assert.match(publisherComparison, /apk_not_compatible_with_verified_runtime_abi/);
  assert.match(comparison, /cold_process/);
  assert.match(comparison, /warm_navigation/);
  assert.match(comparison, /TV_EXPECTED_APK_SHA256/);
  assert.match(telesistemaScript, /tv-provider-process\.py probe --package "\$PACKAGE" --tsv/);
  assert.match(znsScript, /tv-provider-process\.py probe --package "\$PACKAGE" --tsv/);
  assert.match(comparison, /force-stop-verified cold process with retained app data/);
  assert.doesNotMatch(comparison, /pm clear/);
  assert.match(telesistemaScript, /KEYCODE_DPAD_RIGHT/);
  assert.match(telesistemaScript, /boundary marker=\$marker_nonce phase=\$marker_phase device=\$marker_device nav=\$marker_nav tab=\$marker_tab/);
  assert.match(telesistemaScript, /MARKER_WRITE_STATUS=written/);
  assert.match(telesistemaScript, /test_input_dispatch_command_status/);
  assert.doesNotMatch(telesistemaScript, /log -t KfTvTestInput[^\n]*; input keyevent/);
  assert.match(telesistemaScript, /marker_log_capture_status/);
  assert.ok(telesistemaScript.indexOf('boundary marker=$marker_nonce') < telesistemaScript.indexOf('input keyevent KEYCODE_DPAD_RIGHT'));
  const inputDispatch = telesistemaScript.indexOf('input keyevent KEYCODE_DPAD_RIGHT');
  const immediateTransportShot = telesistemaScript.indexOf('capture_screenshot after-dpad-immediate');
  const boundedPostInputPoll = telesistemaScript.indexOf('while (( SECONDS - dpad_started < MAX_POST_DPAD_SECONDS ))');
  assert.ok(inputDispatch >= 0 && inputDispatch < immediateTransportShot && immediateTransportShot < boundedPostInputPoll);
  assert.match(telesistemaScript, /"immediately_after_test_dpad","AFTER_DPAD_IMMEDIATE_SCREENSHOT"/);
  assert.match(telesistemaScript, /"muted":None,"reported_volume":None,"play_pause_state":None/);
  assert.match(telesistemaScript, /visual indicator is preserved in bounded screenshots for review/);
  assert.match(telesistemaScript, /--boundary-context-file/);
  assert.match(znsScript, /prepare-boundary/);
  assert.match(znsScript, /TV_TRANSPORT_BEFORE_SNAPSHOT/);
  assert.match(znsScript, /TV_TRANSPORT_AFTER_SNAPSHOT/);
  assert.match(znsScript, /TV_TRANSPORT_MARKER_WRITE_STATUS=written/);
  assert.match(znsScript, /transport_wake_dispatch_command_status/);
  assert.doesNotMatch(znsScript, /log -t KfTvTestInput[^\n]*; input keyevent/);
  assert.match(znsScript, /zns-transport-before-wake/);
  assert.match(znsScript, /zns-transport-after-wake/);
  assert.match(znsScript, /zns-transport-settled/);
  const znsTransportWake = znsScript.indexOf('input keyevent KEYCODE_DPAD_UP');
  assert.ok(znsScript.indexOf('capture_screenshot transport-before') < znsTransportWake);
  assert.ok(znsTransportWake < znsScript.indexOf('capture_screenshot transport-after'));
  assert.doesNotMatch(znsScript.slice(znsTransportWake, znsScript.indexOf('capture_screenshot transport-after')), /KEYCODE_DPAD_RIGHT|KEYCODE_DPAD_CENTER|KEYCODE_MEDIA_PLAY/);
  assert.ok(znsScript.indexOf('capture_screenshot transport-after') < znsScript.indexOf('capture_screenshot transport-settled'));
  assert.match(znsScript, /transport_settled/);
  assert.match(znsScript, /browser_session_configured_to_view_attached_ms/);
  assert.match(znsScript, /browser_view_attached_to_navigation_request_ms/);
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
