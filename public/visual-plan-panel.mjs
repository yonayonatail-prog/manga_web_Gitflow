import { stableJSON } from '../shared/model.mjs';
import { visualSourcePayload } from '../shared/visual-plan.mjs';

const STATUS_META = {
  valid: { label: 'コンパイル済', bg: '#15803d', fg: '#ffffff' },
  stale: { label: '要再コンパイル', bg: '#c2410c', fg: '#ffffff' },
  missing: { label: '未コンパイル', bg: '#475569', fg: '#ffffff' },
  invalid: { label: '検証エラー', bg: '#b24f37', fg: '#ffffff' },
  backend_mismatch: { label: 'Backend不一致', bg: '#b24f37', fg: '#ffffff' },
  no_figures: { label: '人物生成なし', bg: '#64748b', fg: '#ffffff' }
};

function defaultEditBuffer(panel, data) {
  const plan = data?.plan;
  return {
    visual_prompt: plan?.visual_prompt ?? '',
    negative_prompt: plan?.negative_prompt ?? '',
    background_prompt: plan?.background_prompt ?? '',
    workflow_id: plan?.workflow_id ?? panel?.visual?.character ?? 'default',
    workflow_overrides_text: plan?.workflow_overrides ? JSON.stringify(plan.workflow_overrides, null, 2) : '',
    compiler_notes: plan?.compiler_notes ?? '',
    reason: '',
    dirty: false,
    loadedSignature: `${data?.expected_hash ?? ''}|${plan?.manual_edits?.edited_at ?? plan?.compiler_skill?.mode ?? ''}`
  };
}

