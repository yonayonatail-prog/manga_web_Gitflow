import test from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { createHash } from 'node:crypto';
import { mkdir, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { once } from 'node:events';
import { setTimeout as pause } from 'node:timers/promises';
import { encodePNG, inspectPNG } from '../server/png.mjs';
import { resolvePythonExecutable } from '../server/reference-assets.mjs';
import { findBrowserExecutable } from '../scripts/render_pages_headless.mjs';

const PYTHON = resolvePythonExecutable();
const HAS_BROWSER = Boolean(findBrowserExecutable());

async function startStudio(t) {
  const project = await mkdtemp(join(tmpdir(), 'manga-phase4-e2e-'));
  let child, base;

  async function stop() {
    if (!child || child.exitCode !== null || child.signalCode !== null) return;
    const exited = once(child, 'exit');
    child.kill();
    await exited;
  }

  child = spawn(process.execPath, ['server/index.mjs'], {
    env: { ...process.env, MANGA_PROJECT_DIR: project, HOST: '127.0.0.1', PORT: '0' },
    stdio: ['ignore', 'pipe', 'pipe'],
    windowsHide: true
  });
  let output = '';
  child.stdout.on('data', chunk => { output += chunk; });
  child.stderr.on('data', chunk => { output += chunk; });

  for (let i = 0; i < 200; i++) {
    const ready = output.match(/Studio: (http:\/\/127\.0\.0\.1:\d+)/);
    if (ready) { base = ready[1]; break; }
    if (child.exitCode !== null) break;
    await pause(100);
  }
  assert.ok(base, 'Studio did not start: ' + output);

  t.after(async () => {
    await stop();
    await rm(project, { recursive: true, force: true });
  });

  async function api(path, data, expected = 200) {
    const resp = await fetch(base + path, data === undefined ? undefined : {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(data)
    });
    const json = await resp.json();
    assert.equal(resp.status, expected, json.error);
    return json;
  }

  return { project, base, api };
}

function runWorkerOnce({ project, base, mockSheets, mockDrive, extraArgs = [] }) {
  return new Promise(resolveRun => {
    const child = spawn(
      PYTHON,
      [
        '-m', 'worker.job_runner',
        '--project-dir', project,
        '--mgf-url', base,
        '--mock-sheets', mockSheets,
        '--mock-drive-dir', mockDrive,
        '--once',
        ...extraArgs
      ],
      {
        env: { ...process.env, PYTHONIOENCODING: 'utf-8' },
        stdio: ['ignore', 'pipe', 'pipe'],
        windowsHide: true
      }
    );
    let stdout = '', stderr = '';
    child.stdout.on('data', chunk => { stdout += chunk.toString('utf8'); });
    child.stderr.on('data', chunk => { stderr += chunk.toString('utf8'); });
    child.on('close', code => {
      let parsed = null;
      const lines = (stdout || stderr).trim().split(/\r?\n/).filter(Boolean);
      for (let i = lines.length - 1; i >= 0; i--) {
        try { parsed = JSON.parse(lines[i]); break; } catch {}
      }
      resolveRun({ code, stdout, stderr, parsed });
    });
  });
}

function sampleRgbaPngBytes(w = 64, h = 80) {
  const pixels = new Uint8Array(w * h * 4);
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) {
      const idx = (y * w + x) * 4;
      const inside = x > 12 && x < w - 12 && y > 10 && y < h - 8;
      pixels.set(inside ? [40, 40, 44, 255] : [255, 255, 255, 255], idx);
    }
  }
  return encodePNG(w, h, pixels);
}

