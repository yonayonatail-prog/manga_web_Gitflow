import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { panelLayers } from '../shared/model.mjs';
import { computePanelGeometry } from '../shared/panel-geometry.mjs';
import { renderPage, isPixelTransparent } from '../shared/renderer.mjs';

const minimal = JSON.parse(await readFile(new URL('../examples/scene3d_minimal/master.json', import.meta.url), 'utf8'));

function createMockDOM() {
  class ClassList {
    constructor(el) { this.el = el; this.set = new Set(); }
    add(...tokens) { tokens.forEach(t => this.set.add(t)); }
    remove(...tokens) { tokens.forEach(t => this.set.delete(t)); }
    contains(t) { return this.set.has(t); }
    toggle(t, f) { if (f ?? !this.set.has(t)) this.set.add(t); else this.set.delete(t); }
  }
  class MockElement {
    constructor(tagName) {
      this.tagName = tagName.toUpperCase();
      this.children = [];
      this.attributes = new Map();
      this.style = {};
      this.classList = new ClassList(this);
      this.dataset = new Proxy({}, {
        get: (_, p) => this.attributes.get('data-' + String(p)),
        set: (_, p, v) => { this.attributes.set('data-' + String(p), String(v)); return true; }
      });
    }
    get className() { return [...this.classList.set].join(' '); }
    set className(val) {
      this.classList.set.clear();
      String(val || '').split(/\s+/).filter(Boolean).forEach(t => this.classList.set.add(t));
    }
    append(...nodes) {
      for (const n of nodes) {
        if (typeof n === 'string') continue;
        this.children.push(n);
        n.parentNode = this;
      }
    }
    replaceChildren(...nodes) {
      this.children = [];
      this.append(...nodes);
    }
    cloneNode(deep = false) {
      const c = new MockElement(this.tagName.toLowerCase());
      for (const [k, v] of this.attributes) c.attributes.set(k, v);
      c.style = { ...this.style };
      if (deep) {
        for (const child of this.children) {
          const clonedChild = child.cloneNode ? child.cloneNode(true) : child;
          c.append(clonedChild);
        }
      }
      return c;
    }
    setAttribute(k, v) { this.attributes.set(k, String(v)); }
    getAttribute(k) { return this.attributes.get(k); }
    addEventListener() {}
    getBoundingClientRect() { return { left: 0, top: 0, width: 800, height: 1120 }; }
    querySelectorAll(sel) {
      const res = [];
      const walk = el => {
        if (sel === 'img' && el.tagName === 'IMG') res.push(el);
        if (sel.startsWith('.') && el.classList?.contains(sel.slice(1))) res.push(el);
        for (const c of el.children) walk(c);
      };
      walk(this);
      return res;
    }
    getContext() {
      return {
        scale() {}, save() {}, translate() {}, rotate() {}, strokeText() {}, fillText() {}, restore() {},
        measureText: () => ({ width: 100 }),
        clearRect() {}, drawImage() {},
        getImageData: () => ({ data: doc._mockPixelData ?? [0, 0, 0, 255] })
      };
    }
  }
  const doc = {
    _mockPixelData: [0, 0, 0, 255],
    createElement: tag => new MockElement(tag),
    createElementNS: (_, tag) => new MockElement(tag),
    fonts: { ready: new Promise(() => {}) }
  };
  const prev = {
    document: globalThis.document,
    ResizeObserver: globalThis.ResizeObserver,
    requestAnimationFrame: globalThis.requestAnimationFrame,
    devicePixelRatio: globalThis.devicePixelRatio
  };
  globalThis.document = doc;
  globalThis.ResizeObserver = class { observe() {} disconnect() {} };
  globalThis.requestAnimationFrame = cb => 1;
  globalThis.devicePixelRatio = 1;
  return {
    root: doc.createElement('div'),
    restore: () => {
      globalThis.document = prev.document;
      globalThis.ResizeObserver = prev.ResizeObserver;
      globalThis.requestAnimationFrame = prev.requestAnimationFrame;
      globalThis.devicePixelRatio = prev.devicePixelRatio;
    }
  };
}

