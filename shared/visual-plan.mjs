import { stageReferenceMetadata } from './reference-assets.mjs';

export const COMPILER_MODES = ['agent_skill', 'llm_planner', 'rule_fallback', 'manual_override'];
export const DEFAULT_TARGET_BACKEND = 'sdxl_animagine';
const SHA256_RE = /^[a-f0-9]{64}$/;
const SECRET_KEY_RE = /key|token|secret|password|credential/i;
const JAPANESE_RE = /[\u3040-\u30ff\u4e00-\u9faf]/;

export function containsJapanese(value) {
  return typeof value === 'string' && JAPANESE_RE.test(value);
}

/**
 * 正本からモデル非依存のビジュアル演出意図だけを抽出し、
 * Python側の visual_source_payload と同一構造のオブジェクトを返す。
 */
export function visualSourcePayload(master, page, panel) {
  const scenes = Array.isArray(master?.scenes) ? master.scenes : [];
  const characters = Array.isArray(master?.characters) ? master.characters : [];
  const scene = scenes.find(s => s.id === page?.scene_id) ?? null;
  const noFigures = panel?.no_figures === true;
  const charId = noFigures ? null : (panel?.visual?.character ?? null);
  const ch = charId ? (characters.find(c => c.id === charId) ?? null) : null;
  const bg = panel?.background ?? {};

  const payload = {
    panel_id: panel?.id ?? '',
    scene_direction: scene?.direction ?? '',
    direction: panel?.direction ?? '',
    style_visual: master?.style?.visual ?? '',
    character: ch ? { id: ch.id, name: ch.name ?? '', prompt: ch.prompt ?? '' } : null,
    visual: noFigures
      ? null
      : {
          character: panel?.visual?.character ?? '',
          shot: panel?.visual?.shot ?? '',
          pose: panel?.visual?.pose ?? '',
          expression: panel?.visual?.expression ?? '',
          prompt: panel?.visual?.prompt ?? ''
        },
    background: {
      type: bg.type ?? 'white',
      ...(bg.prompt !== undefined ? { prompt: bg.prompt } : {})
    }
  };

  if (typeof panel?.direction_request === 'string' && panel.direction_request.trim() !== '') {
    payload.direction_request = panel.direction_request.trim();
  }

  if (panel?.human_name_override?.visual_prompt) {
    payload.human_name_override = { visual_prompt: panel.human_name_override.visual_prompt };
  }

  const refMeta = stageReferenceMetadata(panel, { includePathAndHash: false });
  if (refMeta && refMeta.length) {
    payload.reference_assets = refMeta;
  }

  return payload;
}

export function hasJapaneseVisualIntent(master, panel) {
  if (!panel) return false;
  if (!panel.no_figures) {
    const ch = (master?.characters ?? []).find(c => c.id === panel.visual?.character);
    if (containsJapanese(ch?.prompt)) return true;
    if (containsJapanese(panel.visual?.pose)) return true;
    if (containsJapanese(panel.visual?.expression)) return true;
    if (containsJapanese(panel.visual?.prompt)) return true;
    if (containsJapanese(panel.direction_request)) return true;
    if (containsJapanese(panel.human_name_override?.visual_prompt)) return true;
  }
  const bg = panel.background ?? {};
  if (bg.type === 'image' && !bg.file && !bg.composite && containsJapanese(bg.prompt)) {
    return true;
  }
  return false;
}

export function resolveTargetBackend(settings = {}) {
  const explicit = settings?.compiler?.target_backend ?? settings?.target_backend;
  if (typeof explicit === 'string' && explicit.trim()) return explicit.trim();
  const rawWorkflow = settings?.workflows?.raw?.workflow;
  if (typeof rawWorkflow === 'string' && /klein/i.test(rawWorkflow)) {
    return 'flux_klein';
  }
  return DEFAULT_TARGET_BACKEND;
}

