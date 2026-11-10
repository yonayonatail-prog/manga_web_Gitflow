import test from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { mkdtemp, rm, readFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { STAGES, stableJSON, stageInput, validateMaster } from '../shared/model.mjs';
import { renderPage, renderReader } from '../shared/renderer.mjs';
import { exportViewer } from '../scripts/export.mjs';
import { analyzeSemanticDiff, extractExplicitDirectionNotes } from '../shared/semantic-diff.mjs';
import { createBrainstormPrompt, createPanelPrompt } from '../public/guides.mjs';

const sample = JSON.parse(await readFile(new URL('../examples/master.json', import.meta.url), 'utf8'));
const liveSample = JSON.parse(await readFile(new URL('../examples/live/master.json', import.meta.url), 'utf8'));
const masterScript = JSON.parse(await readFile(new URL('../master/script.json', import.meta.url), 'utf8'));
const schema = JSON.parse(await readFile(new URL('../schemas/master.schema.json', import.meta.url), 'utf8'));
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));

function createMockDOM() {
  class ClassList {
    constructor(el) { this.el = el; this.set = new Set(); }
    syncFromString(str) { this.set = new Set(String(str || '').split(/\s+/).filter(Boolean)); }
    syncToEl() { this.el._className = [...this.set].join(' '); }
    add(...tokens) { tokens.forEach(t => this.set.add(t)); this.syncToEl(); }
    remove(...tokens) { tokens.forEach(t => this.set.delete(t)); this.syncToEl(); }
    contains(token) { return this.set.has(token); }
    toggle(token, force) {
      if (force === undefined) force = !this.set.has(token);
      if (force) this.set.add(token); else this.set.delete(token);
      this.syncToEl();
      return force;
    }
  }
  class MockElement {
    constructor(tagName) {
      this.tagName = tagName.toUpperCase();
      this.children = [];
      this.parentNode = null;
      this.attributes = new Map();
      this.style = {};
      this.listeners = new Map();
      this._className = '';
      this._textContent = '';
      this.classList = new ClassList(this);
      this.dataset = new Proxy({}, {
        get: (_, prop) => this.attributes.get('data-' + String(prop).replace(/[A-Z]/g, m => '-' + m.toLowerCase())),
        set: (_, prop, value) => {
          this.attributes.set('data-' + String(prop).replace(/[A-Z]/g, m => '-' + m.toLowerCase()), String(value));
          return true;
        }
      });
    }
    get className() { return this._className; }
    set className(val) { this._className = String(val || ''); this.classList.syncFromString(this._className); }
    get textContent() { return this._textContent + this.children.map(c => c.textContent).join(''); }
    set textContent(val) { this._textContent = String(val ?? ''); this.children = []; }
    setAttribute(k, v) { if (k === 'class') this.className = v; else this.attributes.set(k, String(v)); }
    getAttribute(k) { return k === 'class' ? this.className : (this.attributes.get(k) ?? null); }
    append(...nodes) {
      for (const n of nodes) {
        if (!n) continue;
        if (typeof n === 'object') { n.parentNode = this; this.children.push(n); }
      }
    }
    replaceChildren(...nodes) { this.children = []; this.append(...nodes); }
    addEventListener(type, fn) {
      if (!this.listeners.has(type)) this.listeners.set(type, []);
      this.listeners.get(type).push(fn);
    }
    removeEventListener() {}
    cloneNode(deep) {
      const copy = new MockElement(this.tagName);
      copy._textContent = this._textContent;
      copy.className = this._className;
      copy.attributes = new Map(this.attributes);
      if (deep) copy.children = this.children.map(c => c.cloneNode(true));
      return copy;
    }
    getContext() {
      return { scale() {}, save() {}, translate() {}, rotate() {}, strokeText() {}, fillText() {}, restore() {}, measureText: t => ({ width: String(t).length * 10 }) };
    }
    getBoundingClientRect() { return { left: 0, top: 0, width: 400, height: 600 }; }
    setPointerCapture() {}
    serialize() {
      const attrs = [...this.attributes.entries()].map(([k, v]) => `${k}=${v}`).join(' ');
      return `${this.tagName}[${this._className}|${attrs}]:${this._textContent}(${this.children.map(c => c.serialize()).join('')})`;
    }
  }
  const prev = {
    document: globalThis.document,
    ResizeObserver: globalThis.ResizeObserver,
    requestAnimationFrame: globalThis.requestAnimationFrame,
    devicePixelRatio: globalThis.devicePixelRatio
  };
  globalThis.document = {
    createElement: tag => new MockElement(tag),
    createElementNS: (_, tag) => new MockElement(tag),
    fonts: { ready: Promise.resolve() }
  };
  globalThis.ResizeObserver = class { observe() {} disconnect() {} };
  globalThis.requestAnimationFrame = () => 1;
  globalThis.devicePixelRatio = 1;
  return {
    root: new MockElement('div'),
    restore: () => {
      globalThis.document = prev.document;
      globalThis.ResizeObserver = prev.ResizeObserver;
      globalThis.requestAnimationFrame = prev.requestAnimationFrame;
      globalThis.devicePixelRatio = prev.devicePixelRatio;
    }
  };
}

