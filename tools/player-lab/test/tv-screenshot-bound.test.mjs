import test from 'node:test';
import assert from 'node:assert/strict';
import {mkdtempSync, readFileSync, rmSync, statSync, writeFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join, resolve} from 'node:path';
import {spawnSync} from 'node:child_process';

const tool = resolve(process.cwd(), 'scripts/tv-screenshot-bound.java');
const source = resolve(process.cwd(), 'test/fixtures/provider-comparison-47868224688/evidence/16083241286/google-tv/neutral/initial.png');

test('screenshot downscaler preserves PNG aspect ratio and records bounded dimensions', () => {
  const root = mkdtempSync(join(tmpdir(), 'kf-screenshot-bound-'));
  try {
    const output = join(root, 'bounded.png');
    const metadataPath = join(root, 'metadata.json');
    const result = spawnSync('java', [tool, source, output, '8192', metadataPath], {encoding: 'utf8'});
    assert.equal(result.status, 0, `${result.stderr}\n${result.stdout}`);
    const metadata = JSON.parse(readFileSync(metadataPath, 'utf8'));
    const bytes = statSync(output).size;
    const png = readFileSync(output);
    assert.equal(metadata.status, 'captured');
    assert.equal(metadata.format, 'PNG');
    assert.equal(metadata.stored_bytes, bytes);
    assert.ok(bytes <= 8192);
    assert.ok(metadata.input_bytes > bytes);
    assert.equal(metadata.original_width, 1920);
    assert.equal(metadata.original_height, 1080);
    assert.equal(metadata.downscaled, true);
    assert.ok(metadata.stored_width < metadata.original_width);
    assert.ok(metadata.stored_height < metadata.original_height);
    assert.ok(Math.abs(metadata.original_width / metadata.original_height
      - metadata.stored_width / metadata.stored_height) < 0.01);
    assert.deepEqual([...png.subarray(0, 8)], [137, 80, 78, 71, 13, 10, 26, 10]);
  } finally {
    rmSync(root, {recursive: true, force: true});
  }
});

test('missing and invalid screenshots are safely reported without output image data', () => {
  const root = mkdtempSync(join(tmpdir(), 'kf-screenshot-invalid-'));
  try {
    const missing = spawnSync('java', [tool, join(root, 'missing.png'), join(root, 'missing-out.png'), '8192', join(root, 'missing.json')], {encoding: 'utf8'});
    assert.notEqual(missing.status, 0);
    assert.equal(JSON.parse(readFileSync(join(root, 'missing.json'), 'utf8')).status, 'missing');
    writeFileSync(join(root, 'bad.png'), 'not a png');
    const invalid = spawnSync('java', [tool, join(root, 'bad.png'), join(root, 'bad-out.png'), '8192', join(root, 'bad.json')], {encoding: 'utf8'});
    assert.notEqual(invalid.status, 0);
    const metadata = JSON.parse(readFileSync(join(root, 'bad.json'), 'utf8'));
    assert.equal(metadata.status, 'invalid');
    assert.equal(metadata.format, 'PNG');
    assert.equal('source' in metadata, false);
  } finally {
    rmSync(root, {recursive: true, force: true});
  }
});
