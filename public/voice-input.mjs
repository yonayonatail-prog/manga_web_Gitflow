const escHTML = value =>
  String(value ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

export function appendTranscriptText(existingText, transcript) {
  const addition = String(transcript ?? '').trim();
  const base = String(existingText ?? '');
  if (!addition) return base;
  if (!base.trim()) return base ? `${base}${addition}` : addition;
  if (base.endsWith('\n') || base.endsWith('\r')) return `${base}${addition}`;
  return `${base}\n${addition}`;
}

export function resolveReasonSource(prevSource, mode, resultText = '') {
  if (!String(resultText ?? '').trim()) return 'none';
  const prev = prevSource && prevSource !== 'none' ? prevSource : null;
  if (mode === 'voice') {
    if (!prev || prev === 'voice_transcription') return 'voice_transcription';
    return 'mixed';
  }
  if (mode === 'manual') {
    if (!prev || prev === 'manual') return 'manual';
    return 'mixed';
  }
  return prev ?? 'manual';
}

export function reasonSourceLabel(source) {
  return {
    voice_transcription: '🎤 音声入力',
    manual: '⌨️ 手入力',
    mixed: '🎤＋⌨️ 音声・手入力併用',
    none: '未設定'
  }[source] ?? '手入力';
}

export function selectSupportedAudioMime(MediaRecorderCtor) {
  if (!MediaRecorderCtor || typeof MediaRecorderCtor.isTypeSupported !== 'function') return '';
  const candidates = [
    'audio/webm;codecs=opus',
    'audio/webm',
    'audio/mp4',
    'audio/ogg;codecs=opus',
    'audio/wav'
  ];
  for (const mime of candidates) {
    try {
      if (MediaRecorderCtor.isTypeSupported(mime)) return mime;
    } catch {
      // ignore
    }
  }
  return '';
}

export function formatDurationMs(ms) {
  const totalSec = Math.max(0, Math.floor((Number(ms) || 0) / 1000));
  const min = String(Math.floor(totalSec / 60)).padStart(2, '0');
  const sec = String(totalSec % 60).padStart(2, '0');
  return `${min}:${sec}`;
}

function defaultTranscribeFetch(endpoint = '/api/transcribe') {
  return async ({ blob, mimeType, panelId, language = 'ja' }) => {
    const form = new FormData();
    const cleanMime = String(mimeType || blob?.type || 'audio/webm').split(';')[0].trim() || 'audio/webm';
    const ext = cleanMime.includes('wav') ? 'wav' : cleanMime.includes('mp4') ? 'm4a' : cleanMime.includes('ogg') ? 'ogg' : 'webm';
    form.append('audio', blob, `recording.${ext}`);
    form.append('language', language);
    if (panelId) form.append('panel_id', panelId);

    const response = await fetch(endpoint, { method: 'POST', body: form });
    let data = null;
    try {
      data = await response.json();
    } catch {
      data = null;
    }
    if (!response.ok) {
      throw new Error(data?.error || `文字起こしAPIエラー (HTTP ${response.status})`);
    }
    return data;
  };
}

export function createVoiceInputController({
  transcribeAudio = defaultTranscribeFetch(),
  onApplyTranscript = () => {},
  onStateChange = () => {},
  onError = () => {},
  getMediaDevices = () => globalThis.navigator?.mediaDevices ?? null,
  getMediaRecorder = () => globalThis.MediaRecorder ?? null,
  now = () => Date.now(),
  maxPendingFailures = 8
} = {}) {
  let status = 'idle'; // 'idle' | 'recording' | 'transcribing'
  let activeSession = null;
  let pendingFailures = [];
  let lastError = null;
  let mediaStream = null;
  let mediaRecorder = null;
  let recordedChunks = [];
  let timerId = null;
  let discarded = false;

  const stopTracks = () => {
    if (mediaStream && typeof mediaStream.getTracks === 'function') {
      for (const track of mediaStream.getTracks()) {
        try { track.stop(); } catch {}
      }
    }
    mediaStream = null;
  };

  const clearTimer = () => {
    if (timerId !== null) {
      clearInterval(timerId);
      timerId = null;
    }
  };

  const getState = () => ({
    status,
    activeSession: activeSession ? { ...activeSession } : null,
    pendingFailures: pendingFailures.map(item => ({
      ...item,
      session: { ...item.session }
    })),
    lastError
  });

  const emit = () => {
    onStateChange(getState());
  };

  const isSameTarget = (session, target) => {
    if (!session || !target) return false;
    return (
      session.panelId === (target.panelId ?? null) &&
      session.targetType === (target.targetType ?? 'panel_direction_note') &&
      (session.targetId ?? null) === (target.targetId ?? null)
    );
  };

  async function processTranscription(session, blob, mimeType, durationMs) {
    status = 'transcribing';
    activeSession = { ...session, elapsedMs: durationMs };
    emit();

    try {
      const result = await transcribeAudio({
        blob,
        mimeType,
        panelId: session.panelId,
        language: 'ja'
      });
      const text = String(result?.text ?? '').trim();
      if (!text) {
        throw new Error('文字起こし結果が空でした（無音または認識不能のため録音データを保持しています）');
      }
      lastError = null;
      status = 'idle';
      activeSession = null;
      await onApplyTranscript({ ...session }, text, result);
      emit();
      return { ok: true, text, session: { ...session } };
    } catch (error) {
      const message = String(error?.message || '音声文字起こしに失敗しました');
      lastError = message;
      status = 'idle';
      activeSession = null;
      const failureEntry = {
        id: `vf_${now()}_${Math.random().toString(36).slice(2, 7)}`,
        session: { ...session },
        blob,
        mimeType,
        durationMs,
        createdAt: new Date(now()).toISOString(),
        errorMessage: message
      };
      pendingFailures = [failureEntry, ...pendingFailures].slice(0, maxPendingFailures);
      onError(message, failureEntry);
      emit();
      return { ok: false, error: message, failure: failureEntry };
    }
  }

  async function startRecording(target) {
    if (status === 'recording') {
      if (isSameTarget(activeSession, target)) {
        return stopRecording();
      }
      const busyMsg = `現在コマ「${activeSession?.panelId ?? ''}」を録音中です。先に録音を停止してください。`;
      lastError = busyMsg;
      onError(busyMsg);
      emit();
      return { started: false, error: busyMsg };
    }
    if (status === 'transcribing') {
      const waitMsg = '文字起こし処理中です。完了までお待ちください。';
      lastError = waitMsg;
      onError(waitMsg);
      emit();
      return { started: false, error: waitMsg };
    }

    const devices = getMediaDevices();
    const RecorderCtor = getMediaRecorder();
    if (!devices || typeof devices.getUserMedia !== 'function' || !RecorderCtor) {
      const unsupportedMsg = 'このブラウザ環境ではマイク録音 (MediaRecorder) を利用できません';
      lastError = unsupportedMsg;
      onError(unsupportedMsg);
      emit();
      return { started: false, error: unsupportedMsg };
    }

    // 録音開始時の panel_id と対象フィールドを完全に固定する
    const lockedSession = {
      id: `vs_${now()}_${Math.random().toString(36).slice(2, 7)}`,
      panelId: target?.panelId ?? null,
      panelSlot: target?.panelSlot ?? null,
      targetType: target?.targetType ?? 'panel_direction_note',
      targetId: target?.targetId ?? null,
      fieldLabel: target?.fieldLabel ?? 'メモ',
      startedAt: now(),
      elapsedMs: 0,
      mimeType: ''
    };

    try {
      mediaStream = await devices.getUserMedia({ audio: true });
    } catch (permError) {
      const code = permError?.name || '';
      const message =
        code === 'NotAllowedError' || code === 'PermissionDeniedError'
          ? 'マイクの使用が許可されませんでした。ブラウザの権限設定を確認してください（編集内容は保持されています）'
          : code === 'NotFoundError' || code === 'DevicesNotFoundError'
            ? 'マイクデバイスが見つかりませんでした（編集内容は保持されています）'
            : `マイクの初期化に失敗しました: ${permError?.message || 'permission error'}`;
      lastError = message;
      onError(message);
      emit();
      return { started: false, error: message };
    }

    const mime = selectSupportedAudioMime(RecorderCtor);
    lockedSession.mimeType = mime || 'audio/webm';
    recordedChunks = [];
    discarded = false;

    try {
      mediaRecorder = mime ? new RecorderCtor(mediaStream, { mimeType: mime }) : new RecorderCtor(mediaStream);
    } catch (recErr) {
      stopTracks();
      const message = `録音器の起動に失敗しました: ${recErr?.message || 'recorder error'}`;
      lastError = message;
      onError(message);
      emit();
      return { started: false, error: message };
    }

    mediaRecorder.ondataavailable = event => {
      if (event?.data && event.data.size > 0) {
        recordedChunks.push(event.data);
      }
    };

    status = 'recording';
    lastError = null;
    activeSession = lockedSession;
    clearTimer();
    timerId = setInterval(() => {
      if (status === 'recording' && activeSession) {
        activeSession.elapsedMs = Math.max(0, now() - activeSession.startedAt);
        emit();
      }
    }, 500);

    try {
      mediaRecorder.start(250);
    } catch (startErr) {
      clearTimer();
      stopTracks();
      status = 'idle';
      activeSession = null;
      mediaRecorder = null;
      const message = `録音を開始できませんでした: ${startErr?.message || 'start error'}`;
      lastError = message;
      onError(message);
      emit();
      return { started: false, error: message };
    }

    emit();
    return { started: true, session: { ...lockedSession } };
  }

  async function stopRecording() {
    if (status !== 'recording' || !mediaRecorder || !activeSession) {
      return { stopped: false };
    }
    const session = { ...activeSession };
    const durationMs = Math.max(0, now() - session.startedAt);
    clearTimer();

    const recorder = mediaRecorder;
    mediaRecorder = null;

    const blob = await new Promise(resolve => {
      let settled = false;
      const finalize = () => {
        if (settled) return;
        settled = true;
        const mime = recorder.mimeType || session.mimeType || 'audio/webm';
        const out = new Blob(recordedChunks, { type: mime });
        recordedChunks = [];
        stopTracks();
        resolve(out);
      };
      recorder.onstop = finalize;
      recorder.onerror = finalize;
      try {
        if (recorder.state !== 'inactive') recorder.stop();
        else finalize();
      } catch {
        finalize();
      }
    });

    if (discarded) {
      discarded = false;
      status = 'idle';
      activeSession = null;
      emit();
      return { stopped: true, discarded: true };
    }

    return processTranscription(session, blob, blob.type || session.mimeType || 'audio/webm', durationMs);
  }

  function cancelRecording() {
    if (status !== 'recording' || !mediaRecorder) return false;
    discarded = true;
    clearTimer();
    try {
      if (mediaRecorder.state !== 'inactive') mediaRecorder.stop();
    } catch {}
    stopTracks();
    mediaRecorder = null;
    recordedChunks = [];
    status = 'idle';
    activeSession = null;
    emit();
    return true;
  }

  async function retryFailure(failureId) {
    if (status !== 'idle') {
      const msg = '現在の録音・文字起こしが完了してから再試行してください';
      onError(msg);
      return { ok: false, error: msg };
    }
    const idx = pendingFailures.findIndex(item => item.id === failureId);
    if (idx < 0) return { ok: false, error: '保持された録音データが見つかりません' };
    const [item] = pendingFailures.splice(idx, 1);
    return processTranscription(item.session, item.blob, item.mimeType, item.durationMs);
  }

  function dismissFailure(failureId) {
    const before = pendingFailures.length;
    pendingFailures = pendingFailures.filter(item => item.id !== failureId);
    if (pendingFailures.length !== before) {
      if (pendingFailures.length === 0) lastError = null;
      emit();
      return true;
    }
    return false;
  }

  function clearAllFailures() {
    pendingFailures = [];
    lastError = null;
    emit();
  }

  return {
    getState,
    startRecording,
    stopRecording,
    cancelRecording,
    retryFailure,
    dismissFailure,
    clearAllFailures,
    isSameTarget
  };
}

export function voiceMicButtonHTML({
  panelId,
  panelSlot = null,
  targetType,
  targetId = '',
  fieldLabel = 'メモ',
  buttonText = '音声入力',
  compact = false,
  voiceState = { status: 'idle', activeSession: null }
}) {
  const session = voiceState?.activeSession;
  const isRecordingThis =
    voiceState?.status === 'recording' &&
    session &&
    session.panelId === panelId &&
    session.targetType === targetType &&
    (session.targetId ?? '') === (targetId ?? '');
  const isTranscribingThis =
    voiceState?.status === 'transcribing' &&
    session &&
    session.panelId === panelId &&
    session.targetType === targetType &&
    (session.targetId ?? '') === (targetId ?? '');
  const isBusyOther =
    (voiceState?.status === 'recording' || voiceState?.status === 'transcribing') &&
    !isRecordingThis &&
    !isTranscribingThis;

  const label = isRecordingThis
    ? `⏹ 停止 (${formatDurationMs(session.elapsedMs)})`
    : isTranscribingThis
      ? '変換中…'
      : isBusyOther
        ? `🔒 他録音中`
        : `🎤 ${compact ? '' : buttonText}`.trim();

  const classes = [
    'voice-mic-btn',
    compact ? 'small quiet compact' : 'small',
    isRecordingThis ? 'is-recording' : '',
    isTranscribingThis ? 'is-transcribing' : ''
  ].filter(Boolean).join(' ');

  const title = isRecordingThis
    ? `対象コマ ${panelId} の${fieldLabel}を録音中（クリックで停止・文字起こし）`
    : isBusyOther
      ? `コマ ${session?.panelId ?? ''} の録音を先に完了してください`
      : `コマ ${panelId} の「${fieldLabel}」に音声で追記`;

  return `<button type="button" class="${classes}" data-voice-action="${isRecordingThis ? 'stop' : 'start'}" data-voice-panel-id="${escHTML(panelId)}" data-voice-panel-slot="${escHTML(panelSlot ?? '')}" data-voice-target-type="${escHTML(targetType)}" data-voice-target-id="${escHTML(targetId)}" data-voice-field-label="${escHTML(fieldLabel)}" ${isTranscribingThis || isBusyOther ? 'disabled' : ''} title="${escHTML(title)}" aria-pressed="${isRecordingThis ? 'true' : 'false'}">${escHTML(label)}</button>`;
}

export function voiceDockHTML(voiceState, { currentSelectedPanelId = null, getPanelCaption = id => id } = {}) {
  const { status, activeSession, pendingFailures = [] } = voiceState ?? {};
  if (status === 'idle' && pendingFailures.length === 0) return '';

  const activeHTML = activeSession
    ? `<div class="voice-dock-card ${status === 'recording' ? 'is-recording' : 'is-transcribing'}" role="status" aria-live="polite">
        <span class="voice-dot ${status}"></span>
        <div class="voice-dock-info">
          <strong>${status === 'recording' ? '録音中（レイアウト・コマ選択操作可）' : 'Whisper APIで文字起こし中…'}</strong>
          <span>固定対象: <code>${escHTML(getPanelCaption(activeSession.panelId))}</code> · ${escHTML(activeSession.fieldLabel)}${currentSelectedPanelId && currentSelectedPanelId !== activeSession.panelId ? ` <em class="voice-locked-note">（現在の選択: ${escHTML(currentSelectedPanelId)} — 記録先は固定中）</em>` : ''}</span>
        </div>
        ${status === 'recording' ? `<span class="voice-timer mono">${escHTML(formatDurationMs(activeSession.elapsedMs))}</span>
          <button type="button" class="small primary" data-voice-dock="stop">⏹ 停止して文字起こし</button>
          <button type="button" class="small quiet" data-voice-dock="cancel">破棄</button>` : ''}
      </div>`
    : '';

  const failuresHTML = pendingFailures.slice(0, 3).map(item => `
    <div class="voice-dock-card is-error" role="alert">
      <div class="voice-dock-info">
        <strong>⚠️ 文字起こし失敗（録音データは保持中）</strong>
        <span>対象: <code>${escHTML(getPanelCaption(item.session.panelId))}</code> · ${escHTML(item.session.fieldLabel)} — ${escHTML(item.errorMessage)}</span>
      </div>
      <div class="voice-dock-actions">
        <button type="button" class="small primary" data-voice-retry="${escHTML(item.id)}">再試行</button>
        <button type="button" class="small quiet" data-voice-dismiss="${escHTML(item.id)}">破棄</button>
      </div>
    </div>
  `).join('');

  return `<div class="voice-dock-stack">${activeHTML}${failuresHTML}</div>`;
}

/**
 * 任意のテキスト入力欄 (<textarea> / <input>) に対して再利用可能な音声入力ボタンを後付けマウントする汎用ヘルパー。
 */
export function attachVoiceToTextInput({
  inputEl,
  buttonHostEl,
  controller,
  getTarget,
  fieldLabel = 'メモ'
}) {
  if (!inputEl || !buttonHostEl || !controller) return () => {};
  const renderBtn = voiceState => {
    const target = typeof getTarget === 'function' ? getTarget() : getTarget;
    if (!target?.panelId) {
      buttonHostEl.innerHTML = '';
      return;
    }
    buttonHostEl.innerHTML = voiceMicButtonHTML({
      panelId: target.panelId,
      panelSlot: target.panelSlot ?? null,
      targetType: target.targetType,
      targetId: target.targetId ?? '',
      fieldLabel,
      compact: true,
      voiceState
    });
  };
  const onClick = event => {
    const btn = event.target.closest('[data-voice-action]');
    if (!btn || btn.disabled) return;
    if (btn.dataset.voiceAction === 'stop') {
      controller.stopRecording();
    } else {
      const target = typeof getTarget === 'function' ? getTarget() : getTarget;
      if (target) controller.startRecording(target);
    }
  };
  buttonHostEl.addEventListener('click', onClick);
  renderBtn(controller.getState());
  return {
    sync: renderBtn,
    destroy: () => buttonHostEl.removeEventListener('click', onClick)
  };
}
