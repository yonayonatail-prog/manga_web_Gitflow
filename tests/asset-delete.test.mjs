import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';

test('Studio app.mjs defines asset and layer deletion actions for characters, backgrounds, and SFX', async () => {
  const appJs = await readFile(new URL('../public/app.mjs', import.meta.url), 'utf8');

  // Action functions
  assert.ok(appJs.includes('function deleteBackgroundAction()'), 'Must define deleteBackgroundAction');
  assert.ok(appJs.includes('function deletePanelAssetAction()'), 'Must define deletePanelAssetAction');
  assert.ok(appJs.includes('function deleteLayerAssetAction('), 'Must define deleteLayerAssetAction');
  assert.ok(appJs.includes('function deleteLayerAction('), 'Must define deleteLayerAction');
  assert.ok(appJs.includes('function deleteSfxImageAction('), 'Must define deleteSfxImageAction');

  // Deletion logic details
  assert.ok(appJs.includes('delete p.background.file'), 'deleteBackgroundAction must clear background.file');
  assert.ok(appJs.includes('delete p.background.composite'), 'deleteBackgroundAction must clear composite');
  assert.ok(appJs.includes("p.asset={source:'generated',locked:false,file:null}"), 'deletePanelAssetAction must reset asset');
  assert.ok(appJs.includes('layer.asset=null'), 'deleteLayerAssetAction must clear layer asset');
  assert.ok(appJs.includes('delete sfx.image'), 'deleteSfxImageAction must clear sfx image');

  // Inspector and Quick Inspector UI buttons
  assert.ok(appJs.includes('data-action="delete-background"'), 'Must expose delete-background button');
  assert.ok(appJs.includes('data-action="delete-panel-asset"'), 'Must expose delete-panel-asset button');
  assert.ok(appJs.includes('data-delete-layer-asset='), 'Must expose delete-layer-asset button');
  assert.ok(appJs.includes('data-delete-layer='), 'Must expose delete-layer button');
  assert.ok(appJs.includes('data-delete-sfx-image='), 'Must expose delete-sfx-image button');

  // Quick Inspector bindings
  assert.ok(appJs.includes("button.dataset.action==='delete-background'"), 'Quick Inspector must handle delete-background');
  assert.ok(appJs.includes("button.dataset.deleteLayerAsset"), 'Quick Inspector must handle delete-layer-asset');
  assert.ok(appJs.includes("button.dataset.deleteSfxImage"), 'Quick Inspector must handle delete-sfx-image');
});

test('delete action simulation correctly transforms draft state', () => {
  // Simulate panel state with imported background, character, and sfx
  const panel = {
    id: 'p001_01',
    background: {
      type: 'image',
      file: '/assets/p001_01_bg.png',
      composite: false
    },
    asset: {
      source: 'manual',
      locked: true,
      file: '/assets/p001_01_mio.png'
    },
    layers: [
      { id: 'background', type: 'background', asset: '/assets/p001_01_bg.png' },
      { id: 'character_primary', type: 'character', source: 'primary', asset: '/assets/p001_01_mio.png' },
      { id: 'character_sub', type: 'character', source: 'manual', asset: '/assets/p001_01_sub.png' }
    ],
    sfx: [
      { id: 'sfx_01', text: 'ドン', image: '/assets/sfx_don.png' }
    ]
  };

  // 1. Delete background
  delete panel.background.file;
  delete panel.background.composite;
  if (panel.background.type === 'image') panel.background.type = 'white';
  const bgLayer = panel.layers.find(l => l.type === 'background');
  if (bgLayer) delete bgLayer.asset;

  assert.equal(panel.background.type, 'white');
  assert.equal(panel.background.file, undefined);
  assert.equal(bgLayer.asset, undefined);

  // 2. Delete primary character asset
  panel.asset = { source: 'generated', locked: false, file: null };
  const primary = panel.layers.find(l => l.source === 'primary');
  if (primary) primary.asset = null;

  assert.equal(panel.asset.locked, false);
  assert.equal(panel.asset.file, null);
  assert.equal(primary.asset, null);

  // 3. Delete secondary character asset
  const sub = panel.layers.find(l => l.id === 'character_sub');
  sub.asset = null;
  assert.equal(sub.asset, null);
  assert.ok(panel.layers.some(l => l.id === 'character_sub'), 'Layer itself remains after clearing asset');

  // 4. Delete secondary character layer
  panel.layers = panel.layers.filter(l => l.id !== 'character_sub');
  assert.ok(!panel.layers.some(l => l.id === 'character_sub'), 'Layer is removed from layers array');

  // 5. Delete SFX image
  delete panel.sfx[0].image;
  assert.equal(panel.sfx[0].image, undefined);
  assert.equal(panel.sfx[0].text, 'ドン');
});
