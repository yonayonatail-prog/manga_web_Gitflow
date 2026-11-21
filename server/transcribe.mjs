import { readFileSync, existsSync } from 'node:fs';
import { basename } from 'node:path';

export const DEFAULT_WHISPER_ENDPOINT = 'https://api.openai.com/v1/audio/transcriptions';
export const DEFAULT_WHISPER_MODEL = 'whisper-1';
export const MAX_AUDIO_BYTES = 25 * 1024 * 1024;

const ALLOWED_EXTS = new Set(['webm', 'ogg', 'wav', 'm4a', 'mp3', 'mp4', 'mpeg', 'mpga', 'flac', 'oga']);

export function loadEnvFiles(envPaths = []) {
  const loadedKeys = [];
  for (const filePath of envPaths) {
    if (!filePath || !existsSync(filePath)) continue;
    let raw = '';
    try {
      raw = readFileSync(filePath, 'utf8');
    } catch {
      continue;
    }
    for (const rawLine of raw.split(/\r?\n/)) {
      const line = rawLine.trim();
      if (!line || line.startsWith('#')) continue;
      const cleaned = line.startsWith('export ') ? line.slice(7).trim() : line;
      const eq = cleaned.indexOf('=');
      if (eq <= 0) continue;
      const key = cleaned.slice(0, eq).trim();
      if (!/^[A-Za-z_][A-Za-z0-9_]*$/.test(key)) continue;
      if (process.env[key] !== undefined && process.env[key] !== '') continue;
      let val = cleaned.slice(eq + 1).trim();
      if ((val.startsWith('"') && val.endsWith('"')) || (val.startsWith("'") && val.endsWith("'"))) {
        val = val.slice(1, -1);
      } else {
        const commentIdx = val.indexOf(' #');
        if (commentIdx >= 0) val = val.slice(0, commentIdx).trim();
      }
      process.env[key] = val;
      loadedKeys.push(key);
    }
  }
  return loadedKeys;
}

export function cleanMimeType(rawMime) {
  const base = String(rawMime ?? '').split(';')[0].trim().toLowerCase();
  if (!base || base === 'application/octet-stream') return 'audio/webm';
  return base;
}

export function extensionForAudio(mimeType, filename = '') {
  const extFromName = String(filename ?? '').includes('.')
    ? basename(String(filename)).split('.').pop().toLowerCase()
    : '';
  if (ALLOWED_EXTS.has(extFromName)) return extFromName;
  const mime = cleanMimeType(mimeType);
  if (mime === 'audio/wav' || mime === 'audio/wave' || mime === 'audio/x-wav') return 'wav';
  if (mime === 'audio/ogg' || mime === 'application/ogg') return 'ogg';
  if (mime === 'audio/mp4' || mime === 'audio/m4a' || mime === 'audio/x-m4a') return 'm4a';
  if (mime === 'audio/mpeg' || mime === 'audio/mp3') return 'mp3';
  if (mime === 'audio/flac') return 'flac';
  return 'webm';
}

export function resolveWhisperEndpoint(rawEndpoint) {
  const candidate = String(rawEndpoint || process.env.MANGA_WHISPER_API_URL || DEFAULT_WHISPER_ENDPOINT).trim();
  let url;
  try {
    url = new URL(candidate);
  } catch {
    const err = new Error('文字起こしAPIエンドポイントURLが不正です');
    err.statusCode = 500;
    throw err;
  }
  const host = url.hostname.replace(/^\[|\]$/g, '').toLowerCase();
  const isLocal = ['127.0.0.1', 'localhost', '::1'].includes(host);
  if (url.protocol !== 'https:' && !(url.protocol === 'http:' && isLocal)) {
    const err = new Error('文字起こしAPIエンドポイントはHTTPS（またはローカルHTTP）のみ許可されます');
    err.statusCode = 500;
    throw err;
  }
  return url.toString();
}

