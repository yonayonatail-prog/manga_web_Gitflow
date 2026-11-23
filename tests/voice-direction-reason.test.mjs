import test from 'node:test';
import assert from 'node:assert/strict';
import http from 'node:http';
import { spawn } from 'node:child_process';
import { mkdtemp, mkdir, readFile, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { STAGES, stableJSON, stageInput, validateMaster } from '../shared/model.mjs';
import { analyzeSemanticDiff, extractExplicitDirectionNotes } from '../shared/semantic-diff.mjs';
import { renderPage, renderReader } from '../shared/renderer.mjs';
import { createDraftHistory } from '../public/draft-history.mjs';
import {
  appendTranscriptText,
  attachVoiceToTextInput,
  createVoiceInputController,
  resolveReasonSource
} from '../public/voice-input.mjs';
import { transcribeAudio } from '../server/transcribe.mjs';

const sample = JSON.parse(await readFile(new URL('../examples/master.json', import.meta.url), 'utf8'));
const schema = JSON.parse(await readFile(new URL('../schemas/master.schema.json', import.meta.url), 'utf8'));
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));

function makeCompositionMaster() {
  const m = structuredClone(sample);
  m.pages[0].layout_id = 'custom';
  m.pages[0].composition = {
    gutter_px: 12,
    tree: {
      t: 'split',
      dir: 'h',
      a: 0.3,
      b: 0.3,
      c: [
        { t: 'leaf', panel_id: 'p001_01' },
        {
          t: 'split',
          dir: 'v',
          a: 0.5,
          b: 0.5,
          c: [
            { t: 'leaf', panel_id: 'p001_02' },
            { t: 'leaf', panel_id: 'p001_03' }
          ]
        }
      ]
    }
  };
  return m;
}

class MockMediaRecorder {
  static isTypeSupported(mime) {
    return mime === 'audio/webm;codecs=opus';
  }
  constructor(stream, opts = {}) {
    this.stream = stream;
    this.mimeType = opts.mimeType || 'audio/webm';
    this.state = 'inactive';
    this.ondataavailable = null;
    this.onstop = null;
    this.onerror = null;
  }
  start() {
    this.state = 'recording';
  }
  emitChunk(data = new Uint8Array([1, 2, 3, 4])) {
    if (this.ondataavailable) {
      this.ondataavailable({ data: new Blob([data], { type: this.mimeType }) });
    }
  }
  stop() {
    this.state = 'inactive';
    this.emitChunk(new Uint8Array([10, 20, 30, 40]));
    if (this.onstop) this.onstop();
  }
}

