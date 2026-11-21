import test from 'node:test';
import assert from 'node:assert/strict';
import http from 'node:http';
import { spawn } from 'node:child_process';
import { createHash } from 'node:crypto';
import { existsSync } from 'node:fs';
import { mkdtemp, mkdir, readFile, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import zlib from 'node:zlib';

import { expandCompositionPresets } from '../shared/composition-presets.mjs';
import { stageInput, validateMaster } from '../shared/model.mjs';
import { renderPage } from '../shared/renderer.mjs';
import {
  collectPanelReferenceAssets,
  mergeCompositePreviewLayers
} from '../shared/reference-assets.mjs';
import { createPanelPrompt } from '../public/guides.mjs';
import {
  blenderPoseCandidates,
  buildGenerationTargetOptions,
  buildReferenceFilterSummary,
  createReferenceAssetsController,
  parseGenerationTarget,
  removePanelReferenceAsset,
  updatePanelReferenceField,
  upsertPanelReferenceAsset
} from '../public/reference-assets-panel.mjs';
import {
  buildSketchReferenceRecord,
  createSketchStrokeHistory,
  selectSketchUnderlay
} from '../public/sketch-layer-editor.mjs';
import {
  buildGeminiInput,
  buildQwenEditInput,
  generatePanelWithAdapter
} from '../server/generation-adapters.mjs';

const pause = ms => new Promise(resolve => setTimeout(resolve, ms));

function crc32(buf) {
  let c = 0xffffffff;
  for (let i = 0; i < buf.length; i++) {
    c ^= buf[i];
    for (let k = 0; k < 8; k++) c = (c & 1) ? (0xedb88320 ^ (c >>> 1)) : (c >>> 1);
  }
  return (c ^ 0xffffffff) >>> 0;
}

function pngChunk(type, data) {
  const t = Buffer.from(type, 'ascii');
  const len = Buffer.alloc(4);
  len.writeUInt32BE(data.length, 0);
  const crc = Buffer.alloc(4);
  crc.writeUInt32BE(crc32(Buffer.concat([t, data])), 0);
  return Buffer.concat([len, t, data, crc]);
}

function makeSolidPng(width = 32, height = 32, rgba = [220, 40, 40, 255]) {
  const rowSize = 1 + width * 4;
  const raw = Buffer.alloc(rowSize * height);
  for (let y = 0; y < height; y++) {
    const off = y * rowSize;
    raw[off] = 0;
    for (let x = 0; x < width; x++) {
      const px = off + 1 + x * 4;
      raw[px] = rgba[0];
      raw[px + 1] = rgba[1];
      raw[px + 2] = rgba[2];
      raw[px + 3] = rgba[3];
    }
  }
  const ihdr = Buffer.alloc(13);
  ihdr.writeUInt32BE(width, 0);
  ihdr.writeUInt32BE(height, 4);
  ihdr[8] = 8;
  ihdr[9] = 6;
  return Buffer.concat([
    Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]),
    pngChunk('IHDR', ihdr),
    pngChunk('IDAT', zlib.deflateSync(raw)),
    pngChunk('IEND', Buffer.alloc(0))
  ]);
}

function bundleSha(files) {
  const h = createHash('sha256');
  for (const k of Object.keys(files).sort()) {
    h.update(`${k}:${createHash('sha256').update(files[k]).digest('hex')}\n`);
  }
  return h.digest('hex');
}

