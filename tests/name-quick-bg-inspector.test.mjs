import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { createReferenceAssetsController } from '../public/reference-assets-panel.mjs';
import { openSketchLayerEditor } from '../public/sketch-layer-editor.mjs';

test('Name-mode quick background controller renders quick controls, compact ref list, and syncs origin/purpose', async () => {
  const samplePanel = {
    id: 'p001_01',
    visual: { character: 'mio', width: 768, height: 1024 },
    reference_assets: [
      {
        id: 'sk_1',
        path: 'master/references/p001_01/sk_1.png',
        origin: 'sketch',
        purpose: 'composition',
        role: 'sketch_layer',
        scope: 'panel',
        enabled: true,
        label: '手描きラフ (全体)'
      },
      {
        id: 'prev_1',
        path: 'master/references/p001_01/prev_1.png',
        origin: 'blender',
        purpose: 'pose',
        role: 'previs_char',
        scope: 'character',
        character_id: 'mio',
        enabled: false,
        label: 'blender_previs.png'
      }
    ]
  };

  let sketchOpts = null;
  let renderCount = 0;
  let refreshQuickCount = 0;
  let refreshQuickForce = null;
  let updateCount = 0;

  const ctrl = createReferenceAssetsController({
    currentPanel: () => samplePanel,
    changed: () => false,
    api: async () => ({}),
    toast: () => {},
    esc: v => String(v ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c])),
    options: (list, cur) => list.map(([v, l]) => `<option value="${v}"${v === cur ? ' selected' : ''}>${l}</option>`).join(''),
    icon: n => `<i data-icon="${n}"></i>`,
    updateDraft: () => { updateCount++; },
    render: () => { renderCount++; },
    refreshQuickInspector: force => { refreshQuickCount++; refreshQuickForce = force; },
    openCommitModal: () => {},
    openSketchEditor: opts => { sketchOpts = opts; },
    getFileInput: () => null,
    applyUploadedAssetFile: async () => {}
  });

  const controlsHtml = ctrl.renderQuickControls(samplePanel);
  assert.ok(controlsHtml.includes('3Dプリビズ・ラフ参照'));
  assert.ok(controlsHtml.includes('data-quick-ref-purpose'));
  assert.ok(controlsHtml.includes('data-quick-ref-origin'));
  assert.ok(controlsHtml.includes('data-action="open-sketch-editor"'));
  assert.ok(controlsHtml.includes('下書きラフエディタ'));
  assert.ok(!controlsHtml.includes('下敷き上に手描きラフを描く'));
  assert.ok(controlsHtml.includes('data-action="add-reference-asset"'));
  assert.ok(controlsHtml.includes('画像ファイルを追加'));

  const listHtml = ctrl.renderQuickRefList(samplePanel, [{ id: 'mio', name: '久遠 澪' }]);
  assert.ok(listHtml.includes('登録済みのプリビズ・ラフ'));
  assert.ok(listHtml.includes('2件'));
  assert.ok(listHtml.includes('data-edit-sketch-ref="sk_1"'));
  assert.ok(listHtml.includes('data-replace-ref="prev_1"'));
  assert.ok(listHtml.includes('data-delete-ref="prev_1"'));
  assert.ok(listHtml.includes('久遠 澪'));
  assert.equal(ctrl.renderQuickRefList({ id: 'p_empty', reference_assets: [] }, []), '');

  // Changing origin & purpose via quick inspector attributes updates controller state and refreshes quick inspector with focus preservation
  assert.equal(ctrl.handleChange({ dataset: { quickRefOrigin: '' }, value: 'blender' }), true);
  assert.equal(ctrl.getState().uploadOrigin, 'blender');
  assert.equal(refreshQuickForce, true);

  assert.equal(ctrl.handleChange({ dataset: { quickRefPurpose: '' }, value: 'pose' }), true);
  assert.equal(ctrl.getState().uploadPurpose, 'pose');

  ctrl.handleClick({ dataset: { action: 'open-sketch-editor' } });
  assert.equal(sketchOpts?.initialPurpose, 'pose');

  assert.equal(ctrl.handleChange({ dataset: { quickRefPurpose: '' }, value: 'control' }), true);
  const controlHtml = ctrl.renderQuickControls(samplePanel);
  assert.ok(controlHtml.includes('data-quick-ref-control-type'));
  assert.equal(ctrl.handleChange({ dataset: { quickRefControlType: '' }, value: 'depth' }), true);
  assert.equal(ctrl.getState().uploadControlType, 'depth');

  // Toggle ref enabled from quick list
  assert.equal(ctrl.handleChange({ dataset: { refEnabled: 'prev_1' }, checked: true }), true);
  assert.equal(samplePanel.reference_assets.find(r => r.id === 'prev_1').enabled, true);
  assert.ok(updateCount >= 1 && renderCount >= 1 && refreshQuickCount >= 1);
});