test('schema, validateMaster, and stageInput support optional panel.direction_note without triggering rebuild or reader leak', () => {
  const panelDef = schema.$defs.panel;
  assert.ok(!panelDef.required.includes('direction_note'));
  assert.deepEqual(panelDef.properties.direction_note, { type: 'string', maxLength: 2000 });

  const withNote = makeCompositionMaster();
  withNote.pages[0].panels[0].direction_note = '読者に焦りと緊張感を先に感じさせる';
  assert.doesNotThrow(() => validateMaster(withNote));

  const bad = makeCompositionMaster();
  bad.pages[0].panels[0].direction_note = 'あ'.repeat(2001);
  assert.throws(() => validateMaster(bad), /コマの演出意図/);

  const base = makeCompositionMaster();
  for (const stage of STAGES) {
    const before = stableJSON(stageInput(base, base.pages[0], base.pages[0].panels[0], stage, {}));
    const after = stableJSON(stageInput(withNote, withNote.pages[0], withNote.pages[0].panels[0], stage, {}));
    assert.equal(after, before, `stageInput(${stage}) must not change when only panel.direction_note changes`);
  }

  const extracted = extractExplicitDirectionNotes(withNote);
  assert.equal(extracted.length, 1);
  assert.equal(extracted[0].scope, 'panel');
  assert.equal(extracted[0].field, 'panel_direction_note');
  assert.equal(extracted[0].panelId, 'p001_01');
  assert.equal(extracted[0].directionNote, '読者に焦りと緊張感を先に感じさせる');

  // panel.direction_request validates cleanly, affects script/visual stageInput only when present, and preserves direction_note
  assert.deepEqual(panelDef.properties.direction_request, { type: 'string', maxLength: 2000 });
  const withReq = makeCompositionMaster();
  withReq.pages[0].panels[0].direction_note = '既存の演出意図';
  withReq.pages[0].panels[0].direction_request = '煽り角度を強調して距離感を広げる';
  assert.doesNotThrow(() => validateMaster(withReq));
  assert.notEqual(
    stableJSON(stageInput(withNote, withNote.pages[0], withNote.pages[0].panels[0], 'visual', {})),
    stableJSON(stageInput(withReq, withReq.pages[0], withReq.pages[0].panels[0], 'visual', {}))
  );
  assert.equal(
    stableJSON(stageInput(withNote, withNote.pages[0], withNote.pages[0].panels[0], 'layout', {})),
    stableJSON(stageInput(withReq, withReq.pages[0], withReq.pages[0].panels[0], 'layout', {}))
  );
  const diffReq = analyzeSemanticDiff(withNote, withReq);
  assert.ok(diffReq.panels[0].changedPaths.includes('pages.0.panels.0.direction_request'));
  assert.equal(withReq.pages[0].panels[0].direction_note, '既存の演出意図');
});

test('analyzeSemanticDiff detects composition.tree changes only for geometrically affected panels (no phantom diffs)', () => {
  const before = makeCompositionMaster();
  const after = makeCompositionMaster();

  // 下段の縦分割のみ変更（p001_02 と p001_03 が変化し、上段 p001_01 は無変更）
  after.pages[0].composition.tree.c[1].a = 0.65;
  after.pages[0].composition.tree.c[1].b = 0.65;
  after.pages[0].panels[2].direction_note = 'エミの動作を際立たせるための視線集中';

  const diff = analyzeSemanticDiff(before, after);
  assert.equal(diff.panels.length, 2);
  assert.equal(diff.panels.some(p => p.panelId === 'p001_01'), false, 'Unchanged panel p001_01 must have zero phantom diffs');

  const p2 = diff.panels.find(p => p.panelId === 'p001_02');
  const p3 = diff.panels.find(p => p.panelId === 'p001_03');
  assert.ok(p2 && p3);
  assert.ok(p2.changedPaths.includes('pages.0.composition.tree'));
  assert.ok(p3.changedPaths.includes('pages.0.composition.tree'));
  assert.ok(p3.changedPaths.includes('pages.0.panels.2.direction_note'));
  assert.ok(p3.explicitIntents.some(item => item.scope === 'panel' && item.directionNote.includes('視線集中')));
});

