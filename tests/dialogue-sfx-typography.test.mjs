import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtemp, readFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { STAGES, stableJSON, stageInput, validateMaster } from '../shared/model.mjs';
import { drawDialogue, renderPage } from '../shared/renderer.mjs';
import { analyzeSemanticDiff } from '../shared/semantic-diff.mjs';
import { exportViewer } from '../scripts/export.mjs';

const sample = JSON.parse(await readFile(new URL('../examples/master.json', import.meta.url), 'utf8'));
const masterScript = JSON.parse(await readFile(new URL('../master/script.json', import.meta.url), 'utf8'));
const schema = JSON.parse(await readFile(new URL('../schemas/master.schema.json', import.meta.url), 'utf8'));

function createTypographyMockDOM(rectForEl) {
  class ClassList {
    constructor(el) { this.el = el; this.set = new Set(); }
    syncFromString(str) { this.set = new Set(String(str || '').split(/\s+/).filter(Boolean)); }
    syncToEl() { this.el._className = [...this.set].join(' '); }
    add(...tokens) { tokens.forEach(t => this.set.add(t)); this.syncToEl(); }
    remove(...tokens) { tokens.forEach(t => this.set.delete(t)); this.syncToEl(); }
    contains(token) { return this.set.has(token); }
    toggle(token, force) {
      if (force === undefined) force = !this.set.has(token);
      if (force) this.set.add(token); else this.set.delete(token);
      this.syncToEl();
      return force;
    }
  }

  class MockElement {
    constructor(tagName) {
      this.tagName = tagName.toUpperCase();
      this.children = [];
      this.parentNode = null;
      this.attributes = new Map();
      this.style = {};
      this.listeners = new Map();
      this._className = '';
      this._textContent = '';
      this.classList = new ClassList(this);
      this.dataset = new Proxy({}, {
        get: (_, prop) => this.attributes.get('data-' + String(prop).replace(/[A-Z]/g, m => '-' + m.toLowerCase())),
        set: (_, prop, value) => {
          this.attributes.set('data-' + String(prop).replace(/[A-Z]/g, m => '-' + m.toLowerCase()), String(value));
          return true;
        }
      });
      this.ctxOps = { fonts: [], strokes: 0, fills: 0 };
    }
    get className() { return this._className; }
    set className(val) { this._className = String(val || ''); this.classList.syncFromString(this._className); }
    get textContent() { return this._textContent + this.children.map(c => c.textContent).join(''); }
    set textContent(val) { this._textContent = String(val ?? ''); this.children = []; }
    setAttribute(k, v) { if (k === 'class') this.className = v; else this.attributes.set(k, String(v)); }
    getAttribute(k) { return k === 'class' ? this.className : (this.attributes.get(k) ?? null); }
    append(...nodes) {
      for (const n of nodes) {
        if (!n) continue;
        if (typeof n === 'object') { n.parentNode = this; this.children.push(n); }
      }
    }
    replaceChildren(...nodes) { this.children = []; this.append(...nodes); }
    addEventListener(type, fn) {
      if (!this.listeners.has(type)) this.listeners.set(type, []);
      this.listeners.get(type).push(fn);
    }
    removeEventListener() {}
    matches(selector) {
      return selector.split(',').some(sel => {
        sel = sel.trim();
        if (!sel) return false;
        if (sel.startsWith('.')) return this.classList.contains(sel.slice(1));
        if (sel.startsWith('[')) {
          const [k, rawVal] = sel.slice(1, -1).split('=');
          if (!this.attributes.has(k)) return false;
          return rawVal === undefined ? true : this.attributes.get(k) === rawVal.replace(/^['"]|['"]$/g, '');
        }
        return this.tagName.toLowerCase() === sel.toLowerCase();
      });
    }
    querySelectorAll(sel) {
      const out = [];
      const walk = node => {
        for (const c of node.children) {
          if (c.matches(sel)) out.push(c);
          walk(c);
        }
      };
      walk(this);
      return out;
    }
    querySelector(sel) { return this.querySelectorAll(sel)[0] ?? null; }
    getBoundingClientRect() { return rectForEl(this); }
    setPointerCapture() {}
    getContext() {
      const ops = this.ctxOps;
      let currentFont = '';
      return {
        scale() {},
        save() {},
        translate() {},
        rotate() {},
        restore() {},
        set font(v) { currentFont = v; ops.fonts.push(v); },
        get font() { return currentFont; },
        strokeText() { ops.strokes++; },
        fillText() { ops.fills++; },
        measureText: t => {
          const m = /(\d+(?:\.\d+)?)px/.exec(currentFont);
          const px = m ? Number(m[1]) : 16;
          return { width: String(t).length * px };
        }
      };
    }
  }

  let resizeCallback = null;
  let rafQueue = [];
  const doc = {
    createElement: tag => new MockElement(tag),
    createElementNS: (_, tag) => new MockElement(tag),
    fonts: { ready: Promise.resolve() }
  };
  const prev = {
    document: globalThis.document,
    ResizeObserver: globalThis.ResizeObserver,
    requestAnimationFrame: globalThis.requestAnimationFrame,
    devicePixelRatio: globalThis.devicePixelRatio
  };
  globalThis.document = doc;
  globalThis.ResizeObserver = class {
    constructor(cb) { resizeCallback = cb; }
    observe() {}
    disconnect() { resizeCallback = null; }
  };
  globalThis.requestAnimationFrame = cb => { rafQueue.push(cb); return rafQueue.length; };
  globalThis.devicePixelRatio = 1;

  return {
    root: doc.createElement('div'),
    createCanvas: () => doc.createElement('canvas'),
    flushRAF: () => {
      const copy = [...rafQueue];
      rafQueue = [];
      copy.forEach(cb => cb());
    },
    triggerResize: () => resizeCallback?.(),
    restore: () => {
      globalThis.document = prev.document;
      globalThis.ResizeObserver = prev.ResizeObserver;
      globalThis.requestAnimationFrame = prev.requestAnimationFrame;
      globalThis.devicePixelRatio = prev.devicePixelRatio;
    }
  };
}

test('schema and validateMaster validate optional font_size and font_weight on style.text, dialogue, and sfx', () => {
  const styleTextProps = schema.properties.style.properties.text.properties;
  assert.deepEqual(styleTextProps.font_weight, { type: 'number', minimum: 100, maximum: 900 });

  const dlgProps = schema.$defs.dialogue.properties;
  assert.deepEqual(dlgProps.font_size, { type: 'number', minimum: 8, maximum: 120 });
  assert.deepEqual(dlgProps.font_weight, { type: 'number', minimum: 100, maximum: 900 });

  const sfxProps = schema.$defs.sfx.properties;
  assert.deepEqual(sfxProps.font_size, { type: 'number', minimum: 8, maximum: 240 });
  assert.deepEqual(sfxProps.font_weight, { type: 'number', minimum: 100, maximum: 900 });

  // Backward compatibility on legacy packs
  assert.doesNotThrow(() => validateMaster(sample));
  assert.doesNotThrow(() => validateMaster(masterScript));

  // Valid overrides
  const m = structuredClone(sample);
  m.style.text.font_weight = 700;
  m.pages[0].panels[0].dialogue[0].font_size = 44;
  m.pages[0].panels[0].dialogue[0].font_weight = 900;
  m.pages[0].panels[0].sfx = [
    { id: 'sfx_boom', text: 'ドン！', image: null, x: 0.1, y: 0.2, w: 0.3, h: 0.2, rotation: -12, font_family: 'rock', font_size: 140, font_weight: 400 }
  ];
  assert.doesNotThrow(() => validateMaster(m));

  // Boundary violations
  const badGlobalWeight = structuredClone(m);
  badGlobalWeight.style.text.font_weight = 50;
  assert.throws(() => validateMaster(badGlobalWeight), /文字の太さ/);

  const badDlgSize = structuredClone(m);
  badDlgSize.pages[0].panels[0].dialogue[0].font_size = 150;
  assert.throws(() => validateMaster(badDlgSize), /台詞の文字サイズ/);

  const badDlgWeight = structuredClone(m);
  badDlgWeight.pages[0].panels[0].dialogue[0].font_weight = 950;
  assert.throws(() => validateMaster(badDlgWeight), /台詞の文字の太さ/);

  const badSfxSize = structuredClone(m);
  badSfxSize.pages[0].panels[0].sfx[0].font_size = 300;
  assert.throws(() => validateMaster(badSfxSize), /効果音の文字サイズ/);

  const badSfxWeight = structuredClone(m);
  badSfxWeight.pages[0].panels[0].sfx[0].font_weight = 90;
  assert.throws(() => validateMaster(badSfxWeight), /効果音の文字の太さ/);
});

test('dialogue/sfx font_size and font_weight only invalidate text stage and keep image stages untouched', () => {
  const base = structuredClone(sample);
  base.pages[0].panels[0].sfx = [
    { id: 'sfx_01', text: 'ドン', image: null, x: 0.1, y: 0.2, w: 0.3, h: 0.2, rotation: 0, font_family: 'rock' }
  ];

  const modified = structuredClone(base);
  modified.style.text.font_weight = 500;
  modified.pages[0].panels[0].dialogue[0].font_size = 34;
  modified.pages[0].panels[0].dialogue[0].font_weight = 900;
  modified.pages[0].panels[0].sfx[0].font_size = 92;
  modified.pages[0].panels[0].sfx[0].font_weight = 400;

  for (const stage of STAGES) {
    const before = stableJSON(stageInput(base, base.pages[0], base.pages[0].panels[0], stage, {}));
    const after = stableJSON(stageInput(modified, modified.pages[0], modified.pages[0].panels[0], stage, {}));
    if (stage === 'text') {
      assert.notEqual(after, before, 'text stage must reflect dialogue/sfx font_size and font_weight');
    } else {
      assert.equal(after, before, `stage "${stage}" must not be invalidated by typography changes`);
    }
  }
});

test('drawDialogue renders per-dialogue font_size, font_weight, extra-bold reinforcement, and scales freely inside balloon', () => {
  const dom = createTypographyMockDOM(() => ({ left: 0, top: 0, width: 120, height: 220 }));
  try {
    const canvas = dom.createCanvas();
    // Large explicit size (46px) for short shout "えっ！" fits inside 120x220 canvas without artificial 0.3*W (=36px) cap
    drawDialogue(canvas, 'えっ！', { font_size: 46, font_weight: 900, line_height: 1.3, font_family: 'sans-serif' }, 'vertical', { paddingRatio: 0.11, halo: false });
    assert.equal(Number(canvas.dataset.fontSize), 46);
    assert.equal(Number(canvas.dataset.fontWeight), 900);
    assert.ok(canvas.ctxOps.fonts.some(f => f.startsWith('900 46px ')), 'ctx.font must include weight 900 and size 46px');
    assert.ok(canvas.ctxOps.strokes >= 3, 'Weight > 700 must reinforce strokes for bold contrast across fonts');

    const lightCanvas = dom.createCanvas();
    drawDialogue(lightCanvas, '…うん', { font_size: 14, font_weight: 300, line_height: 1.3, font_family: 'serif' }, 'horizontal', { paddingRatio: 0.11, halo: false });
    assert.equal(Number(lightCanvas.dataset.fontSize), 14);
    assert.equal(Number(lightCanvas.dataset.fontWeight), 300);
    assert.ok(lightCanvas.ctxOps.fonts.some(f => f.startsWith('300 14px ')));
    assert.equal(lightCanvas.ctxOps.strokes, 0);
  } finally {
    dom.restore();
  }
});

test('renderPage applies dialogue overrides and scales SFX font_size proportionally while mapping SFX font_weight', () => {
  const m = structuredClone(sample);
  m.style.text.font_weight = 500;
  m.pages[0].panels[0].dialogue[0].font_size = 38;
  m.pages[0].panels[0].dialogue[0].font_weight = 700;
  m.pages[0].panels[1].dialogue[0].text = 'えっ';
  m.pages[0].panels[1].dialogue[0].font_size = 38;
  m.pages[0].panels[0].sfx = [
    { id: 'sfx_custom', text: 'ゴゴゴ', image: null, x: 0.1, y: 0.2, w: 0.3, h: 0.2, rotation: -5, font_family: 'gothic', font_size: 100, font_weight: 400 },
    { id: 'sfx_heavy', text: 'ドォン', image: null, x: 0.4, y: 0.3, w: 0.4, h: 0.3, rotation: 8, font_family: 'rock', font_size: 120, font_weight: 900 },
    { id: 'sfx_legacy', text: 'シーン', image: null, x: 0.6, y: 0.1, w: 0.2, h: 0.1, rotation: 0, font_family: 'reggae' }
  ];

  let pageWidth = 400; // 0.5x of master.page_size.width (800)
  const dom = createTypographyMockDOM(el => {
    if (el.classList?.contains('manga-page')) return { left: 0, top: 0, width: pageWidth, height: pageWidth * 1.4 };
    return { left: 0, top: 0, width: 140, height: 220 };
  });

  try {
    const res = renderPage(dom.root, m, m.pages[0], {});
    dom.flushRAF();

    const canvases = res.element.querySelectorAll('.dialogue-canvas');
    // 3-column dialogue shrinks proportionally to fit 140px width (> global 23px, capped at 26.5px)
    assert.equal(Number(canvases[0].dataset.fontSize), 26.5);
    assert.equal(Number(canvases[0].dataset.fontWeight), 700);
    // Short 1-column dialogue with explicit 38px and inherited global weight 500
    assert.equal(Number(canvases[1].dataset.fontSize), 38);
    assert.equal(Number(canvases[1].dataset.fontWeight), 500);
    // Untouched 3rd panel dialogue inherits global 23px and global weight 500
    assert.equal(Number(canvases[2].dataset.fontSize), 23);
    assert.equal(Number(canvases[2].dataset.fontWeight), 500);

    const customEl = res.element.querySelector('[data-sfx-id="sfx_custom"]').querySelector('span');
    assert.equal(customEl.style.fontSize, '50px'); // 100 * (400 / 800)
    assert.equal(customEl.style.fontWeight, '400');
    assert.equal(customEl.style.webkitTextStroke, '0px');

    const heavyEl = res.element.querySelector('[data-sfx-id="sfx_heavy"]').querySelector('span');
    assert.equal(heavyEl.style.fontSize, '60px'); // 120 * (400 / 800)
    assert.equal(heavyEl.style.fontWeight, '900');
    assert.equal(heavyEl.style.webkitTextStroke, '0.045em currentColor');

    const legacyEl = res.element.querySelector('[data-sfx-id="sfx_legacy"]').querySelector('span');
    assert.equal(legacyEl.style.fontSize, undefined, 'Legacy SFX without font_size must preserve CSS fallback');
    assert.equal(legacyEl.style.fontWeight, undefined, 'Legacy SFX without font_weight must preserve CSS default');

    // Simulate resize / zoom to full 800px page width
    pageWidth = 800;
    dom.triggerResize();
    assert.equal(customEl.style.fontSize, '100px');
    assert.equal(heavyEl.style.fontSize, '120px');

    res.destroy();
  } finally {
    dom.restore();
  }
});

test('analyzeSemanticDiff and exportViewer preserve typography overrides cleanly', async () => {
  const before = structuredClone(sample);
  before.pages[0].panels[0].sfx = [
    { id: 'sfx_01', text: 'ドン', image: null, x: 0.1, y: 0.2, w: 0.3, h: 0.2, rotation: 0, font_family: 'rock' }
  ];
  const after = structuredClone(before);
  after.style.text.font_weight = 700;
  after.pages[0].panels[0].dialogue[0].font_size = 32;
  after.pages[0].panels[0].dialogue[0].font_weight = 900;
  after.pages[0].panels[0].sfx[0].font_size = 96;
  after.pages[0].panels[0].sfx[0].font_weight = 400;

  const diff = analyzeSemanticDiff(before, after);
  assert.ok(diff.globalDiffs.some(d => d.path === 'style.text.font_weight' && d.skillCategory === 'name_layout'));
  const p0 = diff.panels.find(p => p.panelId === 'p001_01');
  assert.ok(p0);
  assert.equal(p0.suggestedSkill, 'name_layout');
  assert.ok(p0.diffs.some(d => d.field === 'dialogue_font_size'));
  assert.ok(p0.diffs.some(d => d.field === 'dialogue_font_weight'));
  assert.ok(p0.diffs.some(d => d.field === 'sfx_font_size'));
  assert.ok(p0.diffs.some(d => d.field === 'sfx_font_weight'));

  const out = await mkdtemp(join(tmpdir(), 'manga-export-typo-'));
  try {
    await exportViewer(after, { panels: {} }, join(out, 'missing-assets'), out);
    const exportedMaster = JSON.parse(await readFile(join(out, 'master.json'), 'utf8'));
    const exportedHtml = await readFile(join(out, 'index.html'), 'utf8');
    assert.equal(exportedMaster.style.text.font_weight, 700);
    assert.equal(exportedMaster.pages[0].panels[0].dialogue[0].font_size, 32);
    assert.equal(exportedMaster.pages[0].panels[0].dialogue[0].font_weight, 900);
    assert.equal(exportedMaster.pages[0].panels[0].sfx[0].font_size, 96);
    assert.equal(exportedMaster.pages[0].panels[0].sfx[0].font_weight, 400);
    assert.ok(exportedHtml.includes('"font_size":32'));
    assert.ok(exportedHtml.includes('"font_weight":900'));
    assert.ok(exportedHtml.includes('"font_size":96'));
  } finally {
    await rm(out, { recursive: true, force: true });
  }
});

test('Studio UI exposes dialogue and SFX font size/weight controls in both quick and right inspectors', async () => {
  const appJs = await readFile(new URL('../public/app.mjs', import.meta.url), 'utf8');
  const stylesCss = await readFile(new URL('../public/styles.css', import.meta.url), 'utf8');
  const mangaCss = await readFile(new URL('../public/manga.css', import.meta.url), 'utf8');

  assert.ok(appJs.includes('function typographyControlsHTML('));
  assert.ok(appJs.includes("typographyControlsHTML('dialogue',d,'right')"));
  assert.ok(appJs.includes("typographyControlsHTML('sfx',s,'right')"));
  assert.ok(appJs.includes("typographyControlsHTML('dialogue',dialogue,'quick')"));
  assert.ok(appJs.includes("typographyControlsHTML('sfx',sfx,'quick')"));
  assert.ok(appJs.includes("'style.text.font_weight'"));
  assert.ok(appJs.includes('handleTypographyClick'));
  assert.ok(appJs.includes('handleTypographyInput'));
  assert.ok(appJs.includes('handleTypographyChange'));

  assert.match(stylesCss, /\.typo-reset-btn\[hidden\]\s*\{[^}]*display:\s*none/);
  assert.match(stylesCss, /\.size-control-row\s*\{/);
  assert.match(mangaCss, /\.panel-sfx span\{[^}]*paint-order:stroke fill/);
});