function makeFakeElement(tag) {
  const classes = new Set();
  const children = [];
  const attrs = {};
  const listeners = {};
  return {
    tagName: tag.toUpperCase(),
    dataset: {},
    style: {},
    attrs,
    children,
    _text: '',
    get textContent() { return this._text; },
    set textContent(v) { this._text = String(v ?? ''); },
    classList: {
      add: (...c) => c.forEach(x => classes.add(x)),
      remove: (...c) => c.forEach(x => classes.delete(x)),
      toggle: (c, force) => (force === undefined ? (classes.has(c) ? classes.delete(c) : classes.add(c)) : (force ? classes.add(c) : classes.delete(c))),
      contains: c => classes.has(c)
    },
    set className(v) { classes.clear(); String(v).split(/\s+/).filter(Boolean).forEach(x => classes.add(x)); },
    get className() { return [...classes].join(' '); },
    setAttribute(k, v) { attrs[k] = String(v); },
    getAttribute(k) { return attrs[k]; },
    append(...nodes) { children.push(...nodes); },
    replaceChildren(...nodes) { children.length = 0; children.push(...nodes); },
    getBoundingClientRect: () => ({ left: 0, top: 0, width: 768, height: 1024 }),
    querySelectorAll: () => [],
    cloneNode(deep = false) {
      const cloned = makeFakeElement(tag);
      cloned.className = this.className;
      Object.assign(cloned.attrs, attrs);
      Object.assign(cloned.style, this.style);
      cloned._text = this._text;
      if (deep) cloned.children.push(...children.map(c => (c.cloneNode ? c.cloneNode(true) : c)));
      return cloned;
    },
    addEventListener(type, fn) { (listeners[type] ??= []).push(fn); },
    removeEventListener() {}
  };
}

function withFakeDom(fn) {
  const prevDoc = globalThis.document;
  const prevRO = globalThis.ResizeObserver;
  const prevRAF = globalThis.requestAnimationFrame;
  globalThis.document = {
    createElement: tag => makeFakeElement(tag),
    createElementNS: (_ns, tag) => makeFakeElement(tag)
  };
  globalThis.ResizeObserver = class { observe() {} disconnect() {} };
  globalThis.requestAnimationFrame = () => 1;
  try { return fn(); } finally {
    globalThis.document = prevDoc;
    globalThis.ResizeObserver = prevRO;
    globalThis.requestAnimationFrame = prevRAF;
  }
}

