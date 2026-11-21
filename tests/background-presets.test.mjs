import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile, mkdtemp, rm, stat } from 'node:fs/promises';
import { join } from 'node:path';
import { tmpdir } from 'node:os';
import { spawnSync } from 'node:child_process';
import {
  ALL_BACKGROUND_TYPES,
  BACKGROUND_CATEGORIES,
  BACKGROUND_PALETTES,
  BACKGROUND_PRESET_META,
  CUTOUT_MODES,
  PRESET_BACKGROUND_TYPES,
  presetUsesCenterHandle,
  renderBackgroundToRGBA,
  resolveBackgroundOptions
} from '../shared/background-presets.mjs';
import { stageInput, validateMaster } from '../shared/model.mjs';
import { visualSourcePayload } from '../shared/visual-plan.mjs';
import { renderPage } from '../shared/renderer.mjs';
import { exportViewer } from '../scripts/export.mjs';

const sample = JSON.parse(await readFile(new URL('../examples/master.json', import.meta.url), 'utf8'));
const schema = JSON.parse(await readFile(new URL('../schemas/master.schema.json', import.meta.url), 'utf8'));

test('schema, model, and background-presets metadata stay synchronized across all 25 presets', () => {
  assert.equal(PRESET_BACKGROUND_TYPES.length, 25);
  const schemaEnum = schema.$defs.panel.properties.background.properties.type.enum;
  assert.deepEqual([...schemaEnum].sort(), [...ALL_BACKGROUND_TYPES].sort());

  const schemaOpts = schema.$defs.background_options.properties;
  assert.deepEqual([...schemaOpts.palette.enum].sort(), Object.keys(BACKGROUND_PALETTES).sort());
  assert.deepEqual([...schemaOpts.cutout.enum].sort(), CUTOUT_MODES.map(([id]) => id).sort());
  assert.ok(BACKGROUND_CATEGORIES.some(c => c.id === 'brush'));
  assert.ok(BACKGROUND_CATEGORIES.some(c => c.id === 'tone'));
  assert.ok(BACKGROUND_CATEGORIES.some(c => c.id === 'comic'));
});

test('validateMaster accepts all 24 preset types and options in schema 1.0 and rejects invalid options', () => {
  for (const bgType of PRESET_BACKGROUND_TYPES) {
    const doc = structuredClone(sample);
    doc.pages[0].panels[0].background = {
      type: bgType,
      options: {
        density: 0.7,
        scale: 1.2,
        angle: -15,
        invert: false,
        palette: 'warm',
        center: { x: 0.3, y: 0.5 },
        cutout: 'none',
        cutout_radius: 0.4,
        seed: 123
      }
    };
    assert.doesNotThrow(() => validateMaster(doc), `Preset ${bgType} must pass validateMaster`);
  }

  // Reject out-of-range density
  const badDensity = structuredClone(sample);
  badDensity.pages[0].panels[0].background = { type: 'zozo_drip', options: { density: 1.5 } };
  assert.throws(() => validateMaster(badDensity), /density/);

  // Reject unknown option key
  const badKey = structuredClone(sample);
  badKey.pages[0].panels[0].background = { type: 'zozo_drip', options: { unknown_key: 1 } };
  assert.throws(() => validateMaster(badKey), /未定義のキー/);

  // Reject invalid palette
  const badPal = structuredClone(sample);
  badPal.pages[0].panels[0].background = { type: 'halftone_flash', options: { palette: 'neon' } };
  assert.throws(() => validateMaster(badPal), /palette/);

  // Reject options on scene3d
  const badScene3d = structuredClone(sample);
  badScene3d.schema_version = '1.1';
  badScene3d.scene_assets = [{
    id: 'sa_1',
    source_image: { file: '/assets/src.png', sha256: 'a'.repeat(64) },
    generator: { adapter: 'mock', model_version: '1.0' },
    locked: false,
    active_rev: 1,
    revisions: [{ scene_rev: 1, artifact_sha256: 'b'.repeat(64), artifact_format: '3dgs_ply', frame_spec: 'mgf-frame-1', home_fov_y_deg: 45, norm_matrix: Array(16).fill(0) }]
  }];
  badScene3d.pages[0].panels[0].background = {
    type: 'scene3d',
    options: { density: 0.5 },
    scene: {
      asset_id: 'sa_1',
      scene_rev: 1,
      camera: { spec: 'mgf-camera-1', pos: [0, 0, 2], rotation: [0, 0, 0, 1], fov_y_deg: 45 },
      style: { id: 'mono', seed: 1 }
    }
  };
  assert.throws(() => validateMaster(badScene3d), /options/);
});

