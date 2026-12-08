import { mkdirSync, writeFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { loadLiveTvDirectory, renderLiveTvFeedbackCsv, renderLiveTvReadinessMarkdown } from './live-tv-directory.mjs';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '../../..');
const directory = loadLiveTvDirectory();
const outputs = [
  [resolve(root, 'docs/LIVE_TV_CHANNEL_READINESS_2026-12-08.md'), renderLiveTvReadinessMarkdown(directory)],
  [resolve(root, 'docs/LIVE_TV_BRAVIA_FEEDBACK.csv'), renderLiveTvFeedbackCsv(directory)],
];
for (const [path, content] of outputs) {
  mkdirSync(dirname(path), { recursive: true });
  writeFileSync(path, content, 'utf8');
  process.stdout.write(`${path.replace(root + '/', '')}\n`);
}
