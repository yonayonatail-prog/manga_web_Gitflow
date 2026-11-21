import test from 'node:test';
import assert from 'node:assert/strict';
import { spawn, spawnSync } from 'node:child_process';
import { mkdtemp, mkdir, readFile, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { stableJSON } from '../shared/model.mjs';
import {
  COMPILER_MODES,
  DEFAULT_TARGET_BACKEND,
  hasJapaneseVisualIntent,
  resolveTargetBackend,
  validateVisualPlan,
  visualSourcePayload
} from '../shared/visual-plan.mjs';
import {
  computeVisualSourceHash,
  readPanelVisualPlanState,
  saveManualVisualPlan
} from '../server/visual-plan-store.mjs';
import { createVisualPlanController } from '../public/visual-plan-panel.mjs';

const ROOT = fileURLToPath(new URL('..', import.meta.url));
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));

function makeJapaneseMaster({ withExtras = false } = {}) {
  return {
    schema_version: '1.1',
    title: 'コンパイラ検証パック',
    subtitle: '第1話',
    page_size: { width: 800, height: 1200 },
    style: {
      visual: '繊細なペン画の日本のモノクロ青年漫画',
      text: { font_family: 'sans-serif', font_size: 20, line_height: 1.35 }
    },
    characters: [
      { id: 'ren', name: '蓮', prompt: '黒髪短髪の男子高校生、学ランの上にカーディガン' },
      { id: 'aoi', name: '葵', prompt: '黒髪ボブの女子高校生、落ち着いた目元' }
    ],
    scenes: [
      { id: 's01', name: '放課後の屋上', direction: '夕暮れの静かな緊張感' }
    ],
    pages: [
      {
        id: 'page_001',
        scene_id: 's01',
        layout_id: 'custom',
        panels: [
          {
            id: 'p001_01',
            direction: '柵にもたれ、返事を迷いながら視線を逸らす。',
            visual: {
              character: 'ren',
              shot: 'medium',
              pose: '柵に片手を置いて少し後ろを向く',
              expression: 'ためらいがちに視線を伏せる',
              prompt: '逆光気味で輪郭を強調',
              seed: 12345,
              model: 'workflow_default',
              width: 512,
              height: 768
            },
            ...(withExtras ? {
              human_name_override: {
                enabled: true,
                image_path: 'master/overrides/p001_01/sketch.png',
                visual_prompt: '肩の力を抜いて俯き加減にする'
              },
              reference_assets: [
                {
                  id: 'ref_enabled',
                  path: 'master/refs/pose1.png',
                  origin: 'blender',
                  purpose: 'pose',
                  scope: 'character',
                  role: 'previs_char',
                  character_id: 'ren',
                  layer_id: 'layer_1',
                  enabled: true
                },
                {
                  id: 'ref_disabled',
                  path: 'master/refs/ignored.png',
                  origin: 'sketch',
                  purpose: 'composition',
                  scope: 'panel',
                  role: 'general',
                  enabled: false
                }
              ]
            } : {}),
            line: { width: 1.2 },
            segment: { target: 'person', invert: false, feather: 1.0 },
            layout: { slot: 1, x: 0, y: 0, scale: 1, flip: false, rect: { x: 0, y: 0, w: 1, h: 0.65 } },
            background: { type: 'image', prompt: '夕暮れの屋上、金網越しの街並み' },
            effects: [],
            manual_override: false,
            sfx: [],
            asset: { source: 'generated', locked: false, file: null },
            dialogue: [
              {
                id: 'd001_01',
                speaker: 'ren',
                text: '……今すぐは言えない。',
                direction_note: '少し息を呑む間',
                direction: 'vertical',
                type: 'speech',
                balloon: { x: 0.72, y: 0.08, w: 0.22, h: 0.45, shape: 'ellipse' }
              }
            ]
          },
          {
            id: 'p001_02',
            no_figures: true,
            direction: '風だけが吹き抜ける夜の空。',
            line: { width: 1.0 },
            segment: { target: 'person', invert: false, feather: 0.0 },
            layout: { slot: 2, x: 0, y: 0, scale: 1, flip: false, rect: { x: 0, y: 0.68, w: 1, h: 0.32 } },
            background: { type: 'night' },
            effects: [],
            manual_override: false,
            sfx: [],
            asset: { source: 'generated', locked: false, file: null },
            dialogue: []
          }
        ]
      }
    ]
  };
}