test('Voice input controller locks panel_id during recording, appends without overwrite, handles errors/denial, and retries safely', async () => {
  const draftData = makeCompositionMaster();
  draftData.pages[0].panels[0].direction_note = '既存の演出意図メモ';
  const reasonMap = {
    p001_01: { text: '既存の修正理由', source: 'manual' }
  };
  let currentSelectedPanelId = 'p001_01';
  let autoCommitCalled = false;
  let tracksStopped = 0;
  let failOnce = true;
  const errorMessages = [];

  const controller = createVoiceInputController({
    getMediaDevices: () => ({
      async getUserMedia() {
        return {
          getTracks() {
            return [{ stop() { tracksStopped += 1; } }];
          }
        };
      }
    }),
    getMediaRecorder: () => MockMediaRecorder,
    transcribeAudio: async ({ blob, panelId, language }) => {
      assert.ok(blob.size > 0);
      assert.equal(language, 'ja');
      assert.equal(panelId, 'p001_01');
      if (failOnce) {
        failOnce = false;
        throw new Error('Whisper API 一時エラー (500)');
      }
      return { text: 'エミの動作を先に認識させるため、凪を背面構図に変更', panel_id: panelId };
    },
    onApplyTranscript: (session, transcript) => {
      // 録音開始時に固定された session.panelId を使い、現在の選択パネルは無視する
      const targetPanel = draftData.pages[0].panels.find(p => p.id === session.panelId);
      assert.ok(targetPanel);
      if (session.targetType === 'panel_reason') {
        const prev = reasonMap[session.panelId] ?? { text: '', source: 'none' };
        const nextText = appendTranscriptText(prev.text, transcript);
        const nextSource = resolveReasonSource(prev.source, 'voice', nextText);
        reasonMap[session.panelId] = { text: nextText, source: nextSource };
      }
    },
    onError: msg => errorMessages.push(msg)
  });

  // 1. p001_01 選択状態で録音開始
  const started = await controller.startRecording({
    panelId: currentSelectedPanelId,
    targetType: 'panel_reason',
    fieldLabel: '修正理由'
  });
  assert.equal(started.started, true);
  assert.equal(controller.getState().status, 'recording');
  assert.equal(controller.getState().activeSession.panelId, 'p001_01');

  // 2. 録音中に選択コマを p001_02 に切り替え＆レイアウト操作を行っても対象IDが保持される
  currentSelectedPanelId = 'p001_02';
  draftData.pages[0].composition.tree.c[1].a = 0.62;
  assert.equal(controller.getState().activeSession.panelId, 'p001_01');
  assert.equal(controller.getState().status, 'recording');

  // 3. 録音停止 → 1回目はAPI失敗 → 編集データと録音データが保持される
  const firstStop = await controller.stopRecording();
  assert.equal(firstStop.ok, false);
  assert.equal(tracksStopped, 1);
  assert.equal(draftData.pages[0].composition.tree.c[1].a, 0.62, 'Layout edits must survive API failure');
  assert.equal(reasonMap.p001_01.text, '既存の修正理由', 'Existing reason must not be overwritten');
  assert.equal(controller.getState().pendingFailures.length, 1);
  const failureId = controller.getState().pendingFailures[0].id;
  assert.equal(controller.getState().pendingFailures[0].session.panelId, 'p001_01');

  // 4. 保持された録音データで再試行 → 固定されていた p001_01 に追記され、p001_02 へは誤紐付けされない
  const retried = await controller.retryFailure(failureId);
  assert.equal(retried.ok, true);
  assert.equal(controller.getState().pendingFailures.length, 0);
  assert.equal(
    reasonMap.p001_01.text,
    '既存の修正理由\nエミの動作を先に認識させるため、凪を背面構図に変更'
  );
  assert.equal(reasonMap.p001_01.source, 'mixed');
  assert.equal(reasonMap.p001_02, undefined);
  assert.equal(autoCommitCalled, false);

  // 5. 録音拒否（NotAllowedError）時も既存編集データが失われない
  const deniedController = createVoiceInputController({
    getMediaDevices: () => ({
      async getUserMedia() {
        const err = new Error('Permission denied');
        err.name = 'NotAllowedError';
        throw err;
      }
    }),
    getMediaRecorder: () => MockMediaRecorder,
    onError: msg => errorMessages.push(msg)
  });
  const deniedRes = await deniedController.startRecording({ panelId: 'p001_02', targetType: 'panel_reason' });
  assert.equal(deniedRes.started, false);
  assert.match(deniedRes.error, /許可されませんでした/);
  assert.equal(draftData.pages[0].composition.tree.c[1].a, 0.62);
  assert.equal(reasonMap.p001_01.text, '既存の修正理由\nエミの動作を先に認識させるため、凪を背面構図に変更');
});