export function createVisualPlanController(deps) {
  const cache = new Map();
  const inFlight = new Map();
  const editBuffers = new Map();
  let lastStateSignature = '';

  function stateSignature(nextState) {
    return `${nextState?.head?.id ?? ''}|${Boolean(nextState?.job?.running)}|${nextState?.settings?.target_backend ?? ''}|${nextState?.settings?.mode ?? ''}`;
  }

  function syncFromState(nextState) {
    const nextSig = stateSignature(nextState);
    if (nextSig !== lastStateSignature) {
      lastStateSignature = nextSig;
      cache.clear();
    }
  }

  function getHost(panelId) {
    if (typeof document === 'undefined' || !panelId) return null;
    return document.querySelector(`[data-visual-plan-panel="${CSS.escape(String(panelId))}"]`);
  }

  function ensureEditBuffer(panel, data) {
    const existing = editBuffers.get(panel.id);
    const sig = `${data?.expected_hash ?? ''}|${data?.plan?.manual_edits?.edited_at ?? data?.plan?.compiler_skill?.mode ?? ''}`;
    if (!existing || (!existing.dirty && existing.loadedSignature !== sig)) {
      const next = defaultEditBuffer(panel, data);
      editBuffers.set(panel.id, next);
      return next;
    }
    return existing;
  }

  async function loadPanel(panelId, { force = false } = {}) {
    if (!panelId) return null;
    if (!force && cache.has(panelId)) return cache.get(panelId);
    if (!force && inFlight.has(panelId)) return inFlight.get(panelId);

    const request = (async () => {
      try {
        const data = await deps.api(`/api/visual-plan?panel=${encodeURIComponent(panelId)}`);
        cache.set(panelId, { loading: false, error: null, data });
      } catch (error) {
        cache.set(panelId, { loading: false, error: error.message || '読込に失敗しました', data: null });
      } finally {
        inFlight.delete(panelId);
        const panel = deps.currentPanel?.();
        if (panel && panel.id === panelId) {
          refreshDom(panel);
        }
      }
      return cache.get(panelId);
    })();

    inFlight.set(panelId, request);
    if (!cache.has(panelId)) {
      cache.set(panelId, { loading: true, error: null, data: null });
    }
    return request;
  }

  function computeLocalMismatch(panel, data) {
    if (!data?.source_intent || !panel) return false;
    try {
      const currentPayload = visualSourcePayload(deps.getDraft(), deps.currentPage(), panel);
      return stableJSON(currentPayload) !== stableJSON(data.source_intent);
    } catch {
      return false;
    }
  }

  function refreshDom(panel) {
    if (!panel) return;
    const host = getHost(panel.id);
    if (!host) return;
    host.innerHTML = renderInner(panel);
  }

  function refreshDraftHint() {
    const panel = deps.currentPanel?.();
    if (!panel) return;
    const host = getHost(panel.id);
    if (!host) return;
    const notice = host.querySelector('[data-vp-draft-notice]');
    if (!notice) return;
    const entry = cache.get(panel.id);
    const mismatch = computeLocalMismatch(panel, entry?.data);
    notice.style.display = mismatch ? 'block' : 'none';
  }

  function renderInner(panel) {
    const esc = deps.esc;
    const entry = cache.get(panel.id);
    if (!entry || entry.loading) {
      return `<div class="section-label">コンパイル済ビジュアル指示 <span class="eyebrow">DERIVED</span></div><p class="help-text" style="margin:4px 0">状態を確認中…</p>`;
    }
    if (entry.error) {
      return `<div class="section-label">コンパイル済ビジュアル指示 <span class="eyebrow">DERIVED</span></div><p class="inline-error" style="margin:4px 0">${esc(entry.error)}</p><button class="small" data-vp-action="refresh">${deps.icon?.('history') ?? ''} 再読込</button>`;
    }
    const data = entry.data;
    const status = data?.status ?? 'missing';
    const meta = STATUS_META[status] ?? STATUS_META.missing;
    const isWarnMissing = status === 'missing' && data?.has_japanese_intent;
    const badgeBg = isWarnMissing ? '#c2410c' : meta.bg;
    const badgeFg = meta.fg;
    const plan = data?.plan;
    const skillInfo = plan?.compiler_skill
      ? `${plan.compiler_skill.id ?? 'compiler'} · ${plan.compiler_skill.mode ?? 'unknown'}`
      : '未生成';
    const localMismatch = computeLocalMismatch(panel, data);
    const buf = ensureEditBuffer(panel, data);

    const statusSummary = status === 'valid'
      ? `有効 · hash ${String(data.expected_hash ?? '').slice(0, 10)}`
      : status === 'stale'
        ? `正本更新により再コンパイル推奨（現在: ${String(plan?.source_visual_hash ?? '—').slice(0, 8)} / 最新: ${String(data.expected_hash ?? '').slice(0, 8)}）`
        : status === 'missing'
          ? (data?.has_japanese_intent
              ? '正本が日本語演出意図のため、ComfyUI実行前に英語ビジュアル指示へコンパイルが必要です。'
              : 'まだコンパイル済JSONはありません（必要に応じて下で直接作成・調整できます）。')
          : status === 'no_figures'
            ? '人物生成なし（背景・効果のみのコマ）'
            : (data?.error ?? `状態: ${status}`);

    const bodyEditor = status === 'no_figures'
      ? ''
      : `
        <label class="field">
          <span class="field-title">生成プロンプト（英語 / ${esc(data.target_backend)}）</span>
          <textarea data-vp-field="visual_prompt" rows="3" placeholder="例: 1girl, upper body, hesitating expression, looking away, monochrome manga lineart">${esc(buf.visual_prompt)}</textarea>
        </label>
        <label class="field">
          <span class="field-title">ネガティブプロンプト</span>
          <textarea data-vp-field="negative_prompt" rows="2" placeholder="例: speech bubble, text, screentone clutter, watermark">${esc(buf.negative_prompt)}</textarea>
        </label>
        <label class="field">
          <span class="field-title">背景生成プロンプト（英語・任意）</span>
          <textarea data-vp-field="background_prompt" rows="2" placeholder="例: sunset rooftop fence, empty high school courtyard, clean manga ink background">${esc(buf.background_prompt)}</textarea>
        </label>
        <details style="margin:6px 0 8px">
          <summary class="help-text" style="cursor:pointer;user-select:none">ワークフロー上書き・スキルメモ設定</summary>
          <div style="padding-top:6px">
            <label class="field">
              <span class="field-title">ワークフローID（任意）</span>
              <input type="text" data-vp-field="workflow_id" value="${esc(buf.workflow_id)}" placeholder="default">
            </label>
            <label class="field">
              <span class="field-title">workflow_overrides (JSON)</span>
              <textarea data-vp-field="workflow_overrides_text" class="mono" rows="2" placeholder='{"sampler":"euler_ancestral","cfg":5.5}'>${esc(buf.workflow_overrides_text)}</textarea>
            </label>
            <label class="field">
              <span class="field-title">コンパイラメモ（任意）</span>
              <input type="text" data-vp-field="compiler_notes" value="${esc(buf.compiler_notes)}" placeholder="翻訳ルールや注意点">
            </label>
          </div>
        </details>
        <label class="field">
          <span class="field-title">調整理由（Skill学習候補へ記録）</span>
          <input type="text" data-vp-field="reason" value="${esc(buf.reason)}" placeholder="例: 視線の向きを明確化し、背景要素を前景から除外">
        </label>
        <div class="field-row" style="margin-top:8px">
          <button class="small primary" data-vp-action="save">${deps.icon?.('check') ?? ''} 派生指示を保存</button>
          <button class="small quiet" data-vp-action="refresh">${deps.icon?.('history') ?? ''} 再読込</button>
        </div>
      `;

    return `
      <div class="dialogue-card-head" style="margin-bottom:6px">
        <span style="font-weight:600">コンパイル済指示 (${esc(data.target_backend ?? 'sdxl_animagine')})</span>
        <span class="badge" style="font-size:10px;padding:2px 7px;border-radius:4px;background:${badgeBg};color:${badgeFg}">${esc(meta.label)}</span>
      </div>
      <div class="help-text" style="margin:0 0 6px">${esc(statusSummary)}</div>
      <div class="help-text mono" style="margin:0 0 6px;font-size:10px">compiler: ${esc(skillInfo)}${data?.path ? '' : ' · 未出力'}</div>
      <div class="help-text" data-vp-draft-notice style="display:${localMismatch ? 'block' : 'none'};color:#9a3412;margin:0 0 8px">※正本ドラフトに未コミットの演出変更があります。保存する派生JSONはコミット済み正本に紐づきます。</div>
      ${bodyEditor}
    `;
  }

  function renderSection(panel) {
    if (!panel) return '';
    if (!cache.has(panel.id) && typeof fetch === 'function') {
      queueMicrotask(() => {
        loadPanel(panel.id);
      });
    }
    return `<div class="inspector-rule"></div><div class="dialogue-card" data-visual-plan-panel="${deps.esc(panel.id)}">${renderInner(panel)}</div>`;
  }

  function handleInput(input) {
    const key = input?.dataset?.vpField;
    if (!key) return false;
    const panel = deps.currentPanel?.();
    if (!panel) return true;
    const data = cache.get(panel.id)?.data;
    const buf = ensureEditBuffer(panel, data);
    buf[key] = input.value;
    buf.dirty = true;
    return true;
  }

  function handleClick(button) {
    const action = button?.dataset?.vpAction;
    if (!action) return false;
    const panel = deps.currentPanel?.();
    if (!panel) return true;
    if (action === 'refresh') {
      editBuffers.delete(panel.id);
      loadPanel(panel.id, { force: true });
      return true;
    }
    if (action === 'save') {
      saveForPanel(panel);
      return true;
    }
    return false;
  }

  async function saveForPanel(panel) {
    const data = cache.get(panel.id)?.data;
    const buf = ensureEditBuffer(panel, data);
    const visualPrompt = String(buf.visual_prompt ?? '').trim();
    if (!visualPrompt) {
      deps.toast('生成プロンプト（英語）を入力してください', true);
      return;
    }
    let workflowOverrides;
    const rawOverrides = String(buf.workflow_overrides_text ?? '').trim();
    if (rawOverrides) {
      try {
        workflowOverrides = JSON.parse(rawOverrides);
      } catch (error) {
        deps.toast('workflow_overrides のJSON形式が不正です: ' + error.message, true);
        return;
      }
      if (!workflowOverrides || typeof workflowOverrides !== 'object' || Array.isArray(workflowOverrides)) {
        deps.toast('workflow_overrides はJSONオブジェクトで指定してください', true);
        return;
      }
    }
    const payload = {
      panel_id: panel.id,
      visual_prompt: visualPrompt,
      negative_prompt: String(buf.negative_prompt ?? ''),
      background_prompt: String(buf.background_prompt ?? ''),
      workflow_id: String(buf.workflow_id ?? '').trim() || panel.visual?.character || 'default',
      compiler_notes: String(buf.compiler_notes ?? ''),
      reason: String(buf.reason ?? '').trim(),
      ...(workflowOverrides !== undefined ? { workflow_overrides: workflowOverrides } : {})
    };
    try {
      const saved = await deps.api('/api/visual-plan', payload);
      cache.set(panel.id, { loading: false, error: null, data: saved });
      const nextBuf = defaultEditBuffer(panel, saved);
      editBuffers.set(panel.id, nextBuf);
      refreshDom(panel);
      deps.toast('派生ビジュアル指示を保存し、学習候補へ記録しました（正本は未変更）');
    } catch (error) {
      deps.toast(error.message || '派生ビジュアル指示の保存に失敗しました', true);
    }
  }

  return {
    syncFromState,
    loadPanel,
    renderSection,
    handleInput,
    handleClick,
    refreshDraftHint
  };
}
