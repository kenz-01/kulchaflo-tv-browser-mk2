import test from 'node:test';
import assert from 'node:assert/strict';
import {resolve} from 'node:path';
import {spawnSync} from 'node:child_process';

const fixture = resolve(process.cwd(), 'test/fixtures/provider-comparison-47868224688');
const relay = resolve(process.cwd(), 'scripts/tv-zns-evidence-relay.py');

test('third comparison evidence archives and extracted receipts match preserved provenance', () => {
  const script = String.raw`
import hashlib,json,sys,zipfile
from pathlib import Path
root=Path(sys.argv[1])
manifest=json.loads((root/'provenance.json').read_text())
assert manifest['run_id']==47868224688 and manifest['run_attempt']==1
assert manifest['head']=='d897cb2a3c0324aee880cd0f7277a00058be2c0d'
assert manifest['base']=='f1bdb4ec436c62db5dc6692adead1a8e19c88266'
for artifact in manifest['artifacts']:
 archive=root/artifact['archive_path']
 data=archive.read_bytes()
 assert len(data)==artifact['size_bytes']
 assert hashlib.sha256(data).hexdigest()==artifact['sha256']
 with zipfile.ZipFile(archive) as zipped:
  names=sorted(name for name in zipped.namelist() if not name.endswith('/'))
  assert names==sorted(entry['path'] for entry in artifact['entries'])
  for entry in artifact['entries']:
   member=zipped.read(entry['path'])
   assert len(member)==entry['size_bytes']
   assert hashlib.sha256(member).hexdigest()==entry['sha256']
   extracted=root/'evidence'/str(artifact['id'])/entry['path']
   stored=extracted.read_bytes()
   assert len(stored)==entry['size_bytes']
   assert hashlib.sha256(stored).hexdigest()==entry['sha256']
   if entry['path'].lower().endswith('.png'):
    assert entry['size_bytes']<=524288
print(json.dumps({'run_id':manifest['run_id'],'artifact_count':len(manifest['artifacts']),'all_hashes_match':True}))
`;
  const result = spawnSync('python3', ['-c', script, fixture], {encoding: 'utf8'});
  assert.equal(result.status, 0, `${result.stderr}\n${result.stdout}`);
  const report = JSON.parse(result.stdout);
  assert.equal(report.run_id, 47868224688);
  assert.equal(report.artifact_count, 3);
  assert.equal(report.all_hashes_match, true);
});

test('the protected-branch ZNS receipt validator accepts run 47868224688 without turning time progression into playback acceptance', () => {
  const archive = resolve(fixture, 'source-artifacts/16083101397-tv-cloud-emulator-zns.zip');
  const head = 'd897cb2a3c0324aee880cd0f7277a00058be2c0d';
  const result = spawnSync('python3', [relay, '--sanitize-archive', archive], {
    encoding: 'utf8',
    env: {...process.env, TV_TEST_HEAD_SHA: head},
  });
  assert.equal(result.status, 0, `${result.stderr}\n${result.stdout}`);
  const receipt = JSON.parse(result.stdout);
  assert.equal(receipt.head_sha, head);
  assert.equal(receipt.run_id, 1);
  assert.equal(receipt.classification, 'INCONCLUSIVE');
  assert.equal(receipt.video_time_advanced_observed, 'yes');
  assert.equal(receipt.player_state.paused, true);
  assert.equal(receipt.player_state.muted, false);
  assert.equal(receipt.player_state.volume, 1);
  assert.equal(receipt.media_diagnostics.rendered, 'no');
  assert.equal(receipt.moving_picture_verified, false);
  assert.equal(receipt.audio_output_verified, false);
});
