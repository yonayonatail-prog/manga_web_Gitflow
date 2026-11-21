import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { validateMaster } from '../shared/model.mjs';

const minimal = JSON.parse(await readFile(new URL('../examples/scene3d_minimal/master.json', import.meta.url), 'utf8'));
const legacyMaster = JSON.parse(await readFile(new URL('../examples/master.json', import.meta.url), 'utf8'));

test('S-01: 後方互換性 - 既存のmaster.json全件が合格する', () => {
  assert.doesNotThrow(() => validateMaster(legacyMaster));
});

test('S-03: v0.3機能を使用しているのに schema_version が 1.0 の場合は拒否', () => {
  const doc = structuredClone(minimal);
  doc.schema_version = '1.0';
  assert.throws(() => validateMaster(doc), /v0.3機能の使用には schema_version "1.1" が必要です/);
});

test('S-04: scene3d に file, prompt, composite:true があれば拒否', () => {
  const doc1 = structuredClone(minimal);
  doc1.pages[0].panels[0].background.file = '/assets/forbidden.png';
  assert.throws(() => validateMaster(doc1), /file を指定できません/);

  const doc2 = structuredClone(minimal);
  doc2.pages[0].panels[0].background.prompt = 'monochrome classroom';
  assert.throws(() => validateMaster(doc2), /prompt を指定できません/);

  const doc3 = structuredClone(minimal);
  doc3.pages[0].panels[0].background.composite = true;
  assert.throws(() => validateMaster(doc3), /composite を指定できません/);
});

test('S-05: 存在しない asset_id や revisions 外の scene_rev を拒否', () => {
  const doc1 = structuredClone(minimal);
  doc1.pages[0].panels[0].background.scene.asset_id = 'nonexistent_asset';
  assert.throws(() => validateMaster(doc1), /scene_asset が見つかりません/);

  const doc2 = structuredClone(minimal);
  doc2.pages[0].panels[0].background.scene.scene_rev = 999;
  assert.throws(() => validateMaster(doc2), /存在しません/);
});

test('S-06: revisions[].scene_rev の重複または非単調増加を拒否', () => {
  const doc = structuredClone(minimal);
  const rev1 = doc.scene_assets[0].revisions[0];
  const rev2 = structuredClone(rev1);
  rev2.scene_rev = 1; // 重複
  doc.scene_assets[0].revisions.push(rev2);
  assert.throws(() => validateMaster(doc), /狭義増加/);
});

test('S-07: クォータニオンの不正（非単位長、w < 0）を拒否', () => {
  const doc1 = structuredClone(minimal);
  doc1.pages[0].panels[0].background.scene.camera.rotation = [0, 0, 0, -1];
  assert.throws(() => validateMaster(doc1), /w は 0 以上/);

  const doc2 = structuredClone(minimal);
  doc2.pages[0].panels[0].background.scene.camera.rotation = [1, 1, 1, 1];
  assert.throws(() => validateMaster(doc2), /単位長ではありません/);
});

test('S-08: generator.params に秘密情報キーワードが含まれていたら拒否', () => {
  const doc = structuredClone(minimal);
  doc.scene_assets[0].generator.params.api_key = 'secret_12345';
  assert.throws(() => validateMaster(doc), /秘密情報キーワード/);
});

test('S-09 & S-10: no_figures コマの人物レイヤー禁止', () => {
  // S-09: no_figures: true で visual がなくても合格
  const doc = structuredClone(minimal);
  assert.doesNotThrow(() => validateMaster(doc));

  // S-10: no_figures: true のコマに character レイヤーがある場合はエラー
  const docErr = structuredClone(minimal);
  docErr.pages[0].panels[1].layers = [
    { id: 'bg', type: 'background', clip: 'panel' },
    { id: 'char', type: 'character', character_id: 'char_a', source: 'primary', asset: null, transform: { x: 0, y: 0, scale: 1, flip: false } }
  ];
  assert.throws(() => validateMaster(docErr), /character レイヤーは配置できません/);
});

test('S-11: page.trim がないのに panel.bleed がある場合は拒否', () => {
  const doc = structuredClone(minimal);
  delete doc.pages[0].trim;
  assert.throws(() => validateMaster(doc), /page.trim が必要です/);
});

test('S-12: background レイヤーの clip が panel 以外なら拒否', () => {
  const doc = structuredClone(minimal);
  doc.pages[0].panels[2].layers[0].clip = 'page';
  assert.throws(() => validateMaster(doc), /"panel" のみ許可されます/);
});

test('S-13: screen_text のID重複や anchor:scene の制限を検証', () => {
  const doc1 = structuredClone(minimal);
  doc1.pages[0].panels[1].screen_text[0].id = 'd001_01'; // dialogue IDと重複
  assert.throws(() => validateMaster(doc1), /ID重複/);

  const doc2 = structuredClone(minimal);
  doc2.pages[0].panels[1].background.type = 'tone';
  delete doc2.pages[0].panels[1].background.scene;
  doc2.pages[0].panels[1].screen_text[0].anchor = 'scene';
  doc2.pages[0].panels[1].screen_text[0].quad = [[0,0,0],[1,0,0],[1,1,0],[0,1,0]];
  assert.throws(() => validateMaster(doc2), /anchor: "scene" は scene3d のコマでのみ使用できます/);
});
