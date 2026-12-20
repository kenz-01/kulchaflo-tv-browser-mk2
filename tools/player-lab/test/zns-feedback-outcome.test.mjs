import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {resolve} from 'node:path';
import {classifyZnsFeedback} from '../src/zns-feedback-outcome.mjs';

const preservedComparison = resolve(process.cwd(), 'test/fixtures/provider-comparison-47868224688/evidence/16083241286');

const allAppState = (status = 'yes') => Object.fromEntries(
  ['after_launch', 'after_dpad', 'after_back'].map((checkpoint) => [checkpoint, {
    process: status,
    activity_foreground: status,
    window_focus: status,
  }]),
);

function completeEvidence(overrides = {}) {
  return {
    commit: 'a'.repeat(40),
    profile: 'zns',
    source_url: 'https://znsbahamas.com/',
    infrastructure: {emulator_boot: 'yes', apk_install: 'yes', app_launch: 'yes'},
    app_state: allAppState(),
    screenshots: {after_dpad: 'captured', after_back: 'captured'},
    actions: {dpad_down_up_dispatched: 'yes', back_dispatched: 'yes'},
    log_capture: 'complete',
    observation_phases: [],
    player_state: null,
    video_time_advanced_observed: 'no',
    ...overrides,
  };
}

test('classifies actual bounded current-time advancement without claiming live video or audio', () => {
  const receipt = classifyZnsFeedback(completeEvidence({
    observation_phases: ['zns-outer-player-first', 'zns-embedded-observed', 'zns-video-time-advanced'],
    player_state: {ready: '4', paused: 'false', muted: 'true', volume: '0.35'},
    video_time_advanced_observed: 'yes',
  }));

  assert.equal(receipt.classification, 'PROGRESSION_OBSERVED');
  assert.equal(receipt.harness_completed, true);
  assert.equal(receipt.virtual_harness_status, 'PASS');
  assert.equal(receipt.commit, 'a'.repeat(40));
  assert.equal(receipt.selected_profile, 'zns');
  assert.equal(receipt.source.observed, true);
  assert.equal(receipt.official_frame_observed, 'yes');
  assert.equal(receipt.embed_observed, 'yes');
  assert.equal(receipt.player_state.muted, true);
  assert.equal(receipt.player_state.volume, 0.35);
  assert.deepEqual(receipt.screenshots.after_dpad, {file: 'zns-after-dpad.png', status: 'captured'});
  assert.deepEqual(receipt.actions, {dpad_down_up_dispatched: 'yes', back_dispatched: 'yes'});
  assert.equal(receipt.moving_picture_verified, false);
  assert.equal(receipt.live_stream_verified, false);
  assert.equal(receipt.audio_output_verified, false);
});

test('classifies a complete run with no ZNS observation separately from a player with no progression', () => {
  const noSource = classifyZnsFeedback(completeEvidence());
  const noProgress = classifyZnsFeedback(completeEvidence({
    observation_phases: ['zns-outer-player-first', 'zns-embedded-observed'],
    player_state: {ready: '4', paused: 'true', muted: 'true', volume: '0.35'},
  }));

  assert.equal(noSource.classification, 'SOURCE_NOT_OBSERVED');
  assert.equal(noSource.harness_completed, true);
  assert.equal(noSource.virtual_harness_status, 'PASS');
  assert.equal(noSource.source.observed, false);
  assert.equal(noProgress.classification, 'PLAYER_OBSERVED_NO_PROGRESS');
  assert.equal(noProgress.virtual_harness_status, 'PASS');
  assert.equal(noProgress.video_time_advanced_observed, 'no');
  assert.equal(noProgress.diagnostic_success, false);
  assert.equal(noProgress.diagnostic_cause, 'not_established');
  assert.equal(noProgress.playback_progression, 'no');
  assert.equal(noProgress.device_acceptance, 'not_tested');
});

test('incomplete ZNS logs preserve unknown progression instead of converting it to no', () => {
  const receipt = classifyZnsFeedback(completeEvidence({
    log_capture: 'truncated',
    observation_phases: ['zns-outer-player-first', 'zns-embedded-observed'],
    player_state: {ready: '4', paused: 'false', muted: 'true', volume: '0.35'},
    video_time_advanced_observed: 'unknown',
  }));
  assert.equal(receipt.classification, 'INCONCLUSIVE');
  assert.equal(receipt.virtual_harness_status, 'FAIL');
  assert.equal(receipt.video_time_advanced_observed, 'unknown');
  assert.equal(receipt.playback_progression, 'unknown');
});

