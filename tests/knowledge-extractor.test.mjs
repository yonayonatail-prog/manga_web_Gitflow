import test from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { mkdtemp, mkdir, readFile, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import {
  extractKnowledgeCandidates,
  findSimilarKnowledge,
  formatKnowledgeDraftYAML,
  loadExistingKnowledge,
  measurePanelPixels,
  parseKnowledgeYAML
} from '../shared/knowledge-extractor.mjs';
import { formatVerificationLog } from '../scripts/extract_knowledge.mjs';

const kurorekishi = JSON.parse(await readFile(new URL('./fixtures/kurorekishi-ep1-master.json', import.meta.url), 'utf8'));
const sample = JSON.parse(await readFile(new URL('../examples/master.json', import.meta.url), 'utf8'));

function makeP001_01Pair() {
  const before = structuredClone(kurorekishi);
  const after = structuredClone(kurorekishi);
  const panel = after.pages[0].panels[0];
  assert.equal(panel.id, 'p001_01');

  // 1件目: p001_01_d01 (動揺表現: セリフ冒頭に「…」追加、フキダシ縮小・位置調整、尻尾変更、direction_note追加)
  panel.dialogue[0].text = '…失礼します';
  panel.dialogue[0].balloon = {
    x: 0.25,
    y: 0.17,
    w: 0.1,
    h: 0.3,
    shape: 'ellipse',
    tail: { x: 0.35, y: 0.55, style: 'triangle' }
  };
  panel.dialogue[0].direction_note =
    '訝し気にこの黒歴史回収課を配属先に選ばれた新人のナオの動揺がよく見られるため　セリフを小さく。';

  // 2件目: p001_01_d02 (読順・情報設計: ナレーション枠を左→右へ移動して先に見せる、direction_note追加)
  panel.dialogue[1].balloon = {
    x: 0.67,
    y: 0.21,
    w: 0.28,
    h: 0.75,
    shape: 'box'
  };
  panel.dialogue[1].direction_note =
    '「配属通知」というのを読者に先に見せることで、新卒の新人が初めて来たのだなと読者に察させる';

  return { before, after };
}

test('p001_01の2件から知見候補を抽出し、意図分離・比率/px記録・分類・YAMLドラフト出力を検証する', () => {
  const { before, after } = makeP001_01Pair();
  const result = extractKnowledgeCandidates(before, after, {
    generatedAt: '2026-11-10T05:40:00.000Z'
  });

  // ログ出力: 抽出件数・意図の出典・差分の正確性・重複候補・未分類件数
  const logText = formatVerificationLog(result);
  console.log(logText);

  assert.equal(result.draft_only, true);
  assert.equal(result.auto_applied_to_skill, false);
  assert.equal(result.summary.extracted_count, 2);
  assert.equal(result.summary.by_category.emotion, 1);
  assert.equal(result.summary.by_category.exposition, 1);
  assert.equal(result.summary.unclassified_count, 0);
  assert.equal(result.summary.duplicate_candidate_count, 0);
  assert.equal(result.summary.intent_sources.human_explicit_count, 2);
  assert.equal(result.summary.intent_sources.inferred_only_count, 0);
  assert.equal(result.summary.px_measurable_count, 2);

  // 1件目: emotion (p001_01_d01)
  const c1 = result.candidates.find(c => c.evidence[0].dialogue_id === 'p001_01_d01');
  assert.ok(c1);
  assert.equal(c1.provisional_category, 'emotion');
  assert.equal(c1.status, 'hypothesis');
  assert.equal(c1.rule_strength, 'reference_candidate');
  assert.equal(c1.intent_sources.human_explicit.origin, 'human_explicit');
  assert.equal(c1.intent_sources.human_explicit.inferred, false);
  assert.equal(
    c1.intent_sources.human_explicit.text,
    '訝し気にこの黒歴史回収課を配属先に選ばれた新人のナオの動揺がよく見られるため　セリフを小さく。'
  );
  assert.equal(c1.intent_sources.inferred_from_diff.origin, 'inferred_from_diff');
  assert.equal(c1.intent_sources.inferred_from_diff.inferred, true);
  assert.equal(c1.evidence[0].before.text, '失礼します');
  assert.equal(c1.evidence[0].after.text, '…失礼します');
  assert.deepEqual(c1.evidence[0].before.balloon_ratio, { x: 0.75, y: 0.1, w: 0.18, h: 0.55 });
  assert.deepEqual(c1.evidence[0].after.balloon_ratio, { x: 0.25, y: 0.17, w: 0.1, h: 0.3 });
  assert.equal(c1.technique.measured_px.panel_px.width, 800);
  assert.equal(c1.technique.measured_px.panel_px.height, 643.6);
  assert.equal(c1.evidence[0].before.balloon_px.w, 144);
  assert.equal(c1.evidence[0].after.balloon_px.w, 80);
  assert.ok(c1.technique.normalized_metrics.area_ratio_in_panel.relative_scale < 0.35);

  // 2件目: exposition (p001_01_d02)
  const c2 = result.candidates.find(c => c.evidence[0].dialogue_id === 'p001_01_d02');
  assert.ok(c2);
  assert.equal(c2.provisional_category, 'exposition');
  assert.equal(c2.status, 'hypothesis');
  assert.equal(
    c2.intent_sources.human_explicit.text,
    '「配属通知」というのを読者に先に見せることで、新卒の新人が初めて来たのだなと読者に察させる'
  );
  assert.deepEqual(c2.evidence[0].before.balloon_ratio, { x: 0.08, y: 0.1, w: 0.28, h: 0.75 });
  assert.deepEqual(c2.evidence[0].after.balloon_ratio, { x: 0.67, y: 0.21, w: 0.28, h: 0.75 });
  assert.ok(c2.technique.operations.includes('balloon_move_right_earlier'));
  assert.equal(c2.evidence[0].after.balloon_px.w, 224);

  // YAML ドラフト形式と「意図 → 適用条件 → 演出技法 → 例外 → 前例」のキー順確認
  const yamlText = formatKnowledgeDraftYAML(result);
  assert.ok(yamlText.includes('auto_applied_to_skill: false'));
  const firstCandBlock = yamlText.slice(yamlText.indexOf('- id:'));
  const posIntent = firstCandBlock.indexOf('\n    intent:');
  const posConditions = firstCandBlock.indexOf('\n    conditions:');
  const posTechnique = firstCandBlock.indexOf('\n    technique:');
  const posExceptions = firstCandBlock.indexOf('\n    exceptions:');
  const posEvidence = firstCandBlock.indexOf('\n    evidence:');
  assert.ok(posIntent > 0 && posIntent < posConditions);
  assert.ok(posConditions < posTechnique);
  assert.ok(posTechnique < posExceptions);
  assert.ok(posExceptions < posEvidence);

  // YAML パースの往復互換確認
  const parsedBack = parseKnowledgeYAML(yamlText);
  assert.equal(parsedBack.candidates.length, 2);
  assert.equal(parsedBack.candidates[0].intent, c1.intent);
});

test('既存知見との類似候補提示と重複登録防止、および Skill 本体非変更を検証する', async () => {
  const tmpDir = await mkdtemp(join(tmpdir(), 'manga-skills-dedup-'));
  try {
    const emotionDir = join(tmpDir, 'naming', 'emotion');
    await mkdir(emotionDir, { recursive: true });
    const existingYaml = [
      'id: emotion.hesitation.balloon_small',
      'category: emotion',
      'status: hypothesis',
      'intent: "動揺・ためらいを表現するためセリフ枠を小さくする"',
      'technique:',
      '  action: "セリフ枠を縮小し、語頭に間（「…」等）を加えて発話の弱さを表現する"',
      '  operations:',
      '    - balloon_shrink',
      '    - leading_hesitation_pause',
      'evidence:',
      '  - project: kurorekishi',
      '    panel: p001_01',
      '    dialogue_id: p001_01_d01',
      '    source: human_edit'
    ].join('\n');
    const existingFile = join(emotionDir, 'hesitation.yaml');
    await writeFile(existingFile, existingYaml, 'utf8');

    const loaded = await loadExistingKnowledge(tmpDir);
    assert.equal(loaded.length, 1);

    // 同一 p001_01_d01 を再度抽出した場合は重複候補(similarity=1.0)として警告
    const { before, after } = makeP001_01Pair();
    const resSame = extractKnowledgeCandidates(before, after, { existingKnowledge: loaded });
    console.log('[重複検証ログ - 同一前例]\n' + formatVerificationLog(resSame));
    assert.equal(resSame.summary.duplicate_candidate_count, 1);
    assert.equal(resSame.summary.high_duplicate_risk_count, 1);
    const dupCand = resSame.candidates.find(c => c.evidence[0].dialogue_id === 'p001_01_d01');
    assert.equal(dupCand.dedup_recommendation.status, 'duplicate_suspected');
    assert.equal(dupCand.dedup_recommendation.action, 'append_evidence_or_skip');
    assert.equal(dupCand.dedup_recommendation.target_id, 'emotion.hesitation.balloon_small');

    // 別コマ（p001_02）で同じ縮小テクニックを使った場合も類似候補として提示される
    const otherAfter = structuredClone(kurorekishi);
    const p2 = otherAfter.pages[0].panels[1];
    p2.dialogue[0].text = '…本当にここですか';
    p2.dialogue[0].balloon.w = 0.09;
    p2.dialogue[0].balloon.h = 0.25;
    p2.dialogue[0].direction_note = 'ためらいと動揺で声を小さく見せる';
    const resOther = extractKnowledgeCandidates(kurorekishi, otherAfter, { existingKnowledge: loaded });
    assert.equal(resOther.summary.duplicate_candidate_count, 1);
    assert.ok(resOther.candidates[0].similar_candidates.length >= 1);
    assert.equal(resOther.candidates[0].similar_candidates[0].id, 'emotion.hesitation.balloon_small');

    // Skill ファイルが一切書き換えられていないこと
    assert.equal(await readFile(existingFile, 'utf8'), existingYaml);
  } finally {
    await rm(tmpDir, { recursive: true, force: true });
  }
});

test('composition / backend / 未分類・人間メモなし / px実測不可ケースを正確に処理する', () => {
  const before = structuredClone(sample);
  const after = structuredClone(sample);

  // p001_01: 人間メモなし & ニュートラルな語尾修正のみ -> 未分類 + inferred_only
  after.pages[0].panels[0].dialogue[0].text = 'ねえ、蓮。少しだけいいかな。';

  // p001_02: 画角変更 -> composition
  after.pages[0].panels[1].visual.shot = 'extreme_closeup';

  // p001_03: 生成プロンプト変更 -> backend
  after.pages[0].panels[2].visual.prompt = 'a held breath, clean monochrome ink lineart, detailed eyes';

  const result = extractKnowledgeCandidates(before, after);
  console.log('[多様カテゴリ・未分類検証ログ]\n' + formatVerificationLog(result));

  assert.equal(result.summary.extracted_count, 3);
  assert.equal(result.summary.unclassified_count, 1);
  assert.equal(result.summary.by_category.composition, 1);
  assert.equal(result.summary.by_category.backend, 1);
  assert.equal(result.summary.intent_sources.human_explicit_count, 0);
  assert.equal(result.summary.intent_sources.inferred_only_count, 3);

  const cUnclassified = result.candidates.find(c => c.evidence[0].panel_id === 'p001_01');
  assert.equal(cUnclassified.provisional_category, null);
  assert.equal(cUnclassified.intent_sources.human_explicit.present, false);
  assert.equal(cUnclassified.intent_sources.inferred_from_diff.inferred, true);

  // px実測不可ケース（page_size欠損時）は正規化比率のみ保持し px 値は出さない
  const noSizeBefore = structuredClone(sample);
  const noSizeAfter = structuredClone(sample);
  delete noSizeBefore.page_size;
  delete noSizeAfter.page_size;
  noSizeAfter.pages[0].panels[0].dialogue[0].balloon.w = 0.1;
  noSizeAfter.pages[0].panels[0].dialogue[0].direction_note = '緊張感を出すために枠を小さく';

  assert.equal(measurePanelPixels(noSizeAfter, noSizeAfter.pages[0], noSizeAfter.pages[0].panels[0]), null);
  const noPxRes = extractKnowledgeCandidates(noSizeBefore, noSizeAfter);
  assert.equal(noPxRes.summary.px_measurable_count, 0);
  assert.equal(noPxRes.candidates[0].technique.px_measurable, false);
  assert.equal(noPxRes.candidates[0].technique.measured_px, undefined);
  assert.equal(noPxRes.candidates[0].evidence[0].after.balloon_px, undefined);
  assert.deepEqual(noPxRes.candidates[0].evidence[0].after.balloon_ratio, { x: 0.74, y: 0.09, w: 0.1, h: 0.76 });
});

test('CLI scripts/extract_knowledge.mjs が YAML ドラフトと検証ログを出力し既存ファイルを変更しない', async () => {
  const tmpDir = await mkdtemp(join(tmpdir(), 'manga-extract-cli-'));
  try {
    const { before, after } = makeP001_01Pair();
    const beforeFile = join(tmpDir, 'before.json');
    const afterFile = join(tmpDir, 'after.json');
    const draftFile = join(tmpDir, 'draft.yaml');
    await writeFile(beforeFile, JSON.stringify(before, null, 2), 'utf8');
    await writeFile(afterFile, JSON.stringify(after, null, 2), 'utf8');

    const proc = spawnSync(
      process.execPath,
      ['scripts/extract_knowledge.mjs', '--before', beforeFile, '--after', afterFile, '--output', draftFile, '--verify-log'],
      { encoding: 'utf8' }
    );
    assert.equal(proc.status, 0, proc.stderr);
    assert.ok(proc.stderr.includes('抽出件数: 2'));
    assert.ok(proc.stderr.includes('意図の出典: human_explicit=2件'));
    assert.ok(proc.stderr.includes('未分類件数: 0件'));

    const draftYaml = await readFile(draftFile, 'utf8');
    assert.ok(draftYaml.includes('auto_applied_to_skill: false'));
    assert.ok(draftYaml.includes('provisional_category: "emotion"'));
    assert.ok(draftYaml.includes('provisional_category: "exposition"'));
  } finally {
    await rm(tmpDir, { recursive: true, force: true });
  }
});
