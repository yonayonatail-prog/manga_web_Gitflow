import test from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { existsSync } from 'node:fs';
import { mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

function pythonBin() {
  return process.env.PYTHON ?? (process.platform === 'win32' ? 'python' : 'python3');
}

const PYTHON = pythonBin();
const EXTRACTOR_SCRIPT = 'skills/manga-combat-extractor/scripts/combat_extractor.py';
const PY_ENV = { ...process.env, PYTHONIOENCODING: 'utf-8', PYTHONUTF8: '1' };
const runExtractor = args => spawnSync(PYTHON, [EXTRACTOR_SCRIPT, ...args], { encoding: 'utf8', env: PY_ENV });

test('manga-combat-extractor: スキーマファイルの存在と検証フラグの構造', async () => {
  const obsSchema = JSON.parse(await readFile(new URL('../skills/manga-combat-extractor/schema/observation.schema.json', import.meta.url), 'utf8'));
  const beatsSchema = JSON.parse(await readFile(new URL('../skills/manga-combat-extractor/schema/combat-beats.schema.json', import.meta.url), 'utf8'));
  const grammarSchema = JSON.parse(await readFile(new URL('../skills/manga-combat-extractor/schema/combat-grammar.schema.json', import.meta.url), 'utf8'));

  assert.equal(obsSchema.title, 'Manga Panel Objective Observation');
  assert.equal(beatsSchema.title, 'Manga Combat Cognitive Beats');
  assert.equal(grammarSchema.title, 'Manga Combat Grammar Library');

  // verification 必須フィールドの確認
  assert.ok(obsSchema.properties.verification.required.includes('source_verified'));
  assert.ok(obsSchema.properties.verification.required.includes('visual_verified'));

  const srcProps = grammarSchema.properties.grammars.items.properties.sources.items.properties;
  assert.ok(srcProps.source_verified, 'source_verified must exist in grammar sources');
  assert.ok(srcProps.visual_verified, 'visual_verified must exist in grammar sources');
});

test('P1検収: 出典監査(audit)による No.108とヒソカvsカストロの不一致・原画像未確認の検出', () => {
  const res = runExtractor([
    'audit',
    '--observation', 'skills/manga-combat-extractor/references/sample_run/sample_observation.json',
    '--beats', 'skills/manga-combat-extractor/references/sample_run/sample_beats.json',
    '--grammar', 'skills/manga-combat-extractor/references/sample_run/sample_extracted_grammar.yaml',
    '--json'
  ]);

  // 不一致・未確認があるため FAIL で終了すること
  assert.equal(res.status, 1, 'Should exit with status 1 due to source mismatch');
  const diag = JSON.parse(res.stdout);
  assert.equal(diag.status, 'FAIL');

  // SOURCE_MISMATCH の検出確認
  assert.ok(diag.SOURCE_MISMATCH.length >= 1, 'SOURCE_MISMATCH should be detected');
  assert.ok(diag.SOURCE_MISMATCH.some(m => m.detail.includes('No.108') && m.detail.includes('カストロ')));

  // VISUAL_UNVERIFIED の検出確認
  assert.ok(diag.VISUAL_UNVERIFIED.length >= 1, 'VISUAL_UNVERIFIED should be detected');
  assert.ok(diag.VISUAL_UNVERIFIED.some(m => m.detail.includes('visual_verified')));
});

test('P1検収: 原画像未確認（visual_verified: false）文法の承認禁止ルール', async () => {
  const dir = await mkdtemp(join(tmpdir(), 'combat-review-block-'));
  try {
    const unverifiedGrammar = {
      grammars: [
        {
          grammar_id: 'delayed_reveal.unverified_test',
          category: 'delayed_reveal',
          name: '未確認文法テスト',
          principle: '原理テスト',
          mechanism: 'メカニズムテスト',
          applicable_conditions: ['条件A'],
          failure_modes: ['失敗A'],
          sources: [
            {
              source_id: 'src_unverified',
              author: '作家X',
              work_title: '作品X',
              scene_id: 'scene_x',
              source_verified: true,
              visual_verified: false, // 原画像未確認
              referenced_pages: [1],
              referenced_panels: ['P01_01'],
              observation_refs: ['観測A'],
              hypothesis: '仮説A',
              confidence: 0.9
            }
          ],
          review_status: 'pending'
        }
      ]
    };
    const targetFile = join(dir, 'test_grammar.json');
    await writeFile(targetFile, JSON.stringify(unverifiedGrammar, null, 2), 'utf8');

    // approved への更新を試行 -> 拒絶されること
    const res = runExtractor([
      'review',
      '--grammar-file', targetFile,
      '--grammar-id', 'delayed_reveal.unverified_test',
      '--status', 'approved'
    ]);

    assert.equal(res.status, 1, 'Review to approved must fail for unverified visual source');
    assert.match(res.stderr, /visual_verified: false/);
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
});

test('P1検収: 原画像未確認（visual_verified: false）文法の正本マージ禁止ルール', async () => {
  const dir = await mkdtemp(join(tmpdir(), 'combat-merge-block-'));
  try {
    const baseFile = 'skills/manga-combat-extractor/references/combat-grammar.yaml';
    const incomingFile = 'skills/manga-combat-extractor/references/sample_run/sample_extracted_grammar.yaml'; // visual_verified: false
    const outputFile = join(dir, 'blocked_merged.yaml');

    // マージを試行 -> 拒絶されること
    const res = runExtractor([
      'merge',
      '--base', baseFile,
      '--incoming', incomingFile,
      '--output', outputFile
    ]);

    assert.equal(res.status, 1, 'Merge must be rejected for unverified incoming data');
    assert.match(res.stderr, /未確認データ（visual_verified: false/);
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
});

test('P1検収: 読順誤り（READING_ORDER_ERROR）および観測主観語彙混入の診断検出', async () => {
  const dir = await mkdtemp(join(tmpdir(), 'combat-diag-err-'));
  try {
    const invalidObs = {
      scene_id: "scene_invalid_order",
      verification: { source_verified: true, visual_verified: false },
      source: { work_title: "テスト作品", author: "テスト作家" },
      pages: [
        {
          page_number: 1,
          panels: [
            {
              panel_id: "P01_01",
              rect_ratio: [0.0, 0.5, 0.5, 0.5], // 左下
              shot: "medium",
              subjects: [{ entity_id: "a", part: "全身", pose: "直立" }],
              actions_observed: ["相手を誘導するための伏線として動く"] // 主観語彙「伏線」「誘導するため」混入
            },
            {
              panel_id: "P01_02",
              rect_ratio: [0.5, 0.0, 0.5, 0.5], // 右上（P01_01より明らかに右上にあるため読順逆行）
              shot: "closeup",
              subjects: [{ entity_id: "b", part: "顔面", pose: "直立" }],
              actions_observed: ["足音を聞く"]
            }
          ]
        }
      ]
    };
    const obsFile = join(dir, 'invalid_obs.json');
    await writeFile(obsFile, JSON.stringify(invalidObs, null, 2), 'utf8');

    const res = runExtractor([
      'audit',
      '--observation', obsFile,
      '--json'
    ]);

    const diag = JSON.parse(res.stdout);
    assert.equal(diag.status, 'FAIL');
    assert.ok(diag.READING_ORDER_ERROR.length >= 1, 'Should detect reading order error');
    assert.ok(diag.OBSERVATION_ERROR.length >= 1, 'Should detect subjective word in observation');
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
});

test('P1検収: 実画像（Verified Case）を与えた場合の全経路逆引きトレーサビリティ', () => {
  const res = runExtractor([
    'trace',
    '--grammar', 'skills/manga-combat-extractor/references/sample_verified_run/sample_verified_grammar.yaml',
    '--observation', 'skills/manga-combat-extractor/references/sample_verified_run/sample_verified_observation.json',
    '--beats', 'skills/manga-combat-extractor/references/sample_verified_run/sample_verified_beats.json'
  ]);

  assert.equal(res.status, 0, `Trace failed: ${res.stderr}`);
  const report = JSON.parse(res.stdout);
  assert.equal(report.status, 'PASS');
  assert.equal(report.traced_sources, 1);
  assert.equal(report.broken_traces.length, 0);

  // 実在画像ファイルへの逆引き確認
  assert.ok(report.image_traces.length >= 2);
  for (const it of report.image_traces) {
    assert.equal(it.status, 'VERIFIED_WITH_IMAGE');
    assert.equal(it.image_exists_on_disk, true);
    assert.ok(it.image_file.includes('ep01_p001_01.jpg'));
  }
});

test('manga-combat-extractor: 1ビート＝多コマ（one_to_many）マッピングの検証', async () => {
  const beatsData = JSON.parse(await readFile('skills/manga-combat-extractor/references/sample_run/sample_beats.json', 'utf8'));
  const b2 = beatsData.beats.find(b => b.beat_id === 'beat_02');
  assert.ok(b2, 'beat_02 should exist');
  assert.equal(b2.panel_mapping.mapping_type, 'one_to_many');
  assert.equal(b2.panel_mapping.panel_ids.length, 2);
  assert.deepEqual(b2.panel_mapping.panel_ids, ['P14_02', 'P14_03']);
});