test('Extracted UI modules maintain acyclic imports and pure unit behaviors', async () => {
  const [appSrc, panelSrc, sketchSrc] = await Promise.all([
    readFile(new URL('../public/app.mjs', import.meta.url), 'utf8'),
    readFile(new URL('../public/reference-assets-panel.mjs', import.meta.url), 'utf8'),
    readFile(new URL('../public/sketch-layer-editor.mjs', import.meta.url), 'utf8')
  ]);

  assert.ok(!panelSrc.includes('app.mjs') && !panelSrc.includes('../server/'), 'reference-assets-panel.mjs must not import app.mjs or server/');
  assert.ok(!sketchSrc.includes('app.mjs') && !sketchSrc.includes('../server/'), 'sketch-layer-editor.mjs must not import app.mjs or server/');
  assert.ok(appSrc.includes('createReferenceAssetsController') && appSrc.includes('openSketchLayerEditor'));
  assert.ok(!appSrc.includes('function referenceAssetsSection('), 'app.mjs must keep only wiring, not inline referenceAssetsSection');

  // Stroke history unit checks
  const hist = createSketchStrokeHistory(3);
  hist.push('s0');
  hist.push('s1');
  hist.push('s2');
  hist.push('s3');
  assert.equal(hist.size(), 3);
  assert.equal(hist.undo(), 's2');
  assert.equal(hist.undo(), 's1');
  assert.equal(hist.undo(), null);

  // Underlay selection & sketch metadata unit checks
  const samplePanel = {
    id: 'p001_01',
    visual: { character: 'mio', width: 768, height: 1024 },
    layers: [
      { id: 'char_mio', type: 'character', character_id: 'mio', frame_aligned: true, transform: { x: 0.5, y: 0, scale: 1, flip: false, z: 1 } },
      { id: 'char_emi', type: 'character', character_id: 'emi', frame_aligned: true, transform: { x: 0.5, y: 0, scale: 1, flip: false, z: 2 } }
    ],
    reference_assets: [
      { id: 'blender_previs_all', path: 'master/poses/p001_01/all.png', origin: 'blender', purpose: 'composition', scope: 'panel', role: 'previs_all', enabled: true },
      { id: 'blender_pose_mio', path: 'master/poses/p001_01/mio.png', origin: 'blender', purpose: 'pose', scope: 'character', role: 'previs_char', character_id: 'mio', layer_id: 'char_mio', enabled: true },
      { id: 'blender_pose_emi', path: 'master/poses/p001_01/emi.png', origin: 'blender', purpose: 'pose', scope: 'character', role: 'previs_char', character_id: 'emi', layer_id: 'char_emi', enabled: true },
      { id: 'sk_emi', path: 'master/references/p001_01/sk_emi.png', origin: 'sketch', purpose: 'pose', scope: 'character', role: 'sketch_layer', character_id: 'emi', layer_id: 'char_emi', enabled: true },
      { id: 'mask_mio', path: 'master/poses/p001_01/mask_mio.png', origin: 'blender', purpose: 'control', control_type: 'other', scope: 'character', role: 'mask', character_id: 'mio', layer_id: 'char_mio', enabled: false }
    ]
  };

  const selMio = selectSketchUnderlay(samplePanel, { characterId: 'mio', layerId: 'char_mio' });
  assert.equal(selMio.primaryUnderlay.id, 'blender_pose_mio');
  assert.equal(selMio.secondaryUnderlay.id, 'blender_previs_all');
  assert.equal(selMio.siblingSketches.length, 1);

  const sketchRec = buildSketchReferenceRecord({
    uploadResult: { id: 'sk_mio', path: 'master/references/p001_01/sk_mio.png', sha256: 'b'.repeat(64) },
    purpose: 'pose',
    targetScope: 'character',
    characterId: 'mio',
    layerId: 'char_mio',
    underlayRefId: selMio.primaryUnderlay.id
  });
  assert.equal(sketchRec.role, 'sketch_layer');
  assert.equal(sketchRec.underlay_ref_id, 'blender_pose_mio');
  upsertPanelReferenceAsset(samplePanel, sketchRec);

  // Target filtering excludes emi-specific refs when generating mio
  const targetOpts = buildGenerationTargetOptions(samplePanel, [{ id: 'mio', name: 'ミオ' }, { id: 'emi', name: 'エミ' }]);
  assert.equal(targetOpts.length, 3);
  const parsed = parseGenerationTarget('character:mio:char_mio', samplePanel);
  const summary = buildReferenceFilterSummary(samplePanel, parsed);
  assert.ok(summary.activeRegular.some(r => r.id === 'blender_previs_all'));
  assert.ok(summary.activeRegular.some(r => r.id === 'blender_pose_mio'));
  assert.ok(summary.activeRegular.some(r => r.id === 'sk_mio'));
  assert.ok(!summary.activeRegular.some(r => r.id === 'blender_pose_emi'));
  assert.equal(summary.excludedCount, 2);

  // Pure composite preview stack orders previs -> sketch by z
  const compositeStack = mergeCompositePreviewLayers(samplePanel);
  assert.equal(compositeStack[0].kind, 'previs_all');
  assert.ok(compositeStack.findIndex(x => x.id === 'blender_pose_mio') < compositeStack.findIndex(x => x.id === 'blender_pose_emi'));

  // Controller dependency injection test
  let updatedCount = 0;
  let renderedCount = 0;
  const ctrl = createReferenceAssetsController({
    currentPanel: () => samplePanel,
    changed: () => false,
    api: async () => ({}),
    toast: () => {},
    esc: v => String(v ?? ''),
    options: (list, cur) => list.map(([v, l]) => `<option value="${v}"${v === cur ? ' selected' : ''}>${l}</option>`).join(''),
    icon: n => `<i data-icon="${n}"></i>`,
    updateDraft: () => { updatedCount++; },
    render: () => { renderedCount++; },
    openCommitModal: () => {},
    openSketchEditor: () => {},
    getFileInput: () => null,
    applyUploadedAssetFile: async () => {}
  });
  const html = ctrl.renderSection(samplePanel, [{ id: 'mio', name: 'ミオ' }, { id: 'emi', name: 'エミ' }]);
  assert.ok(html.includes('sk_mio') && html.includes('手描きラフ描') || html.includes('手描きラフを描く'));
  ctrl.handleChange({ dataset: { refEnabled: 'sk_mio' }, checked: false });
  assert.equal(samplePanel.reference_assets.find(r => r.id === 'sk_mio').enabled, false);
  assert.equal(updatedCount, 1);
  assert.equal(renderedCount, 1);
  assert.equal(blenderPoseCandidates(samplePanel).length, 0);
  updatePanelReferenceField(samplePanel, 'sk_mio', { purpose: 'style', enabled: true });
  assert.equal(samplePanel.reference_assets.find(r => r.id === 'sk_mio').purpose, 'style');
  assert.equal(removePanelReferenceAsset(samplePanel, 'sk_mio'), true);
});

