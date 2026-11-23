import { createHash, randomUUID } from 'node:crypto';
import { existsSync } from 'node:fs';
import { appendFile, mkdir, readFile, rename, writeFile } from 'node:fs/promises';
import { dirname, join } from 'node:path';
import { stableJSON } from '../shared/model.mjs';
import {
  DEFAULT_TARGET_BACKEND,
  hasJapaneseVisualIntent,
  resolveTargetBackend,
  validateVisualPlan,
  visualSourcePayload
} from '../shared/visual-plan.mjs';

export function computeVisualSourceHash(master, page, panel) {
  const payload = visualSourcePayload(master, page, panel);
  return createHash('sha256').update(stableJSON(payload), 'utf8').digest('hex');
}

async function atomicWriteJSON(file, value) {
  await mkdir(dirname(file), { recursive: true });
  const temp = `${file}.${randomUUID()}.tmp`;
  await writeFile(temp, JSON.stringify(value, null, 2), 'utf8');
  await rename(temp, file);
}

async function readJSONSafe(file, fallback = null) {
  try {
    return JSON.parse((await readFile(file, 'utf8')).replace(/^\uFEFF/, ''));
  } catch {
    return fallback;
  }
}

async function readJSONLines(file) {
  if (!existsSync(file)) return [];
  const text = await readFile(file, 'utf8');
  return text
    .split('\n')
    .filter(Boolean)
    .map(line => {
      try {
        return JSON.parse(line);
      } catch {
        return null;
      }
    })
    .filter(Boolean);
}

export function extractExplicitDirectionNotes(master) {
  const notes = [];
  for (let pIdx = 0; pIdx < (master?.pages?.length ?? 0); pIdx++) {
    const page = master.pages[pIdx];
    for (let panIdx = 0; panIdx < (page?.panels?.length ?? 0); panIdx++) {
      const panel = page.panels[panIdx];
      if (typeof panel.direction_note === 'string' && panel.direction_note.trim() !== '') {
        notes.push({
          scope: 'panel',
          field: 'panel_direction_note',
          pageIndex: pIdx,
          panelId: panel.id,
          dialogueId: null,
          speaker: panel.visual?.character ?? null,
          speakerName: null,
          directionNote: panel.direction_note.trim()
        });
      }
      if (typeof panel.direction_request === 'string' && panel.direction_request.trim() !== '') {
        notes.push({
          scope: 'panel',
          field: 'panel_direction_request',
          pageIndex: pIdx,
          panelId: panel.id,
          dialogueId: null,
          speaker: panel.visual?.character ?? null,
          speakerName: null,
          directionNote: panel.direction_request.trim()
        });
      }
      for (const d of panel.dialogue ?? []) {
        if (typeof d.direction_note === 'string' && d.direction_note.trim() !== '') {
          const spk = master.characters?.find(c => c.id === d.speaker);
          notes.push({
            scope: 'dialogue',
            pageIndex: pIdx,
            panelId: panel.id,
            dialogueId: d.id,
            speaker: d.speaker,
            speakerName: spk?.name ?? d.speaker,
            directionNote: d.direction_note.trim()
          });
        }
      }
    }
  }
  return notes;
}

