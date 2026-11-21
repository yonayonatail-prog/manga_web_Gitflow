import { mergeCompositePreviewLayers } from '../shared/reference-assets.mjs';

export const resolveReferenceUrl = relPath => `/api/reference-asset?path=${encodeURIComponent(String(relPath ?? ''))}`;

export function selectSketchUnderlay(panel, { characterId = null, layerId = null, editRefId = null } = {}) {
  const refs = Array.isArray(panel?.reference_assets) ? panel.reference_assets : [];
  const existingSketch = editRefId
    ? (refs.find(r => r && r.id === editRefId) ?? null)
    : refs.find(r => r && r.role === 'sketch_layer' && (
        (!characterId && !layerId && r.scope !== 'character')
        || (layerId && r.layer_id === layerId)
        || (characterId && r.character_id === characterId)
      )) ?? null;

  const effCharId = characterId ?? existingSketch?.character_id ?? null;
  const effLayerId = layerId ?? existingSketch?.layer_id ?? null;
  const targetScope = (effCharId || effLayerId) ? 'character' : 'panel';

  const previsAll = refs.find(r => r && r.role === 'previs_all' && r.enabled !== false)
    ?? refs.find(r => r && r.role === 'previs_all')
    ?? (panel?.pose_control?.composite_previs ? { id: 'blender_previs_all', path: panel.pose_control.composite_previs, role: 'previs_all', origin: 'blender' } : null);

  const previsChar = (effCharId || effLayerId)
    ? (refs.find(r => r && r.role === 'previs_char' && ((effLayerId && r.layer_id === effLayerId) || (effCharId && r.character_id === effCharId)))
      ?? (() => {
        const layer = (panel?.layers ?? []).find(l => (effLayerId && l.id === effLayerId) || (effCharId && l.character_id === effCharId));
        return layer?.pose_assets?.pose
          ? { id: `blender_pose_${effCharId || layer.id}`, path: layer.pose_assets.pose, role: 'previs_char', origin: 'blender', character_id: effCharId || layer.character_id, layer_id: layer.id }
          : null;
      })())
    : null;

  const primaryUnderlay = targetScope === 'character' ? (previsChar ?? previsAll) : (previsAll ?? refs.find(r => r && r.origin === 'blender' && r.role !== 'mask') ?? null);
  const secondaryUnderlay = targetScope === 'character' && previsChar && previsAll && previsChar.path !== previsAll.path ? previsAll : null;

  const siblingSketches = refs.filter(r =>
    r && r.enabled !== false && r.role === 'sketch_layer' && r.id !== existingSketch?.id
  );

  return {
    targetScope,
    characterId: effCharId,
    layerId: effLayerId,
    existingSketch,
    primaryUnderlay,
    secondaryUnderlay,
    siblingSketches
  };
}

export function createSketchStrokeHistory(maxSnapshots = 20) {
  const limit = Math.max(2, Number(maxSnapshots) || 20);
  const snapshots = [];
  return {
    push(snapshot) {
      snapshots.push(snapshot);
      if (snapshots.length > limit) snapshots.shift();
      return snapshots.length;
    },
    undo() {
      if (snapshots.length <= 1) return null;
      snapshots.pop();
      return snapshots.at(-1) ?? null;
    },
    clear(emptySnapshot) {
      snapshots.length = 0;
      if (emptySnapshot !== undefined) snapshots.push(emptySnapshot);
      return 0;
    },
    canUndo: () => snapshots.length > 1,
    size: () => snapshots.length,
    current: () => snapshots.at(-1) ?? null
  };
}

export function buildSketchReferenceRecord({
  uploadResult,
  origin = 'sketch',
  purpose = 'composition',
  targetScope = 'panel',
  characterId = null,
  layerId = null,
  underlayRefId = null,
  existingRef = null,
  label = null,
  note = null
}) {
  const safePurpose = ['composition', 'pose', 'style'].includes(purpose) ? purpose : 'composition';
  const scope = (targetScope === 'character' && (characterId || layerId)) ? 'character' : 'panel';
  const defaultLabel = scope === 'character'
    ? `手描きラフ (${characterId || layerId})`
    : '手描きラフ (全体)';
  const base = existingRef ? { ...existingRef } : {};
  const record = {
    ...base,
    id: uploadResult.id,
    path: uploadResult.path,
    origin: origin || 'sketch',
    purpose: safePurpose,
    enabled: existingRef ? existingRef.enabled !== false : true,
    scope,
    role: 'sketch_layer',
    label: (label ?? existingRef?.label ?? defaultLabel).slice(0, 160),
    sha256: uploadResult.sha256,
    created_at: existingRef?.created_at ?? new Date().toISOString()
  };
  delete record.control_type;
  if (scope === 'character') {
    if (characterId) record.character_id = characterId;
    if (layerId) record.layer_id = layerId;
  } else {
    delete record.character_id;
    delete record.layer_id;
  }
  if (underlayRefId) record.underlay_ref_id = underlayRefId;
  else delete record.underlay_ref_id;
  if (note !== null && note !== undefined) record.note = String(note).slice(0, 500);
  return record;
}