export function validateVisualPlan(planDoc, required = (ok, msg) => { if (!ok) throw new Error(msg); }) {
  required(planDoc && typeof planDoc === 'object' && !Array.isArray(planDoc), 'visual-plan はオブジェクトで指定してください');
  required(typeof planDoc.panel_id === 'string' && planDoc.panel_id.trim().length > 0, 'visual-plan に panel_id が必要です');
  required(typeof planDoc.visual_prompt === 'string' && planDoc.visual_prompt.trim().length > 0, 'visual-plan に空でない visual_prompt が必要です');
  required(typeof planDoc.negative_prompt === 'string', 'visual-plan の negative_prompt は文字列にしてください');
  required(typeof planDoc.pose_hint === 'string', 'visual-plan の pose_hint は文字列にしてください');
  required(typeof planDoc.workflow_id === 'string', 'visual-plan の workflow_id は文字列にしてください');
  required(typeof planDoc.planner === 'string', 'visual-plan の planner は文字列にしてください');

  if (planDoc.schema_version !== undefined) {
    required(['1.0', '2.0'].includes(planDoc.schema_version), 'visual-plan の schema_version は "1.0" または "2.0" が必要です');
  }
  if (planDoc.target_backend !== undefined) {
    required(
      typeof planDoc.target_backend === 'string' && planDoc.target_backend.trim().length > 0 && planDoc.target_backend.length <= 80,
      'visual-plan の target_backend が不正です'
    );
  }
  if (planDoc.source_visual_hash !== undefined) {
    required(typeof planDoc.source_visual_hash === 'string' && SHA256_RE.test(planDoc.source_visual_hash), 'source_visual_hash は64桁の16進SHA-256が必要です');
  }
  if (planDoc.compiler_skill !== undefined) {
    const cs = planDoc.compiler_skill;
    required(cs && typeof cs === 'object' && !Array.isArray(cs), 'compiler_skill はオブジェクトにしてください');
    required(typeof cs.id === 'string' && cs.id.trim().length > 0 && cs.id.length <= 120, 'compiler_skill.id が不正です');
    required(typeof cs.version === 'string' && cs.version.trim().length > 0 && cs.version.length <= 40, 'compiler_skill.version が不正です');
    required(COMPILER_MODES.includes(cs.mode), `compiler_skill.mode が不正です: ${cs.mode}`);
  }
  if (planDoc.background_prompt !== undefined) {
    required(typeof planDoc.background_prompt === 'string', 'background_prompt は文字列にしてください');
  }
  if (planDoc.workflow_overrides !== undefined) {
    const wo = planDoc.workflow_overrides;
    required(wo && typeof wo === 'object' && !Array.isArray(wo), 'workflow_overrides はオブジェクトにしてください');
    for (const [key, val] of Object.entries(wo)) {
      required(!SECRET_KEY_RE.test(key), `workflow_overrides に秘密情報キーワード "${key}" は使用できません`);
      required(
        typeof val === 'string' || (typeof val === 'number' && Number.isFinite(val)) || typeof val === 'boolean',
        `workflow_overrides.${key} は string / number / boolean のみ許可されます`
      );
    }
  }
  if (planDoc.compiler_notes !== undefined) {
    required(typeof planDoc.compiler_notes === 'string' && planDoc.compiler_notes.length <= 2000, 'compiler_notes は2000文字以内の文字列にしてください');
  }
  if (planDoc.manual_edits !== undefined) {
    const me = planDoc.manual_edits;
    required(me && typeof me === 'object' && !Array.isArray(me), 'manual_edits はオブジェクトにしてください');
    if (me.edited_at !== undefined) required(typeof me.edited_at === 'string' && me.edited_at.length <= 64, 'manual_edits.edited_at が不正です');
    if (me.reason !== undefined) required(typeof me.reason === 'string' && me.reason.length <= 1000, 'manual_edits.reason は1000文字以内の文字列にしてください');
    if (me.edited_fields !== undefined) {
      required(Array.isArray(me.edited_fields) && me.edited_fields.length <= 30 && me.edited_fields.every(f => typeof f === 'string' && f.length <= 80), 'manual_edits.edited_fields が不正です');
    }
  }
  return planDoc;
}
