import { validateMaster } from './model.mjs';

// Template leaves are indices into panels in Japanese reading order.
const rows = (a, top, bottom, b = a) => ({t:'split', dir:'h', a, b, c:[top,bottom]});
const columns = (a, right, left, b = a) => ({t:'split', dir:'v', a, b, c:[left,right]});

export const COMPOSITION_PRESETS = {
  steady_sequence: {count:3, tree:rows(1/3,0,rows(.5,1,2))},
  establish_then_react: {count:3, tree:rows(.58,0,columns(.5,1,2))},
  dialogue_exchange: {count:4, tree:rows(.5,columns(.5,0,1),columns(.5,2,3))},
  build_to_reveal: {count:3, tree:rows(.22,0,rows(.28,1,2))},
  action_then_react: {count:4, tree:rows(.61,rows(.43,0,1,.58),columns(.44,2,3,.62))},
  hold_on_reaction: {count:2, tree:rows(.36,0,1)},
  full_page_impact: {count:1, tree:0}
};

function bindPanels(node, panels) {
  if (typeof node === 'number') return {t:'leaf', panel_id:panels[node].id};
  return {...node, c:node.c.map(child => bindPanels(child, panels))};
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
  const previousPages = sameEpisode(master, previousMaster)
    ? new Map(previousMaster.pages?.map(page => [page.id, page]))
    : new Map();
  if (!Array.isArray(master?.pages)) return validateMaster(master);
  const pages = master.pages.map(page => {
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