export async function rebuildLearningReports({
  historyDir,
  learningDir,
  master = null,
  latestRevision = null,
  timestamp = new Date().toISOString()
}) {
  await mkdir(historyDir, { recursive: true });
  await mkdir(learningDir, { recursive: true });

  const editsLog = join(historyDir, 'edits.jsonl');
  const compilerEditsLog = join(historyDir, 'visual_compiler_edits.jsonl');
  const diffReportPath = join(learningDir, 'diff_report.json');
  const skillCandidatesPath = join(learningDir, 'skill_candidates.json');

  const [sourceEdits, compilerEdits] = await Promise.all([
    readJSONLines(editsLog),
    readJSONLines(compilerEditsLog)
  ]);
  const allEdits = [...sourceEdits, ...compilerEdits];
  const masterNotes = master ? extractExplicitDirectionNotes(master) : [];

  const existingReport = await readJSONSafe(diffReportPath, {});
  const report = {
    generated_at: timestamp,
    latest_revision: latestRevision
      ? { id: latestRevision.id, number: latestRevision.number, message: latestRevision.message }
      : (existingReport?.latest_revision ?? null),
    total_edits: allEdits.length,
    by_skill: {
      name_layout: allEdits.filter(e => e.target_skill === 'name_layout').length,
      visual_direction: allEdits.filter(e => e.target_skill === 'visual_direction').length,
      prompt_generation: allEdits.filter(e => e.target_skill === 'prompt_generation').length,
      none: allEdits.filter(e => e.target_skill === 'none').length
    },
    panel_frequencies: allEdits.reduce((acc, e) => {
      if (e.panel_id) acc[e.panel_id] = (acc[e.panel_id] || 0) + 1;
      return acc;
    }, {})
  };
  await atomicWriteJSON(diffReportPath, report);

  const hasLearningText = e => Boolean(e.intent || e.reason || e.tags?.length);
  const mapCandidate = e => ({
    panel_id: e.panel_id,
    ...(e.backend !== undefined ? { backend: e.backend } : {}),
    ...(e.target_backend !== undefined ? { target_backend: e.target_backend } : {}),
    ...(e.compiler_skill_id !== undefined ? { compiler_skill_id: e.compiler_skill_id } : {}),
    ...(e.character !== undefined ? { character: e.character } : {}),
    intent: e.intent || e.reason || '',
    reason: e.reason || e.intent || '',
    reason_source: e.reason_source ?? 'manual',
    direction_intent: e.direction_intent ?? null,
    revision_before: e.revision_before ?? null,
    revision_after: e.revision_after ?? e.revision_number ?? null,
    changed_paths: e.changed_paths ?? [],
    tags: e.tags ?? [],
    diff_summary: e.diffs?.map(d => d.summary || d.label).join(', ') || '',
    explicit_direction_notes: e.explicit_direction_notes ?? [],
    inferred_classification: e.inferred_classification ?? null,
    ...(e.source_intent !== undefined ? { source_intent: e.source_intent } : {}),
    ...(e.before !== undefined ? { before: e.before } : {}),
    ...(e.after !== undefined ? { after: e.after } : {}),
    recorded_at: e.timestamp
  });

  const candidates = {
    generated_at: timestamp,
    total_candidates: allEdits.filter(e => e.include_in_learning !== false && hasLearningText(e)).length,
    explicit_direction_notes: masterNotes.map(n => ({
      scope: n.scope ?? (n.dialogueId ? 'dialogue' : 'panel'),
      panel_id: n.panelId,
      dialogue_id: n.dialogueId,
      speaker: n.speakerName,
      note: n.directionNote,
      origin: 'human_explicit',
      inferred: false
    })),
    rules: {
      name_layout: allEdits.filter(e => e.target_skill === 'name_layout' && e.include_in_learning !== false && hasLearningText(e)).map(mapCandidate),
      visual_direction: allEdits.filter(e => e.target_skill === 'visual_direction' && e.include_in_learning !== false && hasLearningText(e)).map(mapCandidate),
      prompt_generation: allEdits.filter(e => e.target_skill === 'prompt_generation' && e.include_in_learning !== false && hasLearningText(e)).map(mapCandidate)
    }
  };
  await atomicWriteJSON(skillCandidatesPath, candidates);
  return { report, candidates };
}

