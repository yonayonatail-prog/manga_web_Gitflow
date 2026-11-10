import test from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { mkdtemp, rm, readFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { demoCut } from '../server/png.mjs';

const sample = JSON.parse(await readFile(new URL('../examples/master.json', import.meta.url), 'utf8'));
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));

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
  assert.ok(appJs.includes('_clean_bg'), 'derivatives like _clean_bg must be excluded');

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