test('Uploading a blender 3D pre-vis reference assigns previs_all role automatically', async () => {
  const samplePanel = {
    id: 'p001_01',
    visual: { character: 'mio', width: 768, height: 1024 }
  };
  const prevFetch = globalThis.fetch;
  globalThis.fetch = async () => ({
    ok: true,
    json: async () => ({
      id: 'ref_blender_1',
      path: 'master/references/p001_01/ref_blender_1.png',
      sha256: 'a'.repeat(64)
    })
  });
  try {
    const ctrl = createReferenceAssetsController({
      currentPanel: () => samplePanel,
      changed: () => false,
      api: async () => ({}),
      toast: () => {},
      esc: v => String(v ?? ''),
      options: () => '',
      icon: () => '',
      updateDraft: () => {},
      render: () => {},
      refreshQuickInspector: () => {},
      openCommitModal: () => {},
      openSketchEditor: () => {},
      getFileInput: () => null,
      applyUploadedAssetFile: async () => {}
    });
    ctrl.handleChange({ dataset: { quickRefOrigin: '' }, value: 'blender' });
    ctrl.handleChange({ dataset: { quickRefPurpose: '' }, value: 'composition' });
    await ctrl.handleFileInputChange({
      target: {
        files: [{ name: 'scene_previs.png', type: 'image/png' }],
        value: 'C:\\fakepath\\scene_previs.png'
      }
    });
    assert.equal(samplePanel.reference_assets.length, 1);
    assert.equal(samplePanel.reference_assets[0].origin, 'blender');
    assert.equal(samplePanel.reference_assets[0].role, 'previs_all');
  } finally {
    globalThis.fetch = prevFetch;
  }
});

test('openSketchLayerEditor supports custom title and initialPurpose while preserving default heading', () => {
  let renderedModalHtml = '';
  const fakeEl = () => ({
    value: '',
    textContent: '',
    innerHTML: '',
    disabled: false,
    checked: false,
    classList: { toggle() {} },
    addEventListener() {},
    setPointerCapture() {},
    getBoundingClientRect: () => ({ left: 0, top: 0, width: 400, height: 500 }),
    getContext: () => ({
      getImageData: () => ({}),
      clearRect() {},
      putImageData() {},
      drawImage() {},
      save() {},
      restore() {},
      beginPath() {},
      arc() {},
      fill() {},
      moveTo() {},
      lineTo() {},
      stroke() {}
    })
  });
  const fakeDialog = {
    querySelector: sel => fakeEl(),
    querySelectorAll: () => [],
    close() {}
  };
  const modal = html => {
    renderedModalHtml = html;
    return fakeDialog;
  };
  const basePanel = {
    id: 'p001_01',
    visual: { character: 'mio', width: 768, height: 1024 },
    reference_assets: []
  };

  openSketchLayerEditor({
    modal,
    heading: t => `<h2>${t}</h2>`,
    esc: v => String(v ?? ''),
    options: (list, cur) => list.map(([v, l]) => `<option value="${v}"${v === cur ? ' selected' : ''}>${l}</option>`).join(''),
    notify: () => {},
    getPanel: () => basePanel,
    getCharacters: () => [{ id: 'mio', name: '久遠 澪' }],
    uploadSketchPng: async () => ({}),
    onSaved: () => {},
    title: '下書きラフエディタ',
    initialPurpose: 'pose'
  });
  assert.ok(renderedModalHtml.includes('<h2>下書きラフエディタ</h2>'));
  assert.ok(renderedModalHtml.includes('<option value="pose" selected>人物のポーズ</option>'));

  openSketchLayerEditor({
    modal,
    heading: t => `<h2>${t}</h2>`,
    esc: v => String(v ?? ''),
    options: (list, cur) => list.map(([v, l]) => `<option value="${v}"${v === cur ? ' selected' : ''}>${l}</option>`).join(''),
    notify: () => {},
    getPanel: () => basePanel,
    getCharacters: () => [{ id: 'mio', name: '久遠 澪' }],
    uploadSketchPng: async () => ({}),
    onSaved: () => {}
  });
  assert.ok(renderedModalHtml.includes('<h2>3Dプリビズ下敷き ＋ 手描きラフ編集</h2>'));
});