test('JS and Python visual_source_hash match byte-for-byte across Japanese, refs, hno, and no_figures', () => {
  const master = makeJapaneseMaster({ withExtras: true });
  const page = master.pages[0];
  const pythonScript = `
import json, sys
from builder.visual_compiler import visual_source_payload, visual_source_hash
master = json.loads(sys.stdin.read())
page = master['pages'][0]
out = {p['id']: {'payload': visual_source_payload(master, page, p), 'hash': visual_source_hash(master, page, p)} for p in page['panels']}
print(json.dumps(out, ensure_ascii=False))
`;
  const proc = spawnSync('python', ['-c', pythonScript], {
    cwd: ROOT,
    input: JSON.stringify(master),
    encoding: 'utf8',
    env: { ...process.env, PYTHONIOENCODING: 'utf-8', PYTHONUTF8: '1' }
  });
  assert.equal(proc.status, 0, proc.stderr);
  const pyOut = JSON.parse(proc.stdout);

  for (const panel of page.panels) {
    const jsPayload = visualSourcePayload(master, page, panel);
    const jsHash = computeVisualSourceHash(master, page, panel);
    assert.equal(jsHash, pyOut[panel.id].hash, `hash mismatch for ${panel.id}`);
    assert.equal(stableJSON(jsPayload), stableJSON(pyOut[panel.id].payload), `payload mismatch for ${panel.id}`);
  }

  assert.equal(hasJapaneseVisualIntent(master, page.panels[0]), true);
  assert.equal(hasJapaneseVisualIntent(master, page.panels[1]), false);
  assert.equal(resolveTargetBackend({}), DEFAULT_TARGET_BACKEND);
  assert.equal(resolveTargetBackend({ workflows: { raw: { workflow: 'workflows/flux_klein.json' } } }), 'flux_klein');
});

test('visual-plan schema parses and validator blocks secrets & invalid modes', async () => {
  const schema = JSON.parse(await readFile(join(ROOT, 'schemas/visual-plan.schema.json'), 'utf8'));
  assert.equal(schema.properties.target_backend.type, 'string');
  assert.deepEqual(schema.properties.compiler_skill.properties.mode.enum, COMPILER_MODES);

  const valid = {
    schema_version: '2.0',
    panel_id: 'p001_01',
    target_backend: 'sdxl_animagine',
    source_visual_hash: 'a'.repeat(64),
    compiler_skill: { id: 'manga-compiler-sdxl-animagine', version: '1.0.0', mode: 'agent_skill' },
    visual_prompt: '1boy, clean monochrome manga ink lineart, white background',
    negative_prompt: 'text, speech balloons, colored',
    background_prompt: 'rooftop wire fence at dusk, no people',
    pose_hint: 'leaning on railing',
    workflow_id: 'ren',
    workflow_overrides: { cfg: 5.5, steps: 25 },
    planner: 'skill:manga-compiler-sdxl-animagine@1.0.0'
  };
  assert.ok(validateVisualPlan(valid));

  assert.throws(
    () => validateVisualPlan({ ...valid, workflow_overrides: { api_token: 'leaked' } }),
    /秘密情報/
  );
  assert.throws(
    () => validateVisualPlan({ ...valid, compiler_skill: { id: 'x', version: '1', mode: 'bad_mode' } }),
    /compiler_skill\.mode/
  );
  assert.throws(
    () => validateVisualPlan({ ...valid, source_visual_hash: 'not-a-hash' }),
    /source_visual_hash/
  );
  assert.throws(
    () => validateVisualPlan({ ...valid, visual_prompt: '   ' }),
    /visual_prompt/
  );
});

