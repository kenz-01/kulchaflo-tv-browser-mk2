import test from 'node:test';
import assert from 'node:assert/strict';
import {mkdtempSync, readFileSync, rmSync, writeFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join, resolve} from 'node:path';
import {spawnSync} from 'node:child_process';

const playerLab = process.cwd();
const repository = resolve(playerLab, '../..');
const relayScript = resolve(playerLab, 'scripts/tv-zns-evidence-relay.py');
const relayWorkflowPath = resolve(repository, '.github/workflows/tv-zns-evidence-relay.yml');
const emulatorWorkflowPath = resolve(repository, '.github/workflows/tv-cloud-emulator-qualification.yml');
const sha = 'c'.repeat(40);

function fixtureReceipt(overrides = {}) {
  const allState = (focus = 'unknown') => ({
    process: 'yes',
    activity_foreground: 'yes',
    window_focus: focus,
  });
  return {
    schema_version: 1,
    receipt_finalized: true,
    selected_profile: 'zns',
    commit: sha,
    classification: 'INFRA_FAILURE',
    reason: 'attacker-controlled reason must never be copied',
    failure_stage: 'required_app_state',
    launch_status: 'confirmed',
    source: {url: 'https://untrusted.invalid/?token=secret', observed: true},
    infrastructure: {emulator_boot: 'yes', apk_install: 'yes', app_launch: 'yes'},
    app_state: {
      after_launch: allState(),
      after_dpad: allState(),
      after_back: allState(),
    },
    app_state_diagnostics: {
      after_launch: {pidof: 'target_process', activity_foreground: 'target_component', window_focus: 'entry_missing', window_manager_focus: 'entry_missing', input_focus: 'input_other_window', focus_source: 'input_dispatcher'},
      after_dpad: {pidof: 'target_process', activity_foreground: 'target_component', window_focus: 'entry_missing'},
      after_back: {pidof: 'target_process', activity_foreground: 'target_component', window_focus: 'entry_missing'},
      after_failure: {pidof: 'target_process', activity_foreground: 'target_component', window_focus: 'entry_missing'},
    },
    failure_state: allState(),
    screenshots: {
      after_launch: {file: 'untrusted-path', status: 'captured'},
      after_dpad: {file: '../../secret', status: 'missing'},
      after_back: {file: 'no', status: 'missing'},
      after_failure: {file: 'bad', status: 'captured'},
    },
    actions: {dpad_down_up_dispatched: 'no', back_dispatched: 'no'},
    launch_observations: {},
    diagnostic_continuation: {mode: 'not_used', additional_passive_observation: 'no', remote_keys_withheld: 'no'},
    log_capture: 'complete',
    observation_phases: ['untrusted phase token=secret'],
    player_state: {ready: 9, paused: 'no', muted: 'no', volume: 3},
    video_time_advanced_observed: 'no',
    raw_log: 'never include me: token=secret',
    ...overrides,
  };
}

function sanitize(receipt, extraEnv = {}) {
  return spawnSync('python3', [relayScript, '--sanitize-json'], {
    input: JSON.stringify(receipt),
    encoding: 'utf8',
    env: {
      ...process.env,
      TV_TEST_HEAD_SHA: sha,
      TV_TEST_RUN_ID: '42909999999',
      TV_TEST_ATTEMPT: '1',
      TV_TEST_CONCLUSION: 'failure',
      ...extraEnv,
    },
  });
}

