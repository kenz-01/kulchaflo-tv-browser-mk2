import test from 'node:test';
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {spawnSync} from 'node:child_process';
import {chmodSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join, resolve} from 'node:path';

const scripts = resolve(process.cwd(), 'scripts');
const stateTool = resolve(scripts, 'tv-emulator-state.py');
const logTool = resolve(scripts, 'tv-zns-log-snapshot.py');
const activitySource = readFileSync(resolve(process.cwd(), '../../app-gv/src/main/java/com/kulchaflo/tv/mk2/gv/app/GeckoBrowserActivity.kt'), 'utf8');
const packageName = 'com.kulchaflo.tv.mk2.gv';

function parseState({pidof = {stdout: '412\n', returncode: 0}, activity = {}, window = {}, input = {}} = {}) {
  const result = spawnSync('python3', [stateTool, '--parse-json'], {
    input: JSON.stringify({pidof, activity, window, input}),
    encoding: 'utf8',
  });
  assert.equal(result.status, 0, result.stderr);
  return JSON.parse(result.stdout);
}

function focusedWindow(packageName = 'com.kulchaflo.tv.mk2.gv', displayId = 0) {
  return {
    stdout: [
      'Input Dispatcher State:',
      '  FocusedWindows:',
      `    displayId=${displayId}, name='Window{abc u0 ${packageName}/.app.GeckoBrowserActivity}', token=secret-token`,
      '  FocusedApplications:',
      '    displayId=0, name=secret-application-token',
    ].join('\n'),
    returncode: 0,
  };
}

function captureWithStreamedInput(inputDump) {
  const root = mkdtempSync(join(tmpdir(), 'kf-input-dump-'));
  const bin = join(root, 'bin');
  const fixture = join(root, 'input-dump.txt');
  mkdirSync(bin);
  writeFileSync(fixture, inputDump);
  const adb = `#!/usr/bin/env bash
set -eu
case "$*" in
  "shell pidof com.kulchaflo.tv.mk2.gv") printf '412\\n' ;;
  "shell dumpsys activity activities") printf '%s\\n' 'topResumedActivity=ActivityRecord{a com.kulchaflo.tv.mk2.gv/.app.GeckoBrowserActivity t5}' ;;
  "shell dumpsys window windows") printf '%s\\n' 'mCurrentFocus=Window{b com.kulchaflo.tv.mk2.gv/.app.GeckoBrowserActivity}' ;;
  "shell dumpsys input") cat "$TV_INPUT_FIXTURE" ;;
esac
`;
  writeFileSync(join(bin, 'adb'), adb);
  chmodSync(join(bin, 'adb'), 0o755);
  const result = spawnSync('python3', [stateTool, 'capture'], {
    encoding: 'utf8',
    env: {
      ...process.env,
      PATH: `${bin}:${process.env.PATH}`,
      TV_INPUT_FIXTURE: fixture,
    },
  });
  rmSync(root, {recursive: true, force: true});
  assert.equal(result.status, 0, result.stderr);
  return JSON.parse(result.stdout);
}

test('Android state reports only redacted target/other/unknown parser outcomes', () => {
  const target = parseState({
    activity: {stdout: `topResumedActivity=ActivityRecord{a ${packageName}/.app.GeckoBrowserActivity t5}`, returncode: 0},
    window: {stdout: `mCurrentFocus=Window{b ${packageName}/.app.GeckoBrowserActivity}`, returncode: 0},
    input: focusedWindow(),
  });
  assert.equal(target.process, 'yes');
  assert.equal(target.activity_foreground, 'yes');
  assert.equal(target.window_focus, 'yes');
  assert.equal(target.diagnostics.window_focus, 'target_component');
  assert.equal(target.diagnostics.input_focus, 'input_target_window');
  assert.equal(target.diagnostics.focus_source, 'both');

  const other = parseState({
    activity: {stdout: `topResumedActivity=ActivityRecord{a ${packageName}/.app.GeckoBrowserActivity t5}`, returncode: 0},
    window: {stdout: 'mCurrentFocus=Window{b com.android.launcher/.Launcher}', returncode: 0},
  });
  assert.equal(other.window_focus, 'no');
  assert.equal(other.diagnostics.window_focus, 'other_component');

  const absent = parseState({window: {stdout: '', returncode: 0}});
  assert.equal(absent.window_focus, 'unknown');
  assert.equal(absent.diagnostics.window_focus, 'entry_missing');
  const unreadable = parseState({window: {stdout: 'mCurrentFocus=Window{b splash without a component}', returncode: 0}});
  assert.equal(unreadable.window_focus, 'unknown');
  assert.equal(unreadable.diagnostics.window_focus, 'entry_unparsed');
  assert.doesNotMatch(JSON.stringify(other), /com\.android|GeckoBrowserActivity|412/);
});

test('truncated or unavailable Android state stays unknown unless target presence was observed', () => {
  const truncated = parseState({window: {
    stdout: `${'x'.repeat(64 * 1024)}mCurrentFocus=Window{b com.android.launcher/.Launcher}`,
    returncode: 0,
    truncated: true,
  }});
  assert.equal(truncated.window_focus, 'unknown');
  assert.equal(truncated.diagnostics.window_focus, 'output_truncated');
  const unavailable = parseState({window: {error: 'unavailable'}});
  assert.equal(unavailable.window_focus, 'unknown');
  assert.equal(unavailable.diagnostics.window_focus, 'command_unavailable');
});

test('null mCurrentFocus stays unknown when mFocusedApp reports the target activity', () => {
  const result = parseState({window: {stdout: [
    'mCurrentFocus=null',
    `mFocusedApp=ActivityRecord{a ${packageName}/.app.GeckoBrowserActivity t5}`,
  ].join('\n'), returncode: 0}});
  assert.equal(result.window_focus, 'unknown');
  assert.equal(result.diagnostics.window_focus, 'entry_unparsed');
  assert.equal(result.diagnostics.focus_source, 'unknown');
});