test('background options do not taint visualSourcePayload or character stage inputs', () => {
  const m1 = structuredClone(sample);
  const m2 = structuredClone(sample);
  m1.pages[0].panels[0].background = { type: 'zozo_drip', options: { density: 0.4, palette: 'mono' } };
  m2.pages[0].panels[0].background = { type: 'zozo_drip', options: { density: 0.9, palette: 'warm', invert: true } };

  const p1 = m1.pages[0].panels[0];
  const p2 = m2.pages[0].panels[0];

  assert.deepEqual(visualSourcePayload(m1, m1.pages[0], p1), visualSourcePayload(m2, m2.pages[0], p2));
  assert.deepEqual(stageInput(m1, m1.pages[0], p1, 'raw'), stageInput(m2, m2.pages[0], p2, 'raw'));
  assert.notDeepEqual(stageInput(m1, m1.pages[0], p1, 'background'), stageInput(m2, m2.pages[0], p2, 'background'));
});

test('all 24 preset backgrounds render deterministic non-degenerate RGBA pixels with palette, invert, and cutout', () => {
  const signatures = new Set();

  for (const meta of BACKGROUND_PRESET_META) {
    const out1 = renderBackgroundToRGBA({ type: meta.id }, 120, 90);
    const out2 = renderBackgroundToRGBA({ type: meta.id }, 120, 90);
    assert.equal(out1.pixels.length, 120 * 90 * 4);
    assert.deepEqual(out1.pixels, out2.pixels, `${meta.id} must be deterministic`);

    let minLum = 255, maxLum = 0, darkCount = 0;
    let hash = 2166136261;
    for (let i = 0; i < out1.pixels.length; i += 4) {
      assert.equal(out1.pixels[i + 3], 255, `${meta.id} pixel alpha must be 255`);
      const lum = Math.round((out1.pixels[i] + out1.pixels[i + 1] + out1.pixels[i + 2]) / 3);
      if (lum < minLum) minLum = lum;
      if (lum > maxLum) maxLum = lum;
      if (lum < 210) darkCount++;
      hash = Math.imul(hash ^ lum, 16777619) >>> 0;
    }

    if (meta.id !== 'white') {
      assert.ok(maxLum - minLum >= 12 || darkCount > 0, `${meta.id} should render visible pattern/shading`);
      signatures.add(`${meta.id}:${hash}`);
    }
  }
  // Distinct non-white presets produce distinct outputs
  assert.equal(signatures.size, PRESET_BACKGROUND_TYPES.length - 1);

  // Warm palette uses cream paper color (#fffbe4 -> 255,251,228)
  const warmWhite = renderBackgroundToRGBA({ type: 'white', options: { palette: 'warm' } }, 32, 32);
  assert.equal(warmWhite.pixels[0], 255);
  assert.equal(warmWhite.pixels[1], 251);
  assert.equal(warmWhite.pixels[2], 228);

  // Invert swaps paper & ink
  const normal = renderBackgroundToRGBA({ type: 'gloomy_drip', options: { invert: false } }, 96, 72);
  const inverted = renderBackgroundToRGBA({ type: 'gloomy_drip', options: { invert: true } }, 96, 72);
  const avgLum = px => {
    let sum = 0;
    for (let i = 0; i < px.length; i += 4) sum += px[i];
    return sum / (px.length / 4);
  };
  assert.ok(avgLum(normal.pixels) > 150 && avgLum(inverted.pixels) < 105, 'Invert should flip light/dark dominance');

  // Cutout radial_flash clears center pixel to paper color
  const withCutout = renderBackgroundToRGBA({
    type: 'night',
    options: { cutout: 'radial_flash', cutout_radius: 0.45, center: { x: 0.25, y: 0.5 }, palette: 'mono' }
  }, 120, 90);
  const cx = Math.floor(0.25 * 120);
  const cy = Math.floor(0.5 * 90);
  const cIdx = (cy * 120 + cx) * 4;
  assert.ok(withCutout.pixels[cIdx] >= 250 && withCutout.pixels[cIdx + 1] >= 250, 'Radial flash cutout center must be paper-white');
});

