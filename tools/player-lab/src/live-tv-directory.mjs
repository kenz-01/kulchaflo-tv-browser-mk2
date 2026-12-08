import { readFileSync } from 'node:fs';

export const LIVE_TV_TEST_DIMENSIONS = Object.freeze([
  ['officialNavigation', 'Official navigation'],
  ['playerDetection', 'Player detection'],
  ['startup', 'Startup'],
  ['mediaProgression', 'Media progression'],
  ['fullscreen', 'Fullscreen'],
  ['transportControls', 'Transport controls'],
  ['remoteNavigation', 'Remote navigation'],
  ['channelSwitching', 'Channel switching'],
]);

const ALLOWED_RUNTIME_PROFILES = new Set([
  'none-in-main', 'tego-abs', 'tego-ttt', 'novus-13', 'novus-23', 'novus-49',
  'bradmax-cgtv', 'flowplayer-chtv', 'caribvision', 'cbc-videojs-exact-hls',
  'cbn-wix-player', 'dailymotion-cnc3', 'dailymotion-cvc9', 'jwplayer-compass',
  'vimeo-cvm', 'videojs-dbs-exact-hls', 'dailymotion-gbn', 'vimeo-island-tv',
  'vimeo-island-tv-plus', 'dailymotion-telesistema', 'streamcomedia-zns',
]);

export function validateLiveTvDirectory(directory) {
  const errors = [];
  if (!directory || typeof directory !== 'object' || !Array.isArray(directory.channels)) {
    return ['directory.channels must be an array'];
  }
  if (directory.schemaVersion !== 1) errors.push('unsupported schemaVersion');
  if (directory.source?.observedEntryCount !== directory.channels.length) {
    errors.push('source observedEntryCount does not match channels.length');
  }
  const ids = new Set();
  const urls = new Set();
  for (const [index, channel] of directory.channels.entries()) {
    const prefix = `channels[${index}]`;
    if (!channel || typeof channel !== 'object') {
      errors.push(`${prefix} must be an object`);
      continue;
    }
    if (typeof channel.id !== 'string' || !/^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(channel.id)) {
      errors.push(`${prefix}.id is invalid`);
    } else if (ids.has(channel.id)) errors.push(`${prefix}.id is duplicated`);
    else ids.add(channel.id);
    if (typeof channel.name !== 'string' || !channel.name.trim()) errors.push(`${prefix}.name is missing`);
    if (typeof channel.country !== 'string' || !channel.country.trim()) errors.push(`${prefix}.country is missing`);
    if (!ALLOWED_RUNTIME_PROFILES.has(channel.runtimeProfile)) errors.push(`${prefix}.runtimeProfile is unknown`);
    if (typeof channel.providerNotes !== 'string' || !channel.providerNotes.trim()) errors.push(`${prefix}.providerNotes is missing`);
    try {
      const route = new URL(channel.catalogRoute);
      if (route.protocol !== 'https:' || route.hostname !== 'kulchaflo.com'
        || route.pathname !== `/channels/${channel.id}/` || route.search || route.hash
        || route.username || route.password || (route.port && route.port !== '443')) {
        errors.push(`${prefix}.catalogRoute is not a canonical first-party channel route`);
      }
      if (urls.has(channel.catalogRoute)) errors.push(`${prefix}.catalogRoute is duplicated`);
      urls.add(channel.catalogRoute);
    } catch {
      errors.push(`${prefix}.catalogRoute is invalid`);
    }
    for (const [key] of LIVE_TV_TEST_DIMENSIONS) {
      if (channel.initialReadiness?.[key] !== 'not_tested') {
        errors.push(`${prefix}.initialReadiness.${key} must remain not_tested until measured`);
      }
    }
  }
  return errors;
}

export function loadLiveTvDirectory(path = new URL('../config/live-tv-directory.json', import.meta.url)) {
  const directory = JSON.parse(readFileSync(path, 'utf8'));
  const errors = validateLiveTvDirectory(directory);
  if (errors.length) throw new Error(`Invalid Live TV directory: ${errors.join('; ')}`);
  return directory;
}

function evidenceLabel(value) {
  return value.replaceAll('-', ' ');
}

function profileLabel(channel) {
  return channel.runtimeProfile === 'none-in-main'
    ? 'No channel-specific helper recorded in current main'
    : channel.runtimeProfile;
}