test('an other mCurrentFocus remains no when mFocusedApp reports the target activity', () => {
  const result = parseState({window: {stdout: [
    'mCurrentFocus=Window{b com.android.launcher/.Launcher}',
    `mFocusedApp=ActivityRecord{a ${packageName}/.app.GeckoBrowserActivity t5}`,
  ].join('\n'), returncode: 0}});
  assert.equal(result.window_focus, 'no');
  assert.equal(result.diagnostics.window_focus, 'other_component');
});

test('a target mCurrentFocus remains yes with a target mFocusedApp corroboration', () => {
  const result = parseState({window: {stdout: [
    `mCurrentFocus=Window{b ${packageName}/.app.GeckoBrowserActivity}`,
    `mFocusedApp=ActivityRecord{a ${packageName}/.app.GeckoBrowserActivity t5}`,
  ].join('\n'), returncode: 0}});
  assert.equal(result.window_focus, 'yes');
  assert.equal(result.diagnostics.window_focus, 'target_component');
});

test('truncated or unparseable mCurrentFocus stays unknown despite target mFocusedApp', () => {
  const unparseable = parseState({window: {stdout: [
    'mCurrentFocus=Window{b splash without a component}',
    `mFocusedApp=ActivityRecord{a ${packageName}/.app.GeckoBrowserActivity t5}`,
  ].join('\n'), returncode: 0}});
  assert.equal(unparseable.window_focus, 'unknown');
  assert.equal(unparseable.diagnostics.window_focus, 'entry_unparsed');

  const truncated = parseState({window: {
    stdout: [
      'mCurrentFocus=Window{b splash without a component}',
      `mFocusedApp=ActivityRecord{a ${packageName}/.app.GeckoBrowserActivity t5}`,
      'x'.repeat(64 * 1024),
    ].join('\n'),
    returncode: 0,
    truncated: true,
  }});
  assert.equal(truncated.window_focus, 'unknown');
  assert.equal(truncated.diagnostics.window_focus, 'entry_unparsed');
});