test('relay recomputes a bounded report and drops arbitrary strings, paths, phases, and invalid player values', () => {
  const result = sanitize(fixtureReceipt({official_frame_observed: [], embed_observed: {}}));
  assert.equal(result.status, 0, result.stderr);
  const report = JSON.parse(result.stdout);
  assert.equal(report.classification, 'INCONCLUSIVE');
  assert.equal(report.classification_consistent, false);
  assert.equal(report.source_observed, false);
  assert.equal(report.official_frame_observed, 'no');
  assert.equal(report.embed_observed, 'no');
  assert.equal(report.failure_stage, 'required_app_state');
  assert.equal(report.app_state.after_launch.window_focus, 'unknown');
  assert.equal(report.app_state_diagnostics.after_launch.window_focus, 'entry_missing');
  assert.equal(report.app_state_diagnostics.after_launch.window_manager_focus, 'entry_missing');
  assert.equal(report.app_state_diagnostics.after_launch.input_focus, 'input_other_window');
  assert.equal(report.app_state_diagnostics.after_launch.focus_source, 'input_dispatcher');
  assert.equal(report.screenshots.after_launch, 'captured');
  assert.equal(report.screenshots.after_failure, 'captured');
  assert.deepEqual(report.observation_phases, []);
  assert.equal(report.player_state, null);
  assert.equal(report.helper_initiated_playback, false);
  assert.equal(report.audio_output_verified, false);
  assert.doesNotMatch(result.stdout, /attacker-controlled|untrusted\.invalid|secret|\.\.\//);
});

test('relay bounds focus diagnostics and rejects arbitrary service output', () => {
  const receipt = fixtureReceipt({
    app_state_diagnostics: {
      after_launch: {
        pidof: 'target_process', activity_foreground: 'target_component', window_focus: 'entry_missing',
        window_manager_focus: 'window name token=secret', input_focus: 'other package=secret',
        focus_source: 'raw InputDispatcher dump secret',
      },
    },
  });
  const result = sanitize(receipt);
  assert.equal(result.status, 0, result.stderr);
  const report = JSON.parse(result.stdout);
  assert.equal(report.app_state_diagnostics.after_launch.window_manager_focus, 'unavailable');
  assert.equal(report.app_state_diagnostics.after_launch.input_focus, 'unavailable');
  assert.equal(report.app_state_diagnostics.after_launch.focus_source, 'unknown');
  assert.doesNotMatch(result.stdout, /secret|raw InputDispatcher|window name/);
});

test('relay independently allowlists media and autoplay permission observations', () => {
  const result = sanitize(fixtureReceipt({
    observation_phases: ['zns-outer-player-first', 'zns-embedded-observed'],
    official_frame_observed: 'yes',
    embed_observed: 'yes',
    media_diagnostics: {
      observed: 'yes',
      network_state: 3,
      media_error_code: 4,
      error_observed: 'yes',
      source_present: true,
      rendered: 'yes',
      autoplay: true,
      controls: false,
      events_observed: 'yes',
      events: ['waiting', 'error', 'error', 'private token=secret'],
      autoplay_permission_observed: 'yes',
      autoplay_permission_events: [
        {type: 'inaudible', requested: 'other', decision: 'allow', uri: 'https://private.invalid/?token=secret'},
        {type: 'untrusted', requested: 'allow', decision: 'allow'},
      ],
    },
  }));
  assert.equal(result.status, 0, result.stderr);
  const report = JSON.parse(result.stdout);
  assert.equal(report.official_frame_observed, 'yes');
  assert.equal(report.embed_observed, 'yes');
  assert.equal(report.media_diagnostics.network_state, 3);
  assert.equal(report.media_diagnostics.media_error_code, 4);
  assert.deepEqual(report.media_diagnostics.events, ['waiting', 'error']);
  assert.deepEqual(report.media_diagnostics.autoplay_permission_events, [
    {type: 'inaudible', requested: 'other', decision: 'allow'},
  ]);
  assert.doesNotMatch(result.stdout, /private\.invalid|secret|untrusted/);
});

test('relay keeps launch observations allowlisted and passive focus continuation inconclusive', () => {
  const result = sanitize(fixtureReceipt({
    classification: 'INCONCLUSIVE',
    launch_observations: {
      browser_session_configured: 'yes',
      browser_view_attached: 'yes',
      zns_navigation_requested: 'yes',
      zns_navigation_started: 'no',
      zns_navigation_completed: 'secret-token',
      zns_navigation_failed: 'no',
      raw_url: 'https://private.invalid/?token=secret',
    },
    diagnostic_continuation: {
      mode: 'passive_focus_unknown',
      additional_passive_observation: 'yes',
      remote_keys_withheld: 'yes',
      reason: 'untrusted arbitrary details',
    },
  }));
  assert.equal(result.status, 0, result.stderr);
  const report = JSON.parse(result.stdout);
  assert.equal(report.launch_observations.browser_session_configured, 'yes');
  assert.equal(report.launch_observations.zns_navigation_started, 'no');
  assert.equal(report.launch_observations.zns_navigation_completed, 'unknown');
  assert.equal(report.diagnostic_continuation.mode, 'passive_focus_unknown');
  assert.equal(report.classification, 'INCONCLUSIVE');
  assert.equal(report.classification_consistent, true);
  assert.doesNotMatch(result.stdout, /private\.invalid|secret|untrusted|raw_url/);
});

test('relay rejects wrong profile, SHA, and unfinalized receipts', () => {
  assert.notEqual(sanitize(fixtureReceipt({selected_profile: 'qualification'})).status, 0);
  assert.notEqual(sanitize(fixtureReceipt({commit: 'd'.repeat(40)})).status, 0);
  assert.notEqual(sanitize(fixtureReceipt({receipt_finalized: false})).status, 0);
});

test('run provenance binds the workflow path, same-repository dispatch, and branch head', () => {
  const run = {
    event: 'workflow_dispatch',
    status: 'completed',
    workflow_id: 412417539,
    head_repository: {full_name: 'kenz-01/kulchaflo-tv-browser-mk2'},
    head_sha: sha,
    head_branch: 'codex/zns-on-demand-feedback',
    run_attempt: 1,
  };
  const fixture = {
    repo: 'kenz-01/kulchaflo-tv-browser-mk2',
    workflow_id: 412417539,
    branch: run.head_branch,
    run,
    workflow: {id: 412417539, path: '.github/workflows/tv-cloud-emulator-qualification.yml', state: 'active'},
  };
  const good = spawnSync('python3', [relayScript, '--validate-run-json'], {
    input: JSON.stringify(fixture), encoding: 'utf8',
  });
  assert.equal(good.status, 0, good.stderr);
  assert.equal(JSON.parse(good.stdout).valid, true);

  const fork = spawnSync('python3', [relayScript, '--validate-run-json'], {
    input: JSON.stringify({...fixture, run: {...run, head_repository: {full_name: 'untrusted/fork'}}}),
    encoding: 'utf8',
  });
  assert.notEqual(fork.status, 0);
  const wrongWorkflow = spawnSync('python3', [relayScript, '--validate-run-json'], {
    input: JSON.stringify({...fixture, workflow: {...fixture.workflow, path: '.github/workflows/other.yml'}}),
    encoding: 'utf8',
  });
  assert.notEqual(wrongWorkflow.status, 0);

  const malformedRepository = spawnSync('python3', [relayScript, '--validate-run-json'], {
    input: JSON.stringify({...fixture, run: {...run, head_repository: 'untrusted'}}),
    encoding: 'utf8',
  });
  assert.notEqual(malformedRepository.status, 0);
  const malformedWorkflow = spawnSync('python3', [relayScript, '--validate-run-json'], {
    input: JSON.stringify({...fixture, workflow: null}),
    encoding: 'utf8',
  });
  assert.notEqual(malformedWorkflow.status, 0);
});

test('candidate relay reports explicit no-evidence when the cold ZNS artifact is absent', () => {
  const classify = (display_title, artifacts) => spawnSync('python3', [relayScript, '--classify-artifact-json'], {
    input: JSON.stringify({display_title, artifacts}), encoding: 'utf8',
  });
  const summaryTitle = 'TV cloud emulator qualification [provider-comparison/compare-api36/summary-only]';
  const summaryOnly = classify(summaryTitle, []);
  assert.equal(summaryOnly.status, 0, summaryOnly.stderr);
  assert.deepEqual(JSON.parse(summaryOnly.stdout), {action: 'skip', reason: 'summary_only_no_artifact'});

  assert.notEqual(classify(summaryTitle, [{name: 'tv-cloud-emulator-zns', expired: false}]).status, 0);
  assert.notEqual(classify(summaryTitle, [{name: 'unrelated', expired: false}]).status, 0);
  assert.notEqual(classify('TV cloud emulator qualification [zns/android-tv/summary-only]', []).status, 0);
  assert.notEqual(classify('untrusted run title', []).status, 0);

  const qualification = classify('TV cloud emulator qualification [qualification/android-tv/standard-artifacts]', [
    {name: 'tv-cloud-emulator-qualification', expired: false},
  ]);
  assert.equal(qualification.status, 0, qualification.stderr);
  assert.deepEqual(JSON.parse(qualification.stdout), {action: 'skip', reason: 'non_source_qualification_profile'});

  const standaloneZns = classify('TV cloud emulator qualification [zns/android-tv/standard-artifacts]', [
    {id: 456, name: 'tv-cloud-emulator-zns', expired: false},
  ]);
  assert.equal(standaloneZns.status, 0, standaloneZns.stderr);
  assert.deepEqual(JSON.parse(standaloneZns.stdout), {action: 'relay', artifact_id: 456, name: 'tv-cloud-emulator-zns'});

  const znsArtifact = classify('TV cloud emulator qualification [provider-comparison/compare-api36/bounded-artifacts]', [
    {id: 123, name: 'tv-cloud-emulator-zns', expired: false},
  ]);
  assert.equal(znsArtifact.status, 0, znsArtifact.stderr);
  assert.deepEqual(JSON.parse(znsArtifact.stdout), {action: 'relay', artifact_id: 123, name: 'tv-cloud-emulator-zns'});

  const boundedWithoutZns = classify('TV cloud emulator qualification [provider-comparison/compare-api36/bounded-artifacts]', [
    {id: 124, name: 'tv-cloud-emulator-provider-comparison', expired: false},
  ]);
  assert.equal(boundedWithoutZns.status, 0, boundedWithoutZns.stderr);
  assert.deepEqual(JSON.parse(boundedWithoutZns.stdout), {action: 'skip', reason: 'zns_artifact_absent_no_evidence'});

  const emptyBounded = classify('TV cloud emulator qualification [provider-comparison/compare-api36/bounded-artifacts]', []);
  assert.equal(emptyBounded.status, 0, emptyBounded.stderr);
  assert.deepEqual(JSON.parse(emptyBounded.stdout), {action: 'skip', reason: 'zns_artifact_absent_no_evidence'});

  const emptyZns = classify('TV cloud emulator qualification [zns/android-tv/standard-artifacts]', []);
  assert.equal(emptyZns.status, 0, emptyZns.stderr);
  assert.deepEqual(JSON.parse(emptyZns.stdout), {action: 'skip', reason: 'zns_artifact_absent_no_evidence'});

  assert.notEqual(classify('TV cloud emulator qualification [provider-comparison/compare-api36/bounded-artifacts]', [
    {id: 123, name: 'tv-cloud-emulator-zns', expired: true},
  ]).status, 0);
  assert.notEqual(classify('TV cloud emulator qualification [provider-comparison/compare-api36/bounded-artifacts]', [
    {id: 123, name: 'tv-cloud-emulator-zns', expired: false},
    {id: 124, name: 'tv-cloud-emulator-zns', expired: false},
  ]).status, 0);
  assert.notEqual(classify('TV cloud emulator qualification [provider-comparison/compare-api36/bounded-artifacts]', [
    {id: 123, name: 'tv-cloud-emulator-zns'},
  ]).status, 0);
  assert.notEqual(classify('TV cloud emulator qualification [provider-comparison/compare-api36/bounded-artifacts]', [null]).status, 0);
});

test('artifact parser accepts only the bounded receipt and expected PNG names', () => {
  const root = mkdtempSync(join(tmpdir(), 'kf-zns-relay-'));
  try {
    const zipPath = join(root, 'artifact.zip');
    const receiptPath = join(root, 'receipt.json');
    writeFileSync(receiptPath, JSON.stringify(fixtureReceipt({
      classification: 'INCONCLUSIVE',
      observation_phases: [],
    })));
    const goodZip = spawnSync('python3', ['-c', `
import sys,zipfile
with zipfile.ZipFile(sys.argv[1],'w',compression=zipfile.ZIP_DEFLATED) as z:
 z.write(sys.argv[2],'zns-diagnostic-receipt.json')
 z.writestr('zns-after-launch.png',bytes([137,80,78,71,13,10,26,10]))
`, zipPath, receiptPath], {encoding: 'utf8'});
    assert.equal(goodZip.status, 0, goodZip.stderr);
    const good = spawnSync('python3', [relayScript, '--sanitize-archive', zipPath], {
      encoding: 'utf8',
      env: {...process.env, TV_TEST_HEAD_SHA: sha},
    });
    assert.equal(good.status, 0, good.stderr);
    assert.equal(JSON.parse(good.stdout).run_id, 1);

    const evilZip = spawnSync('python3', ['-c', `
import sys,zipfile
with zipfile.ZipFile(sys.argv[1],'w') as z:
 z.write(sys.argv[2],'zns-diagnostic-receipt.json')
 z.writestr('../unsafe.txt','no')
`, zipPath, receiptPath], {encoding: 'utf8'});
    assert.equal(evilZip.status, 0, evilZip.stderr);
    const rejected = spawnSync('python3', [relayScript, '--sanitize-archive', zipPath], {
      encoding: 'utf8', env: {...process.env, TV_TEST_HEAD_SHA: sha},
    });
    assert.notEqual(rejected.status, 0);
  } finally {
    rmSync(root, {recursive: true, force: true});
  }
});

test('privileged relay exists only on workflow_run and candidate workflow has no write token', () => {
  const relayWorkflow = readFileSync(relayWorkflowPath, 'utf8');
  const emulatorWorkflow = readFileSync(emulatorWorkflowPath, 'utf8');
  const relayCode = readFileSync(relayScript, 'utf8');
  assert.match(relayWorkflow, /workflow_run:[\s\S]*types:\s*\[completed\]/);
  assert.match(relayWorkflow, /ref:\s+main/);
  assert.match(relayWorkflow, /actions:\s+read/);
  assert.match(relayWorkflow, /pull-requests:\s+read/);
  assert.match(relayWorkflow, /issues:\s+write/);
  assert.doesNotMatch(relayWorkflow, /pull_request_target|pull_request:/);
  assert.doesNotMatch(emulatorWorkflow, /issues:\s*write|pull-requests:\s*write|GITHUB_TOKEN/);
  assert.match(relayCode, /workflow_id/);
  assert.match(relayCode, /WORKFLOW_PATH/);
  assert.match(relayCode, /run\.get\("head_sha"\)/);
  assert.match(relayCode, /MAX_RECEIPT_BYTES/);
  assert.match(relayCode, /Never echo API bodies, signed URLs/);
  assert.match(relayCode, /comment_marker\(run_id\)/);
  assert.match(relayCode, /summary_only_no_artifact/);
  assert.match(relayCode, /summary_only_artifacts_present/);
  assert.match(relayCode, /run\.get\("display_title"\)/);
  assert.match(emulatorWorkflow, /run-name: TV cloud emulator qualification/);
  assert.match(emulatorWorkflow, /standard-artifacts/);
  assert.match(relayCode, /standard-artifacts/);
});
