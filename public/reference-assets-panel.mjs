import {
  CONTROL_TYPES,
  CONTROL_TYPE_LABELS,
  REFERENCE_ORIGINS,
  REFERENCE_ORIGIN_LABELS,
  REFERENCE_PURPOSES,
  REFERENCE_PURPOSE_LABELS,
  REFERENCE_ROLE_LABELS,
  collectPanelReferenceAssets
} from '../shared/reference-assets.mjs';

export function blenderPoseCandidates(panel) {
  const candidates = [];
  const existingPaths = new Set((panel?.reference_assets ?? []).map(item => item.path));
  if (panel?.pose_control?.composite_previs && !existingPaths.has(panel.pose_control.composite_previs)) {
    candidates.push({
      id: 'blender_previs_all',
      kind: 'previs_all',
      path: panel.pose_control.composite_previs,
      purpose: 'composition',
      role: 'previs_all',
      scope: 'panel',
      enabled: true,
      label: 'Blender 全体3Dプリビズ'
    });
  }
  for (const layer of (panel?.layers ?? [])) {
    const assets = layer?.pose_assets;
    if (!assets || typeof assets !== 'object') continue;
    for (const [kind, relPath] of Object.entries(assets)) {
      if (!relPath || typeof relPath !== 'string' || !/\.(png|jpe?g|webp)$/i.test(relPath) || existingPaths.has(relPath)) continue;
      if (kind === 'composite' || kind === 'id_matte') continue;
      const cid = layer.character_id ?? panel?.visual?.character;
      candidates.push({
        id: kind === 'pose' ? `blender_pose_${cid}` : `blender_${kind}_${cid}`,
        kind,
        path: relPath,
        purpose: kind === 'pose' ? 'pose' : 'control',
        role: kind === 'pose' ? 'previs_char' : (kind === 'mask' ? 'mask' : 'general'),
        scope: 'character',
        character_id: cid,
        layer_id: layer.id,
        control_type: kind === 'pose' ? undefined : (kind === 'canny' || kind === 'depth' ? kind : 'other'),
        enabled: kind === 'pose',
        label: `Blender ${kind} (${cid})`
      });
    }
  }
  return candidates;
}

export function buildGenerationTargetOptions(panel, characters = []) {
  const result = [['panel', '全体構図（コマ全体）']];
  const seen = new Set();
  for (const layer of (panel?.layers ?? [])) {
    if (layer?.type !== 'character') continue;
    const ch = characters.find(c => c.id === layer.character_id);
    const val = `character:${layer.character_id || ''}:${layer.id}`;
    if (!seen.has(val)) {
      seen.add(val);
      result.push([val, `人物別 · ${ch?.name ?? layer.character_id ?? layer.id} (${layer.id})`]);
    }
  }
  if (panel?.visual?.character && !panel?.layers?.length) {
    const ch = characters.find(c => c.id === panel.visual.character);
    result.push([`character:${panel.visual.character}:character_primary`, `人物別 · ${ch?.name ?? panel.visual.character}`]);
  }
  return result;
}

export function parseGenerationTarget(targetValue, panel) {
  if (!targetValue || targetValue === 'panel' || !String(targetValue).startsWith('character:')) {
    return { targetScope: 'panel', targetCharacterId: null, targetLayerId: null };
  }
  const [, cid, lid] = String(targetValue).split(':');
  const layer = (panel?.layers ?? []).find(l => l.id === lid || (cid && l.character_id === cid)) ?? null;
  return {
    targetScope: 'character',
    targetCharacterId: cid || layer?.character_id || panel?.visual?.character || null,
    targetLayerId: lid || layer?.id || null
  };
}