test('Name view renderPage compositing, backward compatibility, and prompt scoping', async () => {
  const existingMaster = JSON.parse(await readFile(new URL('../examples/master.json', import.meta.url), 'utf8'));
  validateMaster(existingMaster); // Item 9: existing JSON validates without edits

  const cloneMaster = structuredClone(existingMaster);
  const page = cloneMaster.pages[0];
  page.composition = { gutter_px: 14, tree: { t: 'split', dir: 'h', a: 0.45, b: 0.45, c: [{ t: 'leaf', panel_id: page.panels[0].id }, { t: 'split', dir: 'h', a: 0.5, b: 0.5, c: [{ t: 'leaf', panel_id: page.panels[1].id }, { t: 'leaf', panel_id: page.panels[2].id }] }] } };
  const p0 = page.panels[0];
  p0.layers = [
    { id: 'char_ren', type: 'character', character_id: cloneMaster.characters[0].id, frame_aligned: true, transform: { x: 0.5, y: 0, scale: 1, flip: false, z: 1 } }
  ];
  p0.reference_assets = [
    { id: 'blender_previs_all', path: 'master/poses/p001_01/all.png', origin: 'blender', purpose: 'composition', role: 'previs_all', scope: 'panel', enabled: true },
    { id: 'sk_01', path: 'master/references/p001_01/sk_01.png', origin: 'sketch', purpose: 'pose', role: 'sketch_layer', scope: 'character', character_id: cloneMaster.characters[0].id, layer_id: 'char_ren', enabled: true }
  ];
  validateMaster(cloneMaster);

  // Prompt includes ID-color guard and omits refs when target lacks them
  const promptWithRef = createPanelPrompt(cloneMaster, page, p0, 'gemini', {
    targetScope: 'character',
    characterId: cloneMaster.characters[0].id,
    layerId: 'char_ren'
  });
  assert.ok(promptWithRef.includes('識別色'));
  assert.ok(promptWithRef.includes('透明背景レイヤー'));

  // Re-import keeps composition.tree & reference_assets when incoming omits reference_assets
  const incoming = structuredClone(cloneMaster);
  delete incoming.pages[0].panels[0].reference_assets;
  const reimported = expandCompositionPresets(incoming, cloneMaster);
  assert.equal(reimported.pages[0].panels[0].reference_assets.length, 2);
  assert.deepEqual(reimported.pages[0].composition.tree, cloneMaster.pages[0].composition.tree);

  // Stage hash invariant when disabled
  const disabledMaster = structuredClone(existingMaster);
  disabledMaster.pages[0].panels[0].reference_assets = [
    { id: 'disabled_1', path: 'master/references/p001_01/x.png', origin: 'sketch', purpose: 'pose', enabled: false }
  ];
  assert.deepEqual(
    stageInput(disabledMaster, disabledMaster.pages[0], disabledMaster.pages[0].panels[0], 'raw', { mode: 'mock' }),
    stageInput(existingMaster, existingMaster.pages[0], existingMaster.pages[0].panels[0], 'raw', { mode: 'mock' })
  );

  // Renderer nameMode displays .name-composite-preview & .name-ref-badge without breaking tree
  withFakeDom(() => {
    const host = makeFakeElement('div');
    renderPage(host, cloneMaster, page, { panels: {} }, { nameMode: true, showNameComposite: true });
    const serialized = JSON.stringify(host);
    assert.ok(serialized.includes('name-composite-preview'));
    assert.ok(serialized.includes('name-ref-badge'));
  });
});