test('Reusable voice component attaches to arbitrary text inputs and DraftHistory supports Undo/Redo without breaking validateMaster', () => {
  // 再利用可能なテキスト追記と source 解決
  assert.equal(appendTranscriptText('', '新規メモ'), '新規メモ');
  assert.equal(appendTranscriptText('元の文', '追記文'), '元の文\n追記文');
  assert.equal(appendTranscriptText('元の文\n', '追記文'), '元の文\n追記文');
  assert.equal(resolveReasonSource('none', 'voice', '文字起こし'), 'voice_transcription');
  assert.equal(resolveReasonSource('voice_transcription', 'manual', '手修正あり'), 'mixed');
  assert.equal(resolveReasonSource('manual', 'manual', ''), 'none');

  // attachVoiceToTextInput の汎用性チェック
  let clickedPayload = null;
  let clickListener = null;
  const fakeBtnHost = {
    innerHTML: '',
    addEventListener(type, fn) { if (type === 'click') clickListener = fn; },
    removeEventListener() { clickListener = null; }
  };
  const fakeCtrl = {
    getState: () => ({ status: 'idle', activeSession: null }),
    startRecording: payload => { clickedPayload = payload; },
    stopRecording: () => {}
  };
  const handle = attachVoiceToTextInput({
    inputEl: { value: '' },
    buttonHostEl: fakeBtnHost,
    controller: fakeCtrl,
    getTarget: () => ({ panelId: 'p001_03', targetType: 'custom_note', targetId: 'memo_1' }),
    fieldLabel: '汎用メモ'
  });
  assert.ok(fakeBtnHost.innerHTML.includes('data-voice-target-type="custom_note"'));
  clickListener({ target: { closest: () => ({ dataset: { voiceAction: 'start' }, disabled: false }) } });
  assert.deepEqual(clickedPayload, { panelId: 'p001_03', targetType: 'custom_note', targetId: 'memo_1' });
  handle.destroy();

  // Undo / Redo スタック統合テスト
  const history = createDraftHistory({ maxEntries: 20 });
  const d0 = makeCompositionMaster();
  history.reset({ draft: d0, panelReasons: {}, pageId: 'page_001', selected: 'p001_01' });
  assert.equal(history.canUndo(), false);

  const d1 = structuredClone(d0);
  d1.pages[0].composition.tree.c[1].a = 0.7;
  history.push({ draft: d1, panelReasons: {}, pageId: 'page_001', selected: 'p001_02' });

  const d2 = structuredClone(d1);
  d2.pages[0].panels[1].direction_note = '凪を背面構図にする意図';
  const r2 = { p001_02: { text: '視線順序を改善', source: 'voice_transcription' } };
  history.push({ draft: d2, panelReasons: r2, pageId: 'page_001', selected: 'p001_02' });

  assert.equal(history.canUndo(), true);
  const u1 = history.undo();
  assert.equal(u1.draft.pages[0].panels[1].direction_note, undefined);
  assert.deepEqual(u1.panelReasons, {});
  assert.doesNotThrow(() => validateMaster(u1.draft));

  const u2 = history.undo();
  assert.equal(u2.draft.pages[0].composition.tree.c[1].a, 0.5);
  assert.equal(history.canUndo(), false);
  assert.equal(history.canRedo(), true);

  const redone = history.redo();
  assert.equal(redone.draft.pages[0].composition.tree.c[1].a, 0.7);
  const redone2 = history.redo();
  assert.equal(redone2.draft.pages[0].panels[1].direction_note, '凪を背面構図にする意図');
  assert.equal(redone2.panelReasons.p001_02.source, 'voice_transcription');
  assert.doesNotThrow(() => validateMaster(redone2.draft));
});