test('the comparison profile reports exactly one navigation and no recovery retry', () => {
  const receipt = classifyZnsFeedback(completeEvidence({
    single_navigation_attempt: true,
    observation_phases: ['zns-outer-player-first', 'zns-embedded-observed'],
    player_state: {ready: '3', paused: 'true', muted: 'true', volume: '1.0'},
  }));
  assert.equal(receipt.harness_limits.max_navigation_attempts, 1);
  assert.equal(receipt.harness_limits.max_recovery_attempts, 0);
  assert.equal(receipt.classification, 'PLAYER_OBSERVED_NO_PROGRESS');
  assert.equal(receipt.moving_picture_verified, false);
});

test('records bounded attempt comparisons and reports only allowlisted lifecycle and media causes', () => {
  const receipt = classifyZnsFeedback(completeEvidence({
    log_capture: 'complete',
    iframe_load_watch_attached: 'yes',
    iframe_load_event_after_watch: 'yes',
    embedded_helper_active_observed: 'no',
    media_diagnostics: {
      observed: 'yes',
      error_observed: 'yes',
      media_error_code: 2,
      events: ['error'],
    },
    navigation_attempts: [{
      attempt_number: 1,
      recovery_reason: 'initial_navigation',
      poll_count: 15,
      stop_observation: 'official_frame_seen_without_embedded_helper',
      before: {
        capture_status: 'complete',
        official_frame_observed: 'no',
        iframe_load_event_after_watch: 'no',
        helper_initial_state: {video_count: 0, visible_video_count: 0},
      },
      after: {
        capture_status: 'complete',
        official_frame_observed: 'yes',
        iframe_load_event_after_watch: 'yes',
        embedded_helper_active_observed: 'no',
        video_discovery_events: [{
          phase: 'zns-video-discovery',
          helper_age_ms: 39000,
          video_count: 1,
          visible_video_count: 1,
          trigger: 'video_inserted',
          reason: 'none',
          video_ever_observed: false,
          leaked: 'https://player.streamcomedia.com/?token=private',
        }],
        leaked: 'https://player.streamcomedia.com/HTML5/znstv/?token=private',
      },
      screenshots: {before: 'captured', after: 'captured'},
    }, {
      attempt_number: 2,
      recovery_reason: 'navigation_pending_after_bounded_wait',
      poll_count: 99,
      stop_observation: 'made-up-cause',
    }, {
      attempt_number: 3,
      recovery_reason: 'initial_navigation',
    }],
  }));

  assert.equal(receipt.diagnostic_success, true);
  assert.equal(receipt.diagnostic_cause, 'media_network_error');
  assert.equal(receipt.playback_progression, 'no');
  assert.deepEqual(receipt.frame_lifecycle, {
    iframe_load_watch_attached: 'yes',
    iframe_load_event_after_watch: 'yes',
    embedded_helper_active_observed: 'no',
  });
  assert.equal(receipt.navigation_attempts.length, 2);
  assert.equal(receipt.navigation_attempts[1].poll_count, 15);
  assert.equal(receipt.navigation_attempts[1].stop_observation, 'navigation_start_not_observed_at_poll_limit');
  assert.deepEqual(receipt.navigation_attempts[0].before.helper_initial_state, {
    video_count: 0,
    visible_video_count: 0,
  });
  assert.deepEqual(receipt.navigation_attempts[0].after.video_discovery_events, [{
    phase: 'zns-video-discovery',
    helper_age_ms: 39000,
    video_count: 1,
    visible_video_count: 1,
    trigger: 'video_inserted',
    reason: 'none',
    video_ever_observed: false,
  }]);
  assert.deepEqual(receipt.navigation_attempts[1].screenshots, {
    before: {file: 'zns-attempt-2-before.png', status: 'missing'},
    after: {file: 'zns-attempt-2-after.png', status: 'missing'},
  });
  assert.doesNotMatch(JSON.stringify(receipt), /player\.streamcomedia|token=private|made-up-cause/);
  assert.deepEqual(receipt.harness_limits, {
    max_navigation_attempts: 2,
    max_recovery_attempts: 1,
    max_navigation_window_seconds_per_attempt: 45,
    max_log_snapshot_seconds: 6,
    max_polls_per_attempt: 15,
    poll_interval_seconds: 2,
    post_embed_observation_polls: 5,
  });
});

