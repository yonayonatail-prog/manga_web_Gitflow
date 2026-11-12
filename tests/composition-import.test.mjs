import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { expandCompositionPresets, COMPOSITION_PRESETS } from '../shared/composition-presets.mjs';

const currentMaster = JSON.parse(await readFile(new URL('../master/script.json', import.meta.url), 'utf8'));
const ep1v2 = JSON.parse(await readFile(new URL('../examples/kurorekishi/ep2/episode01-master-v2.json', import.meta.url), 'utf8'));
const ep2v1 = JSON.parse(await readFile(new URL('../examples/kurorekishi/epi1/episode02-master-v1.json', import.meta.url), 'utf8'));
const sample = JSON.parse(await readFile(new URL('../examples/master.json', import.meta.url), 'utf8'));

test('importing another episode or custom-rect v2 pack over composition.tree master succeeds', () => {
  // Different episode sharing page_001..page_007
  const loadedEp2 = expandCompositionPresets(structuredClone(ep2v1), currentMaster);
  assert.equal(loadedEp2.subtitle, '第2話 先輩の指導');
  assert.equal(loadedEp2.pages.length, 7);
  assert.equal(loadedEp2.pages[0].panels.length, 6);
  assert.equal(loadedEp2.pages[0].composition, undefined);
  assert.equal(loadedEp2.pages[0].layout_id, 'custom');

  // Same title & subtitle, rebuilt with layout_id=custom + layout.rect (split to 11 pages)
  const loadedEp1v2 = expandCompositionPresets(structuredClone(ep1v2), currentMaster);
  assert.equal(loadedEp1v2.subtitle, '第1話 配属先');
  assert.equal(loadedEp1v2.pages.length, 11);
  assert.deepEqual(loadedEp1v2.pages.map(p => p.panels.length), [5, 4, 3, 7, 5, 4, 3, 2, 3, 4, 5]);
  for (const page of loadedEp1v2.pages) {
    assert.equal(page.composition, undefined);
    assert.equal(page.layout_id, 'custom');
  }
});

test('importing a different work does not inherit current composition tree onto matching IDs', () => {
  const loadedSample = expandCompositionPresets(structuredClone(sample), currentMaster);
  assert.equal(loadedSample.title, sample.title);
  assert.equal(loadedSample.pages[0].layout_id, '3step_emphasis');
  assert.equal(loadedSample.pages[0].composition, undefined);
});

test('re-importing same-episode preset pack preserves existing edited composition.tree', () => {
  const prev = structuredClone(currentMaster);
  prev.pages[0].composition.tree.a = 0.42;
  prev.pages[0].composition.tree.b = 0.68;

  const incoming = structuredClone(currentMaster);
  incoming.pages[0] = {
    ...incoming.pages[0],
    composition: { preset_id: 'establish_then_react' }
  };
  incoming.pages[0].panels[0].dialogue[0].text = '改訂セリフ';

  const result = expandCompositionPresets(incoming, prev);
  assert.equal(result.pages[0].panels[0].dialogue[0].text, '改訂セリフ');
  assert.equal(result.pages[0].composition.tree.a, 0.42);
  assert.equal(result.pages[0].composition.tree.b, 0.68);
});

test('preset expansion handles changed panel counts, explicit trees, and invalid preset errors', () => {
  // Expand preset when page switches panel count from 3 to 4
  const upgraded = structuredClone(currentMaster);
  const extraPanel = structuredClone(upgraded.pages[0].panels[2]);
  extraPanel.id = 'p001_04';
  extraPanel.layout = { ...extraPanel.layout, slot: 4 };
  extraPanel.dialogue = [];
  upgraded.pages[0].panels.push(extraPanel);
  upgraded.pages[0].composition = { preset_id: 'dialogue_exchange' };

  const expanded = expandCompositionPresets(upgraded, currentMaster);
  assert.equal(expanded.pages[0].panels.length, 4);
  assert.equal(expanded.pages[0].composition.tree.t, 'split');

  // Explicit tree edit on same episode is honored instead of overwritten
  const editedTree = structuredClone(currentMaster);
  editedTree.pages[0].composition.tree.a = 0.35;
  const kept = expandCompositionPresets(editedTree, currentMaster);
  assert.equal(kept.pages[0].composition.tree.a, 0.35);

  // Unknown preset / wrong panel count throws
  const unknownPreset = structuredClone(upgraded);
  unknownPreset.pages[0].composition = { preset_id: 'no_such_preset' };
  assert.throws(() => expandCompositionPresets(unknownPreset, null), /未知のコマ割りプリセット/);

  const wrongCount = structuredClone(upgraded);
  wrongCount.pages[0].composition = { preset_id: 'establish_then_react' };
  assert.throws(() => expandCompositionPresets(wrongCount, null), /3 コマ必要/);
  assert.ok(Object.keys(COMPOSITION_PRESETS).includes('action_then_react'));
});

test('Studio client hooks both JSON import paths through applyMasterPack and shows draft subtitle', async () => {
  const appJs = await readFile(new URL('../public/app.mjs', import.meta.url), 'utf8');
  assert.ok(appJs.includes('function applyMasterPack('), 'applyMasterPack helper must exist in app.mjs');
  assert.ok(appJs.includes("case 'apply-source':applyMasterPack("), 'apply-source must use applyMasterPack');
  assert.ok(appJs.includes("$('#import-json').onchange="), '#import-json onchange handler must exist');
  assert.ok(appJs.includes("applyMasterPack(await file.text(),"), '#import-json must use applyMasterPack');
  assert.ok(appJs.includes('esc(draft.subtitle||\'第1話\')'), 'header pill should display draft.subtitle');
});
