import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { computeResizedBox, renderPage, renderReader } from '../shared/renderer.mjs';
import { validateMaster, stageInput } from '../shared/model.mjs';

const sample = JSON.parse(await readFile(new URL('../examples/master.json', import.meta.url), 'utf8'));

function createResizeTestDOM() {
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

  class MockStyle {
    set cssText(text) {
      for (const decl of String(text || '').split(';')) {
        const idx = decl.indexOf(':');
        if (idx === -1) continue;
        const prop = decl.slice(0, idx).trim();
        const val = decl.slice(idx + 1).trim();
        if (!prop.startsWith('--')) {
          const camel = prop.replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
          this[camel] = val;
        }
      }
    }
  }

  class MockElement {
    constructor(tagName) {
      this.tagName = tagName.toUpperCase();
      this.children = [];
      this.parentNode = null;
      this.attributes = new Map();
      this.style = new MockStyle();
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
    addEventListener(type, fn, capture = false) {
      if (!this.listeners.has(type)) this.listeners.set(type, []);
      this.listeners.get(type).push({ fn, capture });
    }
    removeEventListener(type, fn) {
      const list = this.listeners.get(type);
      if (list) this.listeners.set(type, list.filter(l => l.fn !== fn));
    }
    dispatchEvent(event) {
      event.target ??= this;
      event.stopPropagation ??= () => { event._stopped = true; };
      event.preventDefault ??= () => { event._defaultPrevented = true; };
      let cur = this;
      const chain = [];
      while (cur) { chain.unshift(cur); cur = cur.parentNode; }
      for (const node of chain) {
        if (event._stopped) break;
        for (const h of [...(node.listeners.get(event.type) ?? [])]) {
          if (h.capture) h.fn.call(node, event);
        }
      }
      for (let i = chain.length - 1; i >= 0; i--) {
        if (event._stopped) break;
        const node = chain[i];
        for (const h of [...(node.listeners.get(event.type) ?? [])]) {
          if (!h.capture) h.fn.call(node, event);
        }
      }
    }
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
    getBoundingClientRect() {
      if (this.classList.contains('manga-page')) return { left: 0, top: 0, width: 800, height: 1120 };
      if (this.classList.contains('panel-dialogue-group')) return { left: 0, top: 0, width: 800, height: 300 };
      if (this.classList.contains('panel-balloon')) {
        const w = (parseFloat(this.style.width) || 20) / 100 * 800;
        const h = (parseFloat(this.style.height) || 50) / 100 * 300;
        return { left: 0, top: 0, width: w, height: h };
      }
      if (this.classList.contains('dialogue-canvas')) {
        const p = this.parentNode?.getBoundingClientRect?.() ?? { width: 160, height: 150 };
        return { left: 0, top: 0, width: p.width * 0.9, height: p.height * 0.9 };
      }
      return { left: 0, top: 0, width: 400, height: 600 };
    }
    setPointerCapture() {}
    getContext() {
      return { scale() {}, save() {}, translate() {}, rotate() {}, strokeText() {}, fillText() {}, restore() {}, measureText: t => ({ width: String(t).length * 10 }) };
    }
  }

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
  globalThis.ResizeObserver = class { observe() {} disconnect() {} };
  globalThis.requestAnimationFrame = cb => { rafQueue.push(cb); return rafQueue.length; };
  globalThis.devicePixelRatio = 1;

  return {
    root: doc.createElement('div'),
    flushRAF: () => { const q = rafQueue; rafQueue = []; q.forEach(cb => cb()); },
    restore: () => {
      globalThis.document = prev.document;
      globalThis.ResizeObserver = prev.ResizeObserver;
      globalThis.requestAnimationFrame = prev.requestAnimationFrame;
      globalThis.devicePixelRatio = prev.devicePixelRatio;
    }
  };
}

test('computeResizedBox anchors opposite sides, keeps aspect with Shift, centers with Alt, and respects rotation & bounds', () => {
  const start = { x: 0.2, y: 0.2, w: 0.3, h: 0.4 };
  const parent = { width: 1000, height: 500 };

  // Bottom-right (se) keeps top-left anchored
  const se = computeResizedBox(start, 'se', { dx: 100, dy: 50 }, parent);
  assert.deepEqual(se, { x: 0.2, y: 0.2, w: 0.4, h: 0.5 });

  // Top-left (nw) keeps bottom-right (0.5, 0.6) anchored
  const nw = computeResizedBox(start, 'nw', { dx: -50, dy: -50 }, parent);
  assert.deepEqual(nw, { x: 0.15, y: 0.1, w: 0.35, h: 0.5 });
  assert.equal(Math.round((nw.x + nw.w) * 1000), 500);
  assert.equal(Math.round((nw.y + nw.h) * 1000), 600);

  // Single edge (w) leaves y and h untouched and keeps right edge anchored
  const wEdge = computeResizedBox(start, 'w', { dx: 100, dy: 120 }, parent);
  assert.deepEqual(wEdge, { x: 0.3, y: 0.2, w: 0.2, h: 0.4 });

  // Shift preserves initial pixel aspect ratio (300px : 200px = 1.5 : 1)
  const aspectBox = computeResizedBox(start, 'se', { dx: 300, dy: 20 }, parent, { keepAspect: true });
  const pxAspectBefore = (start.w * parent.width) / (start.h * parent.height);
  const pxAspectAfter = (aspectBox.w * parent.width) / (aspectBox.h * parent.height);
  assert.ok(Math.abs(pxAspectBefore - pxAspectAfter) < 0.02, `Expected aspect ${pxAspectBefore}, got ${pxAspectAfter}`);

  // Alt resizes symmetrically around center
  const centeredBox = computeResizedBox(start, 'e', { dx: 50, dy: 0 }, parent, { centered: true });
  assert.equal(centeredBox.w, 0.4);
  assert.equal(centeredBox.x, 0.15);
  assert.equal(Math.round((centeredBox.x + centeredBox.w / 2) * 1000), 350);

  // 90deg rotated SFX: dragging visual east handle downward (+dy) increases w
  const rotated = computeResizedBox(start, 'e', { dx: 0, dy: 100 }, parent, { rotation: 90 });
  assert.ok(rotated.w > start.w, `Expected rotated width > ${start.w}, got ${rotated.w}`);

  // Clamps to minSize (0.03) and schema coordinate limits (-2..2)
  const shrunk = computeResizedBox(start, 'se', { dx: -1000, dy: -1000 }, parent);
  assert.deepEqual(shrunk, { x: 0.2, y: 0.2, w: 0.03, h: 0.03 });

  const expandedOut = computeResizedBox({ x: -1.9, y: -1.9, w: 0.4, h: 0.4 }, 'nw', { dx: -500, dy: -500 }, parent);
  assert.ok(expandedOut.x >= -2 && expandedOut.y >= -2);
  assert.ok(expandedOut.w >= 0.03 && expandedOut.w <= 2);
});

test('renderPage attaches 8-point balloon resize handles that preview live without mutating font_size and avoid move/rebuild', () => {
  const m = structuredClone(sample);
  const panel = m.pages[0].panels[0];
  const d = panel.dialogue[0];
  d.text = 'ああああああああああああああああ';
  d.font_size = 30;
  d.balloon = { x: 0.6, y: 0.1, w: 0.1, h: 0.4, shape: 'ellipse', tail: { x: 0.4, y: 0.7, style: 'triangle' } };

  const dom = createResizeTestDOM();
  const resizeCommits = [];
  const moveCommits = [];

  try {
    const res = renderPage(dom.root, m, m.pages[0], {}, {
      activeItem: { type: 'dialogue', id: d.id, panelId: panel.id },
      onBalloonMove: (pid, id, v) => moveCommits.push({ pid, id, v }),
      onBalloonResize: (pid, id, v) => resizeCommits.push({ pid, id, v }),
      onBalloonTailMove: () => {}
    });
    dom.flushRAF();

    const balloon = res.element.querySelector(`[data-dialogue-id="${d.id}"]`);
    const handles = balloon.querySelectorAll('.bbox-handle');
    assert.equal(handles.length, 8, 'Balloon must expose 8 bounding-box resize handles in editor mode');

    const canvas = balloon.querySelector('.dialogue-canvas');
    const svg = balloon.querySelector('.panel-balloon-svg');
    const initialFontSize = Number(canvas.dataset.fontSize);
    const initialViewBox = svg.getAttribute('viewBox');

    // Micro-jitter <= 2px on handle must not trigger move or resize
    const nwHandle = balloon.querySelector('[data-bbox-handle="nw"]');
    nwHandle.dispatchEvent({ type: 'pointerdown', button: 0, pointerId: 1, clientX: 480, clientY: 30 });
    nwHandle.dispatchEvent({ type: 'pointermove', pointerId: 1, clientX: 481, clientY: 31 });
    nwHandle.dispatchEvent({ type: 'pointerup', pointerId: 1, clientX: 481, clientY: 31 });
    assert.equal(resizeCommits.length, 0);
    assert.equal(moveCommits.length, 0);

    // Dragging west handle left widens balloon live, updates SVG + canvas auto-fit font size, keeps font_size prop untouched
    const wHandle = balloon.querySelector('[data-bbox-handle="w"]');
    wHandle.dispatchEvent({ type: 'pointerdown', button: 0, pointerId: 2, clientX: 480, clientY: 90 });
    wHandle.dispatchEvent({ type: 'pointermove', pointerId: 2, clientX: 320, clientY: 90 }); // -160px on 800px = +0.2 width
    assert.equal(balloon.style.width, '30%');
    assert.equal(balloon.style.left, '40%');
    assert.notEqual(svg.getAttribute('viewBox'), initialViewBox, 'Balloon SVG must update live during resize');
    assert.ok(Number(canvas.dataset.fontSize) > initialFontSize, 'Dialogue text must auto-fit larger when balloon expands');
    wHandle.dispatchEvent({ type: 'pointerup', pointerId: 2, clientX: 320, clientY: 90 });

    assert.equal(moveCommits.length, 0, 'Resizing via handle must not trigger onBalloonMove');
    assert.equal(resizeCommits.length, 1);
    assert.deepEqual(resizeCommits[0], { pid: panel.id, id: d.id, v: { x: 0.4, y: 0.1, w: 0.3, h: 0.4 } });
    assert.equal(d.font_size, 30, 'Explicit dialogue font_size must remain unchanged (Option A)');

    // Validate resulting master and stage dependencies
    const beforeRaw = stageInput(m, m.pages[0], panel, 'raw', {});
    const beforeText = stageInput(m, m.pages[0], panel, 'text', {});
    Object.assign(d.balloon, resizeCommits[0].v);
    assert.doesNotThrow(() => validateMaster(m));
    assert.deepEqual(stageInput(m, m.pages[0], panel, 'raw', {}), beforeRaw, 'Balloon resize must not dirty image generation');
    assert.deepEqual(stageInput(m, m.pages[0], panel, 'text', {}), beforeText, 'Balloon resize must not dirty text stage');

    // Reader mode (renderReader without edit callbacks) must not emit bbox handles
    const readerContainer = globalThis.document.createElement('div');
    const destroyReader = renderReader(readerContainer, m, {});
    assert.equal(readerContainer.querySelectorAll('.bbox-handle').length, 0);
    destroyReader();
    res.destroy();
  } finally {
    dom.restore();
  }
});

test('renderPage attaches 8-point SFX resize handles supporting image SFX, rotation cursors, Shift aspect, and cancel', () => {
  const m = structuredClone(sample);
  const panel = m.pages[0].panels[0];
  panel.sfx = [
    { id: 'sfx_img_1', text: 'ドン', image: '/assets/sfx_don.png', x: 0.2, y: 0.2, w: 0.3, h: 0.4, rotation: 90, font_family: 'rock' }
  ];

  const dom = createResizeTestDOM();
  const sfxResizes = [];
  const sfxMoves = [];

  try {
    const res = renderPage(dom.root, m, m.pages[0], {}, {
      activeItem: { type: 'sfx', id: 'sfx_img_1', panelId: panel.id },
      onSfxMove: (pid, id, v) => sfxMoves.push({ pid, id, v }),
      onSfxResize: (pid, id, v) => sfxResizes.push({ pid, id, v })
    });

    const sfxEl = res.element.querySelector('[data-sfx-id="sfx_img_1"]');
    assert.ok(sfxEl.querySelector('img'), 'Image SFX must render img element');
    const handles = sfxEl.querySelectorAll('.bbox-handle');
    assert.equal(handles.length, 8);

    // At rotation 90deg, north handle should get ew-resize cursor
    const nHandle = sfxEl.querySelector('[data-bbox-handle="n"]');
    assert.equal(nHandle.style.cursor, 'ew-resize');

    // Pointer cancel restores original box styles without committing
    const seHandle = sfxEl.querySelector('[data-bbox-handle="se"]');
    seHandle.dispatchEvent({ type: 'pointerdown', button: 0, pointerId: 3, clientX: 400, clientY: 180 });
    seHandle.dispatchEvent({ type: 'pointermove', pointerId: 3, clientX: 400, clientY: 240 });
    assert.notEqual(sfxEl.style.width, '30%');
    seHandle.dispatchEvent({ type: 'pointercancel', pointerId: 3 });
    assert.equal(sfxEl.style.width, '30%');
    assert.equal(sfxEl.style.height, '40%');
    assert.equal(sfxResizes.length, 0);

    // Dragging se handle commits new box without triggering onSfxMove
    seHandle.dispatchEvent({ type: 'pointerdown', button: 0, pointerId: 4, clientX: 400, clientY: 180 });
    seHandle.dispatchEvent({ type: 'pointermove', pointerId: 4, clientX: 400, clientY: 260, shiftKey: true });
    seHandle.dispatchEvent({ type: 'pointerup', pointerId: 4, clientX: 400, clientY: 260 });
    assert.equal(sfxMoves.length, 0);
    assert.equal(sfxResizes.length, 1);
    assert.ok(sfxResizes[0].v.w > 0.3 && sfxResizes[0].v.h > 0.4);
    Object.assign(panel.sfx[0], sfxResizes[0].v);
    assert.doesNotThrow(() => validateMaster(m));

    res.destroy();
  } finally {
    dom.restore();
  }
});

test('Studio CSS and app.mjs wire bounding box handle visibility, tail handle layering, and resize callbacks', async () => {
  const mangaCss = await readFile(new URL('../public/manga.css', import.meta.url), 'utf8');
  const appJs = await readFile(new URL('../public/app.mjs', import.meta.url), 'utf8');

  assert.match(mangaCss, /\.bbox-handle\s*\{[^}]*display:\s*none/);
  assert.match(mangaCss, /\.editor-view\s+\.panel-balloon\.active-scope\s*>\s*\.bbox-handle,\s*\.editor-view\s+\.panel-sfx\.active-scope\s*>\s*\.bbox-handle\s*\{[^}]*display:\s*block/);
  assert.match(mangaCss, /\.editor-view\s+\.balloon-tail-handle\.active-scope\s*\{[^}]*z-index:\s*45/);

  assert.ok(appJs.includes('onBalloonResize:'));
  assert.ok(appJs.includes('onSfxResize:'));
  assert.ok(appJs.includes('`sfx.${i}.h`'));
});