test('foreground app launch does not imply GeckoView readiness or ZNS navigation', () => {
  const receipt = classifyZnsFeedback(completeEvidence({
    launch_observations: {
      browser_session_configured: 'no',
      browser_view_attached: 'no',
      zns_navigation_requested: 'no',
      zns_navigation_started: 'no',
      zns_navigation_completed: 'no',
      zns_navigation_failed: 'no',
    },
  }));
  assert.equal(receipt.app_state.after_launch.activity_foreground, 'yes');
  assert.equal(receipt.launch_observations.browser_session_configured, 'no');
  assert.equal(receipt.launch_observations.zns_navigation_started, 'no');
  assert.equal(receipt.classification, 'SOURCE_NOT_OBSERVED');
  assert.equal(receipt.source.observed, false);
});

test('missing screenshots stay supplementary when independent app and log measurements are complete', () => {
  const screenshotMissing = classifyZnsFeedback(completeEvidence({
    screenshots: {after_dpad: 'captured', after_back: 'missing'},
    observation_phases: ['zns-embedded-observed', 'zns-video-time-advanced'],
    player_state: {ready: '4', paused: 'false', muted: 'false', volume: '1'},
    video_time_advanced_observed: 'yes',
  }));
  assert.equal(screenshotMissing.classification, 'PROGRESSION_OBSERVED');
  assert.equal(screenshotMissing.harness_completed, true);
  assert.equal(screenshotMissing.screenshots.after_back.status, 'missing');
  assert.equal(screenshotMissing.moving_picture_verified, false);

  const outerOnly = classifyZnsFeedback(completeEvidence({
    observation_phases: ['zns-outer-player-first'],
  }));
  const phaseConflict = classifyZnsFeedback(completeEvidence({
    observation_phases: ['zns-embedded-observed', 'zns-video-time-advanced'],
    player_state: {ready: '4', paused: 'false', muted: 'false', volume: '1'},
    video_time_advanced_observed: 'no',
  }));
  const missingPlayerState = classifyZnsFeedback(completeEvidence({
    observation_phases: ['zns-embedded-observed'],
  }));
  const missingActionEvidence = classifyZnsFeedback(completeEvidence({
    actions: {dpad_down_up_dispatched: 'yes'},
  }));

  for (const receipt of [outerOnly, phaseConflict, missingPlayerState, missingActionEvidence]) {
    assert.equal(receipt.classification, 'INCONCLUSIVE');
    assert.equal(receipt.moving_picture_verified, false);
  }
});

