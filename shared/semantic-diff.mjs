/**
 * Semantic Diff & Intent Analyzer for MangaGitFlow
 * 
 * 変更差分を解析し、再帰改善ループのための3分類（および対象外）に分類します:
 * 1. name_layout: 漫画ネームSkill (コマ割り・視線誘導・セリフ配置)
 * 2. visual_direction: ビジュアル演出Skill (構図・画角・人物配置・画像トランスフォーム)
 * 3. prompt_generation: バックエンド別Prompt Skill (プロンプト・生成パラメータ)
 * 4. none: 学習対象外 (作品固有の修正など)
 */

import { computePanelGeometry } from './panel-geometry.mjs';
import { stableJSON } from './model.mjs';

export const SKILL_CATEGORIES = {
  name_layout: {
    id: 'name_layout',
    name: '漫画ネームSkill',
    subtitle: 'コマ割り・視線誘導・セリフ配置',
    description: 'コマの並び順、アスペクト比、フキダシの位置・形状、読み順、セリフのリズムの改善'
  },
  visual_direction: {
    id: 'visual_direction',
    name: 'ビジュアル演出Skill',
    subtitle: '構図・画角・人物配置',
    description: 'ショット（寄り/引き）、カメラアングル、ポーズ・表情、キャラクター画像の配置・拡縮・傾き'
  },
  prompt_generation: {
    id: 'prompt_generation',
    name: 'バックエンド別Prompt Skill',
    subtitle: 'プロンプト・生成ノウハウ',
    description: '生成プロンプト、ネガティブ指示、シード、モデル設定、ワークフローパラメータの改善'
  },
  none: {
    id: 'none',
    name: '学習対象外',
    subtitle: '作品固有の修正',
    description: 'この作品固有の事情による修正（誤字脱字、固有名詞の修正など再利用しないもの）'
  }
};

export const PRESET_TAGS = {
  name_layout: [
    'セリフ被りの解消',
    '視線誘導の改善',
    '読み順（Z/右→左）の整理',
    'セリフの間・テンポ調整',
    'フキダシ形状の強調',
    'コマの余白・バランス調整'
  ],
  visual_direction: [
    '表情・感情の強調（アップ化）',
    '状況説明・空間の提示（引き）',
    '構図のダイナミズム・傾き',
    'キャラクター立ち位置の整合',
    '見切れ・余白のバランス調整',
    '背景と人物のコントラスト調整'
  ],
  prompt_generation: [
    'AI生成崩れ（手・顔）の抑制',
    '画風・質感・線の統一',
    'ポーズ・小物の指定追加',
    '背景ディテールの明示',
    'ネガティブプロンプトの調整',
    '構図指示の言い換え・強化'
  ]
};

function formatTransform(t) {
  if (!t || typeof t !== 'object') return JSON.stringify(t);
  const parts = [];
  if (t.x !== undefined || t.y !== undefined) parts.push(`位置(${t.x ?? 0}, ${t.y ?? 0})`);
  if (t.scale !== undefined) parts.push(`拡大${t.scale}x`);
  if (t.rotation !== undefined && t.rotation !== 0) parts.push(`回転${t.rotation}°`);
  if (t.mirror) parts.push('左右反転');
  return parts.join(' ') || JSON.stringify(t);
}

function roundBounds(b) {
  if (!b) return null;
  return {
    x: Number(b.x.toFixed(1)),
    y: Number(b.y.toFixed(1)),
    w: Number(b.w.toFixed(1)),
    h: Number(b.h.toFixed(1))
  };
}

function geometrySignature(shape) {
  if (!shape) return null;
  const poly = Array.isArray(shape.polygon)
    ? shape.polygon.map(([x, y]) => [Number(x.toFixed(2)), Number(y.toFixed(2))])
    : null;
  return JSON.stringify({ bounds: roundBounds(shape.bounds), polygon: poly });
}

function collectLeafIds(node, result = new Set()) {
  if (!node || typeof node !== 'object') return result;
  if (node.t === 'leaf' && node.panel_id) {
    result.add(node.panel_id);
  } else if (node.t === 'split' && Array.isArray(node.c)) {
    for (const child of node.c) collectLeafIds(child, result);
  }
  return result;
}

function collectChangedTreeLeafIds(oldNode, newNode, out = new Set()) {
  if (stableJSON(oldNode ?? null) === stableJSON(newNode ?? null)) return out;
  if (!oldNode || !newNode || oldNode.t !== newNode.t) {
    collectLeafIds(oldNode, out);
    collectLeafIds(newNode, out);
    return out;
  }
  if (newNode.t === 'leaf') {
    if (oldNode.panel_id) out.add(oldNode.panel_id);
    if (newNode.panel_id) out.add(newNode.panel_id);
    return out;
  }
  if (newNode.t === 'split') {
    if (oldNode.dir !== newNode.dir || oldNode.a !== newNode.a || oldNode.b !== newNode.b) {
      collectLeafIds(oldNode, out);
      collectLeafIds(newNode, out);
      return out;
    }
    collectChangedTreeLeafIds(oldNode.c?.[0], newNode.c?.[0], out);
    collectChangedTreeLeafIds(oldNode.c?.[1], newNode.c?.[1], out);
  }
  return out;
}