export function buildReferenceFilterSummary(panel, targetSpec = { targetScope: 'panel' }) {
  const { regular, control, enabledAll } = collectPanelReferenceAssets(panel, {
    targetScope: targetSpec.targetScope,
    characterId: targetSpec.targetCharacterId,
    layerId: targetSpec.targetLayerId
  });
  return {
    targetScope: targetSpec.targetScope ?? 'panel',
    targetCharacterId: targetSpec.targetCharacterId ?? null,
    targetLayerId: targetSpec.targetLayerId ?? null,
    activeRegular: regular,
    activeControl: control,
    excludedCount: Math.max(0, enabledAll.length - regular.length - control.length)
  };
}

export function upsertPanelReferenceAsset(panel, entry, { replaceId = null } = {}) {
  panel.reference_assets ??= [];
  if (replaceId) {
    const existing = panel.reference_assets.find(item => item.id === replaceId);
    if (existing) {
      Object.assign(existing, {
        ...entry,
        id: existing.id
      });
      return existing;
    }
  }
  const idx = panel.reference_assets.findIndex(item => item.id === entry.id);
  if (idx >= 0) {
    panel.reference_assets[idx] = { ...panel.reference_assets[idx], ...entry };
    return panel.reference_assets[idx];
  }
  panel.reference_assets.push(entry);
  return entry;
}

export function updatePanelReferenceField(panel, refId, patch = {}) {
  const ref = (panel?.reference_assets ?? []).find(item => item.id === refId);
  if (!ref) return null;
  if (patch.origin !== undefined) ref.origin = patch.origin;
  if (patch.purpose !== undefined) {
    ref.purpose = patch.purpose;
    if (ref.purpose === 'control') ref.control_type = ref.control_type || 'canny';
    else delete ref.control_type;
  }
  if (patch.control_type !== undefined && ref.purpose === 'control') {
    ref.control_type = patch.control_type;
  }
  if (patch.enabled !== undefined) ref.enabled = Boolean(patch.enabled);
  if (patch.scope !== undefined) {
    ref.scope = patch.scope;
    if (patch.scope === 'panel') {
      delete ref.character_id;
      delete ref.layer_id;
    }
  }
  if (patch.character_id !== undefined) {
    if (patch.character_id) ref.character_id = patch.character_id;
    else delete ref.character_id;
  }
  if (patch.layer_id !== undefined) {
    if (patch.layer_id) ref.layer_id = patch.layer_id;
    else delete ref.layer_id;
  }
  return ref;
}

export function removePanelReferenceAsset(panel, refId) {
  if (!Array.isArray(panel?.reference_assets)) return false;
  const before = panel.reference_assets.length;
  panel.reference_assets = panel.reference_assets.filter(item => item.id !== refId);
  if (!panel.reference_assets.length) delete panel.reference_assets;
  return before !== (panel.reference_assets?.length ?? 0);
}