test('transport receipt separates mute and configured volume from audible output', () => {
  const receipt = classifyZnsFeedback(completeEvidence({
    observation_phases: ['zns-embedded-observed'],
    player_state: {ready: '4', paused: 'false', muted: 'true', volume: '1'},
    screenshots: {transport_before: 'captured', transport_after: 'captured', transport_settled: 'captured'},
    screenshot_metadata: {transport_settled: {status: 'captured', format: 'PNG', input_bytes: 900000,
      stored_bytes: 250000, original_width: 1920, original_height: 1080, stored_width: 1280,
      stored_height: 720, downscaled: true}},
    transport_observation: {
      wake_dpad_dispatched: 'yes',
      boundary_kind: 'pre_dispatch_timestamp_boundary',
      boundary_status: 'verified',
      boundary_validation_reason: 'exact_marker_matches_phase_device_navigation_and_tab',
      marker_log_capture_status: 'command_succeeded',
      boundary_phase: 'cold_process',
      device_navigation_tab_binding: 'verified',
      exact_input_delivery_time_observed: false,
      passive_player_state: {ready: 4, paused: false, muted: true, volume: 1},
      passive_player_state_observed: 'yes',
      passive_player_state_status: 'observed',
      after_wake_player_state: {ready: 4, paused: false, muted: false, volume: 0.75},
      after_wake_player_state_observed: 'yes',
      after_wake_player_state_status: 'observed',
      after_wake_player_state_tab_association: 'yes',
      top_level_route_reload_observed_same_tab: 'no',
      browser_media_session_events_after_boundary: {activated: 1, deactivated: 1},
      browser_media_session_telemetry_status_after_boundary: 'observed',
      browser_media_session_reactivation_after_boundary: 'yes',
      browser_media_session_cycle_after_boundary: 'yes',
      media_time_samples_after_boundary: 3,
      media_time_advanced_after_boundary: 'yes',
      media_time_sample_association_status_after_boundary: 'observed',
      helper_progress_telemetry_status_after_boundary: 'observed',
      audio_state_change_telemetry_status_after_boundary: 'missing',
      emulator_audio_output: 'disabled',
      audio_output: 'not_tested',
    },
  }));

  assert.equal(receipt.transport_observation.passive_player_state.muted, true);
  assert.equal(receipt.transport_observation.passive_player_state.reported_volume, 1);
  assert.equal(receipt.transport_observation.passive_player_state.audio_configuration, 'muted');
  assert.equal(receipt.transport_observation.after_wake_player_state.muted, false);
  assert.equal(receipt.transport_observation.after_wake_player_state.reported_volume, 0.75);
  assert.equal(receipt.transport_observation.after_wake_player_state.audio_configuration, 'unmuted_nonzero_volume');
  assert.equal(receipt.screenshots.transport_settled.status, 'captured');
  assert.equal(receipt.screenshot_metadata.transport_settled.downscaled, true);
  assert.equal(receipt.transport_observation.after_wake_player_state_tab_association, 'yes');
  assert.equal(receipt.transport_observation.marker_log_capture_status, 'command_succeeded');
  assert.deepEqual(receipt.transport_observation.browser_media_session_events_after_boundary,
    {activated: 1, deactivated: 1});
  assert.equal(receipt.transport_observation.top_level_route_reload_observed_same_tab, 'no');
  assert.equal(receipt.transport_observation.helper_progress_telemetry_status_after_boundary, 'observed');
  assert.equal(receipt.transport_observation.audio_state_change_telemetry_status_after_boundary, 'missing');
  assert.equal(receipt.transport_observation.emulator_audio_output, 'disabled');
  assert.equal(receipt.transport_observation.audio_output, 'not_tested');
  assert.equal(receipt.audio_output_verified, false);
  assert.doesNotMatch(JSON.stringify(receipt), /"audio_output_verified":true|"moving_picture_verified":true/);
});

test('audio configuration distinguishes mute, zero volume, and unknown without claiming audibility', () => {
  const zeroVolume = classifyZnsFeedback(completeEvidence({
    observation_phases: ['zns-embedded-observed'],
    player_state: {ready: '4', paused: 'false', muted: 'false', volume: '0'},
    transport_observation: {passive_player_state: {ready: 4, paused: false, muted: false, volume: 0}},
  }));
  assert.equal(zeroVolume.transport_observation.passive_player_state.audio_configuration, 'zero_volume');
  assert.equal(zeroVolume.transport_observation.audio_output, 'not_tested');
  assert.equal(zeroVolume.audio_output_verified, false);

  const unknown = classifyZnsFeedback(completeEvidence({
    transport_observation: {passive_player_state: {ready: 4, paused: false, muted: 'unknown', volume: 1}},
  }));
  assert.equal(unknown.transport_observation.passive_player_state, null);
  assert.equal(unknown.transport_observation.audio_output, 'not_tested');
});

