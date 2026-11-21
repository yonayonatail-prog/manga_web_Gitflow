import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { validateMaster, stageInput } from '../shared/model.mjs';
import { computePanelGeometry } from '../shared/panel-geometry.mjs';
import { renderPage } from '../shared/renderer.mjs';

const sample = JSON.parse(await readFile(new URL('../examples/master.json', import.meta.url), 'utf8'));

test('composition tree panel removal safely preserves binary layout tree', () => {
  function removePanelFromTree(node, panelId) {
    if (node.t === 'leaf') return node.panel_id === panelId ? null : node;
    if (node.t === 'split') {
      const left = removePanelFromTree(node.c[0], panelId);
      const right = removePanelFromTree(node.c[1], panelId);
      if (!left && !right) return null;
      if (!left) return right;
      if (!right) return left;
      return { ...node, c: [left, right] };
    }
    return node;
  }

  const leaf = id => ({ t: 'leaf', panel_id: id });
  // Tree with 3 panels: split(top, split(left, right))
  const tree = {
    t: 'split', dir: 'h', a: 0.5, b: 0.5,
    c: [leaf('p_top'), { t: 'split', dir: 'v', a: 0.5, b: 0.5, c: [leaf('p_left'), leaf('p_right')] }]
  };

  // Removing right panel should promote left panel
  const afterRemoveRight = removePanelFromTree(tree, 'p_right');
  assert.deepEqual(afterRemoveRight, {
    t: 'split', dir: 'h', a: 0.5, b: 0.5,
    c: [leaf('p_top'), leaf('p_left')]
  });

  // Verify computePanelGeometry works on the reduced tree
  const size = { width: 400, height: 600 };
  const geometry = computePanelGeometry({ gutter_px: 10, tree: afterRemoveRight }, size, ['p_top', 'p_left']);
  assert.equal(geometry.size, 2);
  assert.ok(geometry.get('p_top'));
  assert.ok(geometry.get('p_left'));

  // Removing top panel leaves only split(left, right) which becomes the root
  const afterRemoveTop = removePanelFromTree(tree, 'p_top');
  assert.deepEqual(afterRemoveTop, {
    t: 'split', dir: 'v', a: 0.5, b: 0.5,
    c: [leaf('p_left'), leaf('p_right')]
  });
  const geometry2 = computePanelGeometry({ gutter_px: 10, tree: afterRemoveTop }, size, ['p_left', 'p_right']);
  assert.equal(geometry2.size, 2);
});

test('background and composite transform validation and layout dependency', () => {
  const master = structuredClone(sample);
  const panel = master.pages[0].panels[0];

  // Adding valid background transform
  panel.background.transform = { x: 0.15, y: -0.2, scale: 1.5, flip: true, z: 2 };
  assert.doesNotThrow(() => validateMaster(master));

  // Layout stage input includes background_transform
  const layoutIn = stageInput(master, master.pages[0], panel, 'layout', {});
  assert.deepEqual(layoutIn.background_transform, { x: 0.15, y: -0.2, scale: 1.5, flip: true, z: 2 });

  // Out of range scale fails validation
  const invalidScale = structuredClone(master);
  invalidScale.pages[0].panels[0].background.transform.scale = 10;
  assert.throws(() => validateMaster(invalidScale), /background\.transformが範囲外/);

  // Out of range x fails validation
  const invalidX = structuredClone(master);
  invalidX.pages[0].panels[0].background.transform.x = -5;
  assert.throws(() => validateMaster(invalidX), /background\.transformが範囲外/);
});

test('dialogue balloons render in top-level dialogue layer for overflow beyond panel border', async () => {
  // Check renderer.mjs uses manga-dialogue-layer
  const rendererCode = await readFile(new URL('../shared/renderer.mjs', import.meta.url), 'utf8');
  assert.ok(rendererCode.includes("node('div','manga-dialogue-layer')"), 'manga-dialogue-layer must be created in renderPage');
  assert.ok(rendererCode.includes("node('div','panel-dialogue-group')"), 'panel-dialogue-group must be created');
  assert.ok(rendererCode.includes('section.append(dialogueLayer)'), 'dialogueLayer must be appended to section to be on top');

  // Verify CSS rules: dialogue layer must be above selected panels (z-index: 30 / 35)
  const css = await readFile(new URL('../public/manga.css', import.meta.url), 'utf8');
  assert.match(css, /\.manga-dialogue-layer\{[^}]*z-index:50/);
  assert.match(css, /\.panel-dialogue-group\{[^}]*overflow:visible/);
});

test('dialogue layer is rendered above selected panels and breakout characters', async () => {
  const css = await readFile(new URL('../public/manga.css', import.meta.url), 'utf8');
  const dialogueZ = Number(css.match(/\.manga-dialogue-layer\{[^}]*z-index:(\d+)/)?.[1] ?? 0);
  const selectedPanelZ = Number(css.match(/\.editor-view\s+\.manga-panel\.selected\{[^}]*z-index:(\d+)/)?.[1] ?? 0);
  const breakoutSelectedZ = Number(css.match(/\.editor-view\s+\.manga-panel\.selected\.has-breakout\{[^}]*z-index:(\d+)/)?.[1] ?? 0);
  assert.ok(dialogueZ > selectedPanelZ, `dialogue layer z-index (${dialogueZ}) must be higher than selected panel (${selectedPanelZ})`);
  assert.ok(dialogueZ > breakoutSelectedZ, `dialogue layer z-index (${dialogueZ}) must be higher than breakout selected panel (${breakoutSelectedZ})`);
});

test('dialogue balloon coordinates support crossing panel boundaries (negative x/y and out-of-panel positions)', () => {
  const master = structuredClone(sample);
  const balloon = master.pages[0].panels[0].dialogue[0].balloon;

  // Crossing panel left border with negative x
  balloon.x = -0.3;
  balloon.y = -0.1;
  balloon.tail = { x: -0.2, y: 0.5 };
  assert.doesNotThrow(() => validateMaster(master));

  // Crossing panel right/bottom border with x + w > 1
  balloon.x = 0.9;
  balloon.w = 0.4;
  assert.doesNotThrow(() => validateMaster(master));

  // Out of allowable -2..2 range fails validation
  const invalidNegative = structuredClone(master);
  invalidNegative.pages[0].panels[0].dialogue[0].balloon.x = -2.5;
  assert.throws(() => validateMaster(invalidNegative), /吹き出しの座標が範囲外/);

  const invalidPositive = structuredClone(master);
  invalidPositive.pages[0].panels[0].dialogue[0].balloon.x = 2.5;
  assert.throws(() => validateMaster(invalidPositive), /吹き出しの座標が範囲外/);
});

test('background image dragging uses center-offset coordinates and provides visual pivot indicator', async () => {
  const rendererCode = await readFile(new URL('../shared/renderer.mjs', import.meta.url), 'utf8');
  assert.ok(rendererCode.includes('bg-pivot-indicator'), 'Must render bg-pivot-indicator for background image drag');
  assert.ok(rendererCode.includes('panel-center-guide'), 'Must render panel-center-guide for visual alignment');
  assert.ok(rendererCode.includes('calc(50% + ${'), 'Must preserve 50% center base offset during positioning');
  assert.ok(rendererCode.includes('applyBgPosition'), 'Must update style via callback during dragging without resetting to 0% base');

  const css = await readFile(new URL('../public/manga.css', import.meta.url), 'utf8');
  assert.match(css, /\.bg-pivot-indicator\{[^}]*z-index:8/);
  assert.match(css, /\.panel-center-guide\{[^}]*left:50%/);
});