export function createReferenceAssetsController(deps) {
  const state = {
    uploadOrigin: 'sketch',
    uploadPurpose: 'composition',
    uploadControlType: 'canny',
    uploadScope: 'panel',
    uploadLayerKey: '',
    replaceRefId: null,
    genTarget: 'panel',
    genAdapter: 'auto',
    generating: false,
    generationError: null,
    generationHistory: []
  };

  function syncFromState(nextState) {
    if (Array.isArray(nextState?.generation_history)) {
      state.generationHistory = nextState.generation_history;
    }
  }

  function optionLists() {
    return {
      originOpts: REFERENCE_ORIGINS.map(id => [id, REFERENCE_ORIGIN_LABELS[id] ?? id]),
      purposeOpts: REFERENCE_PURPOSES.map(id => [id, REFERENCE_PURPOSE_LABELS[id] ?? id]),
      controlOpts: CONTROL_TYPES.map(id => [id, CONTROL_TYPE_LABELS[id] ?? id])
    };
  }

  function renderQuickControls(panel) {
    const { esc, options, icon } = deps;
    const refs = panel?.reference_assets ?? [];
    const blenderCands = blenderPoseCandidates(panel);
    const { originOpts, purposeOpts, controlOpts } = optionLists();

    return `<div class="quick-ref-section">
      <div class="quick-ref-heading">3Dプリビズ・ラフ参照</div>
      <label class="quick-field quick-field-inline">
        <span class="quick-field-label">用途</span>
        <select data-quick-ref-purpose>${options(purposeOpts, state.uploadPurpose)}</select>
      </label>
      <label class="quick-field quick-field-inline quick-ref-origin-field">
        <span class="quick-field-label">出自</span>
        <select data-quick-ref-origin>${options(originOpts, state.uploadOrigin)}</select>
      </label>
      ${state.uploadPurpose === 'control' ? `<label class="quick-field quick-field-inline">
        <span class="quick-field-label">制御</span>
        <select data-quick-ref-control-type>${options(controlOpts, state.uploadControlType)}</select>
      </label>` : ''}
      <div class="quick-ref-actions">
        <button type="button" class="small primary" data-action="open-sketch-editor">${icon('spark')} 下書きラフエディタ</button>
        <button type="button" class="small" data-action="add-reference-asset" ${refs.length >= 50 ? 'disabled' : ''}>${icon('upload')} 画像ファイルを追加</button>
        ${blenderCands.length ? `<button type="button" class="small" data-action="import-blender-pose-ref">Blender出力を登録 (${blenderCands.length})</button>` : ''}
      </div>
    </div>`;
  }

  function renderQuickRefList(panel, characters = []) {
    const { esc, icon } = deps;
    const refs = panel?.reference_assets ?? [];
    if (!refs.length) return '';

    return `<div class="quick-ref-list">
      <div class="quick-ref-list-head">
        <span>登録済みのプリビズ・ラフ</span>
        <span class="mono muted">${refs.length}件</span>
      </div>
      ${refs.map(ref => {
        const enabled = ref.enabled !== false;
        const thumbUrl = '/api/reference-asset?path=' + encodeURIComponent(ref.path);
        const isSketch = ref.role === 'sketch_layer' || ref.origin === 'sketch';
        const originLabel = REFERENCE_ORIGIN_LABELS[ref.origin] ?? ref.origin;
        const purposeLabel = REFERENCE_PURPOSE_LABELS[ref.purpose] ?? ref.purpose;
        const charName = ref.character_id ? (characters.find(c => c.id === ref.character_id)?.name ?? ref.character_id) : '';
        return `<div class="quick-ref-item${enabled ? '' : ' is-disabled'}" data-ref-id="${esc(ref.id)}">
          <div class="quick-ref-thumb-wrap"><img class="quick-ref-thumb" src="${thumbUrl}" alt="${esc(ref.label || ref.id)}" loading="lazy" onerror="this.style.display='none'"></div>
          <div class="quick-ref-info">
            <div class="quick-ref-badges">
              <span class="ref-badge origin-${esc(ref.origin)}">${esc(originLabel)}</span>
              <span class="ref-badge${ref.purpose === 'control' ? ' purpose-control' : ''}">${esc(purposeLabel)}</span>
              ${charName ? `<span class="ref-badge">${esc(charName)}</span>` : ''}
            </div>
            <div class="quick-ref-label" title="${esc(ref.path)}">${esc(ref.label || ref.path)}</div>
          </div>
          <div class="quick-ref-item-actions">
            <label class="quick-ref-toggle" title="生成・合成プレビューに使用"><input type="checkbox" data-ref-enabled="${esc(ref.id)}" ${enabled ? 'checked' : ''}><span>使用</span></label>
            ${isSketch ? `<button type="button" class="quiet small" data-edit-sketch-ref="${esc(ref.id)}" title="下書きラフエディタで編集">編集</button>` : ''}
            <button type="button" class="quiet small" data-replace-ref="${esc(ref.id)}" title="画像を差し替え">差替</button>
            <button type="button" class="quiet small danger" data-delete-ref="${esc(ref.id)}" title="削除" aria-label="削除">${icon('trash')}</button>
          </div>
        </div>`;
      }).join('')}
    </div>`;
  }

  function renderSection(panel, characters = []) {
    const { esc, options, icon } = deps;
    const refs = panel?.reference_assets ?? [];
    const blenderCands = blenderPoseCandidates(panel);
    const targetOptions = buildGenerationTargetOptions(panel, characters);
    if (!targetOptions.some(([k]) => k === state.genTarget)) state.genTarget = 'panel';
    const parsedTarget = parseGenerationTarget(state.genTarget, panel);
    const summary = buildReferenceFilterSummary(panel, parsedTarget);

    const { originOpts, purposeOpts, controlOpts } = optionLists();
    const adapterOpts = [
      ['auto', '自動選択（利用可能なアダプター）'],
      ['mock', 'モック生成（テスト/オフライン）'],
      ['comfy', 'ComfyUI (Animagine I2I / I2I)'],
      ['qwen_edit', 'Qwen-Image-Edit (RunPod / Endpoint)'],
      ['gemini', 'Gemini CLI/CDP (参照画像付き生成)']
    ];

    const panelHist = state.generationHistory.filter(item => item.panel_id === panel.id).slice(-4).reverse();

    return `<section class="dialogue-card" id="panel-reference-assets">
      <div class="section-label">3Dプリビズ・ラフ参照 <span class="eyebrow">REFERENCE ASSETS</span></div>
      <p class="help-text">3Dプリビズの下敷き・人物別マスク・手描きラフをコマ／人物単位で紐づけます（コマ割り・読順は不変）。</p>
      <div class="field-row">
        <label class="field"><span class="field-title">出自</span><select id="ref-origin">${options(originOpts, state.uploadOrigin)}</select></label>
        <label class="field"><span class="field-title">用途</span><select id="ref-purpose">${options(purposeOpts, state.uploadPurpose)}</select></label>
      </div>
      ${state.uploadPurpose === 'control' ? `<label class="field"><span class="field-title">制御画像形式（Control）</span><select id="ref-control-type">${options(controlOpts, state.uploadControlType)}</select></label>` : ''}
      <div class="field-row" style="margin-top:6px;flex-wrap:wrap">
        <button type="button" class="small primary" data-action="open-sketch-editor">${icon('spark')} 下敷き上に手描きラフを描く</button>
        <button type="button" class="small" data-action="add-reference-asset" ${refs.length >= 50 ? 'disabled' : ''}>${icon('upload')} 画像ファイルを追加</button>
        ${blenderCands.length ? `<button type="button" class="small" data-action="import-blender-pose-ref">Blender出力を登録 (${blenderCands.length})</button>` : ''}
      </div>
      ${refs.length ? `<div class="ref-asset-list">${refs.map(ref => {
        const enabled = ref.enabled !== false;
        const thumbUrl = '/api/reference-asset?path=' + encodeURIComponent(ref.path);
        const isSketch = ref.role === 'sketch_layer' || ref.origin === 'sketch';
        const roleBadge = ref.role && ref.role !== 'general'
          ? `<span class="ref-badge">${esc(REFERENCE_ROLE_LABELS[ref.role] ?? ref.role)}</span>`
          : '';
        const charBadge = ref.character_id
          ? `<span class="ref-badge">人物: ${esc(characters.find(c => c.id === ref.character_id)?.name ?? ref.character_id)}</span>`
          : '';
        return `<div class="ref-asset-card${enabled ? '' : ' is-disabled'}" data-ref-id="${esc(ref.id)}">
          <div class="ref-asset-top">
            <div class="ref-thumb-wrap"><img class="ref-thumb" src="${thumbUrl}" alt="${esc(ref.label || ref.id)}" loading="lazy" onerror="this.replaceWith(Object.assign(document.createElement('span'),{className:'ref-thumb-error',textContent:'画像未検出'}))"></div>
            <div class="ref-asset-meta">
              <div class="ref-badges">
                <span class="ref-badge origin-${esc(ref.origin)}">${esc(REFERENCE_ORIGIN_LABELS[ref.origin] ?? ref.origin)}</span>
                <span class="ref-badge${ref.purpose === 'control' ? ' purpose-control' : ''}">${esc(REFERENCE_PURPOSE_LABELS[ref.purpose] ?? ref.purpose)}</span>
                ${roleBadge}
                ${charBadge}
                ${ref.control_type ? `<span class="ref-badge purpose-control">${esc(CONTROL_TYPE_LABELS[ref.control_type] ?? ref.control_type)}</span>` : ''}
                <span class="mono muted" style="font-size:9px">${esc(ref.id)}</span>
              </div>
              <div class="ref-path">${esc(ref.label ? `${ref.label} · ${ref.path}` : ref.path)}</div>
            </div>
          </div>
          <div class="field-row">
            <label class="field"><span class="field-title">出自</span><select data-ref-origin="${esc(ref.id)}">${options(originOpts, ref.origin)}</select></label>
            <label class="field"><span class="field-title">用途</span><select data-ref-purpose="${esc(ref.id)}">${options(purposeOpts, ref.purpose)}</select></label>
          </div>
          ${ref.purpose === 'control' ? `<label class="field"><span class="field-title">制御種別</span><select data-ref-control-type="${esc(ref.id)}">${options(controlOpts, ref.control_type ?? 'canny')}</select></label>` : ''}
          <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap">
            <label class="learning-include-toggle"><input type="checkbox" data-ref-enabled="${esc(ref.id)}" ${enabled ? 'checked' : ''}> 生成に使用する</label>
            <div style="display:flex;gap:6px;flex-wrap:wrap">
              ${isSketch ? `<button type="button" class="small" data-edit-sketch-ref="${esc(ref.id)}">ラフ編集</button>` : ''}
              <button type="button" class="small" data-replace-ref="${esc(ref.id)}">差し替え</button>
              <button type="button" class="small quiet danger" data-delete-ref="${esc(ref.id)}">${icon('trash')} 削除</button>
            </div>
          </div>
        </div>`;
      }).join('')}</div>` : '<p class="help-text" style="margin-top:8px">まだ参照画像はありません（未登録時は従来どおり生成します）。</p>'}
      <div class="inspector-rule"></div>
      <div class="section-label">候補生成（全体構図 / 人物別 I2I）</div>
      <div class="field-row">
        <label class="field"><span class="field-title">生成対象</span><select id="gen-target-select">${options(targetOptions, state.genTarget)}</select></label>
        <label class="field"><span class="field-title">生成ルート</span><select id="gen-adapter-select">${options(adapterOpts, state.genAdapter)}</select></label>
      </div>
      <p class="help-text">送信予定の有効参照: ${summary.activeRegular.length}件${summary.excludedCount ? `（他人物固有参照 ${summary.excludedCount}件は除外）` : ''}</p>
      ${summary.activeControl.length ? `<p class="inline-error" role="status">制御画像（${esc(summary.activeControl.map(c => c.control_type || 'control').join(', '))}）が有効です。現在の標準I2IルートおよびControlNet非対応モデルでは未対応エラーとして明示停止します。</p>` : ''}
      <button type="button" class="small primary" data-action="generate-panel-candidate" ${state.generating ? 'disabled' : ''}>${icon('play')} ${state.generating ? '生成中…' : parsedTarget.targetScope === 'character' ? `人物「${esc(parsedTarget.targetCharacterId)}」の候補を生成` : '全体構図の候補を生成'}</button>
      ${state.generationError ? `<p class="inline-error" id="panel-gen-error" role="alert" style="margin-top:6px">${esc(state.generationError)}</p>` : ''}
      ${panelHist.length ? `<div style="margin-top:8px"><span class="field-title">生成候補・履歴（手動で採用するまで正本は変わりません）</span>${panelHist.map(h => {
        const adoptLayerId = h.target_layer_id || parsedTarget.targetLayerId || ((panel.layers ?? []).find(l => l.type === 'character')?.id ?? null);
        const targetCharLabel = h.target_character_id ? `人物: ${h.target_character_id}` : 'コマ全体';
        return `<div class="cand-card">
          ${h.output_file ? `<img class="cand-thumb" src="/${esc(h.output_file.replace(/^\/+/, ''))}" alt="生成候補 ${esc(h.output_asset_id)}" loading="lazy">` : ''}
          <div class="ref-badges">
            <span class="ref-badge">${esc(h.generation_adapter)}</span>
            <span class="ref-badge">${esc(targetCharLabel)}</span>
            <span class="ref-badge">参照 ${(h.reference_asset_ids ?? []).length}件</span>
            ${h.source_pose_commit_id ? `<span class="ref-badge origin-blender">3D: ${esc(h.source_pose_commit_id.slice(0, 14))}</span>` : ''}
            <span class="mono muted" style="font-size:9px">${esc(h.output_asset_id)}</span>
          </div>
          ${h.output_file ? `<div class="field-row" style="flex-wrap:wrap">
            <button type="button" class="small" data-adopt-candidate="${esc(h.output_file)}" data-adopt-role="composite">完成コマに採用</button>
            ${adoptLayerId ? `<button type="button" class="small" data-adopt-candidate="${esc(h.output_file)}" data-adopt-role="character-layer" data-adopt-layer="${esc(adoptLayerId)}">人物レイヤー (${esc(adoptLayerId)}) に採用</button>` : `<button type="button" class="small" data-adopt-candidate="${esc(h.output_file)}" data-adopt-role="character">人物素材に採用</button>`}
          </div>` : ''}
        </div>`;
      }).join('')}</div>` : ''}
    </section>`;
  }

  async function runGenerateCandidate() {
    const panel = deps.currentPanel();
    if (!panel) return;
    if (deps.changed()) {
      deps.toast('未保存の変更があります。コミット後に候補を生成してください', true);
      deps.openCommitModal();
      return;
    }
    const target = parseGenerationTarget(state.genTarget, panel);
    state.generating = true;
    state.generationError = null;
    deps.render();
    try {
      const result = await deps.api(`/api/panels/${encodeURIComponent(panel.id)}/generate`, {
        adapter: state.genAdapter,
        target_scope: target.targetScope,
        target_character_id: target.targetCharacterId,
        target_layer_id: target.targetLayerId
      });
      if (Array.isArray(result.history)) {
        const other = state.generationHistory.filter(h => h.panel_id !== panel.id);
        state.generationHistory = [...other, ...result.history];
      } else if (result.candidate) {
        state.generationHistory = [...state.generationHistory, result.candidate];
      }
      deps.toast('候補画像を生成しました（正本には自動反映されません）');
    } catch (error) {
      state.generationError = error.message;
      deps.toast(error.message, true);
    } finally {
      state.generating = false;
      deps.render();
    }
  }

  async function adoptCandidate(outputFile, role, layerId) {
    const panel = deps.currentPanel();
    if (!panel || !outputFile) return;
    const urlPath = '/' + String(outputFile).replace(/^\/+/, '');
    const targetLayer = layerId ? (panel.layers ?? []).find(l => l.id === layerId) : null;

    if (role === 'character-layer' && targetLayer?.pose_assets?.mask) {
      try {
        const masked = await deps.api(`/api/panels/${encodeURIComponent(panel.id)}/mask-candidate`, {
          candidate_file: urlPath,
          layer_id: targetLayer.id,
          feather: 1
        });
        targetLayer.asset = masked.file;
        targetLayer.frame_aligned = true;
        if (targetLayer.source === 'primary') {
          panel.asset = { source: 'manual', locked: true, file: masked.file };
        }
        deps.updateDraft();
        deps.render();
        deps.refreshQuickInspector?.();
        deps.toast(`3D遮蔽マスクで切り抜き、人物レイヤー (${targetLayer.id}) へ採用しました（未保存）`);
        return;
      } catch (maskErr) {
        deps.toast(`マスク適用にフォールバック (${maskErr.message}): そのまま取り込みます`, false);
      }
    }

    const resp = await fetch(urlPath);
    if (!resp.ok) throw new Error('候補画像を取得できませんでした');
    const blob = await resp.blob();
    const file = new File([blob], 'candidate.png', { type: blob.type || 'image/png' });
    await deps.applyUploadedAssetFile(file, role, layerId || null);
    if (role === 'character-layer' && targetLayer && panel.pose_control?.composite_previs) {
      targetLayer.frame_aligned = true;
      deps.updateDraft();
      deps.render();
    }
  }

  function handleClick(button) {
    const panel = deps.currentPanel();
    if (!panel) return false;
    const action = button.dataset.action;

    if (action === 'add-reference-asset') {
      state.replaceRefId = null;
      deps.getFileInput()?.click();
      return true;
    }
    if (action === 'open-sketch-editor') {
      const target = parseGenerationTarget(state.genTarget, panel);
      deps.openSketchEditor({
        initialCharacterId: target.targetCharacterId,
        initialLayerId: target.targetLayerId,
        initialPurpose: ['composition', 'pose', 'style'].includes(state.uploadPurpose) ? state.uploadPurpose : 'composition'
      });
      return true;
    }
    if (button.dataset.editSketchRef) {
      deps.openSketchEditor({ editRefId: button.dataset.editSketchRef });
      return true;
    }
    if (action === 'import-blender-pose-ref') {
      const cands = blenderPoseCandidates(panel);
      for (const c of cands) {
        upsertPanelReferenceAsset(panel, {
          id: c.id,
          path: c.path,
          origin: 'blender',
          purpose: c.purpose,
          role: c.role,
          scope: c.scope,
          ...(c.character_id ? { character_id: c.character_id } : {}),
          ...(c.layer_id ? { layer_id: c.layer_id } : {}),
          ...(c.control_type ? { control_type: c.control_type } : {}),
          enabled: c.enabled,
          label: c.label
        });
      }
      deps.updateDraft();
      deps.render();
      deps.toast(`Blender出力 ${cands.length}件 を参照アセットへ登録しました`);
      return true;
    }
    if (action === 'generate-panel-candidate') {
      void runGenerateCandidate();
      return true;
    }
    if (button.dataset.replaceRef) {
      state.replaceRefId = button.dataset.replaceRef;
      deps.getFileInput()?.click();
      return true;
    }
    if (button.dataset.deleteRef) {
      if (removePanelReferenceAsset(panel, button.dataset.deleteRef)) {
        deps.updateDraft();
        deps.render();
        deps.toast('参照画像を削除しました');
      }
      return true;
    }
    if (button.dataset.adoptCandidate) {
      void adoptCandidate(
        button.dataset.adoptCandidate,
        button.dataset.adoptRole || 'composite',
        button.dataset.adoptLayer || null
      ).catch(err => deps.toast(err.message, true));
      return true;
    }
    return false;
  }

  function handleChange(input) {
    const panel = deps.currentPanel();
    if (!panel) return false;

    if (input.id === 'ref-origin') {
      state.uploadOrigin = input.value;
      deps.refreshQuickInspector?.();
      return true;
    }
    if (input.id === 'ref-purpose') {
      state.uploadPurpose = input.value;
      deps.render();
      return true;
    }
    if (input.id === 'ref-control-type') {
      state.uploadControlType = input.value;
      deps.refreshQuickInspector?.();
      return true;
    }
    if (input.dataset?.quickRefOrigin !== undefined) {
      state.uploadOrigin = input.value;
      deps.render();
      deps.refreshQuickInspector?.(true);
      return true;
    }
    if (input.dataset?.quickRefPurpose !== undefined) {
      state.uploadPurpose = input.value;
      deps.render();
      deps.refreshQuickInspector?.(true);
      return true;
    }
    if (input.dataset?.quickRefControlType !== undefined) {
      state.uploadControlType = input.value;
      deps.render();
      deps.refreshQuickInspector?.(true);
      return true;
    }
    if (input.id === 'gen-target-select') {
      state.genTarget = input.value;
      deps.render();
      return true;
    }
    if (input.id === 'gen-adapter-select') {
      state.genAdapter = input.value;
      return true;
    }
    if (input.dataset.refEnabled) {
      updatePanelReferenceField(panel, input.dataset.refEnabled, { enabled: input.checked });
      deps.updateDraft();
      deps.render();
      return true;
    }
    if (input.dataset.refOrigin) {
      updatePanelReferenceField(panel, input.dataset.refOrigin, { origin: input.value });
      deps.updateDraft();
      deps.render();
      return true;
    }
    if (input.dataset.refPurpose) {
      updatePanelReferenceField(panel, input.dataset.refPurpose, { purpose: input.value });
      deps.updateDraft();
      deps.render();
      return true;
    }
    if (input.dataset.refControlType) {
      updatePanelReferenceField(panel, input.dataset.refControlType, { control_type: input.value });
      deps.updateDraft();
      deps.render();
      return true;
    }
    return false;
  }

  async function handleFileInputChange(event) {
    const input = event.target;
    const file = input.files?.[0];
    input.value = '';
    if (!file) {
      state.replaceRefId = null;
      return;
    }
    const panel = deps.currentPanel();
    if (!panel) return;
    try {
      const qs = new URLSearchParams({ panel: panel.id });
      if (state.replaceRefId) qs.set('ref_id', state.replaceRefId);
      const resp = await fetch(`/api/reference-asset?${qs.toString()}`, {
        method: 'POST',
        headers: { 'Content-Type': file.type || 'application/octet-stream' },
        body: file
      });
      const uploaded = await resp.json();
      if (!resp.ok) throw new Error(uploaded.error || '参照画像のアップロードに失敗しました');

      const parsedTarget = parseGenerationTarget(state.genTarget, panel);
      const existing = state.replaceRefId ? (panel.reference_assets ?? []).find(r => r.id === state.replaceRefId) : null;
      const defaultRole = state.uploadOrigin === 'sketch'
        ? 'sketch_layer'
        : (state.uploadOrigin === 'blender' && state.uploadPurpose !== 'control')
          ? (parsedTarget.targetScope === 'character' ? 'previs_char' : 'previs_all')
          : 'general';
      const nextEntry = {
        id: uploaded.id,
        path: uploaded.path,
        origin: existing?.origin ?? state.uploadOrigin,
        purpose: existing?.purpose ?? state.uploadPurpose,
        ...(existing?.purpose === 'control' || state.uploadPurpose === 'control'
          ? { control_type: existing?.control_type ?? state.uploadControlType }
          : {}),
        scope: existing?.scope ?? parsedTarget.targetScope,
        ...(parsedTarget.targetCharacterId && !existing ? { character_id: parsedTarget.targetCharacterId } : existing?.character_id ? { character_id: existing.character_id } : {}),
        ...(parsedTarget.targetLayerId && !existing ? { layer_id: parsedTarget.targetLayerId } : existing?.layer_id ? { layer_id: existing.layer_id } : {}),
        role: existing?.role ?? defaultRole,
        enabled: existing ? existing.enabled !== false : true,
        label: file.name.slice(0, 120),
        sha256: uploaded.sha256,
        created_at: existing?.created_at ?? new Date().toISOString()
      };
      upsertPanelReferenceAsset(panel, nextEntry, { replaceId: state.replaceRefId });
      state.replaceRefId = null;
      deps.updateDraft();
      deps.render();
      deps.toast(existing ? '参照画像を差し替えました' : '参照画像を登録しました');
    } catch (error) {
      state.replaceRefId = null;
      deps.toast(error.message, true);
    }
  }

  return {
    syncFromState,
    renderSection,
    renderQuickControls,
    renderQuickRefList,
    handleClick,
    handleChange,
    handleFileInputChange,
    getState: () => ({ ...state })
  };
}