test('R-04: タチキリ余白0維持テスト - page.trim がない場合は余白0のまま完全一致', () => {
  const pageSize = { width: 800, height: 1120 };
  const comp = {
    gutter_px: 10,
    tree: {
      t: 'split', dir: 'h', a: 0.5, b: 0.5,
      c: [{ t: 'leaf', panel_id: 'p1' }, { t: 'leaf', panel_id: 'p2' }]
    }
  };
  const geomNoTrim = computePanelGeometry(comp, pageSize, ['p1', 'p2']);
  const p1 = geomNoTrim.get('p1');
  const p2 = geomNoTrim.get('p2');
  
  assert.equal(p1.bounds.x, 0);
  assert.equal(p1.bounds.y, 0);
  assert.equal(p2.bounds.w, 800);
});

test('R-05: タチキリ指定 - panel.bleed を付けた辺のみが拡張される', () => {
  const pageSize = { width: 800, height: 1120 };
  const comp = {
    gutter_px: 10,
    tree: {
      t: 'split', dir: 'v', a: 0.5, b: 0.5,
      c: [{ t: 'leaf', panel_id: 'p1' }, { t: 'leaf', panel_id: 'p2' }]
    }
  };
  const trim = { margin_top: 40, margin_bottom: 40, margin_inside: 40, margin_outside: 40 };
  const bleeds = { p1: ['top', 'left'] };
  
  const geom = computePanelGeometry(comp, pageSize, ['p1', 'p2'], undefined, { trim, bleed_mm: 3, bleeds });
  const p1 = geom.get('p1');
  
  assert.ok(p1.bounds.x < 0, `bounds.x should be negative for bleed left: ${p1.bounds.x}`);
  assert.ok(p1.bounds.y < 0, `bounds.y should be negative for bleed top: ${p1.bounds.y}`);
});

test('R-08: 無人コマの合成 - panelLayers() が character_primary を補完しない', () => {
  const normalPanel = minimal.pages[0].panels[0];
  const normalLayers = panelLayers(normalPanel);
  assert.equal(normalLayers.some(l => l.id === 'character_primary'), true);

  const noFigPanel = minimal.pages[0].panels[1];
  const noFigLayers = panelLayers(noFigPanel);
  assert.equal(noFigLayers.some(l => l.id === 'character_primary'), false);
  assert.equal(noFigLayers.length, 1);
  assert.equal(noFigLayers[0].id, 'background');
});

test('R-02 & R-07: scene3d 背景の参照とぶち抜きレイヤーの描画', () => {
  const dom = createMockDOM();
  try {
    const manifest = {
      panels: {
        p001_01: {
          stages: {
            background: { file: '/assets/p001_01_bg.png' },
            segment: { file: '/assets/p001_01_cut.png' }
          }
        },
        p001_03: {
          stages: {
            background: { file: '/assets/p001_03_bg.png' },
            segment: { file: '/assets/p001_03_cut.png' }
          }
        }
      }
    };
    const res = renderPage(dom.root, minimal, minimal.pages[0], manifest);
    assert.ok(res.element, 'renderPage should return an element');

    // scene3d 背景の画像が生成されているか
    const imgs = dom.root.querySelectorAll('img');
    const bgImgs = imgs.filter(img => img.src === '/assets/p001_01_bg.png' || img.src === '/assets/p001_03_bg.png');
    assert.ok(bgImgs.length >= 2, 'scene3d background images must be rendered');

    // ぶち抜きレイヤーのzIndex検査 (p001_03 の character layer は z: 15 + 20 = 35)
    const charImgs = imgs.filter(img => img.classList.contains('panel-character'));
    const popout = charImgs.find(img => img.dataset.layerId === 'char_reach');
    assert.ok(popout, 'Popout character layer must exist');
    assert.equal(popout.style.zIndex, 35, 'Popout character zIndex must be elevated above panel border');
  } finally {
    dom.restore();
  }
});