export async function readPanelVisualPlanState({ buildDir, master, page, panel, settings = {} }) {
  const targetBackend = resolveTargetBackend(settings) || DEFAULT_TARGET_BACKEND;
  const bg = panel?.background ?? {};
  const needsBgCompile = bg.type === 'image' && !bg.file && !bg.composite && Boolean(bg.prompt);
  const expectedHash = computeVisualSourceHash(master, page, panel);
  const sourceIntent = visualSourcePayload(master, page, panel);
  const hasJa = hasJapaneseVisualIntent(master, panel);

  if (panel?.no_figures && !needsBgCompile) {
    return {
      panel_id: panel.id,
      target_backend: targetBackend,
      expected_hash: expectedHash,
      status: 'no_figures',
      has_japanese_intent: false,
      source_intent: sourceIntent,
      path: null,
      plan: null
    };
  }

  const candidatePaths = [
    join(buildDir, 'prompts', targetBackend, `${panel.id}.json`),
    join(buildDir, 'prompts', `${panel.id}.json`)
  ];
  for (const filePath of candidatePaths) {
    if (!existsSync(filePath)) continue;
    let planDoc = null;
    try {
      planDoc = JSON.parse((await readFile(filePath, 'utf8')).replace(/^\uFEFF/, ''));
      validateVisualPlan(planDoc);
    } catch (error) {
      return {
        panel_id: panel.id,
        target_backend: targetBackend,
        expected_hash: expectedHash,
        status: 'invalid',
        error: error.message,
        has_japanese_intent: hasJa,
        source_intent: sourceIntent,
        path: filePath,
        plan: null
      };
    }
    if (planDoc.panel_id !== panel.id) {
      return {
        panel_id: panel.id,
        target_backend: targetBackend,
        expected_hash: expectedHash,
        status: 'invalid',
        error: 'panel_id が一致しません',
        has_japanese_intent: hasJa,
        source_intent: sourceIntent,
        path: filePath,
        plan: planDoc
      };
    }
    if (planDoc.target_backend && planDoc.target_backend !== targetBackend) {
      return {
        panel_id: panel.id,
        target_backend: targetBackend,
        expected_hash: expectedHash,
        status: 'backend_mismatch',
        has_japanese_intent: hasJa,
        source_intent: sourceIntent,
        path: filePath,
        plan: planDoc
      };
    }
    if (!planDoc.source_visual_hash || planDoc.source_visual_hash !== expectedHash) {
      return {
        panel_id: panel.id,
        target_backend: targetBackend,
        expected_hash: expectedHash,
        status: 'stale',
        has_japanese_intent: hasJa,
        source_intent: sourceIntent,
        path: filePath,
        plan: planDoc
      };
    }
    return {
      panel_id: panel.id,
      target_backend: targetBackend,
      expected_hash: expectedHash,
      status: 'valid',
      has_japanese_intent: hasJa,
      source_intent: sourceIntent,
      path: filePath,
      plan: planDoc
    };
  }

  return {
    panel_id: panel.id,
    target_backend: targetBackend,
    expected_hash: expectedHash,
    status: 'missing',
    has_japanese_intent: hasJa,
    source_intent: sourceIntent,
    path: null,
    plan: null
  };
}