test('preserved API 36 receipts retain time progression but do not claim picture or sound', () => {
  for (const relative of [
    'zns/cold_process/zns-diagnostic-receipt.json',
    'zns/warm_navigation/zns-diagnostic-receipt.json',
    'google-tv/zns/cold_process/zns-diagnostic-receipt.json',
    'google-tv/zns/warm_navigation/zns-diagnostic-receipt.json',
  ]) {
    const prior = JSON.parse(readFileSync(resolve(preservedComparison, relative), 'utf8'));
    const receipt = classifyZnsFeedback(completeEvidence({
      commit: prior.commit,
      source_url: prior.source.url,
      infrastructure: prior.infrastructure,
      app_state: prior.app_state,
      screenshots: Object.fromEntries(Object.entries(prior.screenshots).map(([name, item]) => [name, item.status])),
      actions: prior.actions,
      launch_observations: prior.launch_observations,
      log_capture: prior.log_capture,
      observation_phases: prior.observation_phases,
      player_state: prior.player_state,
      media_diagnostics: prior.media_diagnostics,
      video_time_advanced_observed: prior.video_time_advanced_observed,
    }));
    assert.equal(receipt.classification, 'PROGRESSION_OBSERVED', relative);
    assert.equal(receipt.harness_completed, true, relative);
    assert.equal(receipt.player_state.paused, true, relative);
    assert.equal(receipt.player_state.muted, false, relative);
    assert.equal(receipt.player_state.volume, 1, relative);
    assert.equal(receipt.media_diagnostics.rendered, 'no', relative);
    assert.equal(receipt.moving_picture_verified, false, relative);
    assert.equal(receipt.audio_output_verified, false, relative);
    assert.equal(receipt.device_acceptance, 'not_tested', relative);
  }
});

test('classifies emulator and required app-state failures as infrastructure failures', () => {
  const emulatorFailure = classifyZnsFeedback(completeEvidence({
    infrastructure: {emulator_boot: 'no', apk_install: 'unknown', app_launch: 'unknown'},
    failure_stage: 'emulator_boot',
  }));
  const focusFailure = classifyZnsFeedback(completeEvidence({
    app_state: {
      ...allAppState(),
      after_back: {process: 'yes', activity_foreground: 'no', window_focus: 'no'},
    },
  }));

  assert.equal(emulatorFailure.classification, 'INFRA_FAILURE');
  assert.equal(emulatorFailure.virtual_harness_status, 'FAIL');
  assert.equal(focusFailure.classification, 'INFRA_FAILURE');
  assert.equal(emulatorFailure.harness_completed, false);
});

test('an unparseable focus entry stays inconclusive while a parsed other window is a real failure', () => {
  const uncertainFocus = classifyZnsFeedback(completeEvidence({
    app_state: {
      ...allAppState(),
      after_launch: {process: 'yes', activity_foreground: 'yes', window_focus: 'unknown'},
    },
    app_state_diagnostics: {
      after_launch: {pidof: 'target_process', activity_foreground: 'target_component', window_focus: 'entry_missing'},
    },
    failure_state: {process: 'yes', activity_foreground: 'yes', window_focus: 'unknown'},
    failure_stage: 'required_app_state',
    launch_status: 'confirmed',
  }));
  const otherWindow = classifyZnsFeedback(completeEvidence({
    app_state: {
      ...allAppState(),
      after_launch: {process: 'yes', activity_foreground: 'yes', window_focus: 'no'},
    },
    app_state_diagnostics: {
      after_launch: {pidof: 'target_process', activity_foreground: 'target_component', window_focus: 'other_component'},
    },
    failure_stage: 'required_app_state',
  }));

  assert.equal(uncertainFocus.classification, 'INCONCLUSIVE');
  assert.equal(uncertainFocus.failure_stage, 'required_app_state');
  assert.equal(uncertainFocus.app_state_diagnostics.after_launch.window_focus, 'entry_missing');
  assert.equal(uncertainFocus.failure_state.window_focus, 'unknown');
  assert.equal(otherWindow.classification, 'INFRA_FAILURE');
  assert.equal(otherWindow.app_state_diagnostics.after_launch.window_focus, 'other_component');
});

test('focus service evidence is allowlisted and missing diagnostics remain unknown', () => {
  const receipt = classifyZnsFeedback(completeEvidence({
    app_state: {
      ...allAppState(),
      after_launch: {process: 'yes', activity_foreground: 'yes', window_focus: 'unknown'},
    },
    app_state_diagnostics: {
      after_launch: {
        pidof: 'target_process',
        activity_foreground: 'target_component',
        window_focus: 'entry_missing',
        window_manager_focus: 'entry_missing',
        input_focus: 'entry_missing',
        focus_source: 'untrusted token=secret',
      },
    },
  }));

  assert.equal(receipt.classification, 'INCONCLUSIVE');
  assert.deepEqual(receipt.app_state_diagnostics.after_launch, {
    pidof: 'target_process',
    activity_foreground: 'target_component',
    window_focus: 'entry_missing',
    window_manager_focus: 'entry_missing',
    input_focus: 'entry_missing',
    focus_source: 'unknown',
  });
  assert.doesNotMatch(JSON.stringify(receipt), /secret|untrusted/);
});