test('人物透過画像のZインデックスを -1 にすると全てをぶち抜く前面描写になる', () => {
  const dom = createMockDOM();
  try {
    const fixture = structuredClone(minimal);
    // p001_01 のキャラクターレイヤーの z を -1 に設定
    const panel = fixture.pages[0].panels[0];
    panel.layers = [
      { id: 'bg', type: 'background', clip: 'panel' },
      { id: 'char_breakout', type: 'character', character_id: 'char_a', source: 'manual', asset: '/assets/mio.png', transform: { x: 0.8, y: -0.2, scale: 1.5, flip: false, z: -1 } }
    ];

    const manifest = {
      panels: {
        p001_01: { stages: { background: { file: '/assets/bg.png' } } },
        p001_02: { stages: {} },
        p001_03: { stages: {} }
      }
    };

    renderPage(dom.root, fixture, fixture.pages[0], manifest);

    // コマ要素の検証
    const panels = dom.root.querySelectorAll('.manga-panel');
    const p1 = panels.find(p => p.dataset.panelId === 'p001_01');
    assert.ok(p1, 'p001_01 panel element must exist');
    assert.ok(p1.classList.contains('has-breakout'), 'Panel with z=-1 character must have has-breakout class');
    assert.equal(p1.style.overflow, 'visible', 'Panel overflow must be visible to allow character to break out');
    assert.equal(p1.style.clipPath, 'none', 'Panel clipPath must be none to prevent cropping');
    assert.equal(p1.style.zIndex, '15', 'Panel zIndex must be elevated above normal panels');

    // 人物ノードの検証
    const chars = dom.root.querySelectorAll('.panel-character');
    const breakoutChar = chars.find(c => c.dataset.layerId === 'char_breakout');
    assert.ok(breakoutChar, 'Breakout character node must exist');
    assert.ok(breakoutChar.classList.contains('panel-character-breakout'), 'Breakout character must have panel-character-breakout class');
    assert.equal(breakoutChar.style.zIndex, 21, 'Breakout character zIndex must be elevated above borders and background');
  } finally {
    dom.restore();
  }
});

test('編集時の干渉防止: 選択中コマの z-index 浮上（通常コマ30、ぶち抜きコマ35）', () => {
  const dom = createMockDOM();
  try {
    const fixture = structuredClone(minimal);
    fixture.pages[0].panels[0].layers = [
      { id: 'bg', type: 'background' },
      { id: 'char_breakout', type: 'character', character_id: 'char_a', source: 'manual', asset: '/assets/mio.png', transform: { x: 0, y: 0, scale: 1, flip: false, z: -1 } }
    ];
    const manifest = { panels: { p001_01: { stages: {} }, p001_02: { stages: {} }, p001_03: { stages: {} } } };

    // ぶち抜きコマ（p001_01）を選択中
    renderPage(dom.root, fixture, fixture.pages[0], manifest, { selected: 'p001_01' });
    let panels = dom.root.querySelectorAll('.manga-panel');
    let p1 = panels.find(p => p.dataset.panelId === 'p001_01');
    assert.equal(p1.style.zIndex, '35', 'ぶち抜きコマを選択したときは z-index 35 に浮上すること');

    // 通常コマ（p001_02）を選択中
    dom.root.replaceChildren();
    renderPage(dom.root, fixture, fixture.pages[0], manifest, { selected: 'p001_02' });
    panels = dom.root.querySelectorAll('.manga-panel');
    let p2 = panels.find(p => p.dataset.panelId === 'p001_02');
    assert.equal(p2.style.zIndex, '30', '通常コマを選択したときは z-index 30 に浮上すること');
  } finally {
    dom.restore();
  }
});

