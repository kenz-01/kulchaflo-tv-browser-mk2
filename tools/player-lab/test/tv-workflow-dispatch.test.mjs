import test from 'node:test';
import assert from 'node:assert/strict';
import {chmodSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join, resolve} from 'node:path';
import {spawnSync} from 'node:child_process';

const playerLab = process.cwd();
const repository = resolve(playerLab, '../..');
const workflow = readFileSync(resolve(repository, '.github/workflows/tv-cloud-emulator-qualification.yml'), 'utf8');
const dispatcherPath = resolve(playerLab, 'scripts/tv-cloud-emulator-dispatch.sh');
const neutralScript = readFileSync(resolve(playerLab, 'scripts/tv-cloud-emulator-qualification.sh'), 'utf8');
const znsScript = readFileSync(resolve(playerLab, 'scripts/tv-zns-source-feedback.sh'), 'utf8');
const comparisonScript = readFileSync(resolve(playerLab, 'scripts/tv-provider-comparison.sh'), 'utf8');
const environmentScript = readFileSync(resolve(playerLab, 'scripts/tv-emulator-environment.py'), 'utf8');
const classifier = readFileSync(resolve(playerLab, 'src/zns-feedback-outcome.mjs'), 'utf8');
const liveDirectoryDispatcher = readFileSync(resolve(playerLab, 'scripts/tv-cloud-emulator-dispatch.sh'), 'utf8');

function workflowScriptCommand() {
  const lines = workflow.split(/\r?\n/).filter((line) => /^\s+script:/.test(line));
  assert.equal(lines.length, 2, 'expected one runner invocation for each sequentially selectable image');
  const command = lines[0].replace(/^\s+script:\s*/, '').trim();
  assert.notEqual(command, '', 'emulator-runner script input must not be empty');
  assert.equal(command.includes('\n'), false, 'emulator-runner script input must remain one line');
  assert.equal(lines[1].replace(/^\s+script:\s*/, '').trim(), command);
  return command;
}

function createDispatchSandbox() {
  const root = mkdtempSync(join(tmpdir(), 'kf-tv-dispatch-'));
  const scriptsDir = join(root, 'tools/player-lab/scripts');
  mkdirSync(scriptsDir, {recursive: true});
  writeFileSync(join(root, 'routed-profiles.txt'), '');
  writeFileSync(join(root, 'selected-profile-receipt.txt'), '');
  const dispatcher = join(scriptsDir, 'tv-cloud-emulator-dispatch.sh');
  writeFileSync(dispatcher, readFileSync(dispatcherPath));
  chmodSync(dispatcher, 0o755);

  for (const [filename, expectedProfile] of [
    ['tv-cloud-emulator-qualification.sh', 'qualification'],
    ['tv-zns-source-feedback.sh', 'zns'],
    ['tv-provider-comparison.sh', 'provider-comparison'],
  ]) {
    const stub = [
      '#!/usr/bin/env bash',
      'set -euo pipefail',
      `printf '%s\\n' '${expectedProfile}' >> "$TV_ROUTE_LOG"`,
      `printf 'selected_profile=%s\\n' "$TV_TEST_PROFILE" > "$TV_PROFILE_RECEIPT"`,
      '',
    ].join('\n');
    const stubPath = join(scriptsDir, filename);
    writeFileSync(stubPath, stub);
    chmodSync(stubPath, 0o755);
  }

  for (const [file, profile] of [
    ['tv-live-directory-sweep.py', 'live-directory'],
    ['tv-publisher-entry-comparison.py', 'publisher-entry'],
  ]) {
    writeFileSync(join(scriptsDir, file), [
      'import os',
      `with open(os.environ["TV_ROUTE_LOG"], "a", encoding="utf-8") as stream: stream.write("${profile}\\n")`,
      `with open(os.environ["TV_PROFILE_RECEIPT"], "w", encoding="utf-8") as stream: stream.write("selected_profile=${profile}\\n")`,
      '',
    ].join('\n'));
  }

  return root;
}

