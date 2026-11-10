import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtemp, readFile, rm } from 'node:fs/promises';
import { existsSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { BALLOON_SHAPES, TAIL_STYLES, validateMaster, panelLayers } from '../shared/model.mjs';
import {
  BALLOON_SHAPE_META,
  TAIL_STYLE_META,
  balloonIconHTML,
  balloonPaddingRatio,
  buildBalloonGeometry,
  computeBalloonStrokeWidth,
  normalizeBalloonShape,
  resolveTailStyle,
  suggestSpeakerTail
} from '../shared/balloon-svg.mjs';
import { renderPage } from '../shared/renderer.mjs';
import { exportViewer } from '../scripts/export.mjs';

const sample = JSON.parse(await readFile(new URL('../examples/master.json', import.meta.url), 'utf8'));
const schema = JSON.parse(await readFile(new URL('../schemas/master.schema.json', import.meta.url), 'utf8'));

function createResizableMockDOM(rectForEl) {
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
      this.ownerDocument = null;
      this.attributes = new Map();
      this.style = {};
      this.listeners = new Map();
      this._className = '';
      this.classList = new ClassList(this);
      this.dataset = new Proxy({}, {
        get: (_, prop) => this.attributes.get('data-' + String(prop).replace(/[A-Z]/g, m => '-' + m.toLowerCase())),
        set: (_, prop, value) => {
          this.attributes.set('data-' + String(prop).replace(/[A-Z]/g, m => '-' + m.toLowerCase()), String(value));
          return true;
        }
      });
    }
    get className() { return this._className; }
    set className(val) { this._className = String(val || ''); this.classList.syncFromString(this._className); }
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
      return { scale() {}, save() {}, translate() {}, rotate() {}, strokeText() {}, fillText() {}, restore() {}, measureText: t => ({ width: String(t).length * 10 }) };
    }
  }

  let resizeCallback = null;
  const doc = {
    createElement: tag => { const el = new MockElement(tag); el.ownerDocument = doc; return el; },
    createElementNS: (_, tag) => { const el = new MockElement(tag); el.ownerDocument = doc; return el; },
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
  globalThis.requestAnimationFrame = () => 1;
  globalThis.devicePixelRatio = 1;

  return {
    root: doc.createElement('div'),
    triggerResize: () => resizeCallback?.(),
    restore: () => {
      globalThis.document = prev.document;
      globalThis.ResizeObserver = prev.ResizeObserver;
      globalThis.requestAnimationFrame = prev.requestAnimationFrame;
      globalThis.devicePixelRatio = prev.devicePixelRatio;
    }
  };
}

test('schema and validateMaster accept all expanded balloon shapes and tail styles synchronously', () => {
  const schemaShapes = schema.$defs.dialogue.properties.balloon.allOf[1].properties.shape.enum;
  const schemaTailStyles = schema.$defs.dialogue.properties.balloon.allOf[1].properties.tail.properties.style.enum;
  assert.deepEqual(schemaShapes, BALLOON_SHAPES);
  assert.deepEqual(schemaTailStyles, TAIL_STYLES);

  for (const shape of BALLOON_SHAPES) {
    for (const style of TAIL_STYLES) {
      const m = structuredClone(sample);
      m.pages[0].panels[0].dialogue[0].type = 'thought';
      m.pages[0].panels[0].dialogue[0].balloon.shape = shape;
      m.pages[0].panels[0].dialogue[0].balloon.tail = { x: 0.3, y: 0.7, style };
      assert.doesNotThrow(() => validateMaster(m), `Expected shape=${shape} style=${style} to validate`);
    }
  }

  const badShape = structuredClone(sample);
  badShape.pages[0].panels[0].dialogue[0].balloon.shape = 'unknown_shape';
  assert.throws(() => validateMaster(badShape), /shapeが不正/);

  const badTailStyle = structuredClone(sample);
  badTailStyle.pages[0].panels[0].dialogue[0].balloon.tail = { x: 0.3, y: 0.6, style: 'spiral' };
  assert.throws(() => validateMaster(badTailStyle), /尻尾スタイルが不正/);
});

test('ellipse without tail renders a closed oval without stray hardcoded tail, and shape decouples from dialogue.type', () => {
  const noTail = buildBalloonGeometry({ shape: 'ellipse', width: 140, height: 220, tail: null, strokeWidth: 2.4 });
  assert.equal(noTail.elements.length, 1);
  assert.equal(noTail.elements[0].tag, 'path');
  assert.ok(noTail.elements[0].attrs.d.startsWith('M '));
  assert.ok(noTail.elements[0].attrs.d.endsWith('Z'));
  assert.ok(!noTail.elements[0].attrs.d.includes(' L '), 'Tailless ellipse must not draw straight-line tail segments');

  const thoughtNoTail = buildBalloonGeometry({ shape: 'thought', width: 160, height: 180, tail: null, strokeWidth: 2.4 });
  assert.equal(thoughtNoTail.elements.length, 1, 'Thought without tail must not draw fixed bottom-left dots');

  // Decoupled type vs shape in renderPage: type='thought' with shape='flash' renders flash spikes, not thought cloud
  const m = structuredClone(sample);
  m.pages[0].panels[0].dialogue[0].type = 'thought';
  m.pages[0].panels[0].dialogue[0].balloon.shape = 'flash';
  const dom = createResizableMockDOM(() => ({ left: 0, top: 0, width: 400, height: 600 }));
  try {
    const res = renderPage(dom.root, m, m.pages[0], {});
    const svg = res.element.querySelector('.panel-balloon-svg');
    assert.equal(svg.dataset.balloonShape, 'flash');
    assert.equal(res.element.querySelectorAll('.panel-balloon-tail').length, 0);
    res.destroy();
  } finally {
    dom.restore();
  }
});

