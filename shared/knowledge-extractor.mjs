import { readdir, readFile } from 'node:fs/promises';
import { join, extname } from 'node:path';
import { panelRect } from './model.mjs';
import { computePanelGeometry } from './panel-geometry.mjs';
import { analyzeSemanticDiff } from './semantic-diff.mjs';

export const KNOWLEDGE_CATEGORIES = ['emotion', 'exposition', 'composition', 'backend'];

const round = (n, digits = 4) => (typeof n === 'number' && Number.isFinite(n) ? Number(n.toFixed(digits)) : null);
const roundPx = n => round(n, 1);

const EMOTION_KEYWORDS = [
  '動揺', '感情', '心理', '緊張', '不安', 'ためらい', '迷い', '焦り', '怒り', '悲しみ',
  '喜び', '照れ', '驚き', '震え', '恐怖', '弱気', '強気', '圧迫感', '本心', '嘘', '秘密',
  '余韻', '叫び', '小声', 'ささやき', '萎縮', '心の声', '訝し', '恥ずかし', '寂し', '切な'
];

const EXPOSITION_KEYWORDS = [
  '説明', '読者', '先に見せ', '先に読ま', '察させ', '理解', '情報', '認知', '負荷',
  'コンテキスト', '背景説明', 'ナレーション', 'モノローグ', '状況', '導入', '伏線',
  '前提', '連続', '密度', '視線誘導', '読順', '配属通知', '世界観', 'ルール説明', '整理'
];

const COMPOSITION_KEYWORDS = [
  '構図', '画角', 'アングル', 'アップ', '引き', '俯瞰', 'あおり', '立ち位置', '背景配置',
  'トリミング', 'コマ割り', 'コマ枠', '傾き', '見切れ', 'カメラ', '視線', 'レイアウト', '背景移動'
];

const BACKEND_KEYWORDS = [
  'プロンプト', 'prompt', 'seed', 'シード', 'ワークフロー', 'workflow', 'comfyui',
  'gemini', 'flux', 'animagine', 'sam', 'anyline', 'lora', 'モデル', '崩れ', '生成パラメータ'
];

function containsAny(text, keywords) {
  const lower = String(text ?? '').toLowerCase();
  return keywords.filter(kw => lower.includes(kw.toLowerCase()));
}

