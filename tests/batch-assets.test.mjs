import test from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { mkdtemp, rm, readFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { demoCut } from '../server/png.mjs';
import { planBatchAssetMatches } from '../shared/batch-match.mjs';

const sample = JSON.parse(await readFile(new URL('../examples/master.json', import.meta.url), 'utf8'));
const ep1v2 = JSON.parse(await readFile(new URL('../examples/kurorekishi/ep2/episode01-master-v2.json', import.meta.url), 'utf8'));
const ep2v1 = JSON.parse(await readFile(new URL('../examples/kurorekishi/epi1/episode02-master-v1.json', import.meta.url), 'utf8'));
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));

test('batch asset matching handles episode prefixes, duplicate suffixes, mismatch guard, and derivatives', async () => {
  const { readdirSync } = await import('node:fs');
  const epi1Files = readdirSync(new URL('../examples/kurorekishi/epi1', import.meta.url))
    .map(name => ({ name }));
  const ep2Files = readdirSync(new URL('../examples/kurorekishi/ep2', import.meta.url))
    .map(name => ({ name }));

  // Ep1 master + epi1 images (41 unique panels, deduplicating ep01_p002_03- and ep01_p005_01-)
  const plan1 = planBatchAssetMatches(epi1Files, ep1v2);
  assert.equal(plan1.matches.length, 41);
  assert.equal(plan1.errorMessage, null);
  assert.equal(plan1.matches.find(m => m.panel.id === 'p002_03')?.file.name, 'ep01_p002_03.jpg');
  assert.equal(plan1.matches.find(m => m.panel.id === 'p005_01')?.file.name, 'ep01_p005_01.jpg');
  assert.equal(plan1.matches.find(m => m.panel.id === 'p001_01')?.targetName, 'ep01_p001_01.png');

  // Ep2 master + ep2 images (39 unique panels; ep02_p001_06 not present yet, deduplicates ep02_p005_03-2)
  const plan2 = planBatchAssetMatches(ep2Files, ep2v1);
  assert.equal(plan2.matches.length, 39);
  assert.equal(plan2.errorMessage, null);
  assert.equal(plan2.matches.find(m => m.panel.id === 'p005_03')?.file.name, 'ep02_p005_03.jpg');

  // Wrong episode files (ep01_* dropped onto Ep2) gives explicit episode-mismatch guidance
  const wrongEp = planBatchAssetMatches(epi1Files, ep2v1);
  assert.equal(wrongEp.matches.length, 0);
  assert.match(wrongEp.errorMessage, /第1話/);
  assert.match(wrongEp.errorMessage, /第2話 先輩の指導/);

  // Combined folder with unprefixed legacy files + ep01 + ep02 selects matching episode cleanly
  const combined = [
    { name: 'p001_01.jpg' },
    { name: 'p001_01_clean_bg.png' },
    { name: 'p001_01_mask.png' },
    { name: 'p001_02.gif' },
    ...epi1Files,
    ...ep2Files
  ];
  const planCombined = planBatchAssetMatches(combined, ep2v1);
  assert.equal(planCombined.matches.length, 39);
  assert.equal(planCombined.matches.find(m => m.panel.id === 'p001_01')?.file.name, 'ep02_p001_01.jpg');
  assert.equal(planCombined.matches.find(m => m.panel.id === 'p001_02')?.file.name, 'ep02_p001_02.jpg');
  assert.deepEqual(planCombined.skippedDerivatives.sort(), ['p001_01_clean_bg.png', 'p001_01_mask.png']);

  // Direct exact matching on generic master without episode number
  const planSample = planBatchAssetMatches([{ name: 'p001_01.png' }, { name: 'p001_02 (1).jpg' }], sample);
  assert.equal(planSample.matches.length, 2);
  assert.equal(planSample.matches.find(m => m.panel.id === 'p001_02')?.targetName, 'p001_02.png');
});

test('batch asset import: name parameter support, path sanitization, and UI integration', async () => {
  // 1. Check public/index.html input tags
  const html = await readFile(new URL('../public/index.html', import.meta.url), 'utf8');
  assert.ok(html.includes('id="batch-import-folder"'), 'batch-import-folder input must exist');
  assert.ok(html.includes('webkitdirectory'), 'webkitdirectory attribute must exist');
  assert.ok(html.includes('id="batch-import-files"'), 'batch-import-files input must exist');

  // 2. Check public/app.mjs includes batch-import-assets action
  const appJs = await readFile(new URL('../public/app.mjs', import.meta.url), 'utf8');
  assert.ok(appJs.includes('batch-import-assets'), 'batch-import-assets action must exist in app.mjs');
  assert.ok(appJs.includes('batchImportModal'), 'batchImportModal function must exist');
  assert.ok(appJs.includes('planBatchAssetMatches'), 'batch import must use planBatchAssetMatches');
  assert.ok(appJs.includes('_clean_bg'), 'derivatives like _clean_bg must be excluded');
  assert.ok(appJs.includes('id="batch-status"'), 'batch import modal must render inline status feedback');

  // 3. Test server API /api/asset with name parameter
  const project = await mkdtemp(join(tmpdir(), 'manga-batch-asset-'));
  const port = 28000 + Math.floor(Math.random() * 10000);
  const base = `http://127.0.0.1:${port}`;
  const child = spawn(process.execPath, ['server/index.mjs'], {
    env: { ...process.env, PORT: String(port), MANGA_PROJECT_DIR: project },
    windowsHide: true,
    stdio: ['ignore', 'pipe', 'pipe']
  });

  let output = '', error = '';
  child.stdout.on('data', b => output += b);
  child.stderr.on('data', b => error += b);

  try {
    for (let i = 0; i < 150 && !output.includes('Studio:'); i++) {
      if (child.exitCode !== null) throw new Error(error || output);
      await pause(100);
    }
    assert.ok(output.includes('Studio:'), error || output);

    const imageBytes = demoCut(sample.pages[0].panels[0]).image;

    // Normal upload with name parameter
    const res1 = await fetch(`${base}/api/asset?role=background&name=p001_01.png`, {
      method: 'POST',
      headers: { 'Content-Type': 'image/png' },
      body: imageBytes,
    });
    assert.equal(res1.ok, true);
    const asset1 = await res1.json();
    assert.equal(asset1.file, '/assets/p001_01.png');

    // Malicious or invalid name parameter -> fallback to manual_<hash>.png
    const res2 = await fetch(`${base}/api/asset?role=background&name=../../evil.png`, {
      method: 'POST',
      headers: { 'Content-Type': 'image/png' },
      body: imageBytes,
    });
    assert.equal(res2.ok, true);
    const asset2 = await res2.json();
    assert.match(asset2.file, /^\/assets\/manual_[a-f0-9]+\.png$/);
  } finally {
    child.kill();
    await new Promise(resolve => {
      if (child.exitCode !== null) resolve();
      else child.once('exit', resolve);
    });
    await rm(project, { recursive: true, force: true });
  }
});