test('Phase 4 E2E: SAM cutout layers -> MangaGitFlow build -> real headless page composition -> Drive & layout-only recompose', { timeout: 90000, skip: !HAS_BROWSER }, async t => {
  const { project, base, api } = await startStudio(t);
  const before = await api('/api/state');
  const firstPanel = before.master.pages[0].panels[0];
  const pageId = before.master.pages[0].id;

  const mockDir = join(project, '_phase4_sheets');
  const mockDrive = join(mockDir, 'drive');
  const mockSheets = join(mockDir, 'sheets.json');
  await mkdir(join(mockDrive, '1_Queue_Images'), { recursive: true });
  await writeFile(join(mockDrive, '1_Queue_Images', `${firstPanel.id}.previs_charA.png`), sampleRgbaPngBytes());

  await writeFile(mockSheets, JSON.stringify({
    schema_version: 1,
    '1_Queue': [{
      panel_id: firstPanel.id,
      page_id: pageId,
      needs_previs: true,
      charA_id: firstPanel.visual.character,
      previs_charA: `1_Queue_Images/${firstPanel.id}.previs_charA.png`,
      status: 'Ready'
    }],
    '2_Review': [],
    '3_Skill_Gemma4': [],
    '4_Control': {
      control_id: 'MAIN',
      request_id: 'phase4_e2e_run_01',
      action_trigger: 'RUN_ENDPOINT',
      job_status: 'QUEUED'
    }
  }, null, 2));

  // 1. RUN_ENDPOINT with real headless page composition (scale=1 -> 800x1120 PNG)
  const res1 = await runWorkerOnce({
    project,
    base,
    mockSheets,
    mockDrive,
    extraArgs: ['--sam-mode', 'mock', '--render-mode', 'headless', '--render-scale', '1']
  });
  assert.equal(res1.code, 0, res1.stderr || res1.stdout);
  assert.equal(res1.parsed?.action, 'completed');

  const after1 = await api('/api/state');
  const updatedPanel = after1.master.pages[0].panels[0];
  assert.equal(updatedPanel.asset.locked, true);
  assert.ok(Array.isArray(updatedPanel.layers), 'SAM layers must be populated');
  const charLayer = updatedPanel.layers.find(l => l.type === 'character');
  assert.ok(charLayer, 'Character layer missing');
  assert.equal(charLayer.character_id, firstPanel.visual.character);
  assert.equal(charLayer.asset_locked, true);
  assert.equal(charLayer.locked, false);
  assert.equal(charLayer.frame_aligned, true);
  assert.match(charLayer.asset, /^\/assets\/worker_/);

  // Verify composed page PNG uploaded to Drive matches canonical page_size (800x1120 at scale=1)
  const sheetsAfter1 = JSON.parse(await readFile(mockSheets, 'utf8'));
  const previewRel1 = sheetsAfter1['2_Review'][0].preview_image;
  assert.match(previewRel1, /^2_Review_Images\/p001_01_/);
  const pagePng1 = await readFile(join(mockDrive, previewRel1));
  const info1 = inspectPNG(pagePng1, false);
  assert.equal(info1.width, before.master.page_size.width);
  assert.equal(info1.height, before.master.page_size.height);

  // Verify dedicated page PNG was also uploaded
  const pageRel1 = res1.parsed?.detail?.uploaded_page_files?.[pageId];
  assert.match(pageRel1, /^2_Review_Images\/page_/);
  const pagePngFile1 = await readFile(join(mockDrive, pageRel1));
  assert.ok(pagePngFile1.equals(pagePng1));

  // 2. RUN_REBUILD layout-only (dialogue change) -> recomposes page PNG with new pixels without touching character asset
  sheetsAfter1['2_Review'][0].decision = '組版のみ';
  sheetsAfter1['2_Review'][0].revision_instruction = '……やっぱり、今伝えたい。';
  sheetsAfter1['2_Review'][0].reason_why = 'セリフの語尾を明確にして余韻を強める';
  sheetsAfter1['2_Review'][0].target_skill = 'Gemma4_Skill';
  sheetsAfter1['2_Review'][0].applied_revision = '';
  sheetsAfter1['4_Control'].request_id = 'phase4_e2e_rebuild_02';
  sheetsAfter1['4_Control'].action_trigger = 'RUN_REBUILD';
  sheetsAfter1['4_Control'].job_status = 'QUEUED';
  await writeFile(mockSheets, JSON.stringify(sheetsAfter1, null, 2));

  const res2 = await runWorkerOnce({
    project,
    base,
    mockSheets,
    mockDrive,
    extraArgs: ['--sam-mode', 'mock', '--render-mode', 'headless', '--render-scale', '1']
  });
  assert.equal(res2.code, 0, res2.stderr || res2.stdout);
  assert.equal(res2.parsed?.action, 'completed');
  assert.equal(res2.parsed?.detail?.awaiting_approval, true);

  // Staged preview PNG should already render the revised dialogue BEFORE canonical HEAD advances
  const sheetsStage2 = JSON.parse(await readFile(mockSheets, 'utf8'));
  assert.equal(sheetsStage2['4_Control'].job_status, 'AWAITING_APPROVAL');
  const previewRel2 = sheetsStage2['2_Review'][0].preview_image;
  assert.notEqual(previewRel2, previewRel1);
  const pagePng2 = await readFile(join(mockDrive, previewRel2));
  const info2 = inspectPNG(pagePng2, false);
  assert.equal(info2.width, before.master.page_size.width);
  assert.equal(info2.height, before.master.page_size.height);
  const hash1 = createHash('sha256').update(pagePng1).digest('hex');
  const hash2 = createHash('sha256').update(pagePng2).digest('hex');
  assert.notEqual(hash2, hash1, 'Staged Draft recomposed page PNG after dialogue edit should visually differ');
  assert.equal((await api('/api/state')).head.id, after1.head.id, 'HEAD must NOT advance before APPROVE_DRAFT');

  // Approve Draft -> commits canonical master change without touching locked character asset
  sheetsStage2['4_Control'].request_id = 'phase4_e2e_rebuild_02_approve';
  sheetsStage2['4_Control'].action_trigger = 'APPROVE_DRAFT';
  sheetsStage2['4_Control'].job_status = 'QUEUED';
  await writeFile(mockSheets, JSON.stringify(sheetsStage2, null, 2));

  const res2App = await runWorkerOnce({
    project,
    base,
    mockSheets,
    mockDrive,
    extraArgs: ['--sam-mode', 'mock', '--render-mode', 'headless', '--render-scale', '1']
  });
  assert.equal(res2App.code, 0, res2App.stderr || res2App.stdout);
  assert.equal(res2App.parsed?.detail?.approved, true);

  const after2 = await api('/api/state');
  assert.equal(after2.head.parent, after1.head.id);
  // Character asset must remain unchanged (no regeneration on dialogue-only edit)
  assert.equal(after2.master.pages[0].panels[0].asset.file, updatedPanel.asset.file);
  assert.equal(after2.master.pages[0].panels[0].dialogue[0].text, '……やっぱり、今伝えたい。');
});

