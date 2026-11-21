import { stableJSON, validateMaster } from './model.mjs';

// Template leaves are indices into panels in Japanese reading order.
const rows = (a, top, bottom, b = a) => ({t:'split', dir:'h', a, b, c:[top,bottom]});
const columns = (a, right, left, b = a) => ({t:'split', dir:'v', a, b, c:[left,right]});

export const COMPOSITION_PRESETS = {
  steady_sequence: {
    count: 3,
    label: '三段均等（反復・経過）',
    description: '均等な三段割りで淡々とした時間経過や反復を描く',
    tree: rows(1/3,0,rows(.5,1,2))
  },
  establish_then_react: {
    count: 3,
    label: '全景→二コマ反応',
    description: '上段の大きなコマで状況を提示し、下段左右2コマで反応を見せる',
    tree: rows(.58,0,columns(.5,1,2))
  },
  setup_react_reveal: {
    count: 3,
    label: '導入→反応→下段大ゴマ',
    description: '上段左右2コマで状況と反応を示し、下段全幅の大ゴマで余韻や引きを作る',
    tree: rows(.60,columns(.45,0,1),2)
  },
  dialogue_exchange: {
    count: 4,
    label: '四コマ（会話の往復）',
    description: '上下2段×左右2列の4コマでテンポよく会話や視線を往復させる',
    tree: rows(.5,columns(.5,0,1),columns(.5,2,3))
  },
  build_to_reveal: {
    count: 3,
    label: '小→中→大（溜め・オチ）',
    description: '上2段の小コマで溜めを作り、下段の大きなコマでオチや核心を見せる',
    tree: rows(.22,0,rows(.28,1,2))
  },
  action_then_react: {
    count: 4,
    label: '斜め動線（衝撃→反応）',
    description: '斜めの境界線を使い、動きや衝撃から反応へ視線を誘導する',
    tree: rows(.61,rows(.43,0,1,.58),columns(.44,2,3,.62))
  },
  hold_on_reaction: {
    count: 2,
    label: '二段（沈黙・表情重視）',
    description: '上段から下段の大きなコマへ繋ぎ、沈黙や表情の変化をじっくり見せる',
    tree: rows(.36,0,1)
  },
  full_page_impact: {
    count: 1,
    label: '一枚（強い見せ場）',
    description: 'ページ全体を1コマで使い、決定的な瞬間や見開き感を出す',
    tree: 0
  }
};

function bindPanels(node, panels) {
  if (typeof node === 'number') return {t:'leaf', panel_id:panels[node].id};
  return {...node, c:node.c.map(child => bindPanels(child, panels))};
}

export function detectCompositionPreset(page) {
  if (!page?.composition?.tree || !Array.isArray(page?.panels)) return null;
  const currentTree = stableJSON(page.composition.tree);
  for (const [id, preset] of Object.entries(COMPOSITION_PRESETS)) {
    if (preset.count !== page.panels.length) continue;
    if (stableJSON(bindPanels(preset.tree, page.panels)) === currentTree) return id;
  }
  return null;
}

export function applyCompositionPreset(page, presetId, createPanel) {
  const preset = typeof presetId === 'string' && Object.hasOwn(COMPOSITION_PRESETS, presetId) && COMPOSITION_PRESETS[presetId];
  if (!preset) throw new Error(`${page?.id ?? 'page'}: 未知のコマ割りプリセット ${presetId}`);
  const nextPanels = [...(page.panels ?? [])];
  while (nextPanels.length < preset.count) {
    if (typeof createPanel !== 'function') {
      throw new Error(`${page?.id ?? 'page'}: ${presetId} には ${preset.count} コマ必要です`);
    }
    nextPanels.push(createPanel(nextPanels[nextPanels.length - 1], nextPanels.length + 1));
  }
  const removedPanels = nextPanels.length > preset.count ? nextPanels.slice(preset.count) : [];
  const trimmedPanels = nextPanels.slice(0, preset.count).map((panel, index) => ({
    ...panel,
    layout: { ...panel.layout, slot: index + 1 }
  }));
  return {
    page: {
      ...page,
      layout_id: 'custom',
      panels: trimmedPanels,
      composition: {
        gutter_px: page.composition?.gutter_px ?? 12,
        tree: bindPanels(preset.tree, trimmedPanels)
      }
    },
    removedPanels
  };
}

function sameEpisode(master, previousMaster) {
  return Boolean(
    previousMaster &&
    previousMaster.title === master?.title &&
    (previousMaster.subtitle ?? '') === (master?.subtitle ?? '')
  );
}

function samePanelIds(previous, page) {
  if (!Array.isArray(previous?.panels) || !Array.isArray(page?.panels)) return false;
  if (page.panels.length !== previous.panels.length) return false;
  const previousIds = new Set(previous.panels.map(panel => panel.id));
  const incomingIds = new Set(page.panels.map(panel => panel.id));
  return incomingIds.size === previousIds.size && [...incomingIds].every(id => previousIds.has(id));
}

export function expandCompositionPresets(master, previousMaster) {
  const isSameEpisode = sameEpisode(master, previousMaster);
  const previousPages = isSameEpisode
    ? new Map(previousMaster.pages?.map(page => [page.id, page]))
    : new Map();
  const previousPanelsById = isSameEpisode
    ? new Map((previousMaster.pages ?? []).flatMap(page => (page.panels ?? []).map(panel => [panel.id, panel])))
    : new Map();
  if (!Array.isArray(master?.pages)) return validateMaster(master);
  const preservePanelRefs = panels => panels.map(panel => {
    if (panel?.reference_assets !== undefined) return panel;
    const prevPanel = previousPanelsById.get(panel?.id);
    if (!prevPanel?.reference_assets?.length) return panel;
    return { ...panel, reference_assets: structuredClone(prevPanel.reference_assets) };
  });
  const pages = master.pages.map(rawPage => {
    const page = isSameEpisode && Array.isArray(rawPage?.panels)
      ? { ...rawPage, panels: preservePanelRefs(rawPage.panels) }
      : rawPage;
    const previous = previousPages.get(page.id);
    const composition = page.composition;
    if (
      previous?.composition?.tree &&
      composition &&
      typeof composition === 'object' &&
      !Object.hasOwn(composition, 'tree') &&
      samePanelIds(previous, page)
    ) {
      return {...page, layout_id:previous.layout_id, composition:structuredClone(previous.composition)};
    }
    if (!composition || typeof composition !== 'object' || !Object.hasOwn(composition, 'preset_id') || Object.hasOwn(composition, 'tree')) return page;
    const id = composition.preset_id;
    const preset = typeof id === 'string' && Object.hasOwn(COMPOSITION_PRESETS, id) && COMPOSITION_PRESETS[id];
    if (!preset) throw new Error(`${page.id}: 未知のコマ割りプリセット ${id}`);
    if (page.panels?.length !== preset.count) throw new Error(`${page.id}: ${id} には ${preset.count} コマ必要です`);
    return {
      ...page,
      layout_id:'custom',
      composition:{...composition, gutter_px:composition.gutter_px ?? 12, tree:bindPanels(preset.tree,page.panels)}
    };
  });
  const expanded = {...master, pages};
  validateMaster(expanded);
  return expanded;
}