export async function saveManualVisualPlan({
  buildDir,
  historyDir,
  learningDir,
  master,
  page,
  panel,
  settings = {},
  input = {},
  latestRevision = null
}) {
  const prevState = await readPanelVisualPlanState({ buildDir, master, page, panel, settings });
  const prevPlan = prevState.plan;
  const targetBackend = String(input.target_backend ?? prevState.target_backend ?? DEFAULT_TARGET_BACKEND).trim();
  const skillId = prevPlan?.compiler_skill?.id ?? `manga-compiler-${targetBackend.replace(/_/g, '-')}`;
  const skillVersion = prevPlan?.compiler_skill?.version ?? '1.0.0';
  const now = new Date().toISOString();
  const reason = String(input.reason ?? '').trim();

  const nextPlan = {
    schema_version: '2.0',
    panel_id: panel.id,
    target_backend: targetBackend,
    source_visual_hash: prevState.expected_hash,
    compiler_skill: {
      id: skillId,
      version: skillVersion,
      mode: 'manual_override'
    },
    visual_prompt: String(input.visual_prompt ?? prevPlan?.visual_prompt ?? '').trim(),
    negative_prompt: String(input.negative_prompt ?? prevPlan?.negative_prompt ?? ''),
    pose_hint: String(input.pose_hint ?? prevPlan?.pose_hint ?? panel.visual?.pose ?? ''),
    workflow_id: String(input.workflow_id ?? prevPlan?.workflow_id ?? panel.visual?.character ?? 'default'),
    planner: prevPlan?.planner ?? `manual:${skillId}@${skillVersion}`
  };

  if (input.background_prompt !== undefined) {
    nextPlan.background_prompt = String(input.background_prompt);
  } else if (prevPlan?.background_prompt !== undefined) {
    nextPlan.background_prompt = prevPlan.background_prompt;
  }

  if (input.workflow_overrides !== undefined) {
    nextPlan.workflow_overrides = input.workflow_overrides;
  } else if (prevPlan?.workflow_overrides !== undefined) {
    nextPlan.workflow_overrides = prevPlan.workflow_overrides;
  }

  if (input.compiler_notes !== undefined && String(input.compiler_notes).trim() !== '') {
    nextPlan.compiler_notes = String(input.compiler_notes).trim().slice(0, 2000);
  } else if (prevPlan?.compiler_notes) {
    nextPlan.compiler_notes = prevPlan.compiler_notes;
  }

  const compareFields = ['visual_prompt', 'negative_prompt', 'background_prompt', 'workflow_overrides'];
  const editedFields = compareFields.filter(
    f => JSON.stringify(prevPlan?.[f] ?? null) !== JSON.stringify(nextPlan[f] ?? null)
  );

  nextPlan.manual_edits = {
    edited_at: now,
    reason,
    edited_fields: editedFields
  };

  validateVisualPlan(nextPlan);
  const outPath = join(buildDir, 'prompts', `${panel.id}.json`);
  await atomicWriteJSON(outPath, nextPlan);

  if (editedFields.length > 0 || reason) {
    await mkdir(historyDir, { recursive: true });
    const charObj = (master.characters ?? []).find(c => c.id === panel.visual?.character);
    const diffs = editedFields.map(f => ({
      label: f,
      path: `build.prompts.${panel.id}.${f}`,
      summary: `${f} をコンパイル済み派生JSON側で調整`
    }));
    const logEntry = {
      id: `vcomp_${panel.id}_${Date.now()}_${randomUUID().slice(0, 6)}`,
      timestamp: now,
      revision_id: latestRevision?.id ?? null,
      revision_number: latestRevision?.number ?? null,
      target_skill: 'prompt_generation',
      target_backend: targetBackend,
      compiler_skill_id: skillId,
      source_visual_hash: prevState.expected_hash,
      page_id: page.id,
      panel_id: panel.id,
      character: charObj?.name ?? panel.visual?.character ?? null,
      category: 'ビジュアルコンパイラ調整',
      intent: reason,
      reason,
      reason_source: reason ? 'manual' : 'none',
      changed_paths: editedFields.map(f => `visual_plan.${f}`),
      tags: [],
      include_in_learning: true,
      diffs,
      source_intent: prevState.source_intent,
      before: prevPlan
        ? {
            visual_prompt: prevPlan.visual_prompt,
            negative_prompt: prevPlan.negative_prompt,
            background_prompt: prevPlan.background_prompt ?? null,
            workflow_overrides: prevPlan.workflow_overrides ?? null
          }
        : null,
      after: {
        visual_prompt: nextPlan.visual_prompt,
        negative_prompt: nextPlan.negative_prompt,
        background_prompt: nextPlan.background_prompt ?? null,
        workflow_overrides: nextPlan.workflow_overrides ?? null
      },
      backend: targetBackend
    };
    await appendFile(join(historyDir, 'visual_compiler_edits.jsonl'), JSON.stringify(logEntry) + '\n', 'utf8');
    await rebuildLearningReports({ historyDir, learningDir, master, latestRevision, timestamp: now });
  }

  return readPanelVisualPlanState({ buildDir, master, page, panel, settings });
}