test('Phase 4 E2E: RUN_GEMMA4_REVISION runs Vision re-review and writes Human-Why-gated dual-track Skill JSONL without auto-promotion', { timeout: 90000, skip: !HAS_BROWSER }, async t => {
  const { project, base, api } = await startStudio(t);
  const before = await api('/api/state');
  const firstPanel = before.master.pages[0].panels[0];
  const pageId = before.master.pages[0].id;

  const mockDir = join(project, '_phase4_gemma4_rev');
  const mockDrive = join(mockDir, 'drive');
  const mockSheets = join(mockDir, 'sheets.json');
  await mkdir(join(mockDrive, '1_Queue_Images'), { recursive: true });
  await writeFile(join(mockDrive, '1_Queue_Images', `${firstPanel.id}.previs_charA.png`), sampleRgbaPngBytes());

  await writeFile(mockSheets, JSON.stringify({
    schema_version: 1,
    '1_Queue': [{
      panel_id: firstPanel.id,
      page_id: pageId,
      needs_previs: true,
      charA_id: firstPanel.visual.character,
      previs_charA: `1_Queue_Images/${firstPanel.id}.previs_charA.png`,
      status: 'Done'
    }],
    '2_Review': [{
      panel_id: firstPanel.id,
      page_id: pageId,
      decision: '再生成',
      revision_instruction: '官能演出の視線と距離感を強調して再描写する',
      reason_why: '官能演出として視線誘導と距離感を詰めて緊張を作る',
      target_skill: 'Gemma4_Skill',
      applied_revision: ''
    }],
    '3_Skill_Gemma4': [],
    '4_Control': {
      control_id: 'MAIN',
      request_id: 'phase4_g4_rev_e2e_01',
      action_trigger: 'RUN_GEMMA4_REVISION',
      job_status: 'QUEUED'
    }
  }, null, 2));

  const res = await runWorkerOnce({
    project,
    base,
    mockSheets,
    mockDrive,
    extraArgs: ['--sam-mode', 'mock', '--render-mode', 'headless', '--render-scale', '1']
  });
  assert.equal(res.code, 0, res.stderr || res.stdout);
  assert.equal(res.parsed?.action, 'completed');
  assert.equal(res.parsed?.detail?.awaiting_approval, true);
  assert.equal(res.parsed?.detail?.re_reviews?.[firstPanel.id]?.verdict, 'PASS');
  assert.equal((await api('/api/state')).head.id, before.head.id, 'HEAD must stay unchanged before APPROVE_DRAFT');

  const sheetsStage = JSON.parse(await readFile(mockSheets, 'utf8'));
  assert.equal(sheetsStage['4_Control'].job_status, 'AWAITING_APPROVAL');
  assert.match(sheetsStage['2_Review'][0].preview_image, /^2_Review_Images\/p001_01_/);
  assert.equal(sheetsStage['3_Skill_Gemma4'].length, 0);

  // Approve Draft -> commits change and persists dual-track Skill JSONL & 3_Skill_Gemma4 Candidate
  sheetsStage['4_Control'].request_id = 'phase4_g4_rev_e2e_01_approve';
  sheetsStage['4_Control'].action_trigger = 'APPROVE_DRAFT';
  sheetsStage['4_Control'].job_status = 'QUEUED';
  await writeFile(mockSheets, JSON.stringify(sheetsStage, null, 2));

  const resApp = await runWorkerOnce({
    project,
    base,
    mockSheets,
    mockDrive,
    extraArgs: ['--sam-mode', 'mock', '--render-mode', 'headless', '--render-scale', '1']
  });
  assert.equal(resApp.code, 0, resApp.stderr || resApp.stdout);
  assert.equal(resApp.parsed?.detail?.approved, true);

  // P1-02: Work revision approval commits & records learning source without auto-writing 3_Skill_Gemma4;
  // explicit EXTRACT_SKILLS trigger extracts dual-track Skill JSONL & 3_Skill_Gemma4 Candidates.
  const sheetsBeforeExtract = JSON.parse(await readFile(mockSheets, 'utf8'));
  assert.equal(sheetsBeforeExtract['3_Skill_Gemma4'].length, 0);
  sheetsBeforeExtract['4_Control'].request_id = 'phase4_g4_rev_e2e_01_extract';
  sheetsBeforeExtract['4_Control'].action_trigger = 'EXTRACT_SKILLS';
  sheetsBeforeExtract['4_Control'].job_status = 'QUEUED';
  await writeFile(mockSheets, JSON.stringify(sheetsBeforeExtract, null, 2));

  const resExt = await runWorkerOnce({
    project,
    base,
    mockSheets,
    mockDrive,
    extraArgs: ['--sam-mode', 'mock', '--render-mode', 'headless', '--render-scale', '1']
  });
  assert.equal(resExt.code, 0, resExt.stderr || resExt.stdout);
  assert.equal(resExt.parsed?.detail?.extracted_sources_count, 1);

  // Verify dual-track JSONL outputs exist and enforce no auto-promotion & sanitized shared channel
  const g4Jsonl = (await readFile(join(project, 'learning', 'gemma4_only_skills.jsonl'), 'utf8'))
    .trim().split(/\r?\n/).filter(Boolean).map(l => JSON.parse(l));
  const sharedJsonl = (await readFile(join(project, 'learning', 'shared_skills.jsonl'), 'utf8'))
    .trim().split(/\r?\n/).filter(Boolean).map(l => JSON.parse(l));

  assert.equal(g4Jsonl.length, 1);
  assert.equal(sharedJsonl.length, 1);
  assert.equal(g4Jsonl[0].approval_status, 'Candidate');
  assert.equal(g4Jsonl[0].enabled, false);
  assert.equal(g4Jsonl[0].promotion_eligible, false);
  assert.equal(sharedJsonl[0].approval_status, 'Candidate');
  assert.equal(sharedJsonl[0].enabled, false);
  assert.equal(sharedJsonl[0].promotion_eligible, false);
  assert.equal(sharedJsonl[0].human_why, '[REDACTED_USE_SHA256_FOR_TRACE]');
  assert.ok(!sharedJsonl[0].rule_body.includes('官能'), 'Shared skill JSONL must be policy-safe');

  // Verify composed page PNG was uploaded and 2_Review updated
  const sheetsAfter = JSON.parse(await readFile(mockSheets, 'utf8'));
  assert.equal(sheetsAfter['4_Control'].job_status, 'COMPLETED');
  assert.equal(sheetsAfter['4_Control'].action_trigger, 'IDLE');
  assert.match(sheetsAfter['2_Review'][0].preview_image, /^2_Review_Images\/p001_01_/);
  assert.ok(sheetsAfter['2_Review'][0].applied_revision);
  assert.ok(sheetsAfter['3_Skill_Gemma4'].length >= 1);
  assert.ok(sheetsAfter['3_Skill_Gemma4'].every(s => s.approval_status === 'Candidate' && s.enabled === false));
});