function parseStoredZipEntries(zipBuffer) {
  const entries = {};
  let offset = 0;
  while (offset + 30 <= zipBuffer.length) {
    const sig = zipBuffer.readUInt32LE(offset);
    if (sig !== 0x04034b50) break;
    const method = zipBuffer.readUInt16LE(offset + 8);
    assert.equal(method, 0, 'Expected stored ZIP entry');
    const compSize = zipBuffer.readUInt32LE(offset + 18);
    const nameLen = zipBuffer.readUInt16LE(offset + 26);
    const extraLen = zipBuffer.readUInt16LE(offset + 28);
    const nameStart = offset + 30;
    const dataStart = nameStart + nameLen + extraLen;
    const name = zipBuffer.subarray(nameStart, nameStart + nameLen).toString('utf8');
    entries[name] = zipBuffer.subarray(dataStart, dataStart + compSize);
    offset = dataStart + compSize;
  }
  return entries;
}

test('schema and validateMaster preserve backward compatibility and validate dialogue.direction_note', () => {
  const dialogueDef = schema.$defs.dialogue;
  assert.ok(!dialogueDef.required.includes('direction_note'), 'direction_note must remain optional in schema');
  assert.deepEqual(dialogueDef.properties.direction_note, { type: 'string', maxLength: 2000 });

  // Existing legacy packs without direction_note load cleanly
  for (const pack of [sample, liveSample, masterScript]) {
    assert.doesNotThrow(() => validateMaster(pack));
  }

  // Valid multiline & empty direction_note
  const withNote = structuredClone(sample);
  withNote.pages[0].panels[0].dialogue[0].direction_note = '本心を隠しているため、\nセリフは丁寧だが吹き出しは小さく圧迫感を出す';
  assert.doesNotThrow(() => validateMaster(withNote));

  withNote.pages[0].panels[0].dialogue[0].direction_note = '';
  assert.doesNotThrow(() => validateMaster(withNote));

  // Invalid direction_note (non-string or >2000 chars)
  const badType = structuredClone(sample);
  badType.pages[0].panels[0].dialogue[0].direction_note = 12345;
  assert.throws(() => validateMaster(badType), /演出意図（制作メモ）/);

  const tooLong = structuredClone(sample);
  tooLong.pages[0].panels[0].dialogue[0].direction_note = 'あ'.repeat(2001);
  assert.throws(() => validateMaster(tooLong), /演出意図（制作メモ）/);
});