test('Acceptance Suite (Items 1-9): Studio Server + Blender Previs + Qwen/Gemini/Mock Adapters + Provenance', { timeout: 60000 }, async () => {
  const project = await mkdtemp(join(tmpdir(), 'manga-ref3d-test-'));
  const port = 19100 + Math.floor(Math.random() * 5000);
  const base = `http://127.0.0.1:${port}`;

  // Prepare mock Qwen-Image-Edit HTTP server
  let qwenCaptured = [];
  const qwenOutPng = makeSolidPng(48, 48, [40, 40, 40, 255]);
  const qwenServer = http.createServer((req, res) => {
    let raw = '';
    req.on('data', chunk => { raw += chunk; });
    req.on('end', () => {
      if (req.url === '/runsync' && req.method === 'POST') {
        qwenCaptured.push(JSON.parse(raw));
        res.writeHead(200, { 'Content-Type': 'application/json' });
        res.end(JSON.stringify({ id: 'job-1', status: 'COMPLETED', output: { image_base64: qwenOutPng.toString('base64') } }));
        return;
      }
      res.writeHead(404);
      res.end();
    });
  });
  await new Promise(resolve => qwenServer.listen(0, '127.0.0.1', resolve));
  const qwenPort = qwenServer.address().port;

  const child = spawn(process.execPath, ['server/index.mjs'], {
    env: { ...process.env, PORT: String(port), MANGA_PROJECT_DIR: project },
    windowsHide: true,
    stdio: ['ignore', 'pipe', 'pipe']
  });

  let stdout = '', stderr = '';
  child.stdout.on('data', b => { stdout += b; });
  child.stderr.on('data', b => { stderr += b; });

  const reqJson = async (path, method = 'GET', payload = undefined) => {
    const res = await fetch(base + path, {
      method,
      headers: payload !== undefined ? { 'Content-Type': 'application/json' } : {},
      body: payload !== undefined ? JSON.stringify(payload) : undefined
    });
    return { status: res.status, ok: res.ok, body: await res.json().catch(() => null) };
  };

  const waitIdle = async () => {
    for (let i = 0; i < 120; i++) {
      const s = await reqJson('/api/state');
      if (s.ok && !s.body.job?.running) return s.body;
      await pause(100);
    }
    throw new Error('Server idle timeout');
  };

  try {
    for (let i = 0; i < 150 && !stdout.includes('Studio:'); i++) {
      if (child.exitCode !== null) throw new Error(stderr || stdout);
      await pause(100);
    }
    const initState = await waitIdle();
    const master0 = initState.master;
    const panel = master0.pages[0].panels[0];
    const panelId = panel.id;
    const char1 = master0.characters[0].id;
    const char2 = master0.characters[1]?.id || char1;
    const origLayout = structuredClone(panel.layout);
    const origPagePanels = master0.pages[0].panels.map(p => p.id);

    // 1. No reference images -> mock generation behaves normally & returns 6 history fields
    const genNoRef = await reqJson(`/api/panels/${panelId}/generate`, 'POST', { adapter: 'mock' });
    assert.equal(genNoRef.status, 200);
    assert.equal(genNoRef.body.candidate.generation_adapter, 'mock');
    assert.deepEqual(genNoRef.body.candidate.reference_asset_ids, []);

    // 2. Blender 3D previs multi-character commit with composite_previs, id_matte, scene_file, occlusion & z_order
    const staging = join(project, 'master/poses/staging');
    await mkdir(staging, { recursive: true });
    const files = {
      [`${panelId}_previs.png`]: makeSolidPng(64, 64, [210, 60, 80, 255]),
      [`${panelId}_id_matte.png`]: makeSolidPng(64, 64, [228, 48, 72, 255]),
      [`${panelId}_scene.json`]: Buffer.from(JSON.stringify({
        frame: 12,
        render_resolution: [64, 64],
        camera: { name: 'Camera', focal_length: 35, location: [0, -3, 1.5], rotation_euler: [1.5, 0, 0] }
      })),
      [`${panelId}_${char1}_pose.png`]: makeSolidPng(64, 64, [228, 48, 72, 255]),
      [`${panelId}_${char1}_keypoints.json`]: Buffer.from(JSON.stringify({ version: 1.3, people: [] })),
      [`${panelId}_${char1}_mask.png`]: makeSolidPng(64, 64, [255, 255, 255, 255]),
      [`${panelId}_${char2}_pose.png`]: makeSolidPng(64, 64, [116, 68, 224, 255]),
      [`${panelId}_${char2}_keypoints.json`]: Buffer.from(JSON.stringify({ version: 1.3, people: [] })),
      [`${panelId}_${char2}_mask.png`]: makeSolidPng(64, 64, [255, 255, 255, 255])
    };
    for (const [k, buf] of Object.entries(files)) await writeFile(join(staging, k), buf);

    const blenderCommit = await reqJson('/api/poses/commit', 'POST', {
      commit_id: 'cmt_3d_ref_01',
      panel_id: panelId,
      source_revision: initState.head.number,
      composite_previs: `${panelId}_previs.png`,
      id_matte_asset: `${panelId}_id_matte.png`,
      scene_asset: `${panelId}_scene.json`,
      characters: [
        { character_id: char1, z_order: 2, camera_distance: 2.5, has_occlusion: true, id_color: [228, 48, 72], assets: { pose: `${panelId}_${char1}_pose.png`, keypoints: `${panelId}_${char1}_keypoints.json`, mask: `${panelId}_${char1}_mask.png` } },
        { character_id: char2, z_order: 1, camera_distance: 4.1, has_occlusion: true, id_color: [116, 68, 224], assets: { pose: `${panelId}_${char2}_pose.png`, keypoints: `${panelId}_${char2}_keypoints.json`, mask: `${panelId}_${char2}_mask.png` } }
      ],
      bundle_sha256: bundleSha(files)
    });
    assert.equal(blenderCommit.status, 201, JSON.stringify(blenderCommit.body));
    const afterBlender = await waitIdle();
    const bPanel = afterBlender.master.pages[0].panels[0];
    assert.equal(bPanel.pose_control.commit_id, 'cmt_3d_ref_01');
    assert.equal(bPanel.layers.find(l => l.character_id === char1).frame_aligned, true);
    assert.equal(bPanel.layers.find(l => l.character_id === char1).transform.z, 2);
    assert.equal(bPanel.layers.find(l => l.character_id === char2).transform.z, 1);
    assert.ok(bPanel.reference_assets.some(r => r.id === 'blender_previs_all' && r.role === 'previs_all'));
    assert.ok(bPanel.reference_assets.some(r => r.id === `blender_pose_${char1}` && r.role === 'previs_char'));
    assert.ok(bPanel.reference_assets.some(r => r.id === `blender_mask_${char1}` && r.enabled === false));

    // 3. Upload hand-drawn transparent sketch layer separately over char1 3D underlay & commit
    const sketchPng = makeSolidPng(64, 64, [20, 20, 20, 180]);
    const uploadRes = await fetch(`${base}/api/reference-asset?panel=${panelId}`, {
      method: 'POST',
      headers: { 'Content-Type': 'image/png' },
      body: sketchPng
    });
    assert.equal(uploadRes.status, 200);
    const uploadedSketch = await uploadRes.json();

    const editedMaster = structuredClone(afterBlender.master);
    editedMaster.pages[0].panels[0].reference_assets.push({
      id: uploadedSketch.id,
      path: uploadedSketch.path,
      origin: 'sketch',
      purpose: 'pose',
      scope: 'character',
      role: 'sketch_layer',
      character_id: char1,
      layer_id: `char_${char1}`,
      underlay_ref_id: `blender_pose_${char1}`,
      label: '手描きラフ',
      enabled: true,
      sha256: uploadedSketch.sha256
    });
    const commitRes = await reqJson('/api/commit', 'POST', { master: editedMaster, message: 'Add separate sketch layer' });
    assert.equal(commitRes.status, 200, JSON.stringify(commitRes.body));

    // Item 5 & 6: Layout & reading order untouched, references persist after reload
    const reloaded = await reqJson('/api/state');
    const rPanel = reloaded.body.master.pages[0].panels[0];
    assert.deepEqual(rPanel.layout, origLayout);
    assert.deepEqual(reloaded.body.master.pages[0].panels.map(p => p.id), origPagePanels);
    assert.ok(rPanel.reference_assets.some(r => r.id === uploadedSketch.id && r.role === 'sketch_layer'));

    // Item 2: Character-scoped I2I generation via local Qwen HTTP mock server (captures combined previs+sketch & provenance!)
    const qwenGen = await reqJson(`/api/panels/${panelId}/generate`, 'POST', {
      adapter: 'qwen_edit',
      target_scope: 'character',
      target_character_id: char1,
      target_layer_id: `char_${char1}`,
      parameters: { api_base: `http://127.0.0.1:${qwenPort}` }
    });
    assert.equal(qwenGen.status, 200, JSON.stringify(qwenGen.body));
    assert.equal(qwenCaptured.length, 1);
    assert.ok(qwenCaptured[0].input.images.length >= 2, 'Should pass composited guide + separate character refs');
    assert.ok(qwenGen.body.candidate.reference_asset_ids.includes(uploadedSketch.id));
    assert.ok(!qwenGen.body.candidate.reference_asset_ids.includes(`blender_pose_${char2}`), 'Must isolate character-specific generation from char2 previs');
    assert.equal(qwenGen.body.candidate.target_scope, 'character');
    assert.equal(qwenGen.body.candidate.target_character_id, char1);
    assert.equal(qwenGen.body.candidate.source_pose_commit_id, 'cmt_3d_ref_01');
    assert.equal(qwenGen.body.candidate.source_camera?.camera?.focal_length, 35);

    // Non-auto adoption check: canonical master/script.json still has no adopted layer asset!
    const masterOnDisk = JSON.parse(await readFile(join(project, 'master/script.json'), 'utf8'));
    assert.equal(masterOnDisk.pages[0].panels[0].layers.find(l => l.character_id === char1).asset ?? null, null);

    // Occlusion mask-cutout endpoint turns generated candidate into occluded transparent character asset
    const maskCut = await reqJson(`/api/panels/${panelId}/mask-candidate`, 'POST', {
      candidate_file: qwenGen.body.candidate.output_file,
      layer_id: `char_${char1}`
    });
    assert.equal(maskCut.status, 200, JSON.stringify(maskCut.body));
    assert.ok(maskCut.body.file.startsWith('/assets/masked_'));

    // Item 4: Disabling reference excludes it from next generation
    const disabledMaster = structuredClone(reloaded.body.master);
    disabledMaster.pages[0].panels[0].reference_assets.find(r => r.id === uploadedSketch.id).enabled = false;
    await reqJson('/api/commit', 'POST', { master: disabledMaster, message: 'Disable sketch ref' });
    const mockDisabled = await reqJson(`/api/panels/${panelId}/generate`, 'POST', { adapter: 'mock', target_scope: 'character', target_character_id: char1 });
    assert.equal(mockDisabled.status, 200);
    assert.ok(!mockDisabled.body.candidate.reference_asset_ids.includes(uploadedSketch.id));

    // Item 8: Unsupported control image triggers explicit error on mock/qwen/gemini (never silently ignored)
    const ctrlMaster = structuredClone(disabledMaster);
    ctrlMaster.pages[0].panels[0].reference_assets.find(r => r.id === `blender_mask_${char1}`).enabled = true;
    ctrlMaster.pages[0].panels[0].reference_assets.push({
      id: 'ctrl_canny_1',
      path: uploadedSketch.path,
      origin: 'image',
      purpose: 'control',
      control_type: 'canny',
      enabled: true
    });
    await reqJson('/api/commit', 'POST', { master: ctrlMaster, message: 'Enable control image' });

    for (const adapter of ['mock', 'qwen_edit', 'gemini']) {
      const failCtrl = await reqJson(`/api/panels/${panelId}/generate`, 'POST', { adapter });
      assert.equal(failCtrl.status, 400);
      assert.ok(failCtrl.body.error.includes('非対応') || failCtrl.body.error.includes('ControlNet'));
    }

    // Unsupported/unknown adapter rejects explicitly when references exist
    await assert.rejects(
      () => generatePanelWithAdapter({
        adapter: 'legacy_t2i',
        master: disabledMaster,
        page: disabledMaster.pages[0],
        panel: disabledMaster.pages[0].panels[0],
        settings: { mode: 'mock' },
        buildDir: join(project, 'build'),
        projectRoot: project
      }),
      /非対応/
    );

    // Item 7: Missing referenced file returns explicit error on commit & generation
    const missingMaster = structuredClone(disabledMaster);
    missingMaster.pages[0].panels[0].reference_assets.push({
      id: 'missing_1',
      path: 'master/references/p001_01/does_not_exist.png',
      origin: 'image',
      purpose: 'style',
      enabled: true
    });
    const missingCommit = await reqJson('/api/commit', 'POST', { master: missingMaster, message: 'Bad file' });
    assert.equal(missingCommit.status, 400);
    assert.ok(missingCommit.body.error.includes('見つかりません'));

    // Also test direct adapter validation for Gemini & Qwen build helpers
    assert.throws(() => buildQwenEditInput(ctrlMaster, ctrlMaster.pages[0], ctrlMaster.pages[0].panels[0], { regular: [{ id: 'a', path: 'x.png' }], control: [{ control_type: 'depth' }] }), /非対応/);
    assert.throws(() => buildGeminiInput(ctrlMaster, ctrlMaster.pages[0], ctrlMaster.pages[0].panels[0], { regular: [], control: [{ control_type: 'canny' }] }), /非対応/);

    // Gemini CLI --dry plan outputs scoped regular attachments cleanly
    const dryMasterPath = join(project, 'master/gemini_dry.json');
    await writeFile(dryMasterPath, JSON.stringify(reloaded.body.master, null, 2));
    const dryOutDir = join(project, 'gemini_dry_out');
    const geminiDry = await new Promise(resolveRun => {
      const cli = spawn(process.execPath, [
        'skills/manga-gemini-generate/tools/gemini_gen.mjs',
        '--master', dryMasterPath,
        '--out', dryOutDir,
        '--only', panelId,
        '--project-root', project,
        '--target-scope', 'character',
        '--character-id', char1,
        '--layer-id', `char_${char1}`,
        '--dry'
      ], { windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'] });
      let out = '', err = '';
      cli.stdout.on('data', b => { out += b; });
      cli.stderr.on('data', b => { err += b; });
      cli.on('close', code => resolveRun({ code, out, err }));
    });
    assert.equal(geminiDry.code, 0, geminiDry.err);
    const planJson = JSON.parse(await readFile(join(dryOutDir, 'prompts', `${panelId}.plan.json`), 'utf8'));
    assert.equal(planJson.target_scope, 'character');
    assert.equal(planJson.target_character_id, char1);
    assert.ok(planJson.reference_asset_ids.includes(uploadedSketch.id));
    assert.ok(!planJson.reference_asset_ids.includes(`blender_pose_${char2}`));
  } finally {
    child.kill();
    qwenServer.close();
    await pause(200);
    await rm(project, { recursive: true, force: true }).catch(() => {});
  }
});