test('InputDispatcher focused display-0 window verifies API 36 focus when mCurrentFocus is absent', () => {
  const result = parseState({
    activity: {stdout: `topResumedActivity=ActivityRecord{a ${packageName}/.app.GeckoBrowserActivity t5}`, returncode: 0},
    window: {stdout: `mFocusedApp=ActivityRecord{a ${packageName}/.app.GeckoBrowserActivity t5}`, returncode: 0},
    input: focusedWindow(),
  });

  assert.equal(result.activity_foreground, 'yes');
  assert.equal(result.window_focus, 'yes');
  assert.equal(result.diagnostics.window_manager_focus, 'entry_missing');
  assert.equal(result.diagnostics.input_focus, 'input_target_window');
  assert.equal(result.diagnostics.window_focus, 'input_target_window');
  assert.equal(result.diagnostics.focus_source, 'input_dispatcher');
  assert.doesNotMatch(JSON.stringify(result), /secret|GeckoBrowserActivity|kulchaflo|Window\{/);
});

test('a verified other InputDispatcher window is lost app focus, distinct from missing diagnostics', () => {
  const lostFocus = parseState({
    window: {stdout: 'mFocusedApp=ActivityRecord{a com.kulchaflo.tv.mk2.gv/.app.GeckoBrowserActivity}', returncode: 0},
    input: focusedWindow('com.android.launcher', 0),
  });
  const missing = parseState({
    window: {stdout: 'mFocusedApp=ActivityRecord{a com.kulchaflo.tv.mk2.gv/.app.GeckoBrowserActivity}', returncode: 0},
    input: {stdout: 'Input Dispatcher State:\n  FocusedWindows:\n', returncode: 0},
  });

  assert.equal(lostFocus.window_focus, 'no');
  assert.equal(lostFocus.diagnostics.window_manager_focus, 'entry_missing');
  assert.equal(lostFocus.diagnostics.input_focus, 'input_other_window');
  assert.equal(lostFocus.diagnostics.window_focus, 'input_other_window');
  assert.equal(lostFocus.diagnostics.focus_source, 'input_dispatcher');
  assert.equal(missing.window_focus, 'unknown');
  assert.equal(missing.diagnostics.window_manager_focus, 'entry_missing');
  assert.equal(missing.diagnostics.input_focus, 'entry_missing');
  assert.equal(missing.diagnostics.focus_source, 'unknown');
});

test('conflicting, malformed, unavailable, and non-TV-display input evidence stays unknown', () => {
  const conflicting = parseState({
    window: {stdout: 'mCurrentFocus=Window{a com.android.launcher/.Launcher}', returncode: 0},
    input: focusedWindow(),
  });
  const malformed = parseState({input: {stdout: [
    'Input Dispatcher State:', '  FocusedWindows:', "    displayId=0, name='secret-window-without-component'",
  ].join('\n'), returncode: 0}});
  const unavailable = parseState({input: {error: 'unavailable'}});
  const otherDisplay = parseState({input: focusedWindow(packageName, 1)});
  const truncatedOther = parseState({input: {...focusedWindow('com.android.launcher'), truncated: true}});

  assert.equal(conflicting.window_focus, 'unknown');
  assert.equal(conflicting.diagnostics.window_focus, 'focus_signal_conflict');
  assert.equal(conflicting.diagnostics.focus_source, 'conflict');
  assert.equal(malformed.window_focus, 'unknown');
  assert.equal(malformed.diagnostics.input_focus, 'entry_unparsed');
  assert.equal(unavailable.window_focus, 'unknown');
  assert.equal(unavailable.diagnostics.input_focus, 'command_unavailable');
  assert.equal(otherDisplay.window_focus, 'unknown');
  assert.equal(otherDisplay.diagnostics.input_focus, 'entry_missing');
  assert.equal(truncatedOther.window_focus, 'unknown');
  assert.equal(truncatedOther.diagnostics.input_focus, 'output_truncated');
});

test('InputDispatcher with no FocusedWindows header fails closed without parser exceptions', () => {
  for (const stdout of [
    '',
    "Input Dispatcher State:\n  FocusedApplications:\n    displayId=0, name='secret-app'",
  ]) {
    const result = parseState({input: {stdout, returncode: 0}});
    assert.equal(result.window_focus, 'unknown');
    assert.equal(result.diagnostics.input_focus, 'entry_missing');
    assert.equal(result.diagnostics.focus_source, 'unknown');
    assert.doesNotMatch(JSON.stringify(result), /secret-app/);
  }

  const independentWindow = parseState({
    window: {stdout: `mCurrentFocus=Window{b ${packageName}/.app.GeckoBrowserActivity}`, returncode: 0},
    input: {stdout: 'Input Dispatcher State:', returncode: 0},
  });
  assert.equal(independentWindow.window_focus, 'yes');
  assert.equal(independentWindow.diagnostics.input_focus, 'entry_missing');
  assert.equal(independentWindow.diagnostics.focus_source, 'window_manager');
});

test('InputDispatcher finds a complete late section while streaming without retaining the dump', () => {
  const result = captureWithStreamedInput([
    'Input Dispatcher State:',
    'x'.repeat(100_000),
    '  FocusedWindows:',
    `    displayId=0, name='Window{abc u0 ${packageName}/.app.GeckoBrowserActivity}', token=private-token`,
    '  FocusedApplications:',
    '    displayId=0, name=private-application',
  ].join('\n'));
  assert.equal(result.window_focus, 'yes');
  assert.equal(result.diagnostics.input_focus, 'input_target_window');
  assert.equal(result.diagnostics.focus_source, 'both');
  assert.doesNotMatch(JSON.stringify(result), /private-token|private-application|x{100}/);

  const unclosed = captureWithStreamedInput([
    'Input Dispatcher State:',
    '  FocusedWindows:',
    `    displayId=0, name='Window{abc u0 ${packageName}/.app.GeckoBrowserActivity}'`,
  ].join('\n'));
  assert.equal(unclosed.window_focus, 'yes');
  assert.equal(unclosed.diagnostics.input_focus, 'output_truncated');
  assert.equal(unclosed.diagnostics.focus_source, 'window_manager');
});

test('InputDispatcher incomplete, duplicate, malformed, unavailable, and timed-out evidence is unknown', () => {
  const target = focusedWindow();
  const incomplete = parseState({input: {...target, section_complete: false}});
  const duplicateSection = parseState({input: {...target, section_count: 2}});
  const duplicateDisplay = parseState({input: {
    stdout: [
      'Input Dispatcher State:', '  FocusedWindows:',
      `    displayId=0, name='Window{abc ${packageName}/.app.GeckoBrowserActivity}'`,
      `    displayId=0, name='Window{def ${packageName}/.app.GeckoBrowserActivity}'`,
      '  FocusedApplications:',
    ].join('\n'), returncode: 0,
  }});
  const longMalformed = parseState({input: {
    stdout: `Input Dispatcher State:\n  FocusedWindows:\n    displayId=0, name='${'x'.repeat(9000)}`, returncode: 0,
  }});
  const unavailable = parseState({input: {error: 'unavailable'}});
  const timeout = parseState({input: {error: 'timeout'}});
  for (const result of [incomplete, duplicateSection, duplicateDisplay, longMalformed, unavailable, timeout]) {
    assert.equal(result.window_focus, 'unknown');
  }
  assert.equal(incomplete.diagnostics.input_focus, 'output_truncated');
  assert.equal(duplicateSection.diagnostics.input_focus, 'ambiguous_components');
  assert.equal(duplicateDisplay.diagnostics.input_focus, 'ambiguous_components');
  assert.equal(longMalformed.diagnostics.input_focus, 'entry_unparsed');
  assert.equal(unavailable.diagnostics.input_focus, 'command_unavailable');
  assert.equal(timeout.diagnostics.input_focus, 'command_timeout');
  assert.doesNotMatch(JSON.stringify(longMalformed), /x{100}/);
});

test('streamed InputDispatcher timeout terminates the command and preserves an unknown result', () => {
  const root = mkdtempSync(join(tmpdir(), 'kf-input-timeout-'));
  const bin = join(root, 'bin');
  mkdirSync(bin);
  const adb = join(bin, 'adb');
  writeFileSync(adb, '#!/bin/sh\nexec sleep 5\n');
  chmodSync(adb, 0o755);
  const probe = 'import json,runpy,sys; m=runpy.run_path(sys.argv[1]); c=m["run_input_dispatcher"](timeout=0.1); print(json.dumps(m["parse_capture"]({"input": c})))';
  const result = spawnSync('python3', ['-c', probe, stateTool], {
    encoding: 'utf8',
    env: {...process.env, PATH: `${bin}:${process.env.PATH}`},
    timeout: 3000,
  });
  rmSync(root, {recursive: true, force: true});
  assert.equal(result.status, 0, result.stderr);
  const state = JSON.parse(result.stdout);
  assert.equal(state.window_focus, 'unknown');
  assert.equal(state.diagnostics.input_focus, 'command_timeout');
});

test('truncated InputDispatcher dumps cannot establish focus from a retained prefix', () => {
  const target = focusedWindow();
  const other = focusedWindow('com.android.launcher');
  const oversized = {...target, stdout: `${target.stdout}\n${'x'.repeat(64 * 1024)}`};
  for (const input of [
    {...target, truncated: true},
    {...other, truncated: true},
    oversized,
  ]) {
    const result = parseState({input});
    assert.equal(result.window_focus, 'unknown');
    assert.equal(result.diagnostics.input_focus, 'output_truncated');
    assert.equal(result.diagnostics.window_focus, 'entry_missing');
    assert.equal(result.diagnostics.focus_source, 'unknown');
    assert.doesNotMatch(JSON.stringify(result), /secret|GeckoBrowserActivity|com\.android/);
  }

  // An independently complete WindowManager signal remains usable;
  // incomplete InputDispatcher evidence must not corroborate it.
  const windowManager = parseState({
    window: {stdout: `mCurrentFocus=Window{b ${packageName}/.app.GeckoBrowserActivity}`, returncode: 0},
    input: {...target, truncated: true},
  });
  assert.equal(windowManager.window_focus, 'yes');
  assert.equal(windowManager.diagnostics.window_focus, 'target_component');
  assert.equal(windowManager.diagnostics.input_focus, 'output_truncated');
  assert.equal(windowManager.diagnostics.focus_source, 'window_manager');
});

test('log snapshot retains only bounded allowlisted phases and player scalars', () => {
  const input = [
    '11-14 12:00:00.000 1234 1234 I KfMkIIGV:GvTabs: session configured tabId=abc url=https://znsbahamas.com/',
    '11-14 12:00:00.001 1234 1234 I KfMkIIGV:GvTabs: tab activated id=abc url=https://znsbahamas.com/',
    '11-14 12:00:00.002 1234 1234 I KfMkIIGV:GvNav: page start tabId=abc url=https://znsbahamas.com/?session=secret',
    '11-14 12:00:00.003 1234 1234 I KfMkIIGV:GvNav: page stop tabId=abc success=true url=https://znsbahamas.com/',
    '11-14 12:00:00.003 1234 1234 I KfMkIIGV:GvMedia: zns helper phase=zns-outer-frame-load-watch-attached mode=browser-first tabId=abc ready=-1 paused=true muted=true volume=-1.0',
    '11-14 12:00:00.003 1234 1234 I KfMkIIGV:GvMedia: zns helper phase=zns-outer-frame-load-observed mode=browser-first tabId=abc ready=-1 paused=true muted=true volume=-1.0',
    '11-14 12:00:00.004 1234 1234 I KfMkIIGV:GvMedia: zns helper phase=zns-outer-player-first mode=browser-first tabId=abc ready=0 paused=true muted=true volume=0.0',
    '11-14 12:00:00.004 1234 1234 I KfMkIIGV:GvMedia: zns helper phase=zns-embedded-helper-active mode=browser-first tabId=abc ready=-1 paused=true muted=true volume=-1.0 helperAgeMs=0 discoveryTrigger=none initialVideoCount=0 initialVisibleVideoCount=0',
    '11-14 12:00:00.004 1234 1234 I KfMkIIGV:GvMedia: zns video discovery phase=zns-video-discovery tabId=abc ageMs=39000 videoCount=1 visibleVideoCount=1 trigger=video_inserted reason=none videoEverObserved=false',
    '11-14 12:00:00.005 1234 1234 I KfMkIIGV:GvMedia: zns helper phase=zns-embedded-observed mode=browser-first tabId=abc ready=4 paused=false muted=true volume=0.25 networkState=2 mediaError=0 sourcePresent=true rendered=yes autoplay=true controls=false',
    '11-14 12:00:00.005 1234 1234 I KfMkIIGV:GvMedia: zns media event=waiting tabId=abc ready=0 paused=true muted=false volume=1.0 networkState=2 mediaError=0 sourcePresent=true rendered=yes autoplay=true controls=false',
    '11-14 12:00:00.005 1234 1234 E KfMkIIGV:GvMedia: zns media event=error tabId=abc ready=0 paused=true muted=false volume=1.0 networkState=3 mediaError=4 sourcePresent=true rendered=yes autoplay=true controls=false',
    '11-14 12:00:00.005 1234 1234 I KfMkIIGV:GvMedia: zns autoplay permission type=audible requested=other decision=allow origin=publisher scopeMatched=true',
    '11-14 12:00:00.006 1234 1234 I KfMkIIGV:GvMedia: zns helper phase=zns-video-time-advanced mode=browser-first tabId=abc ready=4 paused=false muted=true volume=0.25',
    '11-14 12:00:00.007 1234 1234 I KfMkIIGV:GvMedia: private token=never-copy https://example.invalid/?session=secret',
  ].join('\n');
  const result = spawnSync('python3', [logTool, '--parse'], {input, encoding: 'utf8'});
  assert.equal(result.status, 0, result.stderr);
  const report = JSON.parse(result.stdout);
  assert.equal(report.capture_status, 'complete');
  assert.deepEqual(report.observation_phases, [
    'zns-outer-player-first', 'zns-embedded-observed', 'zns-video-time-advanced',
  ]);
  assert.deepEqual(report.player_state, {ready: 4, paused: false, muted: true, volume: 0.25});
  assert.equal(report.official_frame_observed, 'yes');
  assert.equal(report.embed_observed, 'yes');
  assert.equal(report.iframe_load_watch_attached, 'yes');
  assert.equal(report.iframe_load_event_after_watch, 'yes');
  assert.equal(report.embedded_helper_active_observed, 'yes');
  assert.deepEqual(report.helper_initial_state, {video_count: 0, visible_video_count: 0});
  assert.deepEqual(report.video_discovery_events, [{
    phase: 'zns-video-discovery',
    helper_age_ms: 39000,
    video_count: 1,
    visible_video_count: 1,
    trigger: 'video_inserted',
    reason: 'none',
    video_ever_observed: false,
  }]);
  assert.deepEqual(report.media_diagnostics, {
    observed: 'yes',
    network_state: 3,
    media_error_code: 4,
    error_observed: 'yes',
    source_present: true,
    rendered: 'yes',
    autoplay: true,
    controls: false,
    events_observed: 'yes',
    events: ['waiting', 'error'],
    autoplay_permission_observed: 'yes',
    autoplay_permission_events: [{type: 'audible', requested: 'other', decision: 'allow', origin: 'publisher', scope_matched: true}],
  });
  assert.equal(report.video_time_advanced_observed, 'yes');
  assert.deepEqual(report.provider_navigation, {
    top_level_page_started: 'yes',
    top_level_page_completed: 'yes',
    top_level_page_failed: 'no',
    top_level_page_start_count: 1,
    top_level_page_start_timestamp_count: 1,
    route_start_timestamp_association: 'yes',
    helper_phase_bound_to_current_navigation: 'yes',
  });
  assert.deepEqual(report.launch_observations, {
    browser_session_configured: 'yes',
    browser_view_attached: 'yes',
    zns_navigation_requested: 'yes',
    zns_navigation_started: 'yes',
    zns_navigation_completed: 'yes',
    zns_navigation_failed: 'no',
  });
  assert.equal(report.timing_breakdown.status, 'observed');
  assert.equal(report.timing_breakdown.browser_session_configured_to_view_attached_ms, 1);
  assert.equal(report.timing_breakdown.browser_view_attached_to_navigation_request_ms, null);
  assert.equal(report.timing_breakdown.navigation_request_to_page_start_ms, null);
  assert.equal(report.timing_breakdown.page_start_to_outer_player_ms, 2);
  assert.equal(report.timing_breakdown.outer_player_to_embedded_helper_ms, 1);
  assert.equal(report.timing_breakdown.embedded_helper_to_loadedmetadata_ms, null);
  assert.equal(report.timing_breakdown.page_start_to_first_media_time_progression_ms, 4);
  assert.doesNotMatch(result.stdout, /private|secret|example\.invalid/);

  const incomplete = spawnSync('python3', [logTool, '--parse'], {
    input: 'x'.repeat(70 * 1024),
    encoding: 'utf8',
  });
  assert.equal(incomplete.status, 0, incomplete.stderr);
  const incompleteReport = JSON.parse(incomplete.stdout);
  assert.equal(incompleteReport.capture_status, 'truncated');
  assert.equal(incompleteReport.embed_observed, 'unknown');
  assert.equal(incompleteReport.media_diagnostics.observed, 'unknown');
  assert.equal(incompleteReport.video_time_advanced_observed, 'unknown');

  const oversized = spawnSync('python3', [logTool, '--parse'], {
    input: `token=hidden\n${'x'.repeat(70 * 1024)}`,
    encoding: 'utf8',
  });
  assert.equal(JSON.parse(oversized.stdout).capture_status, 'truncated');
  assert.doesNotMatch(oversized.stdout, /hidden/);
});

test('ZNS launch timing retains the first timestamped event after an earlier untimed log line', () => {
  const input = [
    'I KfMkIIGV:GvTabs: session configured tabId=abc url=https://znsbahamas.com/',
    '1764000000.000 1234 1234 I KfMkIIGV:GvTabs: session configured tabId=abc url=https://znsbahamas.com/',
    '1764000000.010 1234 1234 I KfMkIIGV:GvTabs: tab activated id=abc url=https://znsbahamas.com/',
    '1764000000.020 1234 1234 I KfMkIIGV:GvTabs: tab created tabId=abc url=https://znsbahamas.com/',
    '1764000000.030 1234 1234 I KfMkIIGV:GvNav: page start tabId=abc url=https://znsbahamas.com/',
  ].join('\n');
  const result = spawnSync('python3', [logTool, '--parse'], {input, encoding: 'utf8'});
  assert.equal(result.status, 0, result.stderr);
  const report = JSON.parse(result.stdout);
  assert.equal(report.timing_breakdown.browser_session_configured_to_view_attached_ms, 10);
  assert.equal(report.timing_breakdown.browser_view_attached_to_navigation_request_ms, 10);
  assert.equal(report.timing_breakdown.navigation_request_to_page_start_ms, 10);
});

test('ZNS passive transport state and post-wake media time use an exact phase/device/navigation/tab boundary', () => {
  const serial = 'emulator-5554';
  const marker = 'b'.repeat(32);
  const raw = [
    '1764000000.000 1234 1234 I KfMkIIGV:GvTabs: session configured tabId=abc url=https://znsbahamas.com/',
    '1764000000.001 1234 1234 I KfMkIIGV:GvNav: page start tabId=abc url=https://znsbahamas.com/',
    '1764000000.002 1234 1234 I KfMkIIGV:GvNav: page stop tabId=abc success=true url=https://znsbahamas.com/',
    '1764000000.100 1234 1234 I KfMkIIGV:GvMedia: zns helper phase=zns-embedded-observed mode=browser-first tabId=abc ready=4 paused=true muted=true volume=1.0 networkState=2 mediaError=0 sourcePresent=true rendered=no autoplay=false controls=true',
    '1764000001.000 1234 1234 I KfMkIIGV:GvBrowserMedia: browser media position tabId=abc position=1.0 duration=900.0 rate=1.0',
    '1764000003.000 1234 1234 I KfMkIIGV:GvBrowserMedia: browser media position tabId=abc position=3.0 duration=900.0 rate=1.0',
    '1764000005.000 1234 1234 I KfMkIIGV:GvMedia: zns media event=play tabId=abc ready=4 paused=false muted=false volume=0.75 networkState=2 mediaError=0 sourcePresent=true rendered=no autoplay=false controls=true',
    '1764000005.100 1234 1234 I KfMkIIGV:GvBrowserMedia: browser media position tabId=abc position=3.1 duration=900.0 rate=1.0',
    '1764000007.000 1234 1234 I KfMkIIGV:GvBrowserMedia: browser media position tabId=abc position=5.0 duration=900.0 rate=1.0',
  ].join('\n');
  const passive = spawnSync('python3', [logTool, '--parse'], {input: raw, encoding: 'utf8'});
  assert.equal(passive.status, 0, passive.stderr);
  const markerContext = spawnSync('python3', [logTool, 'prepare-boundary', '--phase', 'cold_process',
    '--device-serial', serial, '--marker-id', marker], {input: passive.stdout, encoding: 'utf8'});
  assert.equal(markerContext.status, 0, markerContext.stderr);
  const context = JSON.parse(markerContext.stdout);
  assert.equal(context.status, 'prepared');
  const hash = (value) => createHash('sha256').update(value).digest('hex').slice(0, 16);
  const markerLine = `  1764000004.000 5678 5678 I KfTvTestInput: boundary marker=${marker} phase=cold_process device=${hash(serial)} nav=${context.navigation_fingerprint} tab=${context.tab_fingerprint}`;
  const args = ['--parse', '--boundary-context-json', JSON.stringify(context), '--marker-log-json', markerLine,
    '--device-serial', serial, '--expected-phase', 'cold_process'];
  const parsed = spawnSync('python3', [logTool, ...args], {input: raw, encoding: 'utf8'});
  assert.equal(parsed.status, 0, parsed.stderr);
  const report = JSON.parse(parsed.stdout);
  assert.equal(report.transport_observation.boundary_status, 'verified');
  assert.equal(report.transport_observation.device_navigation_tab_binding, 'verified');
  assert.equal(report.transport_observation.exact_input_delivery_time_observed, false);
  assert.deepEqual(report.transport_observation.passive_player_state, {
    ready: 4, paused: true, muted: true, volume: 1,
  });
  assert.deepEqual(report.transport_observation.after_wake_player_state, {
    ready: 4, paused: false, muted: false, volume: 0.75,
  });
  assert.equal(report.transport_observation.after_wake_player_state_tab_association, 'yes');
  assert.equal(report.transport_observation.media_time_samples_after_boundary, 2);
  assert.equal(report.transport_observation.media_time_advanced_after_boundary, 'yes');
  assert.equal(report.transport_observation.audio_output, 'not_tested');
  assert.equal(report.timing_breakdown.page_start_to_first_media_time_progression_ms, null);
  assert.doesNotMatch(parsed.stdout, /znsbahamas\.com/);

  const wrongDevice = spawnSync('python3', [logTool, ...args.map((value) => value === serial ? 'another-device' : value)], {input: raw, encoding: 'utf8'});
  assert.equal(JSON.parse(wrongDevice.stdout).transport_observation.boundary_status, 'unknown');
  const duplicateArgs = [...args];
  duplicateArgs[duplicateArgs.indexOf('--marker-log-json') + 1] += `\n${markerLine}`;
  assert.equal(JSON.parse(spawnSync('python3', [logTool, ...duplicateArgs], {input: raw, encoding: 'utf8'}).stdout)
    .transport_observation.boundary_validation_reason, 'marker_ambiguous');
  const truncated = spawnSync('python3', [logTool, ...args], {input: `${raw}\n${'x'.repeat(70 * 1024)}`, encoding: 'utf8'});
  const incomplete = JSON.parse(truncated.stdout);
  assert.equal(incomplete.capture_status, 'truncated');
  assert.equal(incomplete.transport_observation.boundary_status, 'unknown');
  assert.equal(incomplete.transport_observation.media_time_advanced_after_boundary, 'unknown');
});

test('ZNS transport stays on the marker navigation across later same-tab and other-tab routes', () => {
  const serial = 'emulator-5554';
  const marker = 'c'.repeat(32);
  const raw = [
    '1764000000.000 1234 1234 I KfMkIIGV:GvNav: page start tabId=abc url=https://znsbahamas.com/',
    '1764000000.100 1234 1234 I KfMkIIGV:GvMedia: zns helper phase=zns-embedded-observed mode=browser-first tabId=abc ready=4 paused=true muted=true volume=1.0 networkState=2 mediaError=0 sourcePresent=true rendered=yes autoplay=true controls=true',
    '1764000001.000 1234 1234 I KfMkIIGV:GvBrowserMedia: browser media position tabId=abc position=1.0 duration=900.0 rate=1.0',
    '1764000003.000 1234 1234 I KfMkIIGV:GvBrowserMedia: browser media position tabId=abc position=3.0 duration=900.0 rate=1.0',
  ];
  const passive = spawnSync('python3', [logTool, '--parse'], {input: raw.join('\n'), encoding: 'utf8'});
  assert.equal(passive.status, 0, passive.stderr);
  const prepared = spawnSync('python3', [logTool, 'prepare-boundary', '--phase', 'cold_process',
    '--device-serial', serial, '--marker-id', marker], {input: passive.stdout, encoding: 'utf8'});
  const context = JSON.parse(prepared.stdout);
  assert.equal(context.status, 'prepared');
  const hash = (value) => createHash('sha256').update(value).digest('hex').slice(0, 16);
  const markerLine = `1764000004.000 1 1 I KfTvTestInput: boundary marker=${marker} phase=cold_process device=${hash(serial)} nav=${context.navigation_fingerprint} tab=${context.tab_fingerprint}`;
  const args = ['--parse', '--boundary-context-json', JSON.stringify(context), '--marker-log-json', markerLine,
    '--device-serial', serial, '--expected-phase', 'cold_process'];
  const parse = (lines) => {
    const result = spawnSync('python3', [logTool, ...args], {input: lines.join('\n'), encoding: 'utf8'});
    assert.equal(result.status, 0, result.stderr);
    return JSON.parse(result.stdout);
  };

  const sameTab = parse([
    ...raw,
    '1764000004.500 1234 1234 I KfMkIIGV:GvBrowserMedia: browser media session deactivated tabId=abc',
    '1764000004.700 1234 1234 I KfMkIIGV:GvBrowserMedia: browser media session activated tabId=abc',
    '1764000005.000 1234 1234 I KfMkIIGV:GvMedia: zns media event=play tabId=abc ready=4 paused=false muted=false volume=0.75 networkState=2 mediaError=0 sourcePresent=true rendered=yes autoplay=true controls=true',
    '1764000005.100 1234 1234 I KfMkIIGV:GvBrowserMedia: browser media position tabId=abc position=5.0 duration=900.0 rate=1.0',
    '1764000006.000 1234 1234 I KfMkIIGV:GvNav: page start tabId=abc url=https://znsbahamas.com/',
    '1764000007.000 1234 1234 I KfMkIIGV:GvMedia: zns helper phase=zns-embedded-observed mode=browser-first tabId=abc ready=4 paused=true muted=true volume=1.0 networkState=2 mediaError=0 sourcePresent=true rendered=no autoplay=false controls=true',
    '1764000007.100 1234 1234 I KfMkIIGV:GvBrowserMedia: browser media session activated tabId=abc',
    '1764000008.000 1234 1234 I KfMkIIGV:GvBrowserMedia: browser media position tabId=abc position=0.1 duration=900.0 rate=1.0',
    '1764000009.000 1234 1234 I KfMkIIGV:GvBrowserMedia: browser media position tabId=abc position=1.1 duration=900.0 rate=1.0',
  ]);
  assert.equal(sameTab.transport_observation.top_level_route_reload_observed_same_tab, 'yes');
  assert.deepEqual(sameTab.transport_observation.browser_media_session_events_after_boundary,
    {activated: 1, deactivated: 1});
  assert.equal(sameTab.transport_observation.browser_media_session_reactivation_after_boundary, 'yes');
  assert.equal(sameTab.transport_observation.browser_media_session_cycle_after_boundary, 'yes');
  assert.deepEqual(sameTab.transport_observation.after_wake_player_state,
    {ready: 4, paused: false, muted: false, volume: 0.75});
  assert.equal(sameTab.transport_observation.media_time_samples_after_boundary, 1);
  assert.equal(sameTab.transport_observation.media_time_advanced_after_boundary, 'unknown');

  const otherTab = parse([
    ...raw,
    '1764000005.000 1234 1234 I KfMkIIGV:GvMedia: zns media event=play tabId=abc ready=4 paused=false muted=false volume=0.75 networkState=2 mediaError=0 sourcePresent=true rendered=yes autoplay=true controls=true',
    '1764000005.100 1234 1234 I KfMkIIGV:GvBrowserMedia: browser media position tabId=abc position=5.0 duration=900.0 rate=1.0',
    '1764000006.000 1234 1234 I KfMkIIGV:GvNav: page start tabId=other url=https://znsbahamas.com/',
    '1764000007.000 1234 1234 I KfMkIIGV:GvMedia: zns helper phase=zns-embedded-observed mode=browser-first tabId=other ready=4 paused=true muted=true volume=1.0 networkState=2 mediaError=0 sourcePresent=true rendered=no autoplay=false controls=true',
    '1764000007.100 1234 1234 I KfMkIIGV:GvBrowserMedia: browser media session activated tabId=other',
    '1764000008.000 1234 1234 I KfMkIIGV:GvBrowserMedia: browser media position tabId=abc position=6.0 duration=900.0 rate=1.0',
    '1764000009.000 1234 1234 I KfMkIIGV:GvBrowserMedia: browser media position tabId=abc position=7.0 duration=900.0 rate=1.0',
  ]);
  assert.equal(otherTab.transport_observation.top_level_route_reload_observed_same_tab, 'no');
  assert.equal(otherTab.transport_observation.subsequent_other_tab_route_start_count, 1);
  assert.equal(otherTab.transport_observation.after_wake_player_state.paused, false);
  assert.equal(otherTab.transport_observation.browser_media_session_reactivation_after_boundary, 'unknown');
  assert.equal(otherTab.transport_observation.browser_media_session_telemetry_status_after_boundary, 'missing');
  assert.equal(otherTab.transport_observation.media_time_advanced_after_boundary, 'yes');
});

test('ZNS refuses tabless post-wake transport claims and reports marker capture failure separately', () => {
  const serial = 'emulator-5554';
  const marker = 'd'.repeat(32);
  const route = '1764000000.000 1234 1234 I KfMkIIGV:GvNav: page start tabId=abc url=https://znsbahamas.com/';
  const state = '1764000000.100 1234 1234 I KfMkIIGV:GvMedia: zns helper phase=zns-embedded-observed mode=browser-first tabId=abc ready=4 paused=true muted=true volume=1.0 networkState=2 mediaError=0 sourcePresent=true rendered=yes autoplay=true controls=true';
  const passive = spawnSync('python3', [logTool, '--parse'], {input: `${route}\n${state}`, encoding: 'utf8'});
  const context = JSON.parse(spawnSync('python3', [logTool, 'prepare-boundary', '--phase', 'cold_process',
    '--device-serial', serial, '--marker-id', marker], {input: passive.stdout, encoding: 'utf8'}).stdout);
  const hash = (value) => createHash('sha256').update(value).digest('hex').slice(0, 16);
  const markerLine = `1764000004.000 1 1 I KfTvTestInput: boundary marker=${marker} phase=cold_process device=${hash(serial)} nav=${context.navigation_fingerprint} tab=${context.tab_fingerprint}`;
  const args = ['--parse', '--boundary-context-json', JSON.stringify(context), '--marker-log-json', markerLine,
    '--device-serial', serial, '--expected-phase', 'cold_process'];
  const tabless = [route, state,
    '1764000005.000 1234 1234 I KfMkIIGV:GvMedia: zns helper phase=zns-embedded-observed mode=browser-first ready=4 paused=false muted=false volume=0.75 networkState=2 mediaError=0 sourcePresent=true rendered=yes autoplay=true controls=true',
    '1764000005.100 1234 1234 I KfMkIIGV:GvMedia: zns helper phase=zns-video-time-advanced mode=browser-first ready=4 paused=false muted=false volume=0.75'];
  const result = spawnSync('python3', [logTool, ...args], {input: tabless.join('\n'), encoding: 'utf8'});
  const receipt = JSON.parse(result.stdout);
  assert.equal(receipt.transport_observation.after_wake_player_state_status, 'unknown');
  assert.equal(receipt.transport_observation.after_wake_player_state, null);
  assert.equal(receipt.transport_observation.single_helper_progression_event_after_boundary, 'unknown');

  const failedArgs = [...args, '--marker-log-status', 'command_failed'];
  const failed = JSON.parse(spawnSync('python3', [logTool, ...failedArgs], {input: `${route}\n${state}`, encoding: 'utf8'}).stdout);
  assert.equal(failed.transport_observation.boundary_status, 'unknown');
  assert.equal(failed.transport_observation.marker_log_capture_status, 'command_failed');

  for (const nextRoute of [
    'I KfMkIIGV:GvNav: page start tabId=abc url=https://znsbahamas.com/',
    '1764000005.000 1234 1234 I KfMkIIGV:GvNav: page start url=https://znsbahamas.com/',
  ]) {
    const ambiguous = JSON.parse(spawnSync('python3', [logTool, ...args], {
      input: `${route}\n${state}\n${nextRoute}`, encoding: 'utf8',
    }).stdout);
    assert.equal(ambiguous.transport_observation.boundary_status, 'unknown');
    assert.equal(ambiguous.transport_observation.boundary_validation_reason, 'route_start_timestamp_or_tab_missing');
  }
  const wrongRouteContext = {...context, page_start_epoch: context.page_start_epoch + 1};
  const wrongContextArgs = [...args];
  wrongContextArgs[wrongContextArgs.indexOf('--boundary-context-json') + 1] = JSON.stringify(wrongRouteContext);
  const wrongContext = JSON.parse(spawnSync('python3', [logTool, ...wrongContextArgs], {
    input: `${route}\n${state}`, encoding: 'utf8',
  }).stdout);
  assert.equal(wrongContext.transport_observation.boundary_validation_reason, 'route_context_mismatch');
});

test('ZNS player-state telemetry includes the owning tab as log-only context', () => {
  assert.match(activitySource, /val diagnosticTabId = tabController\.findTabBySession\(session\)\?\.id \?: "unknown"/);
  assert.match(activitySource, /zns media event=\$mediaEvent tabId=\$diagnosticTabId/);
  assert.match(activitySource, /zns helper phase=\$phase mode=browser-first tabId=\$diagnosticTabId/);
  assert.match(activitySource, /zns audio state event=volumechange tabId=\$diagnosticTabId/);
});

test('ZNS progression is not attributed to a new route when helper progress predates its page start', () => {
  const input = [
    '11-14 12:00:00.000 1234 1234 I KfMkIIGV:GvMedia: zns helper phase=zns-video-time-advanced mode=browser-first tabId=abc ready=4 paused=false muted=true volume=1.0',
    '11-14 12:00:00.001 1234 1234 I KfMkIIGV:GvNav: page start tabId=abc url=https://znsbahamas.com/',
    '11-14 12:00:00.002 1234 1234 I KfMkIIGV:GvMedia: zns helper phase=zns-embedded-observed mode=browser-first tabId=abc ready=4 paused=false muted=true volume=1.0 networkState=2 mediaError=0 sourcePresent=true rendered=yes autoplay=true controls=true',
  ].join('\n');
  const result = spawnSync('python3', [logTool, '--parse'], {input, encoding: 'utf8'});
  assert.equal(result.status, 0, result.stderr);
  const report = JSON.parse(result.stdout);
  assert.equal(report.provider_navigation.top_level_page_started, 'yes');
  assert.deepEqual(report.observation_phases, ['zns-embedded-observed']);
  assert.equal(report.video_time_advanced_observed, 'no');
});

test('log snapshot accepts ZNS evidence only from exact GvMedia message prefixes', () => {
  const spoofed = [
    '11-14 12:00:00.000 1234 1234 I KfMkIIGV:GvNav: zns helper phase=zns-video-time-advanced mode=browser-first ready=4 paused=false muted=true volume=0.25',
    '11-14 12:00:00.001 1234 1234 I KfMkIIGV:GvNav: zns media event=error networkState=3 mediaError=4 sourcePresent=true rendered=yes autoplay=true controls=false',
    '11-14 12:00:00.002 1234 1234 I KfMkIIGV:GvNav: zns autoplay permission type=audible requested=other decision=allow',
    '11-14 12:00:00.003 1234 1234 I KfMkIIGV:GvMedia: unrelated prefix zns media event=error networkState=3 mediaError=4 sourcePresent=true rendered=yes autoplay=true controls=false',
  ].join('\n');
  const result = spawnSync('python3', [logTool, '--parse'], {input: spoofed, encoding: 'utf8'});
  assert.equal(result.status, 0, result.stderr);
  const report = JSON.parse(result.stdout);
  assert.deepEqual(report.observation_phases, []);
  assert.equal(report.player_state, null);
  assert.deepEqual(report.media_diagnostics.events, []);
  assert.equal(report.media_diagnostics.observed, 'no');
  assert.equal(report.media_diagnostics.autoplay_permission_observed, 'unknown');
});

test('ZNS navigation failures reported with GeckoView uri fields are detected without retaining URLs', () => {
  const input = [
    '11-14 12:00:00.000 1234 1234 E KfMkIIGV:GvNav: load error tabId=abc uri=https://znsbahamas.com/?session=secret category=3 code=-11',
    '11-14 12:00:00.001 1234 1234 E KfMkIIGV:GvNav: load error tabId=abc uri=https://other.invalid/ category=3 code=-11',
    '11-14 12:00:00.002 1234 1234 E/GvNav: load error tabId=abc uri=https://znsbahamas.com/private category=3 code=-11',
  ].join('\n');
  const result = spawnSync('python3', [logTool, '--parse'], {input, encoding: 'utf8'});
  assert.equal(result.status, 0, result.stderr);
  const report = JSON.parse(result.stdout);
  assert.equal(report.launch_observations.zns_navigation_failed, 'yes');
  assert.doesNotMatch(result.stdout, /znsbahamas|other\.invalid|secret/);
});

test('log capture keeps navigation evidence older than a fixed 500-line tail', () => {
  const root = mkdtempSync(join(tmpdir(), 'kf-log-tail-'));
  const bin = join(root, 'bin');
  mkdirSync(bin);
  const adb = join(bin, 'adb');
  writeFileSync(adb, `#!/usr/bin/env bash
set -eu
case "$*" in
  "shell pidof com.kulchaflo.tv.mk2.gv") printf '412\\n' ;;
  "logcat -d -v epoch --pid 412")
    printf '%s\\n' '11-14 12:00:00.000 412 412 I KfMkIIGV:GvNav: page start tabId=abc url=https://znsbahamas.com/'
    for i in {1..600}; do printf '%s\\n' "11-14 12:00:00.001 412 412 I KfMkIIGV:GvMedia: unrelated diagnostic $i"; done
    ;;
  "logcat -d -t 500 --pid 412")
    for i in {1..500}; do printf '%s\\n' "11-14 12:00:00.001 412 412 I KfMkIIGV:GvMedia: unrelated diagnostic $i"; done
    ;;
  *) exit 2 ;;
esac
`);
  chmodSync(adb, 0o755);
  const result = spawnSync('python3', [logTool, 'capture'], {
    encoding: 'utf8',
    env: {...process.env, PATH: `${bin}:${process.env.PATH}`},
  });
  rmSync(root, {recursive: true, force: true});
  assert.equal(result.status, 0, result.stderr);
  const report = JSON.parse(result.stdout);
  assert.equal(report.capture_status, 'complete');
  assert.equal(report.launch_observations.zns_navigation_started, 'yes');
});
