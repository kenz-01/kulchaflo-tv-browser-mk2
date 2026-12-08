import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import {
  LIVE_TV_TEST_DIMENSIONS,
  loadLiveTvDirectory,
  renderLiveTvFeedbackCsv,
  renderLiveTvReadinessMarkdown,
  validateLiveTvDirectory,
} from '../src/live-tv-directory.mjs';

const directory = loadLiveTvDirectory();

test('Live TV snapshot contains every official directory entry exactly once', () => {
  assert.equal(directory.channels.length, 71);
  assert.equal(directory.source.observedEntryCount, 71);
  assert.deepEqual(validateLiveTvDirectory(directory), []);
  assert.equal(new Set(directory.channels.map((item) => item.id)).size, 71);
  assert.equal(new Set(directory.channels.map((item) => item.catalogRoute)).size, 71);
  assert.ok(directory.channels.some((item) => item.id === 'zns-tv'));
  assert.ok(directory.channels.some((item) => item.id === 'telesistema-11'));
});

test('catalog routes remain first-party and do not contain guessed player or stream destinations', () => {
  for (const channel of directory.channels) {
    const route = new URL(channel.catalogRoute);
    assert.equal(route.origin, 'https://kulchaflo.com');
    assert.equal(route.pathname, `/channels/${channel.id}/`);
    assert.equal(route.search, '');
    assert.equal(route.hash, '');
    assert.doesNotMatch(channel.catalogRoute, /\.m3u8|\.mp4|player\.|dailymotion|vimeo/i);
  }
  assert.equal(directory.testPolicy.automaticRetries, 0);
  assert.equal(directory.testPolicy.mutatesPlayerState, false);
  assert.equal(directory.testPolicy.dispatchesInput, false);
  assert.equal(directory.testPolicy.capturesArbitraryStreamUrls, false);
});

test('all playback and interaction readiness fields begin unknown until measured', () => {
  for (const channel of directory.channels) {
    for (const [key] of LIVE_TV_TEST_DIMENSIONS) assert.equal(channel.initialReadiness[key], 'not_tested');
  }
  assert.ok(directory.channels.some((item) => item.runtimeProfile !== 'none-in-main'));
  assert.ok(directory.channels.some((item) => item.evidenceState.startsWith('draft')));
  assert.equal(directory.channels.find((item) => item.id === 'telearuba-channel-13').evidenceState, 'owner-reported-complete');
});

test('readiness report covers every catalog entry and marks automation versus TV evidence boundaries', () => {
  const report = renderLiveTvReadinessMarkdown(directory);
  for (const channel of directory.channels) assert.ok(report.includes(`| ${channel.name} (${channel.country}) |`));
  assert.match(report, /current-main|Not tested/);
  assert.match(report, /cannot establish visible moving picture, audible sound, fullscreen usability/);
  assert.match(report, /open draft work/); // Ensures historical candidates remain explicitly distinguished.
});

test('one-install Bravia feedback CSV has one structured row per channel', () => {
  const csv = renderLiveTvFeedbackCsv(directory);
  const rows = csv.trimEnd().split(/\r?\n/);
  assert.equal(rows.length, 72);
  assert.match(rows[0], /moving_picture_30s,audible_sound,fullscreen/);
  assert.match(rows[0], /back_returns,switch_to_next_channel,classification,notes/);
  assert.ok(csv.includes('ZNS TV'));
  assert.ok(csv.includes('Telesistema 11'));
  assert.ok(!csv.includes('PASS'));
});

test('malformed catalog additions fail closed instead of expanding routes silently', () => {
  const changed = structuredClone(directory);
  changed.channels[0].catalogRoute = 'https://stream.example/live.m3u8';
  assert.ok(validateLiveTvDirectory(changed).some((item) => item.includes('canonical first-party')));
});

test('snapshot inventory uses expected authoritative live page URL', () => {
  const configPath = new URL('../config/live-tv-directory.json', import.meta.url);
  const source = JSON.parse(readFileSync(configPath, 'utf8')).source.url;
  assert.equal(source, 'https://kulchaflo.com/channels/?channel_group=live-tv');
});