test('dialogue.direction_note does not change any build stageInput or auto-inject into visual prompts', () => {
  const note = '本心を隠しているため、セリフは丁寧だが吹き出しは小さく圧迫感を出す';
  const withNote = structuredClone(sample);
  withNote.pages[0].panels[0].dialogue[0].direction_note = note;

  for (const stage of STAGES) {
    const before = stableJSON(stageInput(sample, sample.pages[0], sample.pages[0].panels[0], stage, {}));
    const after = stableJSON(stageInput(withNote, withNote.pages[0], withNote.pages[0].panels[0], stage, {}));
    assert.equal(after, before, `stageInput for "${stage}" must not depend on direction_note`);
  }

  for (const format of ['short', 'detailed', 'gemini', 'gpt']) {
    const promptBefore = createPanelPrompt(sample, sample.pages[0], sample.pages[0].panels[0], format);
    const promptAfter = createPanelPrompt(withNote, withNote.pages[0], withNote.pages[0].panels[0], format);
    assert.equal(promptAfter, promptBefore, `createPanelPrompt(${format}) must not auto-inject direction_note`);
    assert.ok(!promptAfter.includes(note));
  }

  const brainstormBefore = createBrainstormPrompt(sample);
  const brainstormAfter = createBrainstormPrompt(withNote);
  assert.equal(brainstormAfter, brainstormBefore);
});