export function computeSketchCanvasDimensions(panel, maxEdge = 960) {
  const w = Number(panel?.visual?.width) || 768;
  const h = Number(panel?.visual?.height) || 1024;
  const scale = Math.min(1, maxEdge / Math.max(w, h));
  return {
    width: Math.max(128, Math.round(w * scale)),
    height: Math.max(128, Math.round(h * scale))
  };
}

export function openSketchLayerEditor({
  modal,
  heading,
  esc,
  options,
  notify,
  getPanel,
  getCharacters,
  uploadSketchPng,
  onSaved,
  initialCharacterId = null,
  initialLayerId = null,
  initialPurpose = null,
  editRefId = null,
  title = null
}) {
  const panel = getPanel();
  if (!panel) {
    notify('コマが選択されていません', true);
    return null;
  }

  const characters = getCharacters() ?? [];
  const panelCharLayers = (panel.layers ?? []).filter(l => l?.type === 'character');
  const scopeChoices = [['panel', 'コマ全体構図']];
  for (const layer of panelCharLayers) {
    const ch = characters.find(c => c.id === layer.character_id);
    scopeChoices.push([`character:${layer.character_id}:${layer.id}`, `人物別 · ${ch?.name ?? layer.character_id} (${layer.id})`]);
  }
  for (const ch of characters) {
    if (!panelCharLayers.some(l => l.character_id === ch.id)) {
      scopeChoices.push([`character:${ch.id}:`, `人物別 · ${ch.name}`]);
    }
  }

  const initScopeKey = initialCharacterId
    ? `character:${initialCharacterId}:${initialLayerId ?? panelCharLayers.find(l => l.character_id === initialCharacterId)?.id ?? ''}`
    : (editRefId ? (() => {
      const r = (panel.reference_assets ?? []).find(x => x.id === editRefId);
      return r?.scope === 'character' && r.character_id
        ? `character:${r.character_id}:${r.layer_id ?? ''}`
        : 'panel';
    })() : 'panel');

  const dims = computeSketchCanvasDimensions(panel, 960);
  let activeScopeKey = scopeChoices.some(([k]) => k === initScopeKey) ? initScopeKey : 'panel';
  let currentEditRefId = editRefId;
  let tool = 'pen';
  let brushColor = '#111111';
  let brushSize = 4;
  let underlayOpacity = 0.48;
  let showCompositeSiblings = true;
  let purpose = ['composition', 'pose', 'style'].includes(initialPurpose) ? initialPurpose : 'composition';
  const modalTitle = title || '3Dプリビズ下敷き ＋ 手描きラフ編集';

  const dialog = modal(`${heading(modalTitle)}
    <div class="sketch-editor-shell">
      <div class="sketch-toolbar">
        <label class="field sketch-field"><span>対象</span><select id="sk-target">${options(scopeChoices, activeScopeKey)}</select></label>
        <label class="field sketch-field"><span>用途</span><select id="sk-purpose">${options([['composition', '構図・カメラアングル'], ['pose', '人物のポーズ'], ['style', '作画スタイル']], purpose)}</select></label>
        <label class="field sketch-field"><span>下敷き濃度 <span id="sk-opacity-val">48%</span></span><input type="range" id="sk-opacity" min="0" max="1" step="0.05" value="${underlayOpacity}"></label>
        <label class="learning-include-toggle"><input type="checkbox" id="sk-composite-preview" checked> 他人物・採用素材と合成プレビュー</label>
      </div>
      <div class="sketch-tools-row">
        <div class="quick-btn-group" role="group" aria-label="描画ツール">
          <button type="button" class="quick-btn active" data-sk-tool="pen">ペン</button>
          <button type="button" class="quick-btn" data-sk-tool="eraser">消しゴム</button>
        </div>
        <div class="quick-btn-group" role="group" aria-label="ペンの色">
          <button type="button" class="quick-btn active" data-sk-color="#111111">黒線</button>
          <button type="button" class="quick-btn" data-sk-color="#2563eb">青アタリ</button>
          <button type="button" class="quick-btn" data-sk-color="#dc2626">赤修正</button>
        </div>
        <label class="field sketch-field-inline"><span>太さ</span><select id="sk-size">${options([['2', '2px'], ['4', '4px'], ['8', '8px'], ['14', '14px']], String(brushSize))}</select></label>
        <button type="button" class="small" id="sk-undo" disabled>元に戻す</button>
        <button type="button" class="small quiet danger" id="sk-clear">クリア</button>
      </div>
      <p class="help-text" id="sk-underlay-status" style="margin:4px 0 8px"></p>
      <div class="sketch-stage-wrap">
        <div class="sketch-stage" id="sk-stage" style="aspect-ratio:${dims.width} / ${dims.height};">
          <div class="sketch-underlay-stack" id="sk-underlay-stack"></div>
          <canvas id="sk-canvas" width="${dims.width}" height="${dims.height}"></canvas>
        </div>
      </div>
      <p class="help-text" style="margin-top:6px">ラフ線のみを透明PNG（<code>role: sketch_layer</code>）として3Dプリビズと別レイヤーで保存します。</p>
      <div class="modal-actions">
        <button type="button" data-close>キャンセル</button>
        <button type="button" class="primary" id="sk-save">ラフ層を保存</button>
      </div>
    </div>`);

  const targetSel = dialog.querySelector('#sk-target');
  const purposeSel = dialog.querySelector('#sk-purpose');
  const opacityInput = dialog.querySelector('#sk-opacity');
  const opacityVal = dialog.querySelector('#sk-opacity-val');
  const compCheckbox = dialog.querySelector('#sk-composite-preview');
  const sizeSel = dialog.querySelector('#sk-size');
  const undoBtn = dialog.querySelector('#sk-undo');
  const clearBtn = dialog.querySelector('#sk-clear');
  const saveBtn = dialog.querySelector('#sk-save');
  const statusEl = dialog.querySelector('#sk-underlay-status');
  const underlayStack = dialog.querySelector('#sk-underlay-stack');
  const canvas = dialog.querySelector('#sk-canvas');
  const ctx = canvas.getContext('2d');
  const history = createSketchStrokeHistory(20);

  const snapshot = () => ctx.getImageData(0, 0, canvas.width, canvas.height);
  const refreshUndo = () => { undoBtn.disabled = !history.canUndo(); };
  history.push(snapshot());

  const parseScope = key => {
    if (!key || key === 'panel') return { targetScope: 'panel', characterId: null, layerId: null };
    const [, cid, lid] = key.split(':');
    return { targetScope: 'character', characterId: cid || null, layerId: lid || null };
  };

  let activeSelection = null;

  function renderUnderlayStack() {
    const scope = parseScope(activeScopeKey);
    activeSelection = selectSketchUnderlay(panel, { ...scope, editRefId: currentEditRefId });
    if (activeSelection.existingSketch?.purpose) {
      purpose = activeSelection.existingSketch.purpose;
      purposeSel.value = purpose;
    }

    const imgElements = [];
    if (activeSelection.secondaryUnderlay) {
      imgElements.push({ src: resolveReferenceUrl(activeSelection.secondaryUnderlay.path), opacity: underlayOpacity * 0.45, cls: 'sketch-underlay-img is-secondary' });
    }
    if (activeSelection.primaryUnderlay) {
      imgElements.push({ src: resolveReferenceUrl(activeSelection.primaryUnderlay.path), opacity: underlayOpacity, cls: 'sketch-underlay-img is-primary' });
    }
    if (showCompositeSiblings) {
      for (const layer of mergeCompositePreviewLayers(panel, { includeAdopted: true })) {
        if (layer.kind === 'sketch_layer' && layer.id === activeSelection.existingSketch?.id) continue;
        if (layer.kind === 'previs_all' || layer.kind === 'previs_char') continue;
        imgElements.push({
          src: layer.src,
          opacity: layer.kind === 'generated_asset' ? 0.55 : 0.72,
          cls: `sketch-underlay-img kind-${layer.kind}`
        });
      }
    }

    underlayStack.innerHTML = imgElements.map(item =>
      `<img src="${esc(item.src)}" alt="" class="${esc(item.cls)}" style="opacity:${item.opacity}" draggable="false">`
    ).join('');

    statusEl.textContent = activeSelection.primaryUnderlay
      ? `下敷き: ${activeSelection.primaryUnderlay.label || activeSelection.primaryUnderlay.path}${activeSelection.existingSketch ? ' · 既存ラフを編集中' : ' · 新規ラフ層'}`
      : '3Dプリビズ下敷きなし（白地の上に直接透明ラフを描けます）';
  }

  function loadExistingSketchOnCanvas() {
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    history.clear(snapshot());
    refreshUndo();
    const existing = activeSelection?.existingSketch;
    if (!existing?.path) return;
    const img = new Image();
    img.onload = () => {
      ctx.clearRect(0, 0, canvas.width, canvas.height);
      ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
      history.clear(snapshot());
      refreshUndo();
    };
    img.src = resolveReferenceUrl(existing.path);
  }

  renderUnderlayStack();
  loadExistingSketchOnCanvas();

  targetSel.onchange = () => {
    activeScopeKey = targetSel.value;
    currentEditRefId = null;
    renderUnderlayStack();
    loadExistingSketchOnCanvas();
  };
  purposeSel.onchange = () => { purpose = purposeSel.value; };
  opacityInput.oninput = () => {
    underlayOpacity = Number(opacityInput.value);
    opacityVal.textContent = `${Math.round(underlayOpacity * 100)}%`;
    renderUnderlayStack();
  };
  compCheckbox.onchange = () => {
    showCompositeSiblings = compCheckbox.checked;
    renderUnderlayStack();
  };
  sizeSel.onchange = () => { brushSize = Number(sizeSel.value); };

  dialog.querySelectorAll('[data-sk-tool]').forEach(btn => {
    btn.onclick = () => {
      tool = btn.dataset.skTool;
      dialog.querySelectorAll('[data-sk-tool]').forEach(b => b.classList.toggle('active', b === btn));
    };
  });
  dialog.querySelectorAll('[data-sk-color]').forEach(btn => {
    btn.onclick = () => {
      brushColor = btn.dataset.skColor;
      tool = 'pen';
      dialog.querySelectorAll('[data-sk-tool]').forEach(b => b.classList.toggle('active', b.dataset.skTool === 'pen'));
      dialog.querySelectorAll('[data-sk-color]').forEach(b => b.classList.toggle('active', b === btn));
    };
  });

  undoBtn.onclick = () => {
    const prev = history.undo();
    if (prev) ctx.putImageData(prev, 0, 0);
    refreshUndo();
  };
  clearBtn.onclick = () => {
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    history.push(snapshot());
    refreshUndo();
  };

  let drawing = false;
  let lastPt = null;
  const canvasPoint = event => {
    const rect = canvas.getBoundingClientRect();
    return {
      x: (event.clientX - rect.left) * (canvas.width / Math.max(1, rect.width)),
      y: (event.clientY - rect.top) * (canvas.height / Math.max(1, rect.height))
    };
  };

  canvas.addEventListener('pointerdown', event => {
    if (event.button !== 0) return;
    event.preventDefault();
    drawing = true;
    lastPt = canvasPoint(event);
    canvas.setPointerCapture(event.pointerId);
    ctx.save();
    ctx.globalCompositeOperation = tool === 'eraser' ? 'destination-out' : 'source-over';
    ctx.fillStyle = brushColor;
    ctx.beginPath();
    ctx.arc(lastPt.x, lastPt.y, Math.max(1, brushSize / 2), 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();
  });

  canvas.addEventListener('pointermove', event => {
    if (!drawing || !lastPt) return;
    const pt = canvasPoint(event);
    ctx.save();
    ctx.globalCompositeOperation = tool === 'eraser' ? 'destination-out' : 'source-over';
    ctx.strokeStyle = brushColor;
    ctx.lineWidth = brushSize;
    ctx.lineCap = 'round';
    ctx.lineJoin = 'round';
    ctx.beginPath();
    ctx.moveTo(lastPt.x, lastPt.y);
    ctx.lineTo(pt.x, pt.y);
    ctx.stroke();
    ctx.restore();
    lastPt = pt;
  });

  const stopStroke = () => {
    if (!drawing) return;
    drawing = false;
    lastPt = null;
    history.push(snapshot());
    refreshUndo();
  };
  canvas.addEventListener('pointerup', stopStroke);
  canvas.addEventListener('pointercancel', stopStroke);

  saveBtn.onclick = async () => {
    saveBtn.disabled = true;
    try {
      const blob = await new Promise((resolveBlob, rejectBlob) => {
        canvas.toBlob(b => (b ? resolveBlob(b) : rejectBlob(new Error('ラフ画像の生成に失敗しました'))), 'image/png');
      });
      const existingRef = activeSelection?.existingSketch ?? null;
      const scope = parseScope(activeScopeKey);
      const uploaded = await uploadSketchPng(panel.id, blob, { refId: existingRef?.id ?? undefined });
      const record = buildSketchReferenceRecord({
        uploadResult: uploaded,
        origin: 'sketch',
        purpose,
        targetScope: scope.targetScope,
        characterId: scope.characterId,
        layerId: scope.layerId,
        underlayRefId: activeSelection?.primaryUnderlay?.id ?? null,
        existingRef
      });
      onSaved(panel.id, record, { replaceRefId: existingRef?.id ?? null });
      dialog.close();
      notify('手描きラフ層を別レイヤーとして保存しました');
    } catch (error) {
      notify(error.message, true);
    } finally {
      saveBtn.disabled = false;
    }
  };

  return dialog;
}