export function renderLiveTvReadinessMarkdown(directory) {
  const errors = validateLiveTvDirectory(directory);
  if (errors.length) throw new Error(`Invalid Live TV directory: ${errors.join('; ')}`);
  const profiled = directory.channels.filter((channel) => channel.runtimeProfile !== 'none-in-main').length;
  const draftOnly = directory.channels.filter((channel) => channel.evidenceState.startsWith('draft')).length;
  const lines = [
    '# Live TV directory readiness',
    '',
    `Snapshot date: ${directory.snapshotDate}. Source: [the official Live TV directory](${directory.source.url}).`,
    '',
    `The catalog contains ${directory.channels.length} channels. ${profiled} have a source-scoped or historical runtime profile recorded in current-main source; ${draftOnly} have relevant implementation evidence only in open draft work. The app loads this hosted catalog and its channel pages; the channel list is not compiled into the APK.`,
    '',
    'All eight runtime readiness dimensions below start as **Not tested**. Historical implementation notes do not count as current playback acceptance. The forthcoming passive emulator sweep can observe route starts/stops, candidate/media-session signals, and media-time progression. It cannot establish visible moving picture, audible sound, fullscreen usability, remote controls, or physical Bravia acceptance.',
    '',
    'The existing manual workflow builds one universal APK and uses one standard API 36 Android TV emulator boot for the whole sweep. It force-stops the app once after install to establish a fresh-process baseline without clearing browser/site data; later catalog pages are warm navigations in the same app process when PID continuity is observed. Each official Kulcha Flo page gets one passive 15-second observation, up to a 25-minute sweep cap, with no retries or screenshots. Provider identity, playback availability, and player controls remain separate observations. No helper is activated by the test, no input is dispatched, and no URL from an embedded stream is retained.',
    '',
    '| Channel | Catalog route | Current-main profile / coverage | Prior evidence / state | Navigation / player | Startup / progression | Fullscreen / transport | Remote / switching | Known provider restrictions |',
    '|---|---|---|---|---|---|---|---|---|',
  ];
  for (const channel of directory.channels) {
    const route = `[open](${channel.catalogRoute})`;
    const notTested = 'Not tested';
    lines.push(`| ${channel.name} (${channel.country}) | ${route} | ${profileLabel(channel)} | ${evidenceLabel(channel.evidenceState)} | ${notTested} / ${notTested} | ${notTested} / ${notTested} | ${notTested} / ${notTested} | ${notTested} / ${notTested} | ${channel.providerNotes} |`);
  }
  lines.push(
    '',
    '## Interpretation',
    '',
    '- `owner-reported-*` records owner observations, without independently asserting the underlying picture, sound, or route identity.',
    '- `historical-*` records evidence found in the checked repository notes; broadcaster availability may have changed.',
    '- `draft-*` records candidate work in an open draft PR. It is **not** current-main runtime behavior.',
    '- An absent player or no media-time progression in the bounded window is `not observed`, not proof of an app defect or broadcaster outage.',
    '- Physical acceptance requires a moving picture, audible output, fullscreen, remote controls, Back, and successful switching on the TV.',
    '',
    'See [`LIVE_TV_BRAVIA_FEEDBACK.csv`](LIVE_TV_BRAVIA_FEEDBACK.csv) for the one-install physical feedback sheet.',
    'On the Sony Bravia, install one candidate APK, then for each channel mark: page opened; moving picture within 30 seconds; audible sound; fullscreen; D-pad/transport response; Back returns; switch to the next channel. Classify each result as working, source unavailable, app failure, or not tested. Do not classify a source outage as an app failure.',
    '',
  );
  return lines.join('\n');
}

function csvEscape(value) {
  const text = String(value ?? '');
  return /[",\r\n]/.test(text) ? `"${text.replaceAll('"', '""')}"` : text;
}

export function renderLiveTvFeedbackCsv(directory) {
  const errors = validateLiveTvDirectory(directory);
  if (errors.length) throw new Error(`Invalid Live TV directory: ${errors.join('; ')}`);
  const headers = [
    'channel_id', 'channel_name', 'country', 'official_kulcha_flo_route',
    'publisher_source_identity', 'channel_opened', 'player_visible', 'autostart',
    'moving_picture_30s', 'audible_sound', 'fullscreen', 'dpad_navigation',
    'transport_controls', 'back_returns', 'switch_to_next_channel', 'classification', 'notes',
  ];
  const rows = directory.channels.map((channel) => [
    channel.id, channel.name, channel.country, channel.catalogRoute,
    '', '', '', '', '', '', '', '', '', '', '', '', '',
  ]);
  return `${[headers, ...rows].map((row) => row.map(csvEscape).join(',')).join('\n')}\n`;
}
