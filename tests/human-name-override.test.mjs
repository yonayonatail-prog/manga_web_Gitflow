import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { validateMaster, stageInput } from '../shared/model.mjs';

test('human_name_override: schema validation and backward compatibility', () => {
  const masterRaw = fs.readFileSync('master/script.json', 'utf8');
  const master = JSON.parse(masterRaw);

  // 1. 既存 master/script.json はそのまま通る
  assert.doesNotThrow(() => validateMaster(master));

  // 2. 正常な human_name_override の追加
  const custom = structuredClone(master);
  const p = custom.pages[0].panels[0];
  p.human_name_override = {
    image_path: 'master/overrides/p001_01/v001.png',
    reference_scope: 'panel',
    visual_prompt: '主人公を右手前に大きく、相手を左奥に小さく配置',
    issue_type: 'staging_and_pacing',
    reason: '視線誘導の逆流'
  };
  assert.doesNotThrow(() => validateMaster(custom));

  // 3. reference_scope は 'panel' のみ許可
  const invalidScope = structuredClone(custom);
  invalidScope.pages[0].panels[0].human_name_override.reference_scope = 'page';
  assert.throws(() => validateMaster(invalidScope), /reference_scope は "panel" のみ許可されます/);

  // 4. パストラバーサル (..) の拒否
  const traversal = structuredClone(custom);
  traversal.pages[0].panels[0].human_name_override.image_path = 'master/overrides/p001_01/../../secret.png';
  assert.throws(() => validateMaster(traversal), /image_path/);

  // 5. 不正なパス規約（master/overrides 外）の拒否
  const invalidPath = structuredClone(custom);
  invalidPath.pages[0].panels[0].human_name_override.image_path = 'assets/override.png';
  assert.throws(() => validateMaster(invalidPath), /image_path/);

  // 6. visual_prompt 欠損の拒否
  const missingPrompt = structuredClone(custom);
  delete missingPrompt.pages[0].panels[0].human_name_override.visual_prompt;
  assert.throws(() => validateMaster(missingPrompt), /visual_prompt は2000文字以内の文字列が必要です/);

  // 7. 不正な issue_type の拒否
  const invalidIssue = structuredClone(custom);
  invalidIssue.pages[0].panels[0].human_name_override.issue_type = 'unknown_type';
  assert.throws(() => validateMaster(invalidIssue), /issue_type が不正です/);
});

test('human_name_override: stageInput stage separation', () => {
  const master = JSON.parse(fs.readFileSync('master/script.json', 'utf8'));
  const page = master.pages[0];
  const panel = structuredClone(page.panels[0]);
  panel.human_name_override = {
    image_path: 'master/overrides/p001_01/v001.png',
    reference_scope: 'panel',
    visual_prompt: 'テストビジュアルプロンプト',
    image_sha256: 'a'.repeat(64)
  };

  // visual stage: visual_prompt のみ含み、image_sha256 は含まない（Planner再実行防止）
  const visualInp = stageInput(master, page, panel, 'visual');
  assert.ok(visualInp.human_name_override);
  assert.equal(visualInp.human_name_override.visual_prompt, 'テストビジュアルプロンプト');
  assert.equal(visualInp.human_name_override.image_sha256, undefined);
  assert.equal(visualInp.human_name_override.image_path, undefined);

  // raw stage: image_path と image_sha256 を含む
  const rawInp = stageInput(master, page, panel, 'raw', { mode: 'mock' });
  assert.ok(rawInp.human_name_override);
  assert.equal(rawInp.human_name_override.image_path, 'master/overrides/p001_01/v001.png');
  assert.equal(rawInp.human_name_override.image_sha256, 'a'.repeat(64));
});