test('all bordered shapes merge triangle/curved/zigzag tails into a single closed outline path and guard inside tips', () => {
  const borderedShapes = BALLOON_SHAPES.filter(s => s !== 'none');
  const outlineTails = ['triangle', 'curved', 'zigzag'];
  const aspectCases = [
    { width: 90, height: 280 },
    { width: 280, height: 90 },
    { width: 150, height: 150 }
  ];

  for (const shape of borderedShapes) {
    for (const { width, height } of aspectCases) {
      for (const style of outlineTails) {
        const geom = buildBalloonGeometry({
          shape,
          width,
          height,
          tail: { style, tip: { x: -35, y: height * 0.85 } },
          strokeWidth: 2.4
        });
        assert.ok(geom.elements.length >= 1);
        const outline = geom.elements[0];
        assert.equal(outline.tag, 'path');
        const d = outline.attrs.d;
        assert.ok(d.startsWith('M ') && d.endsWith('Z'), `${shape} ${style} path must start with M and close with Z`);
        assert.ok(!/NaN|Infinity|undefined/.test(d), `${shape} ${style} path must not contain invalid numbers`);
        assert.equal(outline.attrs['vector-effect'], undefined, 'Must not rely on non-scaling-stroke');
      }

      // Inside-body tip guard: tip at center must produce a clean closed body without outward protrusion
      const insideGeom = buildBalloonGeometry({
        shape,
        width,
        height,
        tail: { style: 'triangle', tip: { x: width / 2, y: height / 2 } },
        strokeWidth: 2.4
      });
      const closedGeom = buildBalloonGeometry({ shape, width, height, tail: null, strokeWidth: 2.4 });
      assert.equal(insideGeom.elements[0].attrs.d, closedGeom.elements[0].attrs.d, `${shape} inside-tip must safely omit tail`);
    }
  }
});

test('thought balloons support legacy and explicit dots tails pointing toward speaker while none hides handle', () => {
  const m = structuredClone(sample);
  const d = m.pages[0].panels[0].dialogue[0];
  d.type = 'thought';
  d.balloon.shape = 'thought';
  d.balloon.tail = { x: 0.25, y: 0.7 }; // legacy without explicit style

  assert.equal(resolveTailStyle(d.balloon), 'dots');

  const dom = createResizableMockDOM(() => ({ left: 0, top: 0, width: 400, height: 600 }));
  try {
    const res = renderPage(dom.root, m, m.pages[0], {}, { onBalloonTailMove: () => {} });
    const svg = res.element.querySelector('.panel-balloon-svg');
    assert.equal(svg.dataset.tailStyle, 'dots');
    const ellipses = svg.querySelectorAll('ellipse');
    assert.equal(ellipses.length, 3, 'Dots tail must emit 3 tapered ellipses toward tail tip');
    assert.ok(res.element.querySelector('.balloon-tail-handle'), 'Dots tail must expose draggable handle');
    res.destroy();

    // Explicit style='none' hides handle and removes tail
    d.balloon.tail.style = 'none';
    const resNone = renderPage(dom.root, m, m.pages[0], {}, { onBalloonTailMove: () => {} });
    assert.equal(resNone.element.querySelector('.panel-balloon-svg').querySelectorAll('ellipse').length, 0);
    assert.equal(resNone.element.querySelector('.balloon-tail-handle'), null);
    resNone.destroy();
  } finally {
    dom.restore();
  }
});