test('Phase 4 E2E: target_character_id regenerates only targeted character while protecting locked sibling layers', { timeout: 60000 }, async t => {
  const { project, base, api } = await startStudio(t);
  const before = await api('/api/state');
  const nextMaster = structuredClone(before.master);
  nextMaster.characters ??= [];
  for (const ch of [
    { id: 'emi', name: 'エミ', prompt: 'black long hair' },
    { id: 'nagi', name: '凪', prompt: 'silver short hair' },
    { id: 'mio', name: '澪', prompt: 'brown bob' }
  ]) {
    if (!nextMaster.characters.some(c => c.id === ch.id)) nextMaster.characters.push(ch);
  }
  const p1 = nextMaster.pages[0].panels[0];
  p1.visual.character = 'emi';
  p1.dialogue[0].speaker = 'emi';
  p1.character_ids = ['emi', 'nagi', 'mio'];
  p1.coupling_mode = 'separated';
  p1.layer_prompts = { emi: 'emi standing calm', nagi: 'nagi standing alert', mio: 'mio smiling' };
  const committedInit = await api('/api/commit', { master: nextMaster, message: '3人キャラ分離テストセットアップ' });
  assert.ok(committedInit.head.id);

  const mockDir = join(project, '_phase4_id_lock');
  const mockDrive = join(mockDir, 'drive');
  const mockSheets = join(mockDir, 'sheets.json');
  await mkdir(join(mockDrive, '1_Queue_Images'), { recursive: true });
  for (const cid of ['emi', 'nagi', 'mio']) {
    await writeFile(join(mockDrive, '1_Queue_Images', `${p1.id}.${cid}.png`), sampleRgbaPngBytes());
  }

  await writeFile(mockSheets, JSON.stringify({
    schema_version: 1,
    '1_Queue': [{
      panel_id: p1.id,
      page_id: nextMaster.pages[0].id,
      coupling_mode: 'separated',
      previs_mode: 'single',
      requires_previs: true,
      status: 'Ready'
    }],
    '1_Queue_Characters': [
      { entry_id: `${p1.id}__emi`, panel_id: p1.id, character_id: 'emi', character_name: 'エミ', previs_image: `1_Queue_Images/${p1.id}.emi.png` },
      { entry_id: `${p1.id}__nagi`, panel_id: p1.id, character_id: 'nagi', character_name: '凪', previs_image: `1_Queue_Images/${p1.id}.nagi.png` },
      { entry_id: `${p1.id}__mio`, panel_id: p1.id, character_id: 'mio', character_name: '澪', previs_image: `1_Queue_Images/${p1.id}.mio.png` }
    ],
    '2_Review': [],
    '3_Skill_Gemma4': [],
    '4_Control': { control_id: 'MAIN', request_id: 'req_init_3char_ep', action_trigger: 'RUN_ENDPOINT', job_status: 'QUEUED' }
  }, null, 2));

  const r1 = await runWorkerOnce({ project, base, mockSheets, mockDrive, extraArgs: ['--sam-mode', 'mock', '--render-mode', 'mock'] });
  assert.equal(r1.code, 0, r1.stderr || r1.stdout);

  const stateLocked = await api('/api/state');
  const layers1 = Object.fromEntries(
    stateLocked.master.pages[0].panels[0].layers.filter(l => l.type === 'character').map(l => [l.character_id, l])
  );
  assert.equal(layers1.emi.asset_locked, true);
  assert.equal(layers1.nagi.asset_locked, true);
  assert.equal(layers1.mio.asset_locked, true);
  assert.equal(layers1.emi.locked, false);
  assert.equal(layers1.nagi.locked, false);
  assert.equal(layers1.mio.locked, false);

  // Target ONLY `nagi` in 2_Review
  const s2 = JSON.parse(await readFile(mockSheets, 'utf8'));
  s2['2_Review'] = [{
    panel_id: p1.id,
    page_id: nextMaster.pages[0].id,
    target_character_id: 'nagi',
    decision: '再生成',
    revision_instruction: '凪だけ目線を修正',
    reason_why: '',
    target_skill: '今回のみ',
    applied_revision: ''
  }];
  s2['4_Control'] = { control_id: 'MAIN', request_id: 'req_regen_nagi_only', action_trigger: 'RUN_REBUILD', job_status: 'QUEUED' };
  await writeFile(mockSheets, JSON.stringify(s2, null, 2));

  const r2 = await runWorkerOnce({ project, base, mockSheets, mockDrive, extraArgs: ['--sam-mode', 'mock', '--render-mode', 'mock'] });
  assert.equal(r2.code, 0, r2.stderr || r2.stdout);
  assert.equal(r2.parsed?.detail?.awaiting_approval, true);

  const sApprove = JSON.parse(await readFile(mockSheets, 'utf8'));
  sApprove['4_Control'] = { control_id: 'MAIN', request_id: 'req_regen_nagi_approve', action_trigger: 'APPROVE_DRAFT', job_status: 'QUEUED' };
  await writeFile(mockSheets, JSON.stringify(sApprove, null, 2));

  const r3 = await runWorkerOnce({ project, base, mockSheets, mockDrive, extraArgs: ['--sam-mode', 'mock', '--render-mode', 'mock'] });
  assert.equal(r3.code, 0, r3.stderr || r3.stdout);
  assert.equal(r3.parsed?.detail?.approved, true);

  const stateFinal = await api('/api/state');
  const layers2 = Object.fromEntries(
    stateFinal.master.pages[0].panels[0].layers.filter(l => l.type === 'character').map(l => [l.character_id, l])
  );
  assert.equal(layers2.emi.asset, layers1.emi.asset, 'Protected sibling emi MUST NOT change');
  assert.equal(layers2.mio.asset, layers1.mio.asset, 'Protected sibling mio MUST NOT change');
  assert.notEqual(layers2.nagi.asset, layers1.nagi.asset, 'Targeted nagi MUST update to new asset');
});