test('UI floating panel places direction_note textarea below balloon tail controls with exact label/placeholder and preserves focus/drag', async () => {
  const appJs = await readFile(new URL('../public/app.mjs', import.meta.url), 'utf8');
  const stylesCss = await readFile(new URL('../public/styles.css', import.meta.url), 'utf8');

  const quickMatch = appJs.match(/function quickInspectorHTML\(\)\{[\s\S]*?\n\}/);
  assert.ok(quickMatch, 'quickInspectorHTML must exist');
  const quickFn = quickMatch[0];

  const tailPos = quickFn.indexOf('balloonTailControlsHTML');
  const noteLabelPos = quickFn.indexOf('演出意図（制作メモ）');
  const noteAttrPos = quickFn.indexOf('data-quick-dialogue-note');
  const footerPos = quickFn.indexOf('quick-inspector-footer');

  assert.ok(tailPos > 0, 'balloonTailControlsHTML must exist in quickInspectorHTML');
  assert.ok(noteLabelPos > tailPos, 'direction_note label must appear after balloon tail controls');
  assert.ok(noteAttrPos > noteLabelPos && noteAttrPos < footerPos, 'direction_note textarea must sit between balloon tail controls and footer');
  assert.ok(quickFn.includes('<textarea class="quick-note-textarea" data-quick-dialogue-note='), 'must render multi-line textarea with distinct class');
  assert.ok(quickFn.includes('placeholder="例：本心を隠しているため、セリフは丁寧だが吹き出しは小さく圧迫感を出す"'), 'must include requested placeholder');

  // Keep .quick-textarea exclusively on dialogue text so initial focus/selection behavior is unchanged
  assert.equal((quickFn.match(/class="quick-textarea"/g) ?? []).length, 1);
  // Note typing must update draft without tearing down preview/drag state
  assert.ok(appJs.includes('if(input.dataset.quickDialogueNote){'), 'floating panel must handle direction_note input');
  assert.ok(appJs.includes('updateDraft({renderPreview:false})'), 'note input must not unnecessarily re-render preview canvas');
  assert.match(stylesCss, /\.quick-note-textarea\s*\{/);
});

test('reader rendering and exported HTML do not output direction_note while exported bundle retains master.json', async () => {
  const secretNote = '秘密の制作メモ：ここは読者に見せない圧迫感演出';
  const master = structuredClone(sample);
  master.pages[0].panels[0].dialogue[0].direction_note = secretNote;

  // 1. Reader & page rendering DOM check
  const dom = createMockDOM();
  try {
    const cleanup = renderReader(dom.root, master, {}, { locale: 'ja' });
    assert.ok(!dom.root.serialize().includes(secretNote), 'renderReader must never output direction_note');
    cleanup();

    const pageRes = renderPage(dom.root, master, master.pages[0], {}, { nameMode: true, showNameDirections: true, labels: true });
    assert.ok(!pageRes.element.serialize().includes(secretNote), 'renderPage must never output direction_note');
    pageRes.destroy();
  } finally {
    dom.restore();
  }

  // 2. exportViewer output check
  const out = await mkdtemp(join(tmpdir(), 'manga-export-note-'));
  try {
    await exportViewer(master, { panels: {} }, join(out, 'missing-assets'), out);
    const exportedMaster = JSON.parse(await readFile(join(out, 'master.json'), 'utf8'));
    const exportedHtml = await readFile(join(out, 'index.html'), 'utf8');
    assert.equal(exportedMaster.pages[0].panels[0].dialogue[0].direction_note, secretNote, 'exported master.json must retain direction_note');
    assert.ok(!exportedHtml.includes(secretNote), 'reader-facing index.html must not contain direction_note');
  } finally {
    await rm(out, { recursive: true, force: true });
  }
});

test('analyzeSemanticDiff exposes direction_note as explicit human intent separate from inferred reasons', () => {
  const initialLLM = structuredClone(sample);
  const completed = structuredClone(sample);

  const note1 = '本心を隠しているため、セリフは丁寧だが吹き出しは小さく圧迫感を出す';
  const note2 = '表情の強さを優先してフキダシを隅へ逃がす';

  // Panel 0: balloon shrunk + human explicit direction_note
  completed.pages[0].panels[0].dialogue[0].balloon.w = 0.14;
  completed.pages[0].panels[0].dialogue[0].balloon.h = 0.55;
  completed.pages[0].panels[0].dialogue[0].direction_note = note1;

  // Panel 1: visual shot changed (visual_direction) + human explicit direction_note added
  completed.pages[0].panels[1].visual.shot = 'extreme_closeup';
  completed.pages[0].panels[1].dialogue[0].direction_note = note2;

  // Panel 2: only direction_note added (even with no other diff)
  const note3 = '沈黙の余韻を残すため、行間を広めに維持';
  completed.pages[0].panels[2].dialogue[0].direction_note = note3;

  const diff = analyzeSemanticDiff(initialLLM, completed);

  assert.equal(diff.explicitIntents.length, 3);
  assert.equal(diff.summary.explicitIntentCount, 3);
  for (const intent of diff.explicitIntents) {
    assert.equal(intent.origin, 'human_explicit');
    assert.equal(intent.inferred, false);
    assert.equal(intent.changed, true);
  }

  // Panel 1's inferred classification must stay visual_direction based on structural diff, not skewed by direction_note
  const p1 = diff.panels.find(p => p.panelId === 'p001_02');
  assert.ok(p1);
  assert.equal(p1.inferredClassification.origin, 'inferred_from_diff');
  assert.equal(p1.inferredClassification.inferred, true);
  assert.equal(p1.inferredClassification.suggestedSkill, 'visual_direction');
  assert.equal(p1.explicitIntents.length, 1);
  assert.equal(p1.explicitIntents[0].directionNote, note2);
  assert.equal(p1.explicitIntents[0].origin, 'human_explicit');
  assert.equal(p1.explicitIntents[0].inferred, false);
  assert.ok(p1.inferredDiffs.every(d => d.inferred === true && d.field !== 'dialogue_direction_note'));

  // Panel 2 with only direction_note added is still captured for Skill comparison
  const p2 = diff.panels.find(p => p.panelId === 'p001_03');
  assert.ok(p2);
  assert.equal(p2.explicitIntents[0].directionNote, note3);
  assert.equal(p2.inferredDiffs.length, 0);

  // Standalone extraction helper
  const extracted = extractExplicitDirectionNotes(completed);
  assert.equal(extracted.length, 3);
  assert.deepEqual(extracted.map(e => e.directionNote), [note1, note2, note3]);
});

test('Studio server E2E: load legacy data, save/restore direction_note, keep in ZIP export, hide from reader HTML, zero unnecessary rebuild', { timeout: 30000 }, async () => {
  const project = await mkdtemp(join(tmpdir(), 'manga-note-e2e-'));
  const port = 22000 + Math.floor(Math.random() * 10000);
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

    // 1. Legacy data loaded cleanly without direction_note
    let state = await api('/api/state');
    assert.equal(state.plan.dirty_count, 0);
    assert.equal(state.master.pages[0].panels[0].dialogue[0].direction_note, undefined);
    const initialHead = state.head.id;
    const initialSegmentFile = state.manifest.panels.p001_01.stages.segment.file;

    // 2. Save direction_note (empty allowed on other dialogues)
    const memo = '本心を隠しているため、\nセリフは丁寧だが吹き出しは小さく圧迫感を出す';
    state.master.pages[0].panels[0].dialogue[0].direction_note = memo;
    const semantic = analyzeSemanticDiff((await api(`/api/revision?id=${initialHead}`)), state.master);
    const p0Semantic = semantic.panels.find(p => p.panelId === 'p001_01');
    assert.ok(p0Semantic);

    state = await api('/api/commit', {
      master: state.master,
      message: '演出意図メモを追加',
      edits: [{
        panel_id: 'p001_01',
        page_index: 0,
        category: p0Semantic.categories.join('・'),
        target_skill: p0Semantic.suggestedSkill,
        intent: '',
        tags: [],
        include_in_learning: true,
        diffs: p0Semantic.diffs,
        explicit_direction_notes: p0Semantic.explicitIntents.map(item => ({
          dialogue_id: item.dialogueId,
          speaker: item.speakerName,
          note: item.directionNote,
          origin: 'human_explicit',
          inferred: false
        })),
        inferred_classification: {
          origin: 'inferred_from_diff',
          inferred: true,
          suggested_skill: p0Semantic.inferredClassification.suggestedSkill,
          preset_tags: p0Semantic.inferredClassification.quickTags
        }
      }]
    });
    const noteHead = state.head.id;

    // Verify zero dirty stages -> no rebuild needed!
    assert.equal(state.plan.dirty_count, 0, 'Changing only direction_note must not dirty any build stage');
    assert.equal(state.manifest.panels.p001_01.stages.segment.file, initialSegmentFile);

    // Verify reload from /api/state retains direction_note
    const reloaded = await api('/api/state');
    assert.equal(reloaded.master.pages[0].panels[0].dialogue[0].direction_note, memo);

    // Verify edits & skill_candidates store explicit_direction_notes distinctly
    const revEdits = await api(`/api/edits?revision=${noteHead}`);
    assert.equal(revEdits[0].explicit_direction_notes[0].note, memo);
    assert.equal(revEdits[0].explicit_direction_notes[0].origin, 'human_explicit');
    assert.equal(revEdits[0].explicit_direction_notes[0].inferred, false);
    const candidates = await api('/api/learning-candidates');
    assert.equal(candidates.explicit_direction_notes[0].note, memo);
    assert.equal(candidates.explicit_direction_notes[0].origin, 'human_explicit');

    // 3. Export ZIP works immediately without rebuilding and preserves direction_note in master.json while hiding it from index.html
    const exportRes = await fetch(base + '/api/export');
    assert.equal(exportRes.ok, true);
    const zipEntries = parseStoredZipEntries(Buffer.from(await exportRes.arrayBuffer()));
    assert.ok(zipEntries['master.json'], 'ZIP must include master.json');
    assert.ok(zipEntries['index.html'], 'ZIP must include index.html');
    const zippedMaster = JSON.parse(zipEntries['master.json'].toString('utf8'));
    const zippedHtml = zipEntries['index.html'].toString('utf8');
    assert.equal(zippedMaster.pages[0].panels[0].dialogue[0].direction_note, memo);
    assert.ok(!zippedHtml.includes(memo), 'Exported reader index.html must not contain direction_note');

    // 4. Restore back to initial (without note), then restore back to noteHead (with note)
    state = await api('/api/restore', { id: initialHead });
    assert.equal(state.master.pages[0].panels[0].dialogue[0].direction_note, undefined);
    assert.equal(state.plan.dirty_count, 0);

    state = await api('/api/restore', { id: noteHead });
    assert.equal(state.master.pages[0].panels[0].dialogue[0].direction_note, memo);
    assert.equal(state.plan.dirty_count, 0);
  } finally {
    child.kill();
    await new Promise(resolve => {
      if (child.exitCode !== null) resolve();
      else child.once('exit', resolve);
    });
    await rm(project, { recursive: true, force: true });
  }
});
