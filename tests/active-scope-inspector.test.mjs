import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { renderPage } from '../shared/renderer.mjs';

const sample = JSON.parse(await readFile(new URL('../examples/master.json', import.meta.url), 'utf8'));

function createMockDOM() {
  class ClassList {
    constructor(el) { this.el = el; this.set = new Set(); }
    syncFromString(str) {
      this.set = new Set(String(str || '').split(/\s+/).filter(Boolean));
    }
    syncToEl() {
      this.el._className = [...this.set].join(' ');
    }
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
    setAttribute(k, v) {
      if (k === 'class') this.className = v;
      else this.attributes.set(k, String(v));
    }
    getAttribute(k) { return k === 'class' ? this.className : (this.attributes.get(k) ?? null); }
    append(...nodes) {
      for (const n of nodes) {
        if (!n) continue;
        if (typeof n === 'object') { n.parentNode = this; this.children.push(n); }
      }
    }
    replaceChildren(...nodes) {
      this.children = [];
      this.append(...nodes);
    }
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
      // capture
      for (const node of chain) {
        if (event._stopped) break;
        for (const h of [...(node.listeners.get(event.type) ?? [])]) {
          if (h.capture) h.fn.call(node, event);
        }
      }
      // bubble
      for (let i = chain.length - 1; i >= 0; i--) {
        if (event._stopped) break;
        const node = chain[i];
        for (const h of [...(node.listeners.get(event.type) ?? [])]) {
          if (!h.capture) h.fn.call(node, event);
        }
      }
    }
    contains(other) {
      let cur = other;
      while (cur) { if (cur === this) return true; cur = cur.parentNode; }
      return false;
    }
    matches(selector) {
      return selector.split(',').some(sel => {
        sel = sel.trim();
        if (!sel) return false;
        if (sel.startsWith('.')) return this.classList.contains(sel.slice(1));
        if (sel.startsWith('[')) {
          const inner = sel.slice(1, -1);
          const [k, rawVal] = inner.split('=');
          if (!this.attributes.has(k)) return false;
          if (rawVal === undefined) return true;
          return this.attributes.get(k) === rawVal.replace(/^['"]|['"]$/g, '');
        }
        return this.tagName.toLowerCase() === sel.toLowerCase();
      });
    }
    closest(selector) {
      let cur = this;
      while (cur) { if (cur.matches(selector)) return cur; cur = cur.parentNode; }
      return null;
    }
    findAll(pred) {
      const out = [];
      const walk = node => {
        for (const c of node.children) {
          if (pred(c)) out.push(c);
          walk(c);
        }
      };
      walk(this);
      return out;
    }
    querySelectorAll(sel) {
      return this.findAll(el => el.matches(sel));
    }
    querySelector(sel) {
      return this.querySelectorAll(sel)[0] ?? null;
    }
    getBoundingClientRect() { return { left: 0, top: 0, width: 400, height: 600 }; }
    setPointerCapture() {}
    getContext() {
      return { scale() {}, save() {}, translate() {}, rotate() {}, fillText() {}, restore() {}, measureText: t => ({ width: String(t).length * 10 }) };
    }
  }

  const prev = {
    document: globalThis.document,
    ResizeObserver: globalThis.ResizeObserver,
    requestAnimationFrame: globalThis.requestAnimationFrame,
    devicePixelRatio: globalThis.devicePixelRatio
  };

  globalThis.document = {
    createElement: tag => new MockElement(tag),
    createElementNS: (_, tag) => new MockElement(tag),
    fonts: { ready: Promise.resolve() }
  };
  globalThis.ResizeObserver = class { observe() {} disconnect() {} };
  globalThis.requestAnimationFrame = () => 1;
  globalThis.devicePixelRatio = 1;

  const restore = () => {
    globalThis.document = prev.document;
    globalThis.ResizeObserver = prev.ResizeObserver;
    globalThis.requestAnimationFrame = prev.requestAnimationFrame;
    globalThis.devicePixelRatio = prev.devicePixelRatio;
  };

  return { root: new MockElement('div'), restore };
}

function buildRichMaster() {
  const master = structuredClone(sample);
  const panel = master.pages[0].panels[0];
  panel.background = { type: 'image', file: '/assets/bg.png', transform: { x: 0, y: 0, scale: 1, flip: false, z: 0 } };
  panel.effects = [{ id: 'eff_focus_1', preset: 'focus', intensity: 0.7, center: { x: 0.4, y: 0.5 } }];
  panel.dialogue[0].balloon.tail = { x: 0.25, y: 0.7 };
  panel.sfx = [{ id: 'sfx_don_1', text: 'ドン', image: null, x: 0.1, y: 0.2, w: 0.3, h: 0.2, rotation: 0, font_family: 'rock' }];
  const manifest = {
    panels: {
      [panel.id]: {
        stages: { segment: { file: '/assets/char.png' }, background: { file: '/assets/bg.png' } }
      }
    }
  };
  return { master, page: master.pages[0], panel, manifest };
}

test('renderPage attaches active-scope orange highlight classes to selected elements only', () => {
  const { master, page, panel, manifest } = buildRichMaster();
  const dialogueId = panel.dialogue[0].id;
  const sfxId = panel.sfx[0].id;
  const effectId = panel.effects[0].id;

  const scenarios = [
    {
      activeItem: { type: 'dialogue', id: dialogueId, panelId: panel.id },
      expectedSelectors: ['.panel-balloon', '.balloon-tail-handle'],
      unexpectedSelectors: ['.panel-character', '.panel-sfx', '.panel-background', '.panel-effects', '.manga-panel']
    },
    {
      activeItem: { type: 'character', id: 'character_primary', panelId: panel.id },
      expectedSelectors: ['.panel-character'],
      unexpectedSelectors: ['.panel-balloon', '.panel-sfx', '.panel-background', '.manga-panel']
    },
    {
      activeItem: { type: 'sfx', id: sfxId, panelId: panel.id },
      expectedSelectors: ['.panel-sfx'],
      unexpectedSelectors: ['.panel-balloon', '.panel-character', '.panel-background', '.manga-panel']
    },
    {
      activeItem: { type: 'background', id: 'background', panelId: panel.id },
      expectedSelectors: ['.panel-background', '.bg-pivot-indicator'],
      unexpectedSelectors: ['.panel-balloon', '.panel-character', '.panel-sfx', '.manga-panel']
    },
    {
      activeItem: { type: 'effect', id: effectId, panelId: panel.id },
      expectedSelectors: ['.panel-effects', '.effect-center-handle', '.panel-effect-chip'],
      unexpectedSelectors: ['.panel-balloon', '.panel-character', '.panel-sfx', '.panel-background']
    },
    {
      activeItem: { type: 'panel', id: panel.id, panelId: panel.id },
      expectedSelectors: ['.manga-panel'],
      unexpectedSelectors: ['.panel-balloon', '.panel-character', '.panel-sfx', '.panel-background', '.panel-effects']
    }
  ];

  for (const { activeItem, expectedSelectors, unexpectedSelectors } of scenarios) {
    const dom = createMockDOM();
    try {
      const res = renderPage(dom.root, master, page, manifest, {
        selected: panel.id,
        activeItem,
        labels: true,
        onSelect: () => {},
        onSelectElement: () => {},
        onBackgroundMove: () => {},
        onCharacterMove: () => {},
        onBalloonMove: () => {},
        onBalloonTailMove: () => {},
        onEffectCenterMove: () => {},
        onSfxMove: () => {}
      });

      for (const sel of expectedSelectors) {
        const matches = res.element.querySelectorAll(sel).filter(el => el.dataset?.panelId ? el.dataset.panelId === panel.id : true);
        assert.ok(matches.length > 0, `Expected element for ${sel} in ${activeItem.type}`);
        assert.ok(matches.some(el => el.classList.contains('active-scope')), `Expected .active-scope on ${sel} when activeItem=${activeItem.type}`);
      }
      for (const sel of unexpectedSelectors) {
        const matches = res.element.querySelectorAll(sel);
        assert.ok(matches.every(el => !el.classList.contains('active-scope')), `Did not expect .active-scope on ${sel} when activeItem=${activeItem.type}`);
      }
      res.destroy();
    } finally {
      dom.restore();
    }
  }
});

test('clicking canvas elements triggers onSelectElement with accurate scope and drag threshold separates click vs drag', () => {
  const { master, page, panel, manifest } = buildRichMaster();
  const dialogueId = panel.dialogue[0].id;
  const sfxId = panel.sfx[0].id;
  const effectId = panel.effects[0].id;
  const dom = createMockDOM();
  const selectedEvents = [];
  const moveEvents = [];

  try {
    const res = renderPage(dom.root, master, page, manifest, {
      selected: panel.id,
      activeItem: null,
      labels: true,
      onSelect: id => selectedEvents.push({ legacyPanel: id }),
      onSelectElement: item => selectedEvents.push(item),
      onBackgroundMove: (id, v) => moveEvents.push({ kind: 'bg', id, v }),
      onCharacterMove: (id, layerId, v) => moveEvents.push({ kind: 'char', id, layerId, v }),
      onBalloonMove: (pid, id, v) => moveEvents.push({ kind: 'balloon', pid, id, v }),
      onBalloonTailMove: () => {},
      onEffectCenterMove: () => {},
      onSfxMove: () => {}
    });

    const balloon = res.element.querySelector(`[data-dialogue-id="${dialogueId}"]`);
    const tailHandle = res.element.querySelector('.balloon-tail-handle');
    const character = res.element.querySelector('.panel-character');
    const sfx = res.element.querySelector(`[data-sfx-id="${sfxId}"]`);
    const bg = res.element.querySelector('.panel-background');
    const pivot = res.element.querySelector('.bg-pivot-indicator');
    const effChip = res.element.querySelector('.panel-effect-chip');
    const effHandle = res.element.querySelector('.effect-center-handle');

    // Simple click with <= 3px jitter must NOT trigger onBalloonMove, and MUST fire onSelectElement
    balloon.dispatchEvent({ type: 'pointerdown', button: 0, pointerId: 1, clientX: 100, clientY: 100 });
    balloon.dispatchEvent({ type: 'pointermove', pointerId: 1, clientX: 102, clientY: 101 });
    balloon.dispatchEvent({ type: 'pointerup', pointerId: 1, clientX: 102, clientY: 101 });
    assert.equal(moveEvents.length, 0, '2px micro-movement should not trigger onMove');

    balloon.dispatchEvent({ type: 'click', clientX: 102, clientY: 101 });
    tailHandle.dispatchEvent({ type: 'click', clientX: 110, clientY: 120 });
    character.dispatchEvent({ type: 'click', clientX: 150, clientY: 150 });
    sfx.dispatchEvent({ type: 'click', clientX: 80, clientY: 80 });
    bg.dispatchEvent({ type: 'click', clientX: 50, clientY: 50 });
    pivot.dispatchEvent({ type: 'click', clientX: 200, clientY: 200 });
    effChip.dispatchEvent({ type: 'click', clientX: 220, clientY: 40 });
    effHandle.dispatchEvent({ type: 'click', clientX: 160, clientY: 160 });

    assert.deepEqual(selectedEvents, [
      { type: 'dialogue', id: dialogueId, panelId: panel.id },
      { type: 'dialogue', id: dialogueId, panelId: panel.id },
      { type: 'character', id: 'character_primary', panelId: panel.id },
      { type: 'sfx', id: sfxId, panelId: panel.id },
      { type: 'background', id: 'background', panelId: panel.id },
      { type: 'background', id: 'background', panelId: panel.id, fromHandle: true },
      { type: 'effect', id: effectId, panelId: panel.id },
      { type: 'effect', id: effectId, panelId: panel.id }
    ]);

    // Real drag (> 3px) triggers onBalloonMove with updated coordinates
    balloon.dispatchEvent({ type: 'pointerdown', button: 0, pointerId: 2, clientX: 100, clientY: 100 });
    balloon.dispatchEvent({ type: 'pointermove', pointerId: 2, clientX: 140, clientY: 160 });
    balloon.dispatchEvent({ type: 'pointerup', pointerId: 2, clientX: 140, clientY: 160 });
    assert.equal(moveEvents.length, 1, 'Dragging 40x60px must trigger onBalloonMove');
    assert.equal(moveEvents[0].kind, 'balloon');
    assert.equal(moveEvents[0].id, dialogueId);

    res.destroy();
  } finally {
    dom.restore();
  }
});

test('nameMode supports active-scope and click selection on background label, characters, and dialogue', () => {
  const { master, page, panel, manifest } = buildRichMaster();
  const dom = createMockDOM();
  const selectedEvents = [];

  try {
    const res = renderPage(dom.root, master, page, manifest, {
      selected: panel.id,
      activeItem: { type: 'background', id: 'background', panelId: panel.id },
      labels: true,
      nameMode: true,
      onSelect: () => {},
      onSelectElement: item => selectedEvents.push(item)
    });

    const bg = res.element.querySelector('.name-background');
    const bgLabel = res.element.querySelector('.name-background-label');
    const charBadge = res.element.querySelector('.name-character');

    assert.ok(bg.classList.contains('active-scope'), 'nameMode background must carry active-scope when selected');
    bgLabel.dispatchEvent({ type: 'click', clientX: 30, clientY: 30 });
    charBadge.dispatchEvent({ type: 'click', clientX: 90, clientY: 90 });

    assert.deepEqual(selectedEvents, [
      { type: 'background', id: 'background', panelId: panel.id, fromHandle: true },
      { type: 'character', id: 'character_primary', panelId: panel.id }
    ]);
    res.destroy();
  } finally {
    dom.restore();
  }
});

test('Studio UI styles and app script implement orange active-scope borders, card sync, and floating quick inspector modal', async () => {
  const mangaCss = await readFile(new URL('../public/manga.css', import.meta.url), 'utf8');
  const stylesCss = await readFile(new URL('../public/styles.css', import.meta.url), 'utf8');
  const appJs = await readFile(new URL('../public/app.mjs', import.meta.url), 'utf8');

  // Orange scope borders on canvas elements
  assert.match(mangaCss, /\.editor-view\s+\.panel-balloon\.active-scope\s*\{[^}]*#ff6600/);
  assert.match(mangaCss, /\.editor-view\s+\.panel-character\.active-scope\s*\{[^}]*#ff6600/);
  assert.match(mangaCss, /\.editor-view\s+\.panel-sfx\.active-scope\s*\{[^}]*#ff6600/);
  assert.match(mangaCss, /\.editor-view\s+\.panel-background\.active-scope\s*\{[^}]*#ff6600/);
  assert.match(mangaCss, /\.editor-view\s+\.panel-effects\.active-scope\s*\{[^}]*#ff6600/);
  assert.match(mangaCss, /\.panel-effect-chip\.active-scope\s*\{[^}]*#ff6600/);

  // Right panel card highlight and floating modal inspector
  assert.match(stylesCss, /\.dialogue-card\.active-card[^}]*\{[^}]*#ff6600/);
  assert.match(stylesCss, /\.quick-floating-inspector\s*\{[^}]*border:\s*2px solid #ff6600/);
  assert.match(stylesCss, /\.inspector-scope-banner\s*\{/);

  // Floating quick inspector behaviors & IME focus protection & sync
  assert.ok(appJs.includes('#quick-inspector-root'), 'Must mount independent overlay root for modal inspector');
  assert.ok(appJs.includes('function selectElement('), 'Must define selectElement handler');
  assert.ok(appJs.includes('function quickInspectorHTML('), 'Must build quick floating inspector UI');
  assert.ok(appJs.includes('function renderQuickInspector('), 'Must render quick inspector safely');
  assert.ok(appJs.includes("root.contains(activeElement)"), 'Must preserve focus/IME while typing inside quick inspector');
  assert.ok(appJs.includes('updateActiveScopeElements'), 'Must sync right panel focus to canvas active-scope outline');
  assert.ok(appJs.includes('updateActiveCardStyles'), 'Must sync canvas scope selection to right panel card highlight');
  assert.ok(appJs.includes("event.key==='Escape'&&quickInspectorVisible"), 'Escape key must close floating quick inspector');
});