function safeComputeGeometryMap(page, pageSize) {
  if (!page?.composition?.tree || !pageSize) return null;
  try {
    const geomOptions = (page.trim || (page.panels ?? []).some(p => p.bleed))
      ? {
          trim: page.trim,
          bleed_mm: page.bleed_mm,
          bleeds: Object.fromEntries((page.panels ?? []).filter(p => p.bleed).map(p => [p.id, p.bleed]))
        }
      : {};
    return computePanelGeometry(page.composition, pageSize, (page.panels ?? []).map(p => p.id), undefined, geomOptions);
  } catch {
    return null;
  }
}

function detectCompositionPanelDiffs(oldMaster, newMaster, oldPage, newPage, pageIndex) {
  const byPanel = new Map();
  if (!oldPage || !newPage) return byPanel;
  const oldComp = oldPage.composition ?? null;
  const newComp = newPage.composition ?? null;
  if (!oldComp && !newComp) return byPanel;

  const treeChanged = stableJSON(oldComp?.tree ?? null) !== stableJSON(newComp?.tree ?? null);
  const gutterChanged = (oldComp?.gutter_px ?? null) !== (newComp?.gutter_px ?? null);
  if (!treeChanged && !gutterChanged) return byPanel;

  const oldGeom = safeComputeGeometryMap(oldPage, oldMaster.page_size);
  const newGeom = safeComputeGeometryMap(newPage, newMaster.page_size);
  const fallbackAffected = treeChanged
    ? collectChangedTreeLeafIds(oldComp?.tree, newComp?.tree)
    : new Set();

  const pushPanelDiff = (panelId, item) => {
    if (!byPanel.has(panelId)) byPanel.set(panelId, []);
    byPanel.get(panelId).push(item);
  };

  for (const panel of newPage.panels ?? []) {
    const pid = panel.id;
    const oldShape = oldGeom?.get(pid) ?? null;
    const newShape = newGeom?.get(pid) ?? null;
    const oldSig = geometrySignature(oldShape);
    const newSig = geometrySignature(newShape);
    const shapeChanged = oldSig !== newSig;

    if (treeChanged && (shapeChanged || (!oldGeom && !newGeom && fallbackAffected.has(pid)) || (oldShape === null && newShape === null && fallbackAffected.has(pid)))) {
      const ob = oldShape ? roundBounds(oldShape.bounds) : null;
      const nb = newShape ? roundBounds(newShape.bounds) : null;
      const summary = ob && nb
        ? `コマ割り変更 (${Math.round(ob.w)}×${Math.round(ob.h)} → ${Math.round(nb.w)}×${Math.round(nb.h)})`
        : 'コマ割りツリー (composition.tree) を変更';
      pushPanelDiff(pid, {
        path: `pages.${pageIndex}.composition.tree`,
        field: 'composition_tree',
        label: 'コマ割り (composition.tree)',
        skillCategory: 'name_layout',
        origin: 'inferred_from_diff',
        inferred: true,
        before: ob,
        after: nb,
        summary
      });
    } else if (treeChanged && fallbackAffected.has(pid) && oldGeom && newGeom && oldSig === newSig && oldComp && newComp) {
      // 幾何座標は同じだがツリー構成が変わったケース（対象サブツリー配下のみ）
      pushPanelDiff(pid, {
        path: `pages.${pageIndex}.composition.tree`,
        field: 'composition_tree',
        label: 'コマ割り (composition.tree)',
        skillCategory: 'name_layout',
        origin: 'inferred_from_diff',
        inferred: true,
        before: oldShape ? roundBounds(oldShape.bounds) : null,
        after: newShape ? roundBounds(newShape.bounds) : null,
        summary: 'コマ割り構造 (composition.tree) を変更'
      });
    }

    if (gutterChanged) {
      pushPanelDiff(pid, {
        path: `pages.${pageIndex}.composition.gutter_px`,
        field: 'composition_gutter',
        label: 'コマ間隔 (gutter_px)',
        skillCategory: 'name_layout',
        origin: 'inferred_from_diff',
        inferred: true,
        before: oldComp?.gutter_px ?? null,
        after: newComp?.gutter_px ?? null,
        summary: `コマ間隔: ${oldComp?.gutter_px ?? '-'}px → ${newComp?.gutter_px ?? '-'}px`
      });
    }
  }

  return byPanel;
}

export function extractExplicitDirectionNotes(master) {
  const notes = [];
  if (!master) return notes;
  const chars = new Map((master.characters ?? []).map(c => [c.id, c.name]));
  (master.pages ?? []).forEach((page, pageIndex) => {
    const pageId = page.id ?? `page_${pageIndex + 1}`;
    (page.panels ?? []).forEach((panel, panelIndex) => {
      const panelId = panel.id;
      const panelSlot = panel.layout?.slot ?? (panelIndex + 1);
      const panelNote = typeof panel.direction_note === 'string' ? panel.direction_note : '';
      if (panelNote.trim() !== '') {
        notes.push({
          origin: 'human_explicit',
          inferred: false,
          scope: 'panel',
          field: 'panel_direction_note',
          pageId,
          pageIndex,
          panelId,
          panelSlot,
          dialogueId: null,
          dialogueIndex: null,
          speakerId: panel.visual?.character ?? null,
          speakerName: chars.get(panel.visual?.character) ?? panel.visual?.character ?? '',
          dialogueText: null,
          directionNote: panelNote
        });
      }
      const panelRequest = typeof panel.direction_request === 'string' ? panel.direction_request : '';
      if (panelRequest.trim() !== '') {
        notes.push({
          origin: 'human_explicit',
          inferred: false,
          scope: 'panel',
          field: 'panel_direction_request',
          pageId,
          pageIndex,
          panelId,
          panelSlot,
          dialogueId: null,
          dialogueIndex: null,
          speakerId: panel.visual?.character ?? null,
          speakerName: chars.get(panel.visual?.character) ?? panel.visual?.character ?? '',
          dialogueText: null,
          directionNote: panelRequest
        });
      }
      (panel.dialogue ?? []).forEach((d, dIndex) => {
        const note = typeof d.direction_note === 'string' ? d.direction_note : '';
        if (note.trim() === '') return;
        notes.push({
          origin: 'human_explicit',
          inferred: false,
          scope: 'dialogue',
          field: 'direction_note',
          pageId,
          pageIndex,
          panelId,
          panelSlot,
          dialogueId: d.id,
          dialogueIndex: dIndex,
          speakerId: d.speaker,
          speakerName: chars.get(d.speaker) ?? d.speaker ?? '',
          dialogueText: d.text,
          directionNote: note
        });
      });
    });
  });
  return notes;
}

