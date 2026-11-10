import test from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { mkdtemp, rm, readFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { analyzeSemanticDiff, SKILL_CATEGORIES } from '../shared/semantic-diff.mjs';

const sample = JSON.parse(await readFile(new URL('../examples/master.json', import.meta.url), 'utf8'));
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));

test('Semantic Diff Analyzer categorizes changes into 3 skill categories', () => {
  const oldMaster = structuredClone(sample);
  const newMaster = structuredClone(sample);

  // 1. セリフ・フキダシ変更 -> name_layout
  newMaster.pages[0].panels[0].dialogue[0].text = '変更後のセリフ';
  newMaster.pages[0].panels[0].dialogue[0].balloon.position = { x: 50, y: 80 };

  // 2. 画像配置・構図変更 -> visual_direction
  newMaster.pages[0].panels[1].visual.shot = 'extreme_closeup';
  newMaster.pages[0].panels[1].asset.transform = { x: 10, y: -20, scale: 1.2, rotation: 5 };

  // 3. プロンプト・パラメータ変更 -> prompt_generation
  newMaster.pages[0].panels[2].visual.prompt = 'updated prompt description with extra details';
  newMaster.pages[0].panels[2].visual.seed = 9999;

  const result = analyzeSemanticDiff(oldMaster, newMaster);

  assert.equal(result.panels.length, 3);

  // パネル0: セリフ変更 -> name_layout
  const p0 = result.panels.find(p => p.panelId === 'p001_01');
  assert.ok(p0);
  assert.equal(p0.suggestedSkill, 'name_layout');
  assert.ok(p0.diffs.some(d => d.field === 'dialogue_text'));
  assert.ok(p0.diffs.some(d => d.field === 'balloon_position'));

  // パネル1: ショット & トランスフォーム -> visual_direction
  const p1 = result.panels.find(p => p.panelId === 'p001_02');
  assert.ok(p1);
  assert.equal(p1.suggestedSkill, 'visual_direction');
  assert.ok(p1.diffs.some(d => d.field === 'visual_shot'));
  assert.ok(p1.diffs.some(d => d.field === 'asset_transform'));

  // パネル2: プロンプト & シード -> prompt_generation
  const p2 = result.panels.find(p => p.panelId === 'p001_03');
  assert.ok(p2);
  assert.equal(p2.suggestedSkill, 'prompt_generation');
  assert.ok(p2.diffs.some(d => d.field === 'prompt'));
  assert.ok(p2.diffs.some(d => d.field === 'generation_parameters'));
});

test('Commit Intent & Recursive Learning Loop persistence and API', { timeout: 30000 }, async () => {
  const project = await mkdtemp(join(tmpdir(), 'manga-intent-test-'));
  const port = 19000 + Math.floor(Math.random() * 10000);
  const base = `http://127.0.0.1:${port}`;
  const child = spawn(process.execPath, ['server/index.mjs'], {
    env: { ...process.env, PORT: String(port), MANGA_PROJECT_DIR: project },
    windowsHide: true,
    stdio: ['ignore', 'pipe', 'pipe']
  });

  let output = '', error = '';
  child.stdout.on('data', b => output += b);
  child.stderr.on('data', b => error += b);

  async function api(path, data) {
    const res = await fetch(base + path, {
      method: data === undefined ? 'GET' : 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: data === undefined ? undefined : JSON.stringify(data)
    });
    const result = await res.json();
    assert.equal(res.ok, true, result.error);
    return result;
  }

  try {
    for (let i = 0; i < 150 && !output.includes('Studio:'); i++) {
      if (child.exitCode !== null) throw new Error(error || output);
      await pause(100);
    }
    assert.ok(output.includes('Studio:'), error || output);

    let state = await api('/api/state');
    assert.equal(state.history.length, 1);

    // 変更を加えて編集意図付きでコミット
    state.master.pages[0].panels[0].dialogue[0].text = 'セリフ修正テスト';
    state.master.pages[0].panels[1].asset.transform = { x: 15, y: -5, scale: 1.15 };

    const edits = [
      {
        panel_id: 'p001_01',
        page_index: 0,
        category: 'セリフ配置',
        target_skill: 'name_layout',
        intent: 'フキダシが顔に被っていたため右上に移動し、視線誘導を改善',
        tags: ['セリフ被りの解消', '視線誘導の改善'],
        include_in_learning: true,
        diffs: [{ label: 'セリフ本文', summary: '「……」→「セリフ修正テスト」' }]
      },
      {
        panel_id: 'p001_02',
        page_index: 0,
        category: '人物画像配置',
        target_skill: 'visual_direction',
        intent: '人物の表情を強調するために拡大配置',
        tags: ['表情・感情の強調（アップ化）'],
        include_in_learning: true,
        diffs: [{ label: '人物画像配置', summary: '位置(15, -5) 拡大1.15x' }]
      }
    ];

    state = await api('/api/commit', {
      master: state.master,
      message: 'セリフと人物配置の微調整',
      edits
    });

    assert.equal(state.history.length, 2);
    assert.equal(state.head.edits_count, 2);
    assert.ok(state.head.edits_summary);

    // API検証: GET /api/edits
    const latestEdits = await api('/api/edits');
    assert.equal(latestEdits.length, 2);
    assert.equal(latestEdits[0].target_skill, 'visual_direction');
    assert.equal(latestEdits[1].target_skill, 'name_layout');

    // API検証: GET /api/edits?revision=<id>
    const revEdits = await api(`/api/edits?revision=${state.head.id}`);
    assert.equal(revEdits.length, 2);
    assert.equal(revEdits[0].panel_id, 'p001_01');

    // API検証: GET /api/learning-candidates
    const candidates = await api('/api/learning-candidates');
    assert.equal(candidates.total_candidates, 2);
    assert.equal(candidates.rules.name_layout.length, 1);
    assert.equal(candidates.rules.visual_direction.length, 1);
    assert.equal(candidates.rules.name_layout[0].panel_id, 'p001_01');
    assert.ok(candidates.rules.name_layout[0].intent.includes('視線誘導'));

    // API検証: GET /api/diff-report
    const report = await api('/api/diff-report');
    assert.equal(report.total_edits, 2);
    assert.equal(report.by_skill.name_layout, 1);
    assert.equal(report.by_skill.visual_direction, 1);
    assert.equal(report.panel_frequencies.p001_01, 1);
  } finally {
    child.kill();
    await new Promise(resolve => {
      if (child.exitCode !== null) resolve();
      else child.once('exit', resolve);
    });
    await rm(project, { recursive: true, force: true });
  }
});