test('transcribeAudio enforces API key security, sanitizes errors, and sends Japanese multipart request', async () => {
  await assert.rejects(
    () => transcribeAudio({ audioBytes: Buffer.from([1, 2, 3]), apiKey: '' }),
    /OPENAI_API_KEY が未設定/
  );

  await assert.rejects(
    () => transcribeAudio({ audioBytes: Buffer.alloc(0), apiKey: 'sk-dummy-12345678' }),
    /音声データが空/
  );

  const secret = 'sk-super-secret-token-987654';
  const errorRes = await assert.rejects(
    () =>
      transcribeAudio({
        audioBytes: Buffer.from('fake-webm'),
        mimeType: 'audio/webm;codecs=opus',
        panelId: 'p001_01',
        apiKey: secret,
        endpoint: 'https://api.openai.com/v1/audio/transcriptions',
        sanitize: text => String(text).split(secret).join('[REDACTED]'),
        fetchImpl: async () =>
          new Response(JSON.stringify({ error: { message: `Invalid key ${secret}` } }), {
            status: 401,
            headers: { 'Content-Type': 'application/json' }
          })
      }),
    err => {
      assert.ok(!err.message.includes(secret), 'Error message must never leak API key');
      assert.ok(err.message.includes('[REDACTED]'));
      assert.equal(err.statusCode, 401);
      return true;
    }
  );
  assert.equal(errorRes, undefined);
});