test('app.mjs and styles.css wire Name-only quick background layout, voice input, and editor-mode preservation', async () => {
  const [appJs, stylesCss] = await Promise.all([
    readFile(new URL('../public/app.mjs', import.meta.url), 'utf8'),
    readFile(new URL('../public/styles.css', import.meta.url), 'utf8')
  ]);

  // View-scoped switch keeps 素材配置 (view !== 'name') untouched and uses quickNameBackgroundHTML for ネーム
  assert.ok(appJs.includes("function quickNameBackgroundHTML("));
  assert.ok(appJs.includes("body=view==='name'\n      ?quickNameBackgroundHTML(panel,bgT,isImageBg,bgTypeOpts)\n      :`"));
  assert.ok(appJs.includes("const isNameBg=view==='name'&&activeItem.type==='background';"));
  assert.ok(appJs.includes("quick-floating-inspector${isNameBg?' is-name-bg':''}"));

  // Two-column controls, static effect, transforms (disabled when !isImageBg), ref controls, bg.prompt + direction tabs + voice
  assert.ok(appJs.includes('data-quick-static-effect'));
  assert.ok(appJs.includes('refAssetsUI.renderQuickControls(panel)'));
  assert.ok(appJs.includes('refAssetsUI.renderQuickRefList(panel,draft.characters)'));
  assert.ok(appJs.includes('data-quick-bg-prompt'));
  assert.ok(appJs.includes('data-quick-panel-direction'));
  assert.ok(appJs.includes("targetType:'background_prompt'"));
  assert.ok(appJs.includes("session.targetType==='background_prompt'"));
  assert.ok(appJs.includes("title:view==='name'?'下書きラフエディタ':undefined"));
  assert.ok(appJs.includes('refAssetsUI.handleClick(button)'));
  assert.ok(appJs.includes('refAssetsUI.handleChange(input)'));

  // Styles support 2-column layout and floating textarea mic button
  assert.match(stylesCss, /\.quick-floating-inspector\.is-name-bg\s*\{/);
  assert.match(stylesCss, /\.quick-name-bg-grid\s*\{/);
  assert.match(stylesCss, /\.quick-textarea-mic-wrap\s*\{/);
  assert.match(stylesCss, /\.quick-textarea-mic-float\s*\{/);
  assert.match(stylesCss, /\.quick-ref-list\s*\{/);
});

test('openSketchLayerEditor renders underlay images with sketch-underlay-img matching styles.css contain rules', async () => {
  const stylesCss = await readFile(new URL('../public/styles.css', import.meta.url), 'utf8');
  const ruleMatch = stylesCss.match(/\.sketch-underlay-img\s*\{([^}]*)\}/);
  assert.ok(ruleMatch, '.sketch-underlay-img CSS rule must exist');
  assert.match(ruleMatch[1], /width:\s*100%/);
  assert.match(ruleMatch[1], /height:\s*100%/);
  assert.match(ruleMatch[1], /object-fit:\s*contain/);

  const elementsBySel = new Map();
  const makeEl = sel => {
    if (elementsBySel.has(sel)) return elementsBySel.get(sel);
    const el = {
      value: '',
      textContent: '',
      innerHTML: '',
      disabled: false,
      checked: false,
      classList: { toggle() {} },
      addEventListener() {},
      setPointerCapture() {},
      getBoundingClientRect: () => ({ left: 0, top: 0, width: 540, height: 405 }),
      getContext: () => ({
        getImageData: () => ({}),
        clearRect() {},
        putImageData() {},
        drawImage() {},
        save() {},
        restore() {},
        beginPath() {},
        arc() {},
        fill() {},
        moveTo() {},
        lineTo() {},
        stroke() {}
      })
    };
    elementsBySel.set(sel, el);
    return el;
  };
  const fakeDialog = {
    querySelector: sel => makeEl(sel),
    querySelectorAll: () => [],
    close() {}
  };
  const panelWithUnderlays = {
    id: 'p001_01',
    visual: { character: 'mio', width: 1024, height: 768 },
    layers: [{ id: 'char_mio', type: 'character', character_id: 'mio', frame_aligned: true, transform: { x: 0.5, y: 0, scale: 1, flip: false, z: 1 } }],
    reference_assets: [
      { id: 'prev_all', path: 'master/references/p001_01/all.png', origin: 'blender', purpose: 'composition', role: 'previs_all', scope: 'panel', enabled: true },
      { id: 'prev_mio', path: 'master/references/p001_01/mio.png', origin: 'blender', purpose: 'pose', role: 'previs_char', scope: 'character', character_id: 'mio', layer_id: 'char_mio', enabled: true },
      { id: 'sk_other', path: 'master/references/p001_01/other.png', origin: 'sketch', purpose: 'composition', role: 'sketch_layer', scope: 'panel', enabled: true }
    ]
  };

  openSketchLayerEditor({
    modal: () => fakeDialog,
    heading: t => `<h2>${t}</h2>`,
    esc: v => String(v ?? ''),
    options: (list, cur) => list.map(([v, l]) => `<option value="${v}"${v === cur ? ' selected' : ''}>${l}</option>`).join(''),
    notify: () => {},
    getPanel: () => panelWithUnderlays,
    getCharacters: () => [{ id: 'mio', name: '久遠 澪' }],
    uploadSketchPng: async () => ({}),
    onSaved: () => {},
    initialCharacterId: 'mio',
    initialLayerId: 'char_mio'
  });

  const underlayHtml = elementsBySel.get('#sk-underlay-stack')?.innerHTML ?? '';
  assert.ok(underlayHtml.includes('class="sketch-underlay-img is-primary"'));
  assert.ok(underlayHtml.includes('class="sketch-underlay-img is-secondary"'));
  assert.ok(underlayHtml.includes('class="sketch-underlay-img kind-sketch_layer"'));
  assert.ok(!underlayHtml.includes('sk-underlay-img'));
});