function bigrams(text) {
  const normalized = String(text ?? '')
    .toLowerCase()
    .replace(/[\s「」『』（）()、。・,.!！?？:：;；"'`\-_/\\[\]{}]/g, '');
  const set = new Set();
  for (let i = 0; i < normalized.length - 1; i++) {
    set.add(normalized.slice(i, i + 2));
  }
  if (set.size === 0 && normalized.length > 0) set.add(normalized);
  return set;
}

function diceSimilarity(a, b) {
  const sa = bigrams(a);
  const sb = bigrams(b);
  if (sa.size === 0 || sb.size === 0) return 0;
  let overlap = 0;
  for (const token of sa) if (sb.has(token)) overlap++;
  return (2 * overlap) / (sa.size + sb.size);
}

/**
 * ページサイズとコマ配置（composition または layout.rect）からコマ実寸(px)を算出する。
 * 実測できない場合は null を返す。
 */
export function measurePanelPixels(master, page, panel) {
  const pageSize = master?.page_size;
  if (!pageSize || !Number.isFinite(pageSize.width) || !Number.isFinite(pageSize.height) || pageSize.width <= 0 || pageSize.height <= 0) {
    return null;
  }
  if (page?.composition) {
    try {
      const geometry = computePanelGeometry(
        page.composition,
        pageSize,
        (page.panels ?? []).map(item => item.id)
      );
      const bounds = geometry.get(panel.id)?.bounds;
      if (bounds && Number.isFinite(bounds.w) && Number.isFinite(bounds.h) && bounds.w > 0 && bounds.h > 0) {
        return { width: roundPx(bounds.w), height: roundPx(bounds.h), source: 'composition' };
      }
    } catch {
      // composition 計算に失敗した場合は layout.rect へのフォールバック可否を見る
    }
  }
  const rect = page ? panelRect(page, panel) : null;
  if (rect && Number.isFinite(rect.w) && Number.isFinite(rect.h) && rect.w > 0 && rect.h > 0) {
    return {
      width: roundPx(rect.w * pageSize.width),
      height: roundPx(rect.h * pageSize.height),
      source: 'layout_rect'
    };
  }
  return null;
}

function measureBalloon(balloon, panelPx) {
  if (!balloon || typeof balloon !== 'object') return null;
  const x = round(balloon.x, 4);
  const y = round(balloon.y, 4);
  const w = round(balloon.w, 4);
  const h = round(balloon.h, 4);
  if ([x, y, w, h].some(v => v === null)) return null;
  const ratio = { x, y, w, h };
  const areaRatio = round(w * h, 4);
  const result = {
    ratio,
    area_ratio: areaRatio
  };
  if (balloon.shape !== undefined) result.shape = balloon.shape;
  if (balloon.tail !== undefined) result.tail = structuredClone(balloon.tail);
  if (panelPx) {
    result.px = {
      x: roundPx(x * panelPx.width),
      y: roundPx(y * panelPx.height),
      w: roundPx(w * panelPx.width),
      h: roundPx(h * panelPx.height)
    };
  }
  return result;
}

function detectOperations(unit) {
  const ops = [];
  const before = unit.before ?? {};
  const after = unit.after ?? {};

  if (before.text !== after.text) {
    ops.push('dialogue_text_edit');
    if (typeof after.text === 'string' && typeof before.text === 'string' && /^[…・]/.test(after.text) && !/^[…・]/.test(before.text)) {
      ops.push('leading_hesitation_pause');
    }
  }

  const bRatio = before.balloon?.ratio;
  const aRatio = after.balloon?.ratio;
  if (bRatio && aRatio) {
    const bArea = bRatio.w * bRatio.h;
    const aArea = aRatio.w * aRatio.h;
    if (bArea > 0 && aArea / bArea <= 0.75) ops.push('balloon_shrink');
    else if (bArea > 0 && aArea / bArea >= 1.35) ops.push('balloon_expand');
    if (Math.abs(aRatio.x - bRatio.x) >= 0.2) {
      ops.push(aRatio.x > bRatio.x ? 'balloon_move_right_earlier' : 'balloon_move_left_later');
    } else if (aRatio.x !== bRatio.x || aRatio.y !== bRatio.y) {
      ops.push('balloon_reposition');
    }
  } else if (!bRatio && aRatio) {
    ops.push('balloon_add');
  }

  if (before.balloon?.shape !== after.balloon?.shape) ops.push('balloon_shape_change');
  if (JSON.stringify(before.balloon?.tail ?? null) !== JSON.stringify(after.balloon?.tail ?? null)) ops.push('balloon_tail_change');

  for (const field of unit.inferredDiffFields ?? []) {
    if (['visual_shot', 'visual_pose', 'visual_expression', 'background_transform', 'asset_transform', 'layers', 'layout_slot', 'composition_tree', 'composition_gutter', 'prompt', 'generation_parameters', 'asset_file'].includes(field)) {
      ops.push(field);
    }
  }
  return [...new Set(ops)];
}

/**
 * 知見候補を emotion / exposition / composition / backend / null(未分類) に仮分類する。
 */
export function classifyKnowledgeCandidate(unit) {
  const scores = { emotion: 0, exposition: 0, composition: 0, backend: 0 };
  const signals = { emotion: [], exposition: [], composition: [], backend: [] };
  const note = unit.humanNote ?? '';

  const emotionHits = containsAny(note, EMOTION_KEYWORDS);
  if (emotionHits.length) {
    scores.emotion += 3 + emotionHits.length;
    signals.emotion.push(...emotionHits.map(k => `note:${k}`));
  }

  const expositionHits = containsAny(note, EXPOSITION_KEYWORDS);
  if (expositionHits.length) {
    scores.exposition += 3 + expositionHits.length;
    signals.exposition.push(...expositionHits.map(k => `note:${k}`));
  }

  const compositionHits = containsAny(note, COMPOSITION_KEYWORDS);
  if (compositionHits.length) {
    scores.composition += 3 + compositionHits.length;
    signals.composition.push(...compositionHits.map(k => `note:${k}`));
  }

  const backendHits = containsAny(note, BACKEND_KEYWORDS);
  if (backendHits.length) {
    scores.backend += 3 + backendHits.length;
    signals.backend.push(...backendHits.map(k => `note:${k}`));
  }

  // 構造差分シグナル（人間メモと独立に補助判定）
  const ops = unit.operations ?? [];
  const dType = unit.after?.type ?? unit.before?.type;
  const bShape = unit.after?.balloon?.shape ?? unit.before?.balloon?.shape;

  if (dType === 'thought') {
    scores.emotion += 2;
    signals.emotion.push('dialogue_type:thought');
  }
  if (['jagged', 'flash', 'burst', 'wavy', 'dashed', 'thought'].includes(bShape) && ops.includes('balloon_shape_change')) {
    scores.emotion += 2;
    signals.emotion.push(`balloon_shape:${bShape}`);
  }
  if (ops.includes('leading_hesitation_pause') && ops.includes('balloon_shrink')) {
    scores.emotion += 2;
    signals.emotion.push('hesitation_pause+balloon_shrink');
  }

  if (dType === 'narration' && (ops.includes('balloon_move_right_earlier') || ops.includes('balloon_move_left_later') || ops.includes('balloon_reposition'))) {
    scores.exposition += 2;
    signals.exposition.push('narration_reading_order_shift');
  }
  if (['box', 'double_box'].includes(bShape) && expositionHits.length) {
    scores.exposition += 1;
    signals.exposition.push(`balloon_shape:${bShape}`);
  }

  const compFields = (unit.inferredDiffFields ?? []).filter(f =>
    ['visual_shot', 'visual_pose', 'visual_expression', 'background_transform', 'asset_transform', 'layers', 'layout_slot', 'composition_tree', 'composition_gutter', 'panel_create'].includes(f)
  );
  if (compFields.length) {
    scores.composition += 2 + compFields.length;
    signals.composition.push(...compFields.map(f => `diff:${f}`));
  }

  const backendFields = (unit.inferredDiffFields ?? []).filter(f =>
    ['prompt', 'generation_parameters', 'asset_file'].includes(f)
  );
  if (backendFields.length) {
    scores.backend += 3 + backendFields.length;
    signals.backend.push(...backendFields.map(f => `diff:${f}`));
  }

  const ranked = Object.entries(scores)
    .filter(([, score]) => score > 0)
    .sort((a, b) => b[1] - a[1]);

  if (ranked.length === 0) {
    return {
      category: null,
      confidence: 'none',
      origin: note ? 'human_note_unmatched' : 'inferred_unmatched',
      signals: []
    };
  }

  const [bestCategory, bestScore] = ranked[0];
  const confidence = bestScore >= 4 ? 'high' : bestScore >= 2 ? 'medium' : 'low';
  if (bestScore < 2) {
    return {
      category: null,
      confidence: 'low',
      origin: 'insufficient_signal',
      signals: signals[bestCategory]
    };
  }

  return {
    category: bestCategory,
    confidence,
    origin: note ? 'human_note_and_diff' : 'diff_only',
    signals: signals[bestCategory]
  };
}

function buildProvisionalText(unit, category) {
  const ops = unit.operations ?? [];
  const speaker = unit.speakerName ? `${unit.speakerName}` : '話者';

  let action = 'セリフ・配置を調整して演出意図を反映する';
  if (ops.includes('balloon_shrink') && ops.includes('leading_hesitation_pause')) {
    action = 'セリフ枠を縮小し、語頭に間（「…」等）を加えて発話の弱さ・動揺を表現する';
  } else if (ops.includes('balloon_shrink')) {
    action = 'セリフ枠を縮小して発話の小ささ・萎縮を視覚化する';
  } else if (ops.includes('balloon_move_right_earlier')) {
    action = '先に認識させたい説明・モノローグ枠をコマ内の右側（読順の先頭）に配置する';
  } else if (ops.includes('balloon_shape_change')) {
    action = `吹き出し形状を ${unit.after?.balloon?.shape ?? '指定形状'} へ変更し表現を切り替える`;
  } else if (ops.includes('dialogue_text_edit')) {
    action = `${speaker}のセリフ表現を調整する`;
  } else if ((unit.inferredDiffFields ?? []).includes('visual_shot')) {
    action = `画角を ${unit.after?.visual?.shot ?? '調整値'} に変更し見せ方を強める`;
  } else if ((unit.inferredDiffFields ?? []).includes('prompt')) {
    action = '画像生成プロンプトを調整して描写の安定性を高める';
  }

  const conditions = [];
  if (category === 'emotion') {
    conditions.push('感情や発話トーンの揺れ・強弱をセリフや枠の見た目で補いたいとき');
    if (typeof unit.after?.text === 'string' && unit.after.text.length <= 15) {
      conditions.push(`短文（実績 ${unit.after.text.length} 文字）で縮小しても文字の可読性を維持できるとき`);
    }
  } else if (category === 'exposition') {
    conditions.push('日本語縦書き（右→左）で状況の前提や説明を先に読者へ届けたいとき');
    conditions.push('同じコマ内に前提説明とキャラクターの台詞が同居しているとき');
  } else if (category === 'composition') {
    conditions.push('コマ内の視線誘導や画角・人物と背景のバランスを整えたいとき');
  } else if (category === 'backend') {
    conditions.push('生成モデルの出力品質やプロンプト再現性を調整したいとき');
  } else {
    conditions.push('同様の文脈・レイアウト条件が再現しているとき（要人間確認）');
  }

  const exceptions = [];
  if (ops.includes('balloon_shrink')) {
    exceptions.push('長文で縮小するとフォントが小さくなりすぎて可読性を損なう場合');
    exceptions.push('萎縮よりも勢い・主張の強さを優先したい場合');
  } else if (ops.includes('balloon_move_right_earlier')) {
    exceptions.push('行動や台詞で驚かせてから後付けで種明かししたい構成の場合');
    exceptions.push('キャラクターの顔や視線を遮って読みにくくなる場合');
  } else if (category === 'composition') {
    exceptions.push('前後のコマとの視線・立ち位置の連続性を優先する必要がある場合');
  } else if (category === 'backend') {
    exceptions.push('ロック済み素材や別バックエンドへ切り替えた場合');
  } else {
    exceptions.push('作品の場面意図と相反する場合や可読性が落ちる場合');
  }

  return { action, conditions, exceptions };
}

function buildInferredReasonSummary(diffs) {
  const structural = diffs.filter(d => !d.isExplicitIntent);
  if (structural.length === 0) return '構造差分なし（制作メモの追加・更新のみ）';
  return `${structural.map(d => d.label).filter((v, i, a) => a.indexOf(v) === i).join('・')}の変更（構造差分から推定）`;
}

function buildCandidateId(unit, category) {
  const cat = category ?? 'unclassified';
  const target = unit.dialogueId ?? unit.panelId;
  return `${cat}.${target}.hypothesis`;
}

/**
 * 既存知見 YAML 文字列を最小パースし、オブジェクト/配列構造を返す（外部依存なし）。
 */
export function parseKnowledgeYAML(text) {
  const lines = String(text ?? '').replace(/\r\n/g, '\n').split('\n');
  const tokens = [];
  for (const rawLine of lines) {
    // 文字列外コメントを除去（簡易）
    const withoutComment = rawLine.replace(/^\s*#.*$/, '');
    if (!withoutComment.trim()) continue;
    const indent = withoutComment.match(/^(\s*)/)[1].length;
    tokens.push({ indent, content: withoutComment.trim() });
  }
  if (tokens.length === 0) return null;

  function parseScalar(raw) {
    const val = raw.trim();
    if (val === 'null' || val === '~') return null;
    if (val === 'true') return true;
    if (val === 'false') return false;
    if (val === '[]') return [];
    if (val === '{}') return {};
    if ((val.startsWith('"') && val.endsWith('"')) || (val.startsWith("'") && val.endsWith("'"))) {
      if (val.startsWith('"')) {
        try { return JSON.parse(val); } catch { return val.slice(1, -1); }
      }
      return val.slice(1, -1).replace(/''/g, "'");
    }
    if (/^-?\d+(?:\.\d+)?$/.test(val)) return Number(val);
    return val;
  }

  function splitKeyValue(str) {
    let inSingle = false;
    let inDouble = false;
    for (let i = 0; i < str.length; i++) {
      const ch = str[i];
      if (ch === "'" && !inDouble) inSingle = !inSingle;
      else if (ch === '"' && !inSingle && str[i - 1] !== '\\') inDouble = !inDouble;
      else if (ch === ':' && !inSingle && !inDouble) {
        const next = str[i + 1];
        if (next === undefined || next === ' ') {
          return [str.slice(0, i).trim(), str.slice(i + 1).trim()];
        }
      }
    }
    return null;
  }

  let idx = 0;
  function parseBlock(minIndent) {
    if (idx >= tokens.length) return null;
    const isArray = tokens[idx].content.startsWith('- ') || tokens[idx].content === '-';
    if (isArray) {
      const arr = [];
      const arrIndent = tokens[idx].indent;
      while (idx < tokens.length && tokens[idx].indent === arrIndent && (tokens[idx].content.startsWith('- ') || tokens[idx].content === '-')) {
        const itemContent = tokens[idx].content === '-' ? '' : tokens[idx].content.slice(2).trim();
        const itemIndent = tokens[idx].indent;
        idx++;
        if (!itemContent) {
          if (idx < tokens.length && tokens[idx].indent > itemIndent) arr.push(parseBlock(tokens[idx].indent));
          else arr.push(null);
        } else {
          const kv = splitKeyValue(itemContent);
          if (kv) {
            const obj = {};
            const [k, v] = kv;
            if (v === '') {
              if (idx < tokens.length && tokens[idx].indent > itemIndent) obj[k] = parseBlock(tokens[idx].indent);
              else obj[k] = null;
            } else {
              obj[k] = parseScalar(v);
            }
            if (idx < tokens.length && tokens[idx].indent > itemIndent) {
              const rest = parseMap(tokens[idx].indent);
              Object.assign(obj, rest);
            }
            arr.push(obj);
          } else {
            arr.push(parseScalar(itemContent));
          }
        }
      }
      return arr;
    }
    return parseMap(minIndent);
  }

  function parseMap(mapIndent) {
    const obj = {};
    while (idx < tokens.length && tokens[idx].indent === mapIndent && !tokens[idx].content.startsWith('- ') && tokens[idx].content !== '-') {
      const kv = splitKeyValue(tokens[idx].content);
      if (!kv) {
        idx++;
        continue;
      }
      const [k, v] = kv;
      idx++;
      if (v === '') {
        if (idx < tokens.length && tokens[idx].indent > mapIndent) {
          obj[k] = parseBlock(tokens[idx].indent);
        } else {
          obj[k] = null;
        }
      } else {
        obj[k] = parseScalar(v);
      }
    }
    return obj;
  }

  return parseBlock(tokens[0].indent);
}

function normalizeExistingEntry(raw, file = null) {
  if (!raw || typeof raw !== 'object') return null;
  const category = raw.provisional_category ?? raw.category ?? (typeof raw.id === 'string' && KNOWLEDGE_CATEGORIES.includes(raw.id.split('.')[0]) ? raw.id.split('.')[0] : null);
  const action = raw.technique?.action ?? (Array.isArray(raw.heuristics) ? raw.heuristics.join(' / ') : '') ?? '';
  const ops = Array.isArray(raw.technique?.operations) ? raw.technique.operations : [];
  return {
    id: raw.id ?? file ?? 'unknown',
    file,
    category,
    intent: String(raw.intent ?? ''),
    action: String(action),
    operations: ops,
    evidence: Array.isArray(raw.evidence) ? raw.evidence : [],
    status: raw.status ?? 'hypothesis'
  };
}

/**
 * 既存知見ディレクトリ（例: manga-skills/）から YAML ファイルを読み込む（存在しない場合は空配列）。
 */
export async function loadExistingKnowledge(skillsDir) {
  if (!skillsDir) return [];
  const entries = [];
  async function walk(dir) {
    let dirItems;
    try {
      dirItems = await readdir(dir, { withFileTypes: true });
    } catch (error) {
      if (error.code === 'ENOENT') return;
      throw error;
    }
    for (const item of dirItems) {
      const fullPath = join(dir, item.name);
      if (item.isDirectory()) {
        await walk(fullPath);
      } else if (['.yaml', '.yml'].includes(extname(item.name).toLowerCase())) {
        const parsed = parseKnowledgeYAML(await readFile(fullPath, 'utf8'));
        if (!parsed) continue;
        const list = Array.isArray(parsed)
          ? parsed
          : Array.isArray(parsed.candidates)
            ? parsed.candidates
            : Array.isArray(parsed.techniques)
              ? parsed.techniques
              : Array.isArray(parsed.entries)
                ? parsed.entries
                : [parsed];
        for (const raw of list) {
          const norm = normalizeExistingEntry(raw, fullPath);
          if (norm && norm.id !== 'unknown') entries.push(norm);
        }
      }
    }
  }
  await walk(skillsDir);
  return entries;
}

/**
 * 既存の知見と照合し、類似候補と重複防止アクションを返す。
 */
export function findSimilarKnowledge(candidate, existingEntries = []) {
  const similar = [];
  const candEvidence = candidate.evidence?.[0] ?? {};
  const candText = `${candidate.intent ?? ''} ${candidate.technique?.action ?? ''}`.trim();
  const candOps = new Set(candidate.technique?.operations ?? []);

  for (const raw of existingEntries) {
    const existing = raw.action !== undefined ? raw : normalizeExistingEntry(raw, raw.file ?? null);
    if (!existing) continue;

    const reasons = [];
    let score = 0;

    // 同一前例（panel_id + dialogue_id）の重複チェック
    const exactEvidence = existing.evidence.some(ev => {
      const evPanel = ev.panel_id ?? ev.panel;
      const evDialogue = ev.dialogue_id ?? ev.dialogueId;
      if (!evPanel || evPanel !== candEvidence.panel_id) return false;
      if (candEvidence.dialogue_id && evDialogue) return evDialogue === candEvidence.dialogue_id;
      return !candEvidence.dialogue_id && !evDialogue;
    });
    if (exactEvidence) {
      score = 1.0;
      reasons.push('同一コマ・同一セリフの前例が既に登録されています');
    } else {
      if (candidate.provisional_category && existing.category === candidate.provisional_category) {
        score += 0.25;
        reasons.push(`同じ分類(${existing.category})`);
      }
      const existingOps = new Set(existing.operations ?? []);
      const sharedOps = [...candOps].filter(op => existingOps.has(op));
      if (sharedOps.length > 0) {
        score += 0.30;
        reasons.push(`共通技法(${sharedOps.join(', ')})`);
      }
      const textSim = Math.max(
        diceSimilarity(candidate.intent, existing.intent),
        diceSimilarity(candText, `${existing.intent} ${existing.action}`.trim())
      );
      if (textSim >= 0.2) {
        score += textSim * 0.55;
        reasons.push(`意図・表現の類似(${Math.round(textSim * 100)}%)`);
      }
    }

    score = round(Math.min(1, score), 3);
    if (score >= 0.45) {
      similar.push({
        id: existing.id,
        file: existing.file ?? null,
        category: existing.category ?? null,
        intent: existing.intent,
        status: existing.status,
        similarity: score,
        reasons
      });
    }
  }

  similar.sort((a, b) => b.similarity - a.similarity);
  const top = similar[0] ?? null;

  let dedupRecommendation;
  if (top && top.similarity >= 0.65) {
    dedupRecommendation = {
      status: 'duplicate_suspected',
      action: 'append_evidence_or_skip',
      target_id: top.id,
      reason: `既存知見「${top.id}」と高い類似度 (${top.similarity}) のため、新規作成ではなく evidence 追記または重複回避を推奨`
    };
  } else if (top) {
    dedupRecommendation = {
      status: 'similar_found',
      action: 'review_before_registering',
      target_id: top.id,
      reason: `類似する既存知見「${top.id}」(${top.similarity}) を確認してから登録を判断`
    };
  } else {
    dedupRecommendation = {
      status: 'unique',
      action: 'create_new_hypothesis',
      target_id: null,
      reason: '類似する既存知見はありません'
    };
  }

  return { similarCandidates: similar, dedupRecommendation };
}

function findOldPanel(oldMaster, newPageIndex, panelId) {
  const oldPages = oldMaster?.pages ?? [];
  const samePage = oldPages[newPageIndex];
  return (
    samePage?.panels?.find(p => p.id === panelId) ??
    oldPages.flatMap(op => op.panels ?? []).find(p => p.id === panelId) ??
    null
  );
}

function findOldDialogue(oldDialogues, newD, dIndex, newDialogues) {
  const byId = oldDialogues.find(od => od.id === newD.id);
  if (byId) return byId;
  const atIndex = oldDialogues[dIndex];
  if (atIndex && !newDialogues.some(nd => nd.id === atIndex.id)) return atIndex;
  return null;
}

/**
 * 初版JSONと完成版JSONを比較し、analyzeSemanticDiff と direction_note を再利用して
 * 知見候補を抽出する。Skill 本体や既存正本ファイルは一切変更しない。
 */
export function extractKnowledgeCandidates(beforeMaster, afterMaster, options = {}) {
  const existingEntries = options.existingKnowledge ?? [];
  const semanticDiff = analyzeSemanticDiff(beforeMaster, afterMaster);
  const chars = new Map((afterMaster?.characters ?? []).map(c => [c.id, c.name]));
  const candidates = [];

  for (const panelDiff of semanticDiff.panels) {
    const newPage = (afterMaster?.pages ?? [])[panelDiff.pageIndex];
    const newPanel = newPage?.panels?.find(p => p.id === panelDiff.panelId);
    if (!newPanel) continue;

    const oldPanel = findOldPanel(beforeMaster, panelDiff.pageIndex, panelDiff.panelId);
    const oldPage = (beforeMaster?.pages ?? []).find(pg => (pg.panels ?? []).some(p => p.id === panelDiff.panelId)) ?? null;
    const panelPxAfter = measurePanelPixels(afterMaster, newPage, newPanel);
    const panelPxBefore = oldPanel ? measurePanelPixels(beforeMaster, oldPage, oldPanel) : panelPxAfter;

    const dialoguePrefix = `pages.${panelDiff.pageIndex}.panels.${newPage.panels.indexOf(newPanel)}.dialogue.`;
    const dialogueUnitsMap = new Map();
    const panelLevelDiffs = [];

    for (const d of panelDiff.diffs) {
      if (d.path?.startsWith(dialoguePrefix)) {
        const rest = d.path.slice(dialoguePrefix.length);
        const dIndex = Number(rest.split('.')[0]);
        if (Number.isInteger(dIndex) && newPanel.dialogue?.[dIndex]) {
          if (!dialogueUnitsMap.has(dIndex)) dialogueUnitsMap.set(dIndex, []);
          dialogueUnitsMap.get(dIndex).push(d);
        }
      } else if (d.field === 'dialogue_count') {
        // dialogue_add で既に個別セリフ単位が拾われている場合は重複ユニットにしない
        const hasDialogueAdd = panelDiff.diffs.some(item => item.field === 'dialogue_add');
        if (!hasDialogueAdd) panelLevelDiffs.push(d);
      } else {
        panelLevelDiffs.push(d);
      }
    }

    // セリフ修正単位ごとの知見候補抽出
    for (const [dIndex, unitDiffs] of [...dialogueUnitsMap.entries()].sort((a, b) => a[0] - b[0])) {
      const newD = newPanel.dialogue[dIndex];
      const oldD = oldPanel ? findOldDialogue(oldPanel.dialogue ?? [], newD, dIndex, newPanel.dialogue ?? []) : null;
      const explicitIntent = (panelDiff.explicitIntents ?? []).find(e => e.dialogueId === newD.id) ?? null;
      const humanNote = explicitIntent?.directionNote ?? (typeof newD.direction_note === 'string' && newD.direction_note.trim() ? newD.direction_note : null);
      const speakerName = chars.get(newD.speaker) ?? newD.speaker ?? '';

      const beforeBalloon = oldD ? measureBalloon(oldD.balloon, panelPxBefore) : null;
      const afterBalloon = measureBalloon(newD.balloon, panelPxAfter);

      const beforeSnapshot = oldD
        ? {
            text: oldD.text,
            text_length: [...String(oldD.text ?? '')].length,
            direction: oldD.direction,
            type: oldD.type,
            direction_note: oldD.direction_note ?? null,
            balloon_ratio: beforeBalloon?.ratio ?? null,
            ...(beforeBalloon?.px ? { balloon_px: beforeBalloon.px } : {}),
            ...(beforeBalloon?.shape !== undefined ? { balloon_shape: beforeBalloon.shape } : {}),
            ...(beforeBalloon?.tail !== undefined ? { balloon_tail: beforeBalloon.tail } : {})
          }
        : null;

      const afterSnapshot = {
        text: newD.text,
        text_length: [...String(newD.text ?? '')].length,
        direction: newD.direction,
        type: newD.type,
        direction_note: newD.direction_note ?? null,
        balloon_ratio: afterBalloon?.ratio ?? null,
        ...(afterBalloon?.px ? { balloon_px: afterBalloon.px } : {}),
        ...(afterBalloon?.shape !== undefined ? { balloon_shape: afterBalloon.shape } : {}),
        ...(afterBalloon?.tail !== undefined ? { balloon_tail: afterBalloon.tail } : {})
      };

      const unitContext = {
        scope: 'dialogue',
        panelId: panelDiff.panelId,
        pageId: panelDiff.pageId,
        dialogueId: newD.id,
        speakerName,
        humanNote,
        inferredDiffFields: unitDiffs.filter(d => !d.isExplicitIntent).map(d => d.field),
        before: oldD ? { text: oldD.text, type: oldD.type, balloon: beforeBalloon } : null,
        after: { text: newD.text, type: newD.type, balloon: afterBalloon }
      };
      unitContext.operations = detectOperations(unitContext);

      const classification = classifyKnowledgeCandidate(unitContext);
      const { action, conditions, exceptions } = buildProvisionalText(unitContext, classification.category);
      const inferredReasonSummary = buildInferredReasonSummary(unitDiffs);

      const normalizedMetrics = {};
      if (afterBalloon?.ratio) {
        normalizedMetrics.balloon_width_ratio = {
          before: beforeBalloon?.ratio?.w ?? null,
          after: afterBalloon.ratio.w
        };
        normalizedMetrics.balloon_height_ratio = {
          before: beforeBalloon?.ratio?.h ?? null,
          after: afterBalloon.ratio.h
        };
        normalizedMetrics.balloon_position_ratio = {
          before: beforeBalloon ? { x: beforeBalloon.ratio.x, y: beforeBalloon.ratio.y } : null,
          after: { x: afterBalloon.ratio.x, y: afterBalloon.ratio.y }
        };
        normalizedMetrics.area_ratio_in_panel = {
          before: beforeBalloon?.area_ratio ?? null,
          after: afterBalloon.area_ratio,
          relative_scale: beforeBalloon?.area_ratio > 0 ? round(afterBalloon.area_ratio / beforeBalloon.area_ratio, 3) : null
        };
      }

      const candidate = {
        id: buildCandidateId(unitContext, classification.category),
        provisional_category: classification.category,
        classification_confidence: classification.confidence,
        classification_signals: classification.signals,
        status: 'hypothesis',
        rule_strength: 'reference_candidate',
        intent: humanNote ?? `(人間メモ未記入 · 推定理由: ${inferredReasonSummary})`,
        intent_sources: {
          human_explicit: {
            present: Boolean(humanNote),
            origin: 'human_explicit',
            inferred: false,
            field: 'direction_note',
            text: humanNote
          },
          inferred_from_diff: {
            origin: 'inferred_from_diff',
            inferred: true,
            suggested_skill: panelDiff.inferredClassification?.suggestedSkill ?? 'name_layout',
            reason_summary: inferredReasonSummary,
            diff_fields: unitContext.inferredDiffFields
          }
        },
        conditions,
        technique: {
          action,
          operations: unitContext.operations,
          normalized_metrics: normalizedMetrics,
          px_measurable: Boolean(panelPxAfter),
          ...(panelPxAfter
            ? {
                measured_px: {
                  panel_px: panelPxAfter,
                  before: beforeBalloon?.px ?? null,
                  after: afterBalloon?.px ?? null
                }
              }
            : {})
        },
        exceptions,
        evidence: [
          {
            panel_id: panelDiff.panelId,
            page_id: panelDiff.pageId,
            dialogue_id: newD.id,
            speaker: speakerName,
            source: 'human_edit',
            before: beforeSnapshot,
            after: afterSnapshot
          }
        ]
      };

      const { similarCandidates, dedupRecommendation } = findSimilarKnowledge(candidate, existingEntries);
      candidate.dedup_recommendation = dedupRecommendation;
      candidate.similar_candidates = similarCandidates;
      candidates.push(candidate);
    }

    // パネル単位（構図・背景配置・プロンプト等）の変更抽出
    if (panelLevelDiffs.length > 0) {
      const basePanelNote = typeof newPanel.direction_note === 'string' && newPanel.direction_note.trim() ? newPanel.direction_note.trim() : null;
      const panelRequestNote = typeof newPanel.direction_request === 'string' && newPanel.direction_request.trim() ? newPanel.direction_request.trim() : null;
      const panelHumanNote = basePanelNote && panelRequestNote
        ? `${basePanelNote} / [追加指示] ${panelRequestNote}`
        : (basePanelNote ?? panelRequestNote);
      const unitContext = {
        scope: 'panel',
        panelId: panelDiff.panelId,
        pageId: panelDiff.pageId,
        dialogueId: null,
        speakerName: panelDiff.characterName,
        humanNote: panelHumanNote,
        inferredDiffFields: panelLevelDiffs.filter(d => !d.isExplicitIntent).map(d => d.field),
        before: oldPanel ? { visual: oldPanel.visual, layout: oldPanel.layout, background: oldPanel.background } : null,
        after: { visual: newPanel.visual, layout: newPanel.layout, background: newPanel.background }
      };
      unitContext.operations = detectOperations(unitContext);
      const classification = classifyKnowledgeCandidate(unitContext);
      const { action, conditions, exceptions } = buildProvisionalText(unitContext, classification.category);
      const inferredReasonSummary = buildInferredReasonSummary(panelLevelDiffs);

      const candidate = {
        id: buildCandidateId(unitContext, classification.category),
        provisional_category: classification.category,
        classification_confidence: classification.confidence,
        classification_signals: classification.signals,
        status: 'hypothesis',
        rule_strength: 'reference_candidate',
        intent: panelHumanNote ?? `(人間メモ未記入 · 推定理由: ${inferredReasonSummary})`,
        intent_sources: {
          human_explicit: {
            present: Boolean(panelHumanNote),
            origin: 'human_explicit',
            inferred: false,
            field: 'panel_direction_note',
            text: panelHumanNote
          },
          inferred_from_diff: {
            origin: 'inferred_from_diff',
            inferred: true,
            suggested_skill: panelDiff.inferredClassification?.suggestedSkill ?? null,
            reason_summary: inferredReasonSummary,
            diff_fields: unitContext.inferredDiffFields
          }
        },
        conditions,
        technique: {
          action,
          operations: unitContext.operations,
          normalized_metrics: {
            panel_layout_rect: newPanel.layout?.rect ?? null
          },
          px_measurable: Boolean(panelPxAfter),
          ...(panelPxAfter ? { measured_px: { panel_px: panelPxAfter } } : {})
        },
        exceptions,
        evidence: [
          {
            panel_id: panelDiff.panelId,
            page_id: panelDiff.pageId,
            dialogue_id: null,
            speaker: panelDiff.characterName,
            source: 'human_edit',
            before: panelLevelDiffs.map(d => ({ field: d.field, value: d.before ?? null })),
            after: panelLevelDiffs.map(d => ({ field: d.field, value: d.after ?? null }))
          }
        ]
      };

      const { similarCandidates, dedupRecommendation } = findSimilarKnowledge(candidate, existingEntries);
      candidate.dedup_recommendation = dedupRecommendation;
      candidate.similar_candidates = similarCandidates;
      candidates.push(candidate);
    }
  }

  const byCategory = { emotion: 0, exposition: 0, composition: 0, backend: 0 };
  for (const c of candidates) {
    if (c.provisional_category && c.provisional_category in byCategory) {
      byCategory[c.provisional_category]++;
    }
  }
  const unclassifiedCount = candidates.filter(c => !c.provisional_category).length;
  const duplicateCandidateCount = candidates.filter(c => c.similar_candidates.length > 0).length;
  const highDuplicateRiskCount = candidates.filter(c => c.dedup_recommendation.status === 'duplicate_suspected').length;
  const humanExplicitCount = candidates.filter(c => c.intent_sources.human_explicit.present).length;
  const inferredOnlyCount = candidates.length - humanExplicitCount;

  return {
    schema_version: '1.0',
    draft_only: true,
    auto_applied_to_skill: false,
    generated_at: options.generatedAt ?? new Date().toISOString(),
    summary: {
      extracted_count: candidates.length,
      by_category: byCategory,
      unclassified_count: unclassifiedCount,
      duplicate_candidate_count: duplicateCandidateCount,
      high_duplicate_risk_count: highDuplicateRiskCount,
      intent_sources: {
        human_explicit_count: humanExplicitCount,
        inferred_only_count: inferredOnlyCount
      },
      px_measurable_count: candidates.filter(c => c.technique.px_measurable).length
    },
    candidates
  };
}

function formatYAMLScalar(value) {
  if (value === null || value === undefined) return 'null';
  if (typeof value === 'boolean' || typeof value === 'number') return String(value);
  return JSON.stringify(String(value));
}

function formatYAMLKeyValue(key, value, indent) {
  const pad = '  '.repeat(indent);
  if (value !== null && typeof value === 'object') {
    if (Array.isArray(value) && value.length === 0) return `${pad}${key}: []`;
    if (!Array.isArray(value) && Object.keys(value).length === 0) return `${pad}${key}: {}`;
    return `${pad}${key}:\n${toYAML(value, indent + 1)}`;
  }
  return `${pad}${key}: ${formatYAMLScalar(value)}`;
}

export function toYAML(value, indent = 0) {
  const pad = '  '.repeat(indent);
  if (value === null || value === undefined || typeof value !== 'object') {
    return formatYAMLScalar(value);
  }
  if (Array.isArray(value)) {
    if (value.length === 0) return '[]';
    return value
      .map(item => {
        if (item !== null && typeof item === 'object' && !Array.isArray(item)) {
          const entries = Object.entries(item).filter(([, v]) => v !== undefined);
          if (entries.length === 0) return `${pad}- {}`;
          const [firstKey, firstVal] = entries[0];
          const firstLine = formatYAMLKeyValue(firstKey, firstVal, indent + 1).replace(/^\s+/, '');
          const firstStr = `${pad}- ${firstLine}`;
          const rest = entries.slice(1).map(([k, v]) => formatYAMLKeyValue(k, v, indent + 1));
          return [firstStr, ...rest].join('\n');
        }
        if (Array.isArray(item)) {
          if (item.length === 0) return `${pad}- []`;
          return `${pad}-\n${toYAML(item, indent + 1)}`;
        }
        return `${pad}- ${formatYAMLScalar(item)}`;
      })
      .join('\n');
  }
  const entries = Object.entries(value).filter(([, v]) => v !== undefined);
  if (entries.length === 0) return '{}';
  return entries.map(([k, v]) => formatYAMLKeyValue(k, v, indent)).join('\n');
}

/**
 * 知見候補の抽出結果を YAML ドラフトとして出力する（Skill 本体へは自動反映しない）。
 */
export function formatKnowledgeDraftYAML(result) {
  const header = [
    '# Manga Gitflow 知見候補ドラフト (auto_applied_to_skill: false)',
    '# 人間の制作意図 (human_explicit) と差分推定 (inferred_from_diff) を分離して出力しています。',
    '# 絶対ルールではなく仮説 (status: hypothesis) として人間が確認後に取り込んでください。',
    ''
  ].join('\n');
  return header + toYAML(result) + '\n';
}