test('E2E Studio server: /api/visual-plan lifecycle, immutable canonical master, learning candidates & stale detection', { timeout: 30000 }, async () => {
  const project = await mkdtemp(join(tmpdir(), 'manga-vp-studio-'));
  const master = makeJapaneseMaster();
  const baseCfg = JSON.parse(await readFile(join(ROOT, 'config/builder.json'), 'utf8'));
  const mockCfg = { ...baseCfg, mode: 'mock', target_backend: 'sdxl_animagine' };

  await mkdir(join(project, 'master'), { recursive: true });
  await mkdir(join(project, 'config'), { recursive: true });
  const initialMasterText = JSON.stringify(master, null, 2);
  await writeFile(join(project, 'master/script.json'), initialMasterText, 'utf8');
  await writeFile(join(project, 'config/builder.json'), JSON.stringify(mockCfg, null, 2), 'utf8');

  const port = 19000 + Math.floor(Math.random() * 9000);
  const base = `http://127.0.0.1:${port}`;
  const child = spawn(process.execPath, ['server/index.mjs'], {
    cwd: ROOT,
    env: { ...process.env, PORT: String(port), MANGA_PROJECT_DIR: project },
    windowsHide: true,
    stdio: ['ignore', 'pipe', 'pipe']
  });
  let output = '';
  let errorOutput = '';
  child.stdout.on('data', b => { output += b; });
  child.stderr.on('data', b => { errorOutput += b; });

  async function api(path, data) {
    const res = await fetch(base + path, {
      method: data === undefined ? 'GET' : 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: data === undefined ? undefined : JSON.stringify(data)
    });
    const result = await res.json();
    assert.equal(res.ok, true, result.error || `HTTP ${res.status}`);
    return result;
  }

  try {
    for (let i = 0; i < 150 && !output.includes('Studio:'); i++) {
      if (child.exitCode !== null) throw new Error(errorOutput || output);
      await pause(100);
    }
    assert.ok(output.includes('Studio:'), errorOutput || output);

    // 0. Before any build, readPanelVisualPlanState reports missing
    const unbuiltState = await readPanelVisualPlanState({
      buildDir: join(project, 'unbuilt-check'),
      master,
      page: master.pages[0],
      panel: master.pages[0].panels[0],
      settings: mockCfg
    });
    assert.equal(unbuiltState.status, 'missing');
    assert.equal(unbuiltState.has_japanese_intent, true);

    // 1. After initial mock startup build, status is valid via rule_fallback and Japanese intent is detected
    const vpInitial = await api('/api/visual-plan?panel=p001_01');
    assert.equal(vpInitial.panel_id, 'p001_01');
    assert.equal(vpInitial.target_backend, 'sdxl_animagine');
    assert.equal(vpInitial.status, 'valid');
    assert.equal(vpInitial.plan.compiler_skill.mode, 'rule_fallback');
    assert.equal(vpInitial.has_japanese_intent, true);
    assert.equal(vpInitial.source_intent.visual.expression, 'ためらいがちに視線を伏せる');

    // 2. POST /api/visual-plan writes build/prompts/p001_01.json without touching canonical master
    const masterBeforeSave = await readFile(join(project, 'master/script.json'), 'utf8');
    const reasonText = '横向き視線でためらいを表現し、背景要素を前景から除外';
    const saved = await api('/api/visual-plan', {
      panel_id: 'p001_01',
      visual_prompt: '1boy, dark short hair, leaning on railing, looking away hesitantly, white background, clean manga ink lineart',
      negative_prompt: 'text, speech balloons, colored, 3d',
      background_prompt: 'sunset rooftop wire fence, monochrome screentone, no people',
      workflow_overrides: { cfg: 5.5, steps: 25 },
      compiler_notes: 'Studio UI manual override test',
      reason: reasonText
    });
    assert.equal(saved.status, 'valid');
    assert.equal(saved.plan.schema_version, '2.0');
    assert.equal(saved.plan.compiler_skill.mode, 'manual_override');
    assert.equal(saved.plan.source_visual_hash, vpInitial.expected_hash);

    // Canonical master/script.json remained byte-for-byte untouched by visual-plan save
    const masterAfterSave = await readFile(join(project, 'master/script.json'), 'utf8');
    assert.equal(masterAfterSave, masterBeforeSave);

    // Verify history/visual_compiler_edits.jsonl and /api/learning-candidates contain prompt_generation entry
    const logLines = (await readFile(join(project, 'history/visual_compiler_edits.jsonl'), 'utf8'))
      .trim()
      .split('\n')
      .map(line => JSON.parse(line));
    assert.equal(logLines.length, 1);
    assert.equal(logLines[0].target_skill, 'prompt_generation');
    assert.equal(logLines[0].reason, reasonText);

    const learning = await api('/api/learning-candidates');
    assert.ok(Array.isArray(learning.rules.prompt_generation));
    assert.ok(learning.rules.prompt_generation.some(item => item.panel_id === 'p001_01' && item.reason === reasonText));

    // 3. Modifying Japanese canonical intent via /api/commit transitions compiled plan to stale
    const updatedMaster = structuredClone(master);
    updatedMaster.pages[0].panels[0].visual.pose = '柵から離れて振り返る';
    await api('/api/commit', { master: updatedMaster, message: 'ポーズ演出意図を日本語で変更' });

    const vpStale = await api('/api/visual-plan?panel=p001_01');
    assert.equal(vpStale.status, 'stale');
    assert.notEqual(vpStale.expected_hash, saved.plan.source_visual_hash);
  } finally {
    child.kill();
    await new Promise(resolve => {
      if (child.exitCode !== null) resolve();
      else child.once('exit', resolve);
    });
    await rm(project, { recursive: true, force: true });
  }
});