function runWorkflowCommand(root, profile, target = 'android-tv') {
  const routeLog = join(root, 'routed-profiles.txt');
  const receipt = join(root, 'selected-profile-receipt.txt');
  const result = spawnSync('/usr/bin/sh', ['-c', workflowScriptCommand()], {
    cwd: root,
    encoding: 'utf8',
    env: {
      ...process.env,
      TV_TEST_PROFILE: profile,
      TV_SYSTEM_TARGET: target,
      TV_ROUTE_LOG: routeLog,
      TV_PROFILE_RECEIPT: receipt,
    },
  });
  return {result, routeLog, receipt};
}

test('the original multiline dispatch failure reproduces under /usr/bin/sh -c', () => {
  const result = spawnSync('/usr/bin/sh', ['-c', 'case "$TV_TEST_PROFILE" in'], {
    encoding: 'utf8',
    env: {...process.env, TV_TEST_PROFILE: 'zns'},
  });

  assert.equal(result.status, 2);
  assert.match(result.stderr, /Syntax error: end of file unexpected/);
});

test('the actual workflow script command is one shell invocation and routes each profile exclusively', () => {
  const command = workflowScriptCommand();
  assert.equal(command, 'bash tools/player-lab/scripts/tv-cloud-emulator-dispatch.sh "$TV_TEST_PROFILE"');
  assert.match(workflow, /workflow_dispatch:/);
  assert.doesNotMatch(workflow, /^\s*(pull_request|push|schedule):/m);

  for (const profile of ['qualification', 'zns', 'provider-comparison', 'live-directory', 'publisher-entry']) {
    const root = createDispatchSandbox();
    try {
      const {result, routeLog, receipt} = runWorkflowCommand(root, profile);
      assert.equal(result.status, 0, result.stderr);
      assert.deepEqual(readFileSync(routeLog, 'utf8').trim().split('\n'), [profile]);
      assert.equal(readFileSync(receipt, 'utf8').trim(), `selected_profile=${profile}`);
    } finally {
      rmSync(root, {recursive: true, force: true});
    }
  }
});

test('unsupported profiles fail closed without routing either test', () => {
  const root = createDispatchSandbox();
  try {
    const {result, routeLog, receipt} = runWorkflowCommand(root, 'zns-and-qualification');
    assert.equal(result.status, 2);
    assert.match(result.stderr, /Unsupported TV emulator profile/);
    assert.equal(readFileSync(routeLog, 'utf8'), '');
    assert.equal(readFileSync(receipt, 'utf8'), '');
  } finally {
    rmSync(root, {recursive: true, force: true});
  }
});

test('the selected profile is recorded by each production receipt path', () => {
  assert.match(neutralScript, /echo "selected_profile=qualification"/);
  assert.match(znsScript, /export TV_TEST_PROFILE=zns/);
  assert.match(comparisonScript, /selected_profile/);
  assert.match(environmentScript, /system-images\/android-36\/{target}\/x86_64/);
  assert.match(classifier, /selected_profile: evidence\.profile === 'zns' \? 'zns' : 'unknown'/);
  assert.match(workflow, /"selected_profile": "zns"/);
});

test('the whole-directory sweep is one Android TV profile with passive bounded evidence', () => {
  assert.match(workflow, /- live-directory/);
  assert.match(workflow, /TV_SYSTEM_IMAGE: \$\{\{ inputs\.system_image \}\}/);
  assert.match(workflow, /live-directory.*android-tv/s);
  assert.match(workflow, /TV_DIRECTORY_OBSERVE_SECONDS: '15'/);
  assert.match(workflow, /TV_DIRECTORY_TOTAL_BUDGET_SECONDS: '1500'/);
  assert.match(workflow, /inputs\.test_profile == 'live-directory'.*&& 1 \|\| 7/);
  assert.match(liveDirectoryDispatcher, /--total-budget-seconds/);
  assert.match(liveDirectoryDispatcher, /--no-screenshots/);
  assert.match(liveDirectoryDispatcher, /live-directory\)/);
});

test('publisher entry refuses a Google TV target before handing off to the diagnostic script', () => {
  const root = createDispatchSandbox();
  try {
    const {result, routeLog} = runWorkflowCommand(root, 'publisher-entry', 'google-tv');
    assert.equal(result.status, 2);
    assert.equal(readFileSync(routeLog, 'utf8'), '');
  } finally {
    rmSync(root, {recursive: true, force: true});
  }
});