test('install, launch, profile, and commit prerequisites fail closed', () => {
  const installFailure = classifyZnsFeedback(completeEvidence({
    infrastructure: {emulator_boot: 'yes', apk_install: 'no', app_launch: 'unknown'},
    failure_stage: 'apk_install',
  }));
  const launchFailure = classifyZnsFeedback(completeEvidence({
    infrastructure: {emulator_boot: 'yes', apk_install: 'yes', app_launch: 'no'},
    failure_stage: 'launch',
  }));
  const identityIncomplete = classifyZnsFeedback(completeEvidence({commit: 'main', profile: 'qualification'}));

  assert.equal(installFailure.classification, 'INFRA_FAILURE');
  assert.equal(launchFailure.classification, 'INFRA_FAILURE');
  assert.equal(identityIncomplete.classification, 'INCONCLUSIVE');
  assert.equal(identityIncomplete.commit, 'unknown');
  assert.equal(identityIncomplete.selected_profile, 'unknown');
});

test('receipt whitelists log phases and never copies arbitrary diagnostic strings', () => {
  const receipt = classifyZnsFeedback(completeEvidence({
    observation_phases: ['zns-embedded-observed', 'secret token=private'],
    player_state: {ready: '4', paused: 'true', muted: 'true', volume: '0'},
  }));

  assert.equal(receipt.classification, 'INCONCLUSIVE');
  assert.deepEqual(receipt.observation_phases, []);
  assert.doesNotMatch(JSON.stringify(receipt), /private|secret/);
});

test('media diagnostics are bounded and do not change no-progression classification', () => {
  const receipt = classifyZnsFeedback(completeEvidence({
    observation_phases: ['zns-outer-player-first', 'zns-embedded-observed'],
    player_state: {ready: '0', paused: 'true', muted: 'false', volume: '1'},
    media_diagnostics: {
      observed: 'yes',
      network_state: 3,
      media_error_code: 4,
      error_observed: 'yes',
      source_present: false,
      rendered: 'no',
      autoplay: true,
      controls: false,
      events_observed: 'yes',
      events: ['waiting', 'error', 'error', 'attacker token=secret'],
      autoplay_permission_observed: 'yes',
      autoplay_permission_events: [
        {type: 'audible', requested: 'other', decision: 'allow', origin: 'publisher', scope_matched: true, uri: 'https://private.invalid/?token=secret'},
        {type: 'attacker', requested: 'allow', decision: 'allow'},
      ],
    },
  }));

  assert.equal(receipt.classification, 'PLAYER_OBSERVED_NO_PROGRESS');
  assert.deepEqual(receipt.media_diagnostics.events, ['waiting', 'error']);
  assert.deepEqual(receipt.media_diagnostics.autoplay_permission_events, [
    {type: 'audible', requested: 'other', decision: 'allow', origin: 'publisher', scope_matched: true},
  ]);
  assert.equal(receipt.media_diagnostics.source_present, false);
  assert.equal(receipt.media_diagnostics.media_error_code, 4);
  assert.doesNotMatch(JSON.stringify(receipt), /attacker|private\.invalid|secret/);
});

test('passive continuation with withheld remote keys cannot be reported as completed playback', () => {
  const receipt = classifyZnsFeedback(completeEvidence({
    observation_phases: ['zns-outer-player-first', 'zns-embedded-observed', 'zns-video-time-advanced'],
    player_state: {ready: '4', paused: 'false', muted: 'true', volume: '0.35'},
    video_time_advanced_observed: 'yes',
    diagnostic_continuation: {
      mode: 'passive_focus_unknown',
      additional_passive_observation: 'yes',
      remote_keys_withheld: 'yes',
    },
  }));
  assert.equal(receipt.classification, 'INCONCLUSIVE');
  assert.equal(receipt.harness_completed, false);
  assert.equal(receipt.video_time_advanced_observed, 'yes');
  assert.equal(receipt.diagnostic_continuation.remote_keys_withheld, 'yes');
  assert.equal(receipt.moving_picture_verified, false);
});