test('UI modules syntax, Japanese expression free-text field, and visualPlanUI controller behave cleanly', async () => {
  for (const rel of ['public/app.mjs', 'public/visual-plan-panel.mjs']) {
    const res = spawnSync(process.execPath, ['--check', join(ROOT, rel)], { encoding: 'utf8' });
    assert.equal(res.status, 0, `${rel}: ${res.stderr}`);
  }

  const appSrc = await readFile(join(ROOT, 'public/app.mjs'), 'utf8');
  assert.match(appSrc, /visual\.expression'?,?\s*\{\s*placeholder:/);
  assert.match(appSrc, /suggestions:\s*\[/);
  assert.match(appSrc, /visualPlanUI\.renderSection\(panel\)/);
  // visual.prompt and background.prompt are exposed directly in direction inspector (not hidden behind advanced-only)
  const directionLine = appSrc.split('\n').find(l => l.includes("if(tab==='direction')content="));
  assert.ok(directionLine, 'direction tab markup present');
  assert.ok(!directionLine.includes("background.prompt\" data-scope=\"panel\"") || !directionLine.includes("${view==='name'?'':'advanced-only'}"));
  const advIndex = directionLine.indexOf('<div class="advanced-only">');
  const vpIndex = directionLine.indexOf("'visual.prompt'");
  assert.ok(vpIndex > 0 && vpIndex < advIndex, 'visual.prompt must be outside advanced-only');

  // Controller smoke test (without browser DOM)
  const master = makeJapaneseMaster();
  const page = master.pages[0];
  const panel = page.panels[0];
  const expectedHash = computeVisualSourceHash(master, page, panel);
  const toasts = [];
  const posted = [];
  const ctrl = createVisualPlanController({
    currentPanel: () => panel,
    currentPage: () => page,
    getDraft: () => master,
    esc: v => String(v ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c])),
    icon: () => '',
    toast: (msg, err) => toasts.push({ msg, err: Boolean(err) }),
    api: async (url, body) => {
      if (body === undefined) {
        return {
          panel_id: panel.id,
          target_backend: 'sdxl_animagine',
          expected_hash: expectedHash,
          status: 'missing',
          has_japanese_intent: true,
          source_intent: visualSourcePayload(master, page, panel),
          path: null,
          plan: null
        };
      }
      posted.push({ url, body });
      return {
        panel_id: panel.id,
        target_backend: 'sdxl_animagine',
        expected_hash: expectedHash,
        status: 'valid',
        has_japanese_intent: true,
        source_intent: visualSourcePayload(master, page, panel),
        path: 'build/prompts/p001_01.json',
        plan: {
          schema_version: '2.0',
          panel_id: panel.id,
          target_backend: 'sdxl_animagine',
          source_visual_hash: expectedHash,
          compiler_skill: { id: 'manga-compiler-sdxl-animagine', version: '1.0.0', mode: 'manual_override' },
          visual_prompt: body.visual_prompt,
          negative_prompt: body.negative_prompt,
          pose_hint: panel.visual.pose,
          workflow_id: body.workflow_id,
          planner: 'manual:manga-compiler-sdxl-animagine@1.0.0',
          manual_edits: { edited_at: new Date().toISOString(), reason: body.reason, edited_fields: ['visual_prompt'] }
        }
      };
    }
  });

  await ctrl.loadPanel(panel.id);
  const html = ctrl.renderSection(panel);
  assert.match(html, /未コンパイル/);
  assert.match(html, /data-vp-field="visual_prompt"/);
  assert.match(html, /data-vp-field="reason"/);

  assert.equal(ctrl.handleInput({ dataset: { vpField: 'visual_prompt' }, value: '1boy, compiled english prompt' }), true);
  assert.equal(ctrl.handleInput({ dataset: { vpField: 'reason' }, value: '英語タグを具体化' }), true);
  assert.equal(ctrl.handleClick({ dataset: { vpAction: 'save' } }), true);
  await pause(30);
  assert.equal(posted.length, 1);
  assert.equal(posted[0].url, '/api/visual-plan');
  assert.equal(posted[0].body.visual_prompt, '1boy, compiled english prompt');
  assert.equal(posted[0].body.reason, '英語タグを具体化');
  assert.equal(toasts.at(-1)?.err, false);
});
