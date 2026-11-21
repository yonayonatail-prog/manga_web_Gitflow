import test from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { mkdtemp, mkdir, readFile, rm, writeFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { demoCut } from '../server/png.mjs';

test('Studio manages workflows and trained LoRAs without editing the source', { timeout: 60_000 }, async () => {
  const project = await mkdtemp(join(tmpdir(), 'manga-comfy-studio-'));
  const dataset = join(project, 'build/characters/sample/dataset');
  const { image } = demoCut({ line: { width: 1 }, visual: { character: 'sample' } });
  const comfy = createServer((req, res) => {
    if (req.url !== '/models/loras') return res.writeHead(404).end();
    res.setHeader('Content-Type', 'application/json');
    res.end(JSON.stringify(['people/character-v1.safetensors', 'untrusted.pt']));
  }).listen(0, '127.0.0.1');
  let studio;
  try {
    await once(comfy, 'listening');
    await mkdir(dataset, { recursive: true });
    await writeFile(join(dataset, '01.png'), image);
    await writeFile(join(dataset, '01.txt'), 'sample_trigger, upper body');
    await writeFile(join(dataset, 'dataset.json'), '{"private":"metadata"}');

    const port = 42000 + Math.floor(Math.random() * 10000);
    studio = spawn(process.execPath, ['server/index.mjs'], {
      env: { ...process.env, PORT: String(port), HOST: '127.0.0.1', MANGA_PROJECT_DIR: project },
      windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'],
    });
    let output = '';
    await new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error(output)), 20_000);
      studio.on('exit', code => { clearTimeout(timer); reject(new Error(`Studio exited (${code})\n${output}`)); });
      for (const stream of [studio.stdout, studio.stderr]) stream.on('data', chunk => {
        output += chunk;
        if (output.includes(`Studio: http://127.0.0.1:${port}`)) { clearTimeout(timer); resolve(); }
      });
    });
    const base = `http://127.0.0.1:${port}`;
    async function api(path, data, status = 200) {
      const response = await fetch(base + path, data === undefined ? undefined : {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data),
      });
      const result = await response.json();
      assert.equal(response.status, status, result.error);
      return result;
    }

    let state = await api('/api/state');
    const sourceBefore = await readFile(join(project, 'master/script.json'), 'utf8');
    const head = state.head.id;
    const charId = state.master.characters[0].id;
    await api('/api/settings', { ...state.settings, comfy_url: `http://127.0.0.1:${comfy.address().port}` });
    const presets = await api('/api/comfy/workflows');
    const workflows = '/api/comfy/workflows';
    const raw = presets.local.raw;
    const assignment = { scope: 'characters', key: charId };
    assert.ok(presets.klein.raw.workflow.includes('klein4'));
    const bad = await api(workflows, { ...assignment, spec: { ...raw, bindings: { seed: '99.seed' } } }, 400);
    assert.match(bad.error, /bindings/);
    assert.match((await api(workflows, { ...assignment, spec: { ...raw, workflow: { nodes: [] } } }, 400)).error, /Export/);
    state = await api(workflows, { scope: 'workflows', key: 'raw', spec: raw });
    assert.deepEqual(state.settings.workflows.raw, raw);
    state = await api(workflows, { mode: 'comfy' });
    assert.deepEqual(state.settings.workflows.raw, raw);
    assert.equal(state.settings.mode, 'comfy');
    assert.equal(state.settings.characters?.mio, undefined);
    assert.deepEqual((await api('/api/comfy/loras')).models, ['people/character-v1.safetensors']);
    await api(workflows, { ...assignment, lora: 'missing.safetensors', strength: 0.8 }, 400);
    state = await api(workflows, { ...assignment, lora: 'people/character-v1.safetensors', strength: 0.8 });
    const graph = state.settings.characters[charId].workflow;
    const loader = graph[graph['5'].inputs.model[0]];
    assert.equal(loader.class_type, 'LoraLoaderModelOnly');
    assert.deepEqual(loader.inputs, { model: ['1', 0], lora_name: 'people/character-v1.safetensors', strength_model: 0.8 });
    assert.deepEqual(state.settings.workflows.raw, raw);
    assert.equal((await api(workflows, { ...assignment, spec: null })).settings.characters[charId], undefined);
    await writeFile(join(project, 'config/local.json'), JSON.stringify({ workflows: presets.local, characters: { [charId]: raw } }, null, 2));
    state = await api(workflows, { mode: 'comfy' });
    assert.deepEqual(state.settings.characters[charId], raw);
    assert.equal((await api('/api/state')).head.id, head);
    assert.equal(await readFile(join(project, 'master/script.json'), 'utf8'), sourceBefore);

    assert.deepEqual(await api('/api/lora/datasets'), ['sample']);
    const archive = await fetch(base + '/api/lora/dataset?id=sample');
    assert.equal(archive.status, 200);
    const bytes = Buffer.from(await archive.arrayBuffer());
    assert.equal(bytes.readUInt32LE(0), 0x04034b50);
    assert.ok(bytes.includes('dataset/001.png') && bytes.includes('dataset/001.txt'));
    assert.ok(bytes.includes('sample_trigger, upper body') && !bytes.includes('dataset.json'));
    await writeFile(join(dataset, '02.png'), image);
    assert.match((await api('/api/lora/dataset?id=sample', undefined, 400)).error, /02\.txt/);
    await api('/api/lora/dataset?id=..%2Fsample', undefined, 400);
    const notebook = await fetch(base + '/api/lora/notebook');
    assert.equal(notebook.status, 200);
    assert.equal((await notebook.json()).metadata.accelerator, 'GPU');
  } finally {
    if (studio && studio.exitCode === null && studio.signalCode === null) {
      studio.kill();
      await once(studio, 'exit');
    }
    await new Promise(resolve => comfy.close(resolve));
    await rm(project, { recursive: true, force: true });
  }
});