export function analyzeSemanticDiff(oldMaster, newMaster) {
  if (!oldMaster || !newMaster) {
    return {
      summary: { totalChanges: 0, byCategory: {}, panelsChanged: 0, explicitIntentCount: 0 },
      panels: [],
      globalDiffs: [],
      explicitIntents: []
    };
  }

  const panels = [];
  const globalDiffs = [];
  const allExplicitIntents = [];
  const byCategory = { name_layout: 0, visual_direction: 0, prompt_generation: 0, none: 0 };

  // 全体レベルの差分（タイトル・全体文字設定など）
  if (oldMaster.title !== newMaster.title) {
    globalDiffs.push({
      path: 'title',
      label: '作品タイトル',
      skillCategory: 'none',
      origin: 'inferred_from_diff',
      inferred: true,
      before: oldMaster.title,
      after: newMaster.title,
      summary: `タイトル: 「${oldMaster.title}」 → 「${newMaster.title}」`
    });
    byCategory.none++;
  }
  if (oldMaster.style?.text?.font_size !== newMaster.style?.text?.font_size) {
    globalDiffs.push({
      path: 'style.text.font_size',
      label: '全体文字サイズ',
      skillCategory: 'name_layout',
      origin: 'inferred_from_diff',
      inferred: true,
      before: oldMaster.style?.text?.font_size ?? null,
      after: newMaster.style?.text?.font_size ?? null,
      summary: `全体文字サイズ: ${oldMaster.style?.text?.font_size ?? '-'}px → ${newMaster.style?.text?.font_size ?? '-'}px`
    });
    byCategory.name_layout++;
  }
  if ((oldMaster.style?.text?.font_weight ?? 400) !== (newMaster.style?.text?.font_weight ?? 400)) {
    globalDiffs.push({
      path: 'style.text.font_weight',
      label: '全体文字の太さ',
      skillCategory: 'name_layout',
      origin: 'inferred_from_diff',
      inferred: true,
      before: oldMaster.style?.text?.font_weight ?? 400,
      after: newMaster.style?.text?.font_weight ?? 400,
      summary: `全体文字の太さ: ${oldMaster.style?.text?.font_weight ?? 400} → ${newMaster.style?.text?.font_weight ?? 400}`
    });
    byCategory.name_layout++;
  }

  // ページ・コマごとの差分抽出
  const oldPages = oldMaster.pages ?? [];
  const newPages = newMaster.pages ?? [];

  newPages.forEach((newPage, pageIndex) => {
    const oldPage = oldPages.find(op => op.id === newPage.id) ?? oldPages[pageIndex] ?? null;
    const pageId = newPage.id ?? `page_${pageIndex + 1}`;
    const compositionDiffsByPanel = detectCompositionPanelDiffs(oldMaster, newMaster, oldPage, newPage, pageIndex);

    (newPage.panels ?? []).forEach((newPanel, panelIndex) => {
      const panelId = newPanel.id;
      const oldPanel =
        oldPage?.panels?.find(p => p.id === panelId) ??
        oldPages.flatMap(op => op.panels ?? []).find(p => p.id === panelId) ??
        null;
      const character = newMaster.characters?.find(c => c.id === newPanel.visual?.character)?.name ?? newPanel.visual?.character ?? '';

      const diffs = [];
      const panelExplicitIntents = [];
      const oldDialogues = oldPanel?.dialogue ?? [];
      const newDialogues = newPanel.dialogue ?? [];

      const findOldDialogue = (newD, dIndex) => {
        const byId = oldDialogues.find(od => od.id === newD.id);
        if (byId) return byId;
        const atIndex = oldDialogues[dIndex];
        if (atIndex && !newDialogues.some(nd => nd.id === atIndex.id)) return atIndex;
        return undefined;
      };

      // コマ単位の明示的な演出意図 (panel.direction_note) および追加指示 (panel.direction_request)
      const oldPanelNote = typeof oldPanel?.direction_note === 'string' ? oldPanel.direction_note : '';
      const newPanelNote = typeof newPanel.direction_note === 'string' ? newPanel.direction_note : '';
      if (newPanelNote.trim() !== '') {
        const panelIntentRecord = {
          origin: 'human_explicit',
          inferred: false,
          scope: 'panel',
          field: 'panel_direction_note',
          pageId,
          pageIndex,
          panelId,
          panelSlot: newPanel.layout?.slot ?? (panelIndex + 1),
          dialogueId: null,
          dialogueIndex: null,
          speakerId: newPanel.visual?.character ?? null,
          speakerName: character,
          dialogueText: null,
          directionNote: newPanelNote,
          previousDirectionNote: oldPanelNote.trim() ? oldPanelNote : null,
          changed: oldPanelNote !== newPanelNote
        };
        panelExplicitIntents.push(panelIntentRecord);
        allExplicitIntents.push(panelIntentRecord);
      }
      const oldPanelRequest = typeof oldPanel?.direction_request === 'string' ? oldPanel.direction_request : '';
      const newPanelRequest = typeof newPanel.direction_request === 'string' ? newPanel.direction_request : '';
      if (newPanelRequest.trim() !== '') {
        const panelRequestRecord = {
          origin: 'human_explicit',
          inferred: false,
          scope: 'panel',
          field: 'panel_direction_request',
          pageId,
          pageIndex,
          panelId,
          panelSlot: newPanel.layout?.slot ?? (panelIndex + 1),
          dialogueId: null,
          dialogueIndex: null,
          speakerId: newPanel.visual?.character ?? null,
          speakerName: character,
          dialogueText: null,
          directionNote: newPanelRequest,
          previousDirectionNote: oldPanelRequest.trim() ? oldPanelRequest : null,
          changed: oldPanelRequest !== newPanelRequest
        };
        panelExplicitIntents.push(panelRequestRecord);
        allExplicitIntents.push(panelRequestRecord);
      }

      // セリフ単位の明示的な制作意図 (direction_note) は推測情報とは独立して抽出
      newDialogues.forEach((newD, dIndex) => {
        const oldD = oldPanel ? findOldDialogue(newD, dIndex) : undefined;
        const oldNote = typeof oldD?.direction_note === 'string' ? oldD.direction_note : '';
        const newNote = typeof newD.direction_note === 'string' ? newD.direction_note : '';
        if (newNote.trim() !== '') {
          const speakerName = newMaster.characters?.find(c => c.id === newD.speaker)?.name ?? newD.speaker ?? '';
          const explicitRecord = {
            origin: 'human_explicit',
            inferred: false,
            field: 'direction_note',
            pageId,
            pageIndex,
            panelId,
            panelSlot: newPanel.layout?.slot ?? (panelIndex + 1),
            dialogueId: newD.id,
            dialogueIndex: dIndex,
            speakerId: newD.speaker,
            speakerName,
            dialogueText: newD.text,
            directionNote: newNote,
            previousDirectionNote: oldNote.trim() ? oldNote : null,
            changed: oldNote !== newNote
          };
          panelExplicitIntents.push(explicitRecord);
          allExplicitIntents.push(explicitRecord);
        }
      });

      if (!oldPanel) {
        // 新規追加されたコマ
        diffs.push({
          path: `pages.${pageIndex}.panels.${panelIndex}`,
          field: 'panel_create',
          label: 'コマ追加',
          skillCategory: 'name_layout',
          origin: 'inferred_from_diff',
          inferred: true,
          before: null,
          after: panelId,
          summary: `コマ ${panelId} を新規追加`
        });
      } else {
        // 1. セリフ・フキダシ (name_layout)
        // セリフ件数の違い
        if (oldDialogues.length !== newDialogues.length) {
          diffs.push({
            path: `pages.${pageIndex}.panels.${panelIndex}.dialogue`,
            field: 'dialogue_count',
            label: 'セリフ数',
            skillCategory: 'name_layout',
            origin: 'inferred_from_diff',
            inferred: true,
            before: oldDialogues.length,
            after: newDialogues.length,
            summary: `セリフ数: ${oldDialogues.length}件 → ${newDialogues.length}件`
          });
        }

        // 各セリフの変更
        newDialogues.forEach((newD, dIndex) => {
          const oldD = findOldDialogue(newD, dIndex);
          if (!oldD) {
            diffs.push({
              path: `pages.${pageIndex}.panels.${panelIndex}.dialogue.${dIndex}`,
              field: 'dialogue_add',
              label: 'セリフ追加',
              skillCategory: 'name_layout',
              origin: 'inferred_from_diff',
              inferred: true,
              before: null,
              after: newD.text,
              summary: `セリフ追加: 「${newD.text}」`
            });
            return;
          }

          if (oldD.text !== newD.text) {
            diffs.push({
              path: `pages.${pageIndex}.panels.${panelIndex}.dialogue.${dIndex}.text`,
              field: 'dialogue_text',
              label: 'セリフ本文',
              skillCategory: 'name_layout',
              origin: 'inferred_from_diff',
              inferred: true,
              before: oldD.text,
              after: newD.text,
              summary: `セリフ: 「${oldD.text}」 → 「${newD.text}」`
            });
          }

          if (oldD.speaker !== newD.speaker) {
            diffs.push({
              path: `pages.${pageIndex}.panels.${panelIndex}.dialogue.${dIndex}.speaker`,
              field: 'dialogue_speaker',
              label: '話者',
              skillCategory: 'name_layout',
              origin: 'inferred_from_diff',
              inferred: true,
              before: oldD.speaker,
              after: newD.speaker,
              summary: `話者: ${oldD.speaker} → ${newD.speaker}`
            });
          }

          if (oldD.direction !== newD.direction) {
            diffs.push({
              path: `pages.${pageIndex}.panels.${panelIndex}.dialogue.${dIndex}.direction`,
              field: 'dialogue_direction',
              label: '文字方向',
              skillCategory: 'name_layout',
              origin: 'inferred_from_diff',
              inferred: true,
              before: oldD.direction,
              after: newD.direction,
              summary: `文字方向: ${oldD.direction} → ${newD.direction}`
            });
          }

          if (oldD.type !== newD.type) {
            diffs.push({
              path: `pages.${pageIndex}.panels.${panelIndex}.dialogue.${dIndex}.type`,
              field: 'dialogue_type',
              label: '意味分類',
              skillCategory: 'name_layout',
              origin: 'inferred_from_diff',
              inferred: true,
              before: oldD.type,
              after: newD.type,
              summary: `意味分類: ${oldD.type} → ${newD.type}`
            });
          }

          if (oldD.font_size !== newD.font_size) {
            diffs.push({
              path: `pages.${pageIndex}.panels.${panelIndex}.dialogue.${dIndex}.font_size`,
              field: 'dialogue_font_size',
              label: 'セリフ文字サイズ',
              skillCategory: 'name_layout',
              origin: 'inferred_from_diff',
              inferred: true,
              before: oldD.font_size ?? null,
              after: newD.font_size ?? null,
              summary: `セリフ文字サイズ: ${oldD.font_size ?? '標準'} → ${newD.font_size ?? '標準'}`
            });
          }

          if (oldD.font_weight !== newD.font_weight) {
            diffs.push({
              path: `pages.${pageIndex}.panels.${panelIndex}.dialogue.${dIndex}.font_weight`,
              field: 'dialogue_font_weight',
              label: 'セリフ文字の太さ',
              skillCategory: 'name_layout',
              origin: 'inferred_from_diff',
              inferred: true,
              before: oldD.font_weight ?? null,
              after: newD.font_weight ?? null,
              summary: `セリフ文字の太さ: ${oldD.font_weight ?? '標準'} → ${newD.font_weight ?? '標準'}`
            });
          }

          // フキダシ配置（レガシー互換）
          const oldPos = oldD.balloon?.position;
          const newPos = newD.balloon?.position;
          if (JSON.stringify(oldPos) !== JSON.stringify(newPos)) {
            diffs.push({
              path: `pages.${pageIndex}.panels.${panelIndex}.dialogue.${dIndex}.balloon.position`,
              field: 'balloon_position',
              label: 'フキダシ位置',
              skillCategory: 'name_layout',
              origin: 'inferred_from_diff',
              inferred: true,
              before: oldPos,
              after: newPos,
              summary: `フキダシ位置: (${oldPos?.x ?? 0}, ${oldPos?.y ?? 0}) → (${newPos?.x ?? 0}, ${newPos?.y ?? 0})`
            });
          }

          // フキダシ矩形 (x, y, w, h)
          const rectKeys = ['x', 'y', 'w', 'h'];
          if (rectKeys.some(k => oldD.balloon?.[k] !== newD.balloon?.[k])) {
            const oldRect = { x: oldD.balloon?.x, y: oldD.balloon?.y, w: oldD.balloon?.w, h: oldD.balloon?.h };
            const newRect = { x: newD.balloon?.x, y: newD.balloon?.y, w: newD.balloon?.w, h: newD.balloon?.h };
            diffs.push({
              path: `pages.${pageIndex}.panels.${panelIndex}.dialogue.${dIndex}.balloon`,
              field: 'balloon_rect',
              label: 'フキダシ位置・サイズ',
              skillCategory: 'name_layout',
              origin: 'inferred_from_diff',
              inferred: true,
              before: oldRect,
              after: newRect,
              summary: `フキダシ位置/サイズ: (${oldRect.x ?? 0}, ${oldRect.y ?? 0}, ${oldRect.w ?? 0}×${oldRect.h ?? 0}) → (${newRect.x ?? 0}, ${newRect.y ?? 0}, ${newRect.w ?? 0}×${newRect.h ?? 0})`
            });
          }

          // フキダシ種類（レガシー）
          if (oldD.balloon?.type !== newD.balloon?.type) {
            diffs.push({
              path: `pages.${pageIndex}.panels.${panelIndex}.dialogue.${dIndex}.balloon.type`,
              field: 'balloon_type',
              label: 'フキダシ形状',
              skillCategory: 'name_layout',
              origin: 'inferred_from_diff',
              inferred: true,
              before: oldD.balloon?.type,
              after: newD.balloon?.type,
              summary: `フキダシ形状: ${oldD.balloon?.type ?? 'speech'} → ${newD.balloon?.type ?? 'speech'}`
            });
          }

          // フキダシ形状 (shape)
          if (oldD.balloon?.shape !== newD.balloon?.shape) {
            diffs.push({
              path: `pages.${pageIndex}.panels.${panelIndex}.dialogue.${dIndex}.balloon.shape`,
              field: 'balloon_shape',
              label: 'フキダシ形状',
              skillCategory: 'name_layout',
              origin: 'inferred_from_diff',
              inferred: true,
              before: oldD.balloon?.shape,
              after: newD.balloon?.shape,
              summary: `フキダシ形状: ${oldD.balloon?.shape ?? 'ellipse'} → ${newD.balloon?.shape ?? 'ellipse'}`
            });
          }

          // フキダシ尻尾
          if (JSON.stringify(oldD.balloon?.tail ?? null) !== JSON.stringify(newD.balloon?.tail ?? null)) {
            diffs.push({
              path: `pages.${pageIndex}.panels.${panelIndex}.dialogue.${dIndex}.balloon.tail`,
              field: 'balloon_tail',
              label: 'フキダシ尻尾',
              skillCategory: 'name_layout',
              origin: 'inferred_from_diff',
              inferred: true,
              before: oldD.balloon?.tail ?? null,
              after: newD.balloon?.tail ?? null,
              summary: 'フキダシ尻尾の設定を変更'
            });
          }

          // 人間が明示した制作意図メモ (direction_note)
          const oldNote = typeof oldD.direction_note === 'string' ? oldD.direction_note : '';
          const newNote = typeof newD.direction_note === 'string' ? newD.direction_note : '';
          if (oldNote !== newNote) {
            diffs.push({
              path: `pages.${pageIndex}.panels.${panelIndex}.dialogue.${dIndex}.direction_note`,
              field: 'dialogue_direction_note',
              label: '演出意図（制作メモ）',
              skillCategory: 'name_layout',
              origin: 'human_explicit',
              inferred: false,
              isExplicitIntent: true,
              dialogueId: newD.id,
              before: oldD.direction_note ?? null,
              after: newD.direction_note ?? null,
              summary: newNote.trim()
                ? `演出意図メモ: 「${newNote.slice(0, 40)}${newNote.length > 40 ? '…' : ''}」`
                : '演出意図メモを削除'
            });
          }
        });

        // 1b. オノマトペ・効果音 (name_layout)
        const oldSfxList = oldPanel?.sfx ?? [];
        const newSfxList = newPanel.sfx ?? [];
        if (oldSfxList.length !== newSfxList.length) {
          diffs.push({
            path: `pages.${pageIndex}.panels.${panelIndex}.sfx`,
            field: 'sfx_count',
            label: '効果音数',
            skillCategory: 'name_layout',
            origin: 'inferred_from_diff',
            inferred: true,
            before: oldSfxList.length,
            after: newSfxList.length,
            summary: `効果音数: ${oldSfxList.length}件 → ${newSfxList.length}件`
          });
        }
        newSfxList.forEach((newS, sIndex) => {
          const oldS = oldSfxList.find(os => os.id === newS.id) ?? (oldSfxList[sIndex] && !newSfxList.some(ns => ns.id === oldSfxList[sIndex].id) ? oldSfxList[sIndex] : undefined);
          if (!oldS) {
            diffs.push({
              path: `pages.${pageIndex}.panels.${panelIndex}.sfx.${sIndex}`,
              field: 'sfx_add',
              label: '効果音追加',
              skillCategory: 'name_layout',
              origin: 'inferred_from_diff',
              inferred: true,
              before: null,
              after: newS.text,
              summary: `効果音追加: 「${newS.text}」`
            });
            return;
          }
          if (oldS.text !== newS.text) {
            diffs.push({
              path: `pages.${pageIndex}.panels.${panelIndex}.sfx.${sIndex}.text`,
              field: 'sfx_text',
              label: '効果音テキスト',
              skillCategory: 'name_layout',
              origin: 'inferred_from_diff',
              inferred: true,
              before: oldS.text,
              after: newS.text,
              summary: `効果音: 「${oldS.text}」 → 「${newS.text}」`
            });
          }
          if (oldS.font_family !== newS.font_family) {
            diffs.push({
              path: `pages.${pageIndex}.panels.${panelIndex}.sfx.${sIndex}.font_family`,
              field: 'sfx_font_family',
              label: '効果音書体',
              skillCategory: 'name_layout',
              origin: 'inferred_from_diff',
              inferred: true,
              before: oldS.font_family,
              after: newS.font_family,
              summary: `効果音書体: ${oldS.font_family} → ${newS.font_family}`
            });
          }
          if (oldS.font_size !== newS.font_size) {
            diffs.push({
              path: `pages.${pageIndex}.panels.${panelIndex}.sfx.${sIndex}.font_size`,
              field: 'sfx_font_size',
              label: '効果音文字サイズ',
              skillCategory: 'name_layout',
              origin: 'inferred_from_diff',
              inferred: true,
              before: oldS.font_size ?? null,
              after: newS.font_size ?? null,
              summary: `効果音文字サイズ: ${oldS.font_size ?? '自動'} → ${newS.font_size ?? '自動'}`
            });
          }
          if (oldS.font_weight !== newS.font_weight) {
            diffs.push({
              path: `pages.${pageIndex}.panels.${panelIndex}.sfx.${sIndex}.font_weight`,
              field: 'sfx_font_weight',
              label: '効果音文字の太さ',
              skillCategory: 'name_layout',
              origin: 'inferred_from_diff',
              inferred: true,
              before: oldS.font_weight ?? null,
              after: newS.font_weight ?? null,
              summary: `効果音文字の太さ: ${oldS.font_weight ?? '既定'} → ${newS.font_weight ?? '既定'}`
            });
          }
          if (['x', 'y', 'w', 'h', 'rotation'].some(k => oldS[k] !== newS[k])) {
            diffs.push({
              path: `pages.${pageIndex}.panels.${panelIndex}.sfx.${sIndex}`,
              field: 'sfx_transform',
              label: '効果音配置・角度',
              skillCategory: 'name_layout',
              origin: 'inferred_from_diff',
              inferred: true,
              before: { x: oldS.x, y: oldS.y, w: oldS.w, h: oldS.h, rotation: oldS.rotation },
              after: { x: newS.x, y: newS.y, w: newS.w, h: newS.h, rotation: newS.rotation },
              summary: `効果音配置/角度を変更`
            });
          }
        });

        // 2. コマ割り・レイアウト (name_layout)
        if (JSON.stringify(oldPanel.layout) !== JSON.stringify(newPanel.layout)) {
          diffs.push({
            path: `pages.${pageIndex}.panels.${panelIndex}.layout`,
            field: 'layout_slot',
            label: 'コマ割り配置',
            skillCategory: 'name_layout',
            origin: 'inferred_from_diff',
            inferred: true,
            before: oldPanel.layout,
            after: newPanel.layout,
            summary: `コマ配置: スロット ${oldPanel.layout?.slot ?? '-'} → ${newPanel.layout?.slot ?? '-'}`
          });
        }

        // 3. 画像配置・変形 (visual_direction)
        const oldTrans = oldPanel.asset?.transform;
        const newTrans = newPanel.asset?.transform;
        if (JSON.stringify(oldTrans) !== JSON.stringify(newTrans)) {
          diffs.push({
            path: `pages.${pageIndex}.panels.${panelIndex}.asset.transform`,
            field: 'asset_transform',
            label: '人物画像配置',
            skillCategory: 'visual_direction',
            origin: 'inferred_from_diff',
            inferred: true,
            before: oldTrans,
            after: newTrans,
            summary: `人物配置: ${formatTransform(oldTrans)} → ${formatTransform(newTrans)}`
          });
        }

        // 背景配置・変形
        const oldBgTrans = oldPanel.background?.transform;
        const newBgTrans = newPanel.background?.transform;
        if (JSON.stringify(oldBgTrans) !== JSON.stringify(newBgTrans)) {
          diffs.push({
            path: `pages.${pageIndex}.panels.${panelIndex}.background.transform`,
            field: 'background_transform',
            label: '背景配置',
            skillCategory: 'visual_direction',
            origin: 'inferred_from_diff',
            inferred: true,
            before: oldBgTrans,
            after: newBgTrans,
            summary: `背景配置: ${formatTransform(oldBgTrans)} → ${formatTransform(newBgTrans)}`
          });
        }

        // レイヤー構成
        if (JSON.stringify(oldPanel.layers) !== JSON.stringify(newPanel.layers)) {
          diffs.push({
            path: `pages.${pageIndex}.panels.${panelIndex}.layers`,
            field: 'layers',
            label: 'レイヤー構成',
            skillCategory: 'visual_direction',
            origin: 'inferred_from_diff',
            inferred: true,
            before: oldPanel.layers,
            after: newPanel.layers,
            summary: `レイヤー構成を変更 (${(newPanel.layers ?? []).length}レイヤー)`
          });
        }

        // 4. 構図・画角・キャラクター表現 (visual_direction)
        const oldVis = oldPanel.visual ?? {};
        const newVis = newPanel.visual ?? {};

        if (oldVis.shot !== newVis.shot) {
          diffs.push({
            path: `pages.${pageIndex}.panels.${panelIndex}.visual.shot`,
            field: 'visual_shot',
            label: '画角・ショット',
            skillCategory: 'visual_direction',
            origin: 'inferred_from_diff',
            inferred: true,
            before: oldVis.shot,
            after: newVis.shot,
            summary: `ショット: ${oldVis.shot ?? '-'} → ${newVis.shot ?? '-'}`
          });
        }

        if (oldVis.pose !== newVis.pose) {
          diffs.push({
            path: `pages.${pageIndex}.panels.${panelIndex}.visual.pose`,
            field: 'visual_pose',
            label: 'ポーズ',
            skillCategory: 'visual_direction',
            origin: 'inferred_from_diff',
            inferred: true,
            before: oldVis.pose,
            after: newVis.pose,
            summary: `ポーズ: ${oldVis.pose ?? '-'} → ${newVis.pose ?? '-'}`
          });
        }

        if (oldVis.expression !== newVis.expression) {
          diffs.push({
            path: `pages.${pageIndex}.panels.${panelIndex}.visual.expression`,
            field: 'visual_expression',
            label: '表情',
            skillCategory: 'visual_direction',
            origin: 'inferred_from_diff',
            inferred: true,
            before: oldVis.expression,
            after: newVis.expression,
            summary: `表情: ${oldVis.expression ?? '-'} → ${newVis.expression ?? '-'}`
          });
        }

        // 5. プロンプト・生成パラメータ (prompt_generation)
        if (oldVis.prompt !== newVis.prompt) {
          diffs.push({
            path: `pages.${pageIndex}.panels.${panelIndex}.visual.prompt`,
            field: 'prompt',
            label: '生成プロンプト',
            skillCategory: 'prompt_generation',
            origin: 'inferred_from_diff',
            inferred: true,
            before: oldVis.prompt,
            after: newVis.prompt,
            summary: `プロンプト変更: 「${(oldVis.prompt ?? '').slice(0, 30)}…」 → 「${(newVis.prompt ?? '').slice(0, 30)}…」`
          });
        }

        if (oldVis.seed !== newVis.seed || oldVis.model !== newVis.model || JSON.stringify(oldVis.parameters) !== JSON.stringify(newVis.parameters)) {
          diffs.push({
            path: `pages.${pageIndex}.panels.${panelIndex}.visual.parameters`,
            field: 'generation_parameters',
            label: '生成パラメータ',
            skillCategory: 'prompt_generation',
            origin: 'inferred_from_diff',
            inferred: true,
            before: { seed: oldVis.seed, model: oldVis.model },
            after: { seed: newVis.seed, model: newVis.model },
            summary: `生成パラメータ調整 (seed: ${oldVis.seed ?? '-'} → ${newVis.seed ?? '-'})`
          });
        }

        // 素材の差し替え (確定画像)
        if (oldPanel.asset?.file !== newPanel.asset?.file) {
          diffs.push({
            path: `pages.${pageIndex}.panels.${panelIndex}.asset.file`,
            field: 'asset_file',
            label: '素材画像の採用・更新',
            skillCategory: 'prompt_generation',
            origin: 'inferred_from_diff',
            inferred: true,
            before: oldPanel.asset?.file,
            after: newPanel.asset?.file,
            summary: `素材画像差し替え: ${newPanel.asset?.file ?? '(なし)'}`
          });
        }

        // 参照アセット (ラフ / 3Dプリビズ / 既存画像)
        const oldRefs = oldPanel.reference_assets ?? [];
        const newRefs = newPanel.reference_assets ?? [];
        if (JSON.stringify(oldRefs) !== JSON.stringify(newRefs)) {
          diffs.push({
            path: `pages.${pageIndex}.panels.${panelIndex}.reference_assets`,
            field: 'reference_assets',
            label: '参照画像',
            skillCategory: 'visual_direction',
            origin: 'inferred_from_diff',
            inferred: true,
            before: oldRefs.length,
            after: newRefs.length,
            summary: `参照画像: ${oldRefs.length}件 → ${newRefs.length}件`
          });
        }

        // コマ単位の演出意図メモ (panel.direction_note)
        if (oldPanelNote !== newPanelNote) {
          diffs.push({
            path: `pages.${pageIndex}.panels.${panelIndex}.direction_note`,
            field: 'panel_direction_note',
            label: 'コマ演出意図（制作メモ）',
            skillCategory: 'name_layout',
            origin: 'human_explicit',
            inferred: false,
            isExplicitIntent: true,
            before: oldPanel.direction_note ?? null,
            after: newPanel.direction_note ?? null,
            summary: newPanelNote.trim()
              ? `コマ演出意図メモ: 「${newPanelNote.slice(0, 40)}${newPanelNote.length > 40 ? '…' : ''}」`
              : 'コマ演出意図メモを削除'
          });
        }

        // スマホ1_Queueからの追加・修正演出指示 (panel.direction_request)
        if (oldPanelRequest !== newPanelRequest) {
          diffs.push({
            path: `pages.${pageIndex}.panels.${panelIndex}.direction_request`,
            field: 'panel_direction_request',
            label: 'コマ追加演出指示',
            skillCategory: 'visual_direction',
            origin: 'human_explicit',
            inferred: false,
            isExplicitIntent: true,
            before: oldPanel.direction_request ?? null,
            after: newPanel.direction_request ?? null,
            summary: newPanelRequest.trim()
              ? `追加演出指示: 「${newPanelRequest.slice(0, 40)}${newPanelRequest.length > 40 ? '…' : ''}」`
              : '追加演出指示を削除'
          });
        }

        // ページ内 composition.tree / gutter_px による該当コマの変更
        const compDiffs = compositionDiffsByPanel.get(panelId);
        if (compDiffs?.length) {
          diffs.push(...compDiffs);
        }
      }

      if (diffs.length > 0) {
        const inferredDiffs = diffs.filter(d => !d.isExplicitIntent);
        // 最も多く現れたカテゴリをデフォルト推奨スキルとする（推測は構造差分から算出し、制作メモに引きずられないようにする）
        const catCounts = { name_layout: 0, visual_direction: 0, prompt_generation: 0, none: 0 };
        diffs.forEach(d => {
          byCategory[d.skillCategory] = (byCategory[d.skillCategory] || 0) + 1;
        });
        const classificationBasis = inferredDiffs.length > 0 ? inferredDiffs : diffs;
        classificationBasis.forEach(d => {
          catCounts[d.skillCategory] = (catCounts[d.skillCategory] || 0) + 1;
        });

        let suggestedSkill = 'name_layout';
        let maxCount = -1;
        for (const [cat, count] of Object.entries(catCounts)) {
          if (count > maxCount) {
            maxCount = count;
            suggestedSkill = cat;
          }
        }

        const categories = Array.from(new Set(diffs.map(d => d.label)));
        const quickTags = PRESET_TAGS[suggestedSkill] ?? PRESET_TAGS.name_layout;
        const changedPaths = Array.from(new Set(diffs.map(d => d.path).filter(Boolean)));

        panels.push({
          panelId,
          pageId,
          pageIndex,
          panelSlot: newPanel.layout?.slot ?? (panelIndex + 1),
          characterName: character,
          suggestedSkill,
          categories,
          changedPaths,
          diffs,
          quickTags,
          explicitIntents: panelExplicitIntents,
          inferredDiffs,
          inferredClassification: {
            origin: 'inferred_from_diff',
            inferred: true,
            suggestedSkill,
            quickTags
          }
        });
      }
    });
  });

  const totalChanges = panels.reduce((sum, p) => sum + p.diffs.length, 0) + globalDiffs.length;

  return {
    summary: {
      totalChanges,
      byCategory,
      panelsChanged: panels.length,
      explicitIntentCount: allExplicitIntents.length
    },
    panels,
    globalDiffs,
    explicitIntents: allExplicitIntents
  };
}