test('編集時の干渉防止: layer.locked による人物レイヤーのロック (is-locked クラス)', () => {
  const dom = createMockDOM();
  try {
    const fixture = structuredClone(minimal);
    fixture.pages[0].panels[0].layers = [
      { id: 'bg', type: 'background' },
      { id: 'char_locked', type: 'character', character_id: 'char_a', source: 'manual', asset: '/assets/mio.png', locked: true, transform: { x: 0, y: 0, scale: 1, flip: false, z: -1 } }
    ];
    const manifest = { panels: { p001_01: { stages: {} } } };

    renderPage(dom.root, fixture, fixture.pages[0], manifest);
    const chars = dom.root.querySelectorAll('.panel-character');
    const lockedChar = chars.find(c => c.dataset.layerId === 'char_locked');
    assert.ok(lockedChar, 'char_locked 人物要素が存在すること');
    assert.ok(lockedChar.classList.contains('is-locked'), 'locked: true の人物レイヤーは is-locked クラスを持つこと');
  } finally {
    dom.restore();
  }
});

test('編集時の干渉防止: isPixelTransparent による透過アルファ判定 (Alpha Hit-Testing)', () => {
  const dom = createMockDOM();
  try {
    const img = dom.root.children[0] ?? globalThis.document.createElement('img');
    img.naturalWidth = 100;
    img.naturalHeight = 100;
    img.getBoundingClientRect = () => ({ left: 0, top: 0, width: 100, height: 100 });

    // 透明ピクセル (アルファ = 0)
    globalThis.document._mockPixelData = [0, 0, 0, 0];
    const transparentResult = isPixelTransparent(img, 50, 50);
    assert.equal(transparentResult, true, 'アルファ値 < 15 のピクセルは透明と判定されること');

    // 不透明ピクセル (アルファ = 255)
    globalThis.document._mockPixelData = [255, 0, 0, 255];
    const opaqueResult = isPixelTransparent(img, 50, 50);
    assert.equal(opaqueResult, false, 'アルファ値 >= 15 のピクセルは不透明と判定されること');
  } finally {
    dom.restore();
  }
});

test('斜めコマ（composition）でのぶち抜き: 余白の白塗りおよびポインター遮断の防止ルール', async () => {
  const css = await readFile(new URL('../public/manga.css', import.meta.url), 'utf8');

  // .manga-composition .manga-panel は背景が透明で、ポリゴン外の矩形余白が白く塗られないこと
  assert.match(
    css,
    /\.manga-composition\s+\.manga-panel\s*\{[^}]*background:\s*transparent/i,
    '.manga-composition .manga-panel は background: transparent を持つこと'
  );

  // .manga-panel.has-breakout は背景が透明かつ pointer-events: none で背後コマへの余白侵入・遮断を防ぐこと
  assert.match(
    css,
    /\.manga-panel\.has-breakout\s*\{[^}]*background:\s*transparent!important/i,
    '.manga-panel.has-breakout は background: transparent!important を持つこと'
  );
  assert.match(
    css,
    /\.manga-panel\.has-breakout\s*\{[^}]*pointer-events:\s*none/i,
    '.manga-panel.has-breakout は pointer-events: none を持つこと'
  );

  // .manga-panel.has-breakout > * は pointer-events: auto で子要素（キャラ本体など）の操作を維持すること
  assert.match(
    css,
    /\.manga-panel\.has-breakout\s*>\s*\*\s*\{[^}]*pointer-events:\s*auto/i,
    '.manga-panel.has-breakout > * は pointer-events: auto を持つこと'
  );

  // コマの地塗り（白背景）は clipPath が適用される .panel-body が担当すること
  assert.match(
    css,
    /\.panel-body\s*\{[^}]*background:\s*white/i,
    '.panel-body は background: white を持ち、ポリゴンクリップ内部のみを白地で満たすこと'
  );
});