test('scripts/mock_asset.mjs generates valid PNGs for new background presets', async () => {
  const dir = await mkdtemp(join(tmpdir(), 'mgf-bg-mock-'));
  try {
    const outPng = join(dir, 'halftone.png');
    const panel = {
      id: 'p_test',
      background: { type: 'halftone_flash', options: { palette: 'warm', center: { x: 0.28, y: 0.5 } } }
    };
    const res = spawnSync(process.execPath, ['scripts/mock_asset.mjs', outPng, 'background'], {
      input: JSON.stringify(panel),
      encoding: 'utf8'
    });
    assert.equal(res.status, 0, res.stderr);
    const meta = JSON.parse(res.stdout);
    assert.equal(meta.width, 800);
    assert.equal(meta.height, 480);
    const bytes = await readFile(outPng);
    assert.deepEqual([...bytes.slice(0, 8)], [137, 80, 78, 71, 13, 10, 26, 10]);
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
});

test('renderPage attaches canvas preset background and bg-center-handle when center is adjustable', () => {
  assert.equal(presetUsesCenterHandle('halftone_flash', {}), true);
  assert.equal(presetUsesCenterHandle('eerie_lines', {}), true);
  assert.equal(presetUsesCenterHandle('zozo_drip', {}), false);
  assert.equal(presetUsesCenterHandle('zozo_drip', { cutout: 'radial_flash' }), true);

  class MockEl {
    constructor(tag) {
      this.tagName = tag.toUpperCase();
      this.children = [];
      this.attributes = new Map();
      this.style = {};
      this.listeners = new Map();
      this._className = '';
      this.classList = {
        set: new Set(),
        add: (...t) => t.forEach(x => this.classList.set.add(x)),
        remove: (...t) => t.forEach(x => this.classList.set.delete(x)),
        contains: t => this.classList.set.has(t),
        toggle: (t, f) => (f ?? !this.classList.set.has(t)) ? this.classList.set.add(t) : this.classList.set.delete(t)
      };
      this.dataset = new Proxy({}, {
        get: (_, p) => this.attributes.get('data-' + String(p).replace(/[A-Z]/g, m => '-' + m.toLowerCase())),
        set: (_, p, v) => { this.attributes.set('data-' + String(p).replace(/[A-Z]/g, m => '-' + m.toLowerCase()), String(v)); return true; }
      });
    }
    get className() { return [...this.classList.set].join(' '); }
    set className(val) { this.classList.set = new Set(String(val || '').split(/\s+/).filter(Boolean)); }
    append(...nodes) { for (const n of nodes) if (n && typeof n === 'object') this.children.push(n); }
    replaceChildren(...nodes) { this.children = []; this.append(...nodes); }
    setAttribute(k, v) { this.attributes.set(k, String(v)); }
    getAttribute(k) { return this.attributes.get(k) ?? null; }
    addEventListener(t, fn) { if (!this.listeners.has(t)) this.listeners.set(t, []); this.listeners.get(t).push(fn); }
    getBoundingClientRect() { return { left: 0, top: 0, width: 400, height: 600 }; }
    querySelectorAll(sel) {
      const out = [];
      const walk = el => {
        if ((sel.startsWith('.') && el.classList?.contains(sel.slice(1))) || el.tagName.toLowerCase() === sel.toLowerCase()) out.push(el);
        for (const c of el.children) walk(c);
      };
      walk(this);
      return out;
    }
    querySelector(sel) { return this.querySelectorAll(sel)[0] ?? null; }
    getContext() { return null; }
  }

  const prev = {
    document: globalThis.document,
    ResizeObserver: globalThis.ResizeObserver,
    requestAnimationFrame: globalThis.requestAnimationFrame,
    devicePixelRatio: globalThis.devicePixelRatio
  };
  globalThis.document = {
    createElement: t => new MockEl(t),
    createElementNS: (_, t) => new MockEl(t),
    fonts: { ready: new Promise(() => {}) }
  };
  globalThis.ResizeObserver = class { observe() {} disconnect() {} };
  globalThis.requestAnimationFrame = () => 1;
  globalThis.devicePixelRatio = 1;

  try {
    const doc = structuredClone(sample);
    doc.pages[0].panels[0].background = {
      type: 'halftone_flash',
      options: { palette: 'warm', center: { x: 0.28, y: 0.5 } }
    };
    const host = new MockEl('div');
    const res = renderPage(host, doc, doc.pages[0], { panels: {} }, {
      onBackgroundCenterMove: () => {}
    });
    const bgCanvas = res.element.querySelector('.panel-preset-bg');
    const centerHandle = res.element.querySelector('.bg-center-handle');
    assert.ok(bgCanvas, 'Must create .panel-preset-bg canvas for new background preset');
    assert.ok(centerHandle, 'Must attach .bg-center-handle when preset supports center adjustment');
    assert.equal(centerHandle.style.left, '28%');
    assert.equal(centerHandle.style.top, '50%');
    res.destroy();
  } finally {
    globalThis.document = prev.document;
    globalThis.ResizeObserver = prev.ResizeObserver;
    globalThis.requestAnimationFrame = prev.requestAnimationFrame;
    globalThis.devicePixelRatio = prev.devicePixelRatio;
  }
});

test('exportViewer copies background-presets.mjs into standalone viewer output', async () => {
  const out = await mkdtemp(join(tmpdir(), 'mgf-export-bg-'));
  try {
    await exportViewer(sample, { panels: {} }, join(out, 'missing-assets'), out);
    const s = await stat(join(out, 'background-presets.mjs'));
    assert.ok(s.size > 0);
  } finally {
    await rm(out, { recursive: true, force: true });
  }
});

test('Studio app.mjs and styles.css wire preset picker UI and background options controls', async () => {
  const [appJs, stylesCss, mangaCss] = await Promise.all([
    readFile(new URL('../public/app.mjs', import.meta.url), 'utf8'),
    readFile(new URL('../public/styles.css', import.meta.url), 'utf8'),
    readFile(new URL('../public/manga.css', import.meta.url), 'utf8')
  ]);
  assert.ok(appJs.includes('backgroundPresetPickerHTML'));
  assert.ok(appJs.includes('backgroundOptionsHTML'));
  assert.ok(appJs.includes('data-bg-preset-pick'));
  assert.ok(appJs.includes('data-bg-category'));
  assert.ok(appJs.includes('data-bg-opt'));
  assert.ok(appJs.includes('onBackgroundCenterMove'));
  assert.match(stylesCss, /\.bg-preset-grid\s*\{/);
  assert.match(stylesCss, /\.bg-options-box\s*\{/);
  assert.match(mangaCss, /\.bg-center-handle\s*\{/);
});

test('flash_only, cutout="flash", and cutout_scale work independently from background scale and survive image background', () => {
  const doc = structuredClone(sample);
  doc.pages[0].panels[0].background = {
    type: 'image',
    file: '/assets/bg_test.png',
    options: {
      cutout: 'flash',
      cutout_radius: 0.42,
      cutout_scale: 1.8,
      center: { x: 0.3, y: 0.5 },
      seed: 301
    }
  };
  assert.doesNotThrow(() => validateMaster(doc));
  assert.equal(presetUsesCenterHandle('image', doc.pages[0].panels[0].background.options), true);

  const badCutoutScale = structuredClone(doc);
  badCutoutScale.pages[0].panels[0].background.options.cutout_scale = 10;
  assert.throws(() => validateMaster(badCutoutScale), /cutout_scale/);

  // halftone_flash: changing cutout_scale alone alters rendered output without changing halftone dot scale
  const hfBase = renderBackgroundToRGBA({ type: 'halftone_flash', options: { scale: 1.0, cutout_scale: 0.5 } }, 120, 90);
  const hfDenseRays = renderBackgroundToRGBA({ type: 'halftone_flash', options: { scale: 1.0, cutout_scale: 2.5 } }, 120, 90);
  assert.notDeepEqual(hfBase.pixels, hfDenseRays.pixels);

  // flash_only: renders cleanly without halftone dots and responds to cutout_scale
  const foBase = renderBackgroundToRGBA({ type: 'flash_only', options: { cutout_scale: 0.5 } }, 120, 90);
  const foDense = renderBackgroundToRGBA({ type: 'flash_only', options: { cutout_scale: 2.5 } }, 120, 90);
  assert.notDeepEqual(foBase.pixels, foDense.pixels);
  assert.notDeepEqual(foBase.pixels, hfBase.pixels);

  // white background + cutout: 'flash' matches flash_only when options match
  const wFlash = renderBackgroundToRGBA({ type: 'white', options: { cutout: 'flash', cutout_radius: 0.38, cutout_scale: 1.0, center: { x: 0.28, y: 0.5 }, seed: 301 } }, 120, 90);
  const foDefault = renderBackgroundToRGBA({ type: 'flash_only' }, 120, 90);
  assert.deepEqual(wFlash.pixels, foDefault.pixels);
});