test('stroke width scales proportionally with page size and adapts isotropically on responsive resize', () => {
  const sw800 = computeBalloonStrokeWidth(800);
  const sw1600 = computeBalloonStrokeWidth(1600);
  const sw2400 = computeBalloonStrokeWidth(2400);
  assert.equal(sw1600 / sw800, 2);
  assert.equal(sw2400 / sw800, 3);

  const g800 = buildBalloonGeometry({ shape: 'jagged', width: 160, height: 240, tail: { style: 'curved', tip: { x: -20, y: 200 } }, strokeWidth: sw800 });
  const g1600 = buildBalloonGeometry({ shape: 'jagged', width: 320, height: 480, tail: { style: 'curved', tip: { x: -40, y: 400 } }, strokeWidth: sw1600 });
  const rel800 = Number(g800.elements[0].attrs['stroke-width']) / g800.width;
  const rel1600 = Number(g1600.elements[0].attrs['stroke-width']) / g1600.width;
  assert.ok(Math.abs(rel800 - rel1600) < 1e-6, 'Relative stroke width to balloon/page width must stay identical across export resolutions');

  // Responsive ResizeObserver adaptation (e.g. mobile CSS min-width stretching balloon horizontally)
  const m = structuredClone(sample);
  m.pages[0].panels[0].dialogue[0].balloon.shape = 'thought';
  let balloonRect = { left: 0, top: 0, width: 76, height: 115 };
  const dom = createResizableMockDOM(el => {
    if (el.classList?.contains('manga-page')) return { left: 0, top: 0, width: 400, height: 560 };
    if (el.classList?.contains('panel-balloon')) return balloonRect;
    return { left: 0, top: 0, width: 400, height: 600 };
  });
  try {
    const res = renderPage(dom.root, m, m.pages[0], {});
    const svg = res.element.querySelector('.panel-balloon-svg');
    assert.equal(svg.getAttribute('preserveAspectRatio'), 'xMidYMid meet');
    const beforeVB = svg.getAttribute('viewBox');

    // Simulate mobile min-width override changing rendered aspect ratio
    balloonRect = { left: 0, top: 0, width: 120, height: 90 };
    dom.triggerResize();
    const afterVB = svg.getAttribute('viewBox');
    assert.notEqual(afterVB, beforeVB, 'ResizeObserver must regenerate isotropic viewBox when rendered aspect ratio changes');
    const [, , vbW, vbH] = afterVB.split(' ').map(Number);
    assert.ok(Math.abs((vbW / vbH) - (120 / 90)) < 0.02, 'Updated viewBox must match actual rendered aspect ratio');
    assert.equal(Number(svg.querySelector('path').getAttribute('stroke-width')), sw800);
    res.destroy();
  } finally {
    dom.restore();
  }
});

test('miniature icon HTML covers all UI shapes, paddingRatio adapts to spiky shapes, and speaker aim targets character', async () => {
  assert.equal(BALLOON_SHAPE_META.length, 11);
  assert.equal(TAIL_STYLE_META.length, 5);
  assert.equal(normalizeBalloonShape('cloud'), 'thought');
  assert.ok(balloonPaddingRatio('jagged') > balloonPaddingRatio('box'));

  for (const meta of BALLOON_SHAPE_META) {
    const html = balloonIconHTML(meta.id);
    assert.ok(html.startsWith('<svg ') && html.includes('</svg>'), `Icon HTML missing for ${meta.id}`);
    assert.ok(!/NaN|undefined/.test(html), `Icon HTML invalid for ${meta.id}`);
  }

  // Speaker auto-aim points toward speaker position
  const m = structuredClone(sample);
  const panel = m.pages[0].panels[0];
  panel.layers = [
    { id: 'background', type: 'background' },
    { id: 'c_left', type: 'character', character_id: 'yui', source: 'primary', asset: null, transform: { x: 0.2, y: 0.1, scale: 1, flip: false } },
    { id: 'c_right', type: 'character', character_id: 'ren', source: 'manual', asset: null, transform: { x: 0.85, y: 0.1, scale: 1, flip: false } }
  ];
  const d = panel.dialogue[0];
  d.balloon = { x: 0.4, y: 0.08, w: 0.2, h: 0.4, shape: 'thought' };
  d.speaker = 'yui';
  const aimLeft = suggestSpeakerTail(panel, d, panelLayers(panel).filter(l => l.type === 'character'));
  assert.ok(aimLeft.x < 0.4, `Expected tail for left speaker yui to aim left (< 0.4), got ${aimLeft.x}`);
  assert.equal(aimLeft.style, 'dots');

  d.speaker = 'ren';
  const aimRight = suggestSpeakerTail(panel, d, panelLayers(panel).filter(l => l.type === 'character'));
  assert.ok(aimRight.x > 0.6, `Expected tail for right speaker ren to aim right (> 0.6), got ${aimRight.x}`);

  // UI integration check in app.mjs
  const appJs = await readFile(new URL('../public/app.mjs', import.meta.url), 'utf8');
  assert.ok(appJs.includes('balloonShapePickerHTML'));
  assert.ok(appJs.includes('balloonTailControlsHTML'));
  assert.ok(appJs.includes('aimBalloonTailToSpeaker'));
  assert.ok(appJs.includes('...(d.balloon.tail??{})'), 'Dragging tail must preserve tail.style');
  assert.ok(!appJs.includes("d.type=v==='box'?'narration'"), 'Must not force-couple dialogue.type to balloon.shape');

  // Export bundle check
  const out = await mkdtemp(join(tmpdir(), 'manga-export-balloon-'));
  try {
    await exportViewer(m, { panels: {} }, join(out, 'missing-assets'), out);
    assert.ok(existsSync(join(out, 'balloon-svg.mjs')), 'exportViewer must bundle balloon-svg.mjs');
    assert.ok(existsSync(join(out, 'renderer.mjs')));
  } finally {
    await rm(out, { recursive: true, force: true });
  }
});