test('Studio server E2E: Whisper transcription, diff+reason commit integration, reload persistence, and secret protection', { timeout: 45000 }, async () => {
  const project = await mkdtemp(join(tmpdir(), 'manga-voice-e2e-'));
  const port = 25000 + Math.floor(Math.random() * 5000);
  const base = `http://127.0.0.1:${port}`;
  const fakeApiKey = 'sk-e2e-voice-secret-key-000111222';
  const whisperRequests = [];
  let mockWhisperMode = 'ok';

  // ローカルモック Whisper API サーバー
  const whisperServer = http.createServer(async (req, res) => {
    const chunks = [];
    for await (const c of req) chunks.push(c);
    const bodyBuf = Buffer.concat(chunks);
    const bodyStr = bodyBuf.toString('utf8');
    whisperRequests.push({
      method: req.method,
      url: req.url,
      auth: req.headers.authorization,
      contentType: req.headers['content-type'],
      bodyPreview: bodyStr
    });
    if (mockWhisperMode === 'fail') {
      res.writeHead(500, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify({ error: { message: `Upstream error with ${fakeApiKey}` } }));
      return;
    }
    res.writeHead(200, { 'Content-Type': 'application/json' });
    res.end(JSON.stringify({ text: 'エミの動作を先に認識させるため、凪を背面構図に変更' }));
  });

  await new Promise(resolve => whisperServer.listen(0, '127.0.0.1', resolve));
  const whisperPort = whisperServer.address().port;
  const whisperUrl = `http://127.0.0.1:${whisperPort}/v1/audio/transcriptions`;

  // mock モード用の設定と composition 付き初期台本を配置
  await mkdir(join(project, 'config'), { recursive: true });
  await mkdir(join(project, 'master'), { recursive: true });
  await writeFile(
    join(project, 'config/builder.json'),
    JSON.stringify({ mode: 'mock', comfy_url: 'http://127.0.0.1:8188', timeout_seconds: 60, planner: { enabled: false }, workflows: {} }, null, 2)
  );
  await writeFile(join(project, 'master/script.json'), JSON.stringify(makeCompositionMaster(), null, 2));

  const child = spawn(process.execPath, ['server/index.mjs'], {
    env: {
      ...process.env,
      PORT: String(port),
      MANGA_PROJECT_DIR: project,
      OPENAI_API_KEY: fakeApiKey,
      MANGA_WHISPER_API_URL: whisperUrl
    },
    windowsHide: true,
    stdio: ['ignore', 'pipe', 'pipe']
  });

  let output = '';
  let errorLog = '';
  child.stdout.on('data', b => { output += b; });
  child.stderr.on('data', b => { errorLog += b; });

  async function api(path, data) {
    const res = await fetch(base + path, {
      method: data === undefined ? 'GET' : 'POST',
      headers: data === undefined ? {} : { 'Content-Type': 'application/json' },
      body: data === undefined ? undefined : JSON.stringify(data)
    });
    const result = await res.json();
    return { ok: res.ok, status: res.status, result };
  }

  try {
    for (let i = 0; i < 150 && !output.includes('Studio:'); i++) {
      if (child.exitCode !== null) throw new Error(errorLog || output);
      await pause(100);
    }
    assert.ok(output.includes('Studio:'), errorLog || output);

    // 1. /api/state は API キーを一切返さない
    const stateRes = await api('/api/state');
    assert.equal(stateRes.ok, true);
    const stateText = JSON.stringify(stateRes.result);
    assert.ok(!stateText.includes(fakeApiKey), 'Frontend state must never contain OPENAI_API_KEY');
    assert.equal(stateRes.result.transcription.configured, true);
    const revBefore = stateRes.result.head.number;
    const headBefore = stateRes.result.head.id;

    // 2. /api/transcribe 成功（multipart/form-data 日本語設定）
    const form = new FormData();
    form.append('audio', new Blob([Buffer.from('DUMMY_WEBM_AUDIO_BYTES')], { type: 'audio/webm' }), 'voice.webm');
    form.append('language', 'ja');
    form.append('panel_id', 'p001_03');
    const trRes = await fetch(base + '/api/transcribe', { method: 'POST', body: form });
    const trData = await trRes.json();
    assert.equal(trRes.ok, true, trData.error);
    assert.equal(trData.text, 'エミの動作を先に認識させるため、凪を背面構図に変更');
    assert.equal(trData.panel_id, 'p001_03');
    assert.equal(whisperRequests.length, 1);
    assert.equal(whisperRequests[0].auth, `Bearer ${fakeApiKey}`);
    assert.ok(whisperRequests[0].bodyPreview.includes('name="language"'));
    assert.ok(whisperRequests[0].bodyPreview.includes('ja'));

    // 3. /api/transcribe エラー時：キー漏洩せず、正本保存を妨げない
    mockWhisperMode = 'fail';
    const failForm = new FormData();
    failForm.append('audio', new Blob([Buffer.from('DUMMY_WEBM_AUDIO_BYTES_2')], { type: 'audio/webm' }), 'voice2.webm');
    failForm.append('panel_id', 'p001_03');
    const failTr = await fetch(base + '/api/transcribe', { method: 'POST', body: failForm });
    const failData = await failTr.json();
    assert.equal(failTr.ok, false);
    assert.ok(!failData.error.includes(fakeApiKey), 'API failure response must redact secret key');

    // 4. API失敗後も composition.tree + 演出意図 + 音声由来修正理由をコミットできる
    const nextMaster = structuredClone(stateRes.result.master);
    nextMaster.pages[0].composition.tree.c[1].a = 0.64;
    nextMaster.pages[0].composition.tree.c[1].b = 0.64;
    nextMaster.pages[0].panels[2].direction_note = 'エミの脅威を強調して読者に息をのませる';

    const semantic = analyzeSemanticDiff(stateRes.result.master, nextMaster);
    const p3 = semantic.panels.find(p => p.panelId === 'p001_03');
    assert.ok(p3);
    assert.equal(semantic.panels.some(p => p.panelId === 'p001_01'), false);

    const commitRes = await api('/api/commit', {
      master: nextMaster,
      message: 'コマ割り変更と修正理由の記録',
      edits: [
        {
          panel_id: p3.panelId,
          page_index: p3.pageIndex,
          page_id: p3.pageId,
          character: p3.characterName,
          category: p3.categories.join('・'),
          target_skill: p3.suggestedSkill,
          intent: trData.text,
          reason: trData.text,
          reason_source: 'voice_transcription',
          direction_intent: nextMaster.pages[0].panels[2].direction_note,
          changed_paths: p3.changedPaths,
          diffs: p3.diffs
        }
      ]
    });
    assert.equal(commitRes.ok, true, commitRes.result.error);
    const newHead = commitRes.result.head;
    assert.equal(newHead.number, revBefore + 1);

    // 5. 再取得・永続化チェック（GET /api/edits?revision= & ?panel= 及び history/edits.jsonl）
    const byRev = await api(`/api/edits?revision=${newHead.id}`);
    assert.equal(byRev.ok, true);
    assert.equal(byRev.result.length, 1);
    const rec = byRev.result[0];
    assert.equal(rec.panel_id, 'p001_03');
    assert.equal(rec.revision_before, revBefore);
    assert.equal(rec.revision_after, newHead.number);
    assert.ok(rec.changed_paths.includes('pages.0.composition.tree'));
    assert.ok(rec.changed_paths.includes('pages.0.panels.2.direction_note'));
    assert.equal(rec.reason, trData.text);
    assert.equal(rec.reason_source, 'voice_transcription');
    assert.equal(rec.direction_intent, 'エミの脅威を強調して読者に息をのませる');

    const byPanel = await api('/api/edits?panel=p001_03');
    assert.equal(byPanel.ok, true);
    assert.equal(byPanel.result.length, 1);
    assert.equal(byPanel.result[0].reason, trData.text);

    const editsJsonl = await readFile(join(project, 'history/edits.jsonl'), 'utf8');
    assert.ok(editsJsonl.includes('voice_transcription'));
    assert.ok(editsJsonl.includes('pages.0.composition.tree'));

    // 6. direction_note だけの変更で余計なリビルド dirty にならないこと
    assert.equal(commitRes.result.plan.panels.p001_03.raw.status, 'clean');
    assert.equal(commitRes.result.plan.panels.p001_03.segment.status, 'clean');

    // 7. 既存リビジョン復元と状態参照確認
    const restoreRes = await api('/api/restore', { id: headBefore });
    assert.equal(restoreRes.ok, true);
    assert.equal(restoreRes.result.master.pages[0].panels[2].direction_note, undefined);

    // 8. サーバーログに APIキー・音声生データ・文字起こしが無条件出力されていないこと
    const combinedLogs = `${output}\n${errorLog}`;
    assert.ok(!combinedLogs.includes(fakeApiKey), 'Server logs must never contain API key');
    assert.ok(!combinedLogs.includes('DUMMY_WEBM_AUDIO_BYTES'), 'Server logs must never contain audio bytes');
    assert.ok(!combinedLogs.includes('エミの動作を先に認識させるため'), 'Server logs must never print transcription text');
  } finally {
    child.kill();
    await new Promise(resolve => {
      if (child.exitCode !== null) resolve();
      else child.once('exit', resolve);
    });
    whisperServer.close();
    await rm(project, { recursive: true, force: true });
  }
});

test('Studio frontend wiring: app.mjs exposes panel memo fields, voice buttons, floating dock, and Undo/Redo controls', async () => {
  const appJs = await readFile(new URL('../public/app.mjs', import.meta.url), 'utf8');
  const stylesCss = await readFile(new URL('../public/styles.css', import.meta.url), 'utf8');

  assert.ok(appJs.includes('data-panel-direction-note='));
  assert.ok(appJs.includes('data-panel-reason='));
  assert.ok(appJs.includes('data-action="undo"'));
  assert.ok(appJs.includes('data-action="redo"'));
  assert.ok(appJs.includes('#voice-dock-root'));
  assert.ok(appJs.includes('voiceMicButtonHTML'));
  assert.ok(appJs.includes('performUndo'));
  assert.ok(appJs.includes('performRedo'));
  assert.ok(appJs.includes('revision_before'));
  assert.ok(appJs.includes('changed_paths'));
  assert.ok(appJs.includes('reason_source'));
  assert.match(stylesCss, /\.voice-dock-card\.is-recording/);
  assert.match(stylesCss, /\.voice-mic-btn\.is-recording/);
});