export function resolveWhisperConfig() {
  const apiKey = String(process.env.OPENAI_API_KEY ?? '').trim();
  const model = String(process.env.OPENAI_WHISPER_MODEL || DEFAULT_WHISPER_MODEL).trim() || DEFAULT_WHISPER_MODEL;
  const endpoint = resolveWhisperEndpoint(process.env.MANGA_WHISPER_API_URL || DEFAULT_WHISPER_ENDPOINT);
  return {
    configured: Boolean(apiKey),
    provider: 'openai-whisper',
    model,
    endpoint
  };
}

export async function transcribeAudio({
  audioBytes,
  mimeType = 'audio/webm',
  filename = '',
  language = 'ja',
  panelId = null,
  apiKey = process.env.OPENAI_API_KEY,
  endpoint = process.env.MANGA_WHISPER_API_URL || DEFAULT_WHISPER_ENDPOINT,
  model = process.env.OPENAI_WHISPER_MODEL || DEFAULT_WHISPER_MODEL,
  fetchImpl = fetch,
  timeoutMs = 60000,
  sanitize = text => String(text ?? '')
} = {}) {
  const resolvedKey = String(apiKey ?? '').trim();
  if (!resolvedKey) {
    const err = new Error('サーバーの環境変数 OPENAI_API_KEY が未設定のため音声文字起こしを実行できません（編集内容と録音データは保持されています）');
    err.statusCode = 503;
    throw err;
  }

  if (panelId !== null && panelId !== undefined && panelId !== '') {
    if (typeof panelId !== 'string' || !/^[a-zA-Z0-9_-]{1,80}$/.test(panelId)) {
      const err = new Error('panel_id が不正です');
      err.statusCode = 400;
      throw err;
    }
  }

  const buffer = Buffer.isBuffer(audioBytes) ? audioBytes : Buffer.from(audioBytes ?? []);
  if (!buffer.length) {
    const err = new Error('音声データが空です');
    err.statusCode = 400;
    throw err;
  }
  if (buffer.length > MAX_AUDIO_BYTES) {
    const err = new Error('音声データは25MB以内にしてください');
    err.statusCode = 413;
    throw err;
  }

  const targetUrl = resolveWhisperEndpoint(endpoint);
  const resolvedModel = String(model || DEFAULT_WHISPER_MODEL).trim() || DEFAULT_WHISPER_MODEL;
  const resolvedLang = String(language || 'ja').trim() || 'ja';
  const safeMime = cleanMimeType(mimeType);
  const ext = extensionForAudio(safeMime, filename);
  const safeName = `voice_note.${ext}`;

  const form = new FormData();
  form.append('file', new Blob([buffer], { type: safeMime }), safeName);
  form.append('model', resolvedModel);
  form.append('language', resolvedLang);
  form.append('response_format', 'json');

  let response;
  try {
    response = await fetchImpl(targetUrl, {
      method: 'POST',
      headers: {
        Authorization: `Bearer ${resolvedKey}`
      },
      body: form,
      signal: AbortSignal.timeout(timeoutMs)
    });
  } catch (networkError) {
    const err = new Error(`Whisper API への接続に失敗しました: ${sanitize(networkError?.message || 'network error')}`);
    err.statusCode = 502;
    throw err;
  }

  const rawText = await response.text();
  let parsed = null;
  try {
    parsed = rawText ? JSON.parse(rawText) : null;
  } catch {
    parsed = null;
  }

  if (!response.ok) {
    const upstreamMsg = parsed?.error?.message || parsed?.error || rawText || `HTTP ${response.status}`;
    const err = new Error(`Whisper API エラー (${response.status}): ${sanitize(upstreamMsg, 400)}`);
    err.statusCode = response.status === 401 || response.status === 403 || response.status === 429 ? response.status : 502;
    throw err;
  }

  const text = typeof parsed?.text === 'string' ? parsed.text : (typeof parsed === 'string' ? parsed : rawText);
  return {
    text: String(text ?? '').trim(),
    language: resolvedLang,
    model: resolvedModel,
    panel_id: panelId || null
  };
}
