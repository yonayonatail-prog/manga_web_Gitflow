import { spawn } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { existsSync } from 'node:fs';
import { mkdir, readdir, readFile, writeFile } from 'node:fs/promises';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createPanelPrompt } from '../public/guides.mjs';
import {
  buildPanelTraceProvenance,
  detectImageFormat,
  prepareI2IAttachmentsWithComposite,
  recordGenerationHistory,
  resolveAndHashPanelReferences
} from './reference-assets.mjs';

const ROOT_DIR = resolve(dirname(fileURLToPath(import.meta.url)), '..');

export function buildQwenEditInput(master, page, panel, resolvedRefs, parameters = {}) {
  if (resolvedRefs.control.length > 0) {
    const types = [...new Set(resolvedRefs.control.map(c => c.control_type || 'other'))].join(', ');
    const err = new Error(`Qwen-Image-Edit アダプターは Canny / Depth 等の制御画像 (${types}) に非対応です。`);
    err.code = 'UNSUPPORTED_CONTROL_TYPE';
    throw err;
  }
  if (resolvedRefs.regular.length === 0) {
    const err = new Error('Qwen-Image-Edit アダプターは I2I 専用のため、1枚以上の有効な参照画像が必要です。');
    err.code = 'REFERENCE_REQUIRED';
    throw err;
  }
  const targetOptions = {
    targetScope: parameters.target_scope === 'character' ? 'character' : 'panel',
    characterId: parameters.target_character_id ?? null,
    layerId: parameters.target_layer_id ?? null
  };
  const prompt = createPanelPrompt(master, page, panel, parameters.prompt_format ?? 'gemini', targetOptions);
  const negativePrompt = parameters.negative_prompt ?? 'color, photorealistic, 3d render, extra people, text, speech balloons, blurry, low quality';
  const seed = Number.isInteger(parameters.seed) ? parameters.seed : (panel.visual?.seed ?? 3829102);
  const steps = Number.isInteger(parameters.num_inference_steps) ? parameters.num_inference_steps : 30;
  const trueCfgScale = Number.isFinite(Number(parameters.true_cfg_scale)) ? Number(parameters.true_cfg_scale) : 4.0;

  return {
    prompt,
    negative_prompt: negativePrompt,
    seed,
    num_inference_steps: steps,
    true_cfg_scale: trueCfgScale,
    attachments: resolvedRefs.regular,
    reference_asset_ids: resolvedRefs.reference_asset_ids,
    reference_hashes: resolvedRefs.reference_hashes,
    generation_parameters: {
      seed,
      model: 'Qwen/Qwen-Image-Edit-2511',
      num_inference_steps: steps,
      true_cfg_scale: trueCfgScale,
      width: panel.visual?.width ?? 768,
      height: panel.visual?.height ?? 1024
    }
  };
}

export async function buildQwenEditPayload(master, page, panel, resolvedRefs, parameters = {}, workDir = null) {
  const inputSpec = buildQwenEditInput(master, page, panel, resolvedRefs, parameters);
  const attachments = await prepareI2IAttachmentsWithComposite(panel, resolvedRefs, workDir);
  const dataUris = [];
  const rawB64s = [];

  for (const item of attachments) {
    const bytes = await readFile(item.resolved_path);
    const fmt = detectImageFormat(bytes);
    const b64 = bytes.toString('base64');
    rawB64s.push(b64);
    dataUris.push(`data:${fmt.mime};base64,${b64}`);
  }

  const payload = {
    input: {
      prompt: inputSpec.prompt,
      negative_prompt: inputSpec.negative_prompt,
      image: dataUris[0],
      images: dataUris,
      num_inference_steps: inputSpec.num_inference_steps,
      true_cfg_scale: inputSpec.true_cfg_scale,
      seed: inputSpec.seed,
      format: 'PNG',
      openai_route: '/v1/images/edits',
      openai_input: {
        prompt: inputSpec.prompt,
        image_b64: rawB64s[0],
        ...(rawB64s[1] ? { ref_image_b64: rawB64s[1] } : {}),
        response_format: 'b64_json'
      }
    }
  };

  return { ...inputSpec, payload };
}

export async function executeQwenEditAdapter({
  master,
  page,
  panel,
  resolvedRefs,
  settings = {},
  buildDir,
  parameters = {},
  fetchImpl = fetch
}) {
  const candDir = join(buildDir, 'candidates', panel.id);
  const built = await buildQwenEditPayload(master, page, panel, resolvedRefs, parameters, candDir);
  const qwenCfg = settings.qwen_edit ?? {};
  const endpointId = parameters.endpoint_id ?? qwenCfg.endpoint_id ?? process.env.RUNPOD_ENDPOINT_ID;
  const apiBase = parameters.api_base ?? qwenCfg.api_base ?? (endpointId ? `https://api.runpod.ai/v2/${endpointId}` : null);
  if (!apiBase) {
    throw new Error('Qwen-Image-Edit の接続先設定（settings.qwen_edit.endpoint_id または api_base）がありません');
  }
  const keyEnv = qwenCfg.key_env ?? 'RUNPOD_API_KEY';
  const apiKey = parameters.api_key ?? process.env[keyEnv];
  const parsedBase = new URL(apiBase);
  const isLocal = ['127.0.0.1', 'localhost', '::1'].includes(parsedBase.hostname.replace(/^\[|\]$/g, '').toLowerCase());
  if (!isLocal && !apiKey) {
    throw new Error(`環境変数 ${keyEnv} が設定されていません（APIキーはソースJSONへ保存できません）`);
  }

  const headers = { 'Content-Type': 'application/json', ...(apiKey ? { Authorization: `Bearer ${apiKey}` } : {}) };
  const baseTrimmed = apiBase.replace(/\/+$/, '');
  const resp = await fetchImpl(`${baseTrimmed}/runsync`, {
    method: 'POST',
    headers,
    body: JSON.stringify(built.payload)
  });
  if (!resp.ok) {
    throw new Error(`Qwen-Image-Edit API エラー (${resp.status}): ${(await resp.text()).slice(0, 500)}`);
  }
  let data = await resp.json();
  const jobId = data.id;
  let polls = 0;
  while ((data.status === 'IN_QUEUE' || data.status === 'IN_PROGRESS') && polls < 120) {
    polls++;
    await new Promise(resolve => setTimeout(resolve, parameters.poll_interval_ms ?? 2000));
    const statusResp = await fetchImpl(`${baseTrimmed}/status/${jobId}`, { headers });
    if (statusResp.ok) data = await statusResp.json();
  }
  if (data.status && data.status !== 'COMPLETED') {
    throw new Error(`Qwen-Image-Edit 実行が失敗しました: ${data.error || data.status}`);
  }

  const out = data.output ?? data;
  const b64Raw = typeof out === 'string' && out.startsWith('data:image')
    ? out
    : (out?.image_base64 ?? out?.data?.[0]?.b64_json ?? out?.result);
  if (!b64Raw || typeof b64Raw !== 'string') {
    throw new Error('Qwen-Image-Edit レスポンスに画像データが含まれていません');
  }

  const cleanB64 = b64Raw.replace(/^data:image\/\w+;base64,/, '');
  const imgBuf = Buffer.from(cleanB64, 'base64');
  const fmt = detectImageFormat(imgBuf);

  const candidateId = `cand_${panel.id}_${Date.now()}_${randomUUID().slice(0, 8)}`;
  await mkdir(candDir, { recursive: true });
  const fileName = `${candidateId}${fmt.ext}`;
  const fullPath = join(candDir, fileName);
  await writeFile(fullPath, imgBuf);

  const traceProvenance = parameters._traceProvenance ?? {};
  const entry = {
    candidate_id: candidateId,
    panel_id: panel.id,
    reference_asset_ids: built.reference_asset_ids,
    reference_hashes: built.reference_hashes,
    generation_adapter: 'qwen_edit',
    generation_parameters: built.generation_parameters,
    output_asset_id: candidateId,
    output_file: `/candidates/${panel.id}/${fileName}`,
    prompt: built.prompt,
    ...traceProvenance,
    status: 'success',
    adopted: false,
    created_at: new Date().toISOString()
  };
  await recordGenerationHistory(buildDir, entry);
  return { ...entry, file_path: fullPath };
}

export function buildGeminiInput(master, page, panel, resolvedRefs, parameters = {}) {
  if (resolvedRefs.control.length > 0) {
    const types = [...new Set(resolvedRefs.control.map(c => c.control_type || 'other'))].join(', ');
    const err = new Error(`Gemini Web UI アダプターは Canny / Depth 等の制御画像 (${types}) に非対応です。`);
    err.code = 'UNSUPPORTED_CONTROL_TYPE';
    throw err;
  }
  const targetOptions = {
    targetScope: parameters.target_scope === 'character' ? 'character' : 'panel',
    characterId: parameters.target_character_id ?? null,
    layerId: parameters.target_layer_id ?? null
  };
  const prompt = createPanelPrompt(master, page, panel, 'gemini', targetOptions);
  return {
    prompt,
    attachments: resolvedRefs.regular.map(item => ({
      id: item.id,
      path: item.path,
      resolved_path: item.resolved_path,
      origin: item.origin,
      purpose: item.purpose,
      sha256: item.actual_sha256
    })),
    reference_asset_ids: resolvedRefs.reference_asset_ids,
    reference_hashes: resolvedRefs.reference_hashes,
    generation_parameters: {
      model: 'gemini-web-ui',
      width: panel.visual?.width ?? 768,
      height: panel.visual?.height ?? 1024,
      cdp_port: Number(parameters.cdp_port ?? 9222)
    }
  };
}

export async function executeGeminiAdapter({
  master,
  page,
  panel,
  resolvedRefs,
  buildDir,
  projectRoot,
  masterPath,
  parameters = {},
  geminiRunner = null
}) {
  const candDir = join(buildDir, 'candidates', panel.id);
  const built = buildGeminiInput(master, page, panel, resolvedRefs, parameters);
  const preparedAttachments = await prepareI2IAttachmentsWithComposite(panel, resolvedRefs, candDir);
  built.attachments = preparedAttachments.map(item => ({
    id: item.id,
    path: item.path,
    resolved_path: item.resolved_path,
    origin: item.origin,
    purpose: item.purpose,
    ...(item.role ? { role: item.role } : {}),
    sha256: item.actual_sha256
  }));
  let outputBuffer;
  if (typeof geminiRunner === 'function') {
    const res = await geminiRunner(built);
    if (Buffer.isBuffer(res)) outputBuffer = res;
    else if (res?.filePath && existsSync(res.filePath)) outputBuffer = await readFile(res.filePath);
    else if (res?.buffer) outputBuffer = res.buffer;
    else throw new Error('Gemini ランナーが有効な画像を返しませんでした');
  } else {
    const port = Number(parameters.cdp_port ?? 9222);
    let tabs;
    try {
      const resp = await fetch(`http://127.0.0.1:${port}/json/list`, { signal: AbortSignal.timeout(2500) });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      tabs = await resp.json();
    } catch (error) {
      throw new Error(`Gemini Web UI (Chrome CDP ポート ${port}) に接続できません（mock へのフォールバックはしません）: ${error.message}`);
    }
    const geminiTab = Array.isArray(tabs) && tabs.find(t => t.type === 'page' && /gemini\.google\.com/.test(t.url || ''));
    if (!geminiTab) {
      throw new Error(`Chrome CDP ポート ${port} に gemini.google.com のタブが開かれていません。先に Gemini を開いてログインしてください。`);
    }
    const workDir = join(buildDir, 'candidates', panel.id, '_gemini_tmp_' + randomUUID().slice(0, 8));
    await mkdir(workDir, { recursive: true });
    const scriptPath = join(ROOT_DIR, 'skills/manga-gemini-generate/tools/gemini_gen.mjs');
    const sourceFile = masterPath ?? join(projectRoot, 'master/script.json');
    const childResult = await new Promise(resolveRun => {
      const child = spawn(
        process.execPath,
        [
          scriptPath,
          '--master', sourceFile,
          '--out', workDir,
          '--port', String(port),
          '--only', panel.id,
          '--project-root', projectRoot,
          ...(parameters.target_scope === 'character' ? ['--target-scope', 'character'] : []),
          ...(parameters.target_character_id ? ['--character-id', String(parameters.target_character_id)] : []),
          ...(parameters.target_layer_id ? ['--layer-id', String(parameters.target_layer_id)] : []),
          '--force'
        ],
        { cwd: ROOT_DIR, windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'] }
      );
      let stdout = '', stderr = '';
      child.stdout.on('data', b => { stdout += b; });
      child.stderr.on('data', b => { stderr += b; });
      child.on('error', err => resolveRun({ code: 1, stdout, stderr: err.message }));
      child.on('close', code => resolveRun({ code, stdout, stderr }));
    });
    if (childResult.code !== 0) {
      throw new Error(`Gemini CDP 実行エラー: ${(childResult.stderr || childResult.stdout).slice(0, 500)}`);
    }
    const files = await readdir(workDir);
    const produced = files.find(name => name.startsWith(panel.id + '.') && /\.(png|jpe?g|webp)$/i.test(name));
    if (!produced) {
      throw new Error(`Gemini Web UI 生成出力が見つかりませんでした (${panel.id})`);
    }
    outputBuffer = await readFile(join(workDir, produced));
  }

  const fmt = detectImageFormat(outputBuffer);
  const candidateId = `cand_${panel.id}_${Date.now()}_${randomUUID().slice(0, 8)}`;
  await mkdir(candDir, { recursive: true });
  const fileName = `${candidateId}${fmt.ext}`;
  const fullPath = join(candDir, fileName);
  await writeFile(fullPath, outputBuffer);

  const traceProvenance = parameters._traceProvenance ?? {};
  const entry = {
    candidate_id: candidateId,
    panel_id: panel.id,
    reference_asset_ids: built.reference_asset_ids,
    reference_hashes: built.reference_hashes,
    generation_adapter: built.attachments.length > 0 ? 'gemini_i2i' : 'gemini',
    generation_parameters: built.generation_parameters,
    output_asset_id: candidateId,
    output_file: `/candidates/${panel.id}/${fileName}`,
    prompt: built.prompt,
    ...traceProvenance,
    status: 'success',
    adopted: false,
    created_at: new Date().toISOString()
  };
  await recordGenerationHistory(buildDir, entry);
  return { ...entry, file_path: fullPath };
}

export async function generatePanelWithAdapter({
  adapter,
  master,
  page,
  panel,
  settings,
  buildDir,
  projectRoot,
  masterPath,
  parameters = {},
  runPythonCandidate,
  fetchImpl = fetch,
  geminiRunner = null
}) {
  if (panel.no_figures) {
    throw new Error(`no_figures コマは人物生成の対象外です: ${panel.id}`);
  }
  const targetScope = parameters.target_scope === 'character' ? 'character' : 'panel';
  const layerId = targetScope === 'character' ? (parameters.target_layer_id ?? null) : null;
  const matchedLayer = layerId ? (panel.layers ?? []).find(l => l.id === layerId) : null;
  const characterId = targetScope === 'character'
    ? (parameters.target_character_id ?? matchedLayer?.character_id ?? panel.visual?.character ?? null)
    : null;

  const resolvedRefs = await resolveAndHashPanelReferences(panel, projectRoot, {
    targetScope,
    characterId,
    layerId
  });
  const traceProvenance = await buildPanelTraceProvenance(panel, projectRoot, {
    targetScope,
    characterId,
    layerId,
    resolvedRefs
  });
  const enrichedParameters = {
    ...parameters,
    target_scope: targetScope,
    target_character_id: characterId,
    target_layer_id: layerId,
    _traceProvenance: traceProvenance
  };
  const selectedAdapter = !adapter || adapter === 'auto' ? (settings?.mode ?? 'mock') : adapter;

  if (selectedAdapter === 'mock' || selectedAdapter === 'comfy') {
    if (typeof runPythonCandidate !== 'function') {
      throw new Error('Python 候補生成ランナーが未設定です');
    }
    return runPythonCandidate({
      adapter: selectedAdapter,
      panelId: panel.id,
      targetScope,
      characterId,
      layerId
    });
  }
  if (selectedAdapter === 'qwen_edit') {
    return executeQwenEditAdapter({
      master,
      page,
      panel,
      resolvedRefs,
      settings,
      buildDir,
      parameters: enrichedParameters,
      fetchImpl
    });
  }
  if (selectedAdapter === 'gemini') {
    return executeGeminiAdapter({
      master,
      page,
      panel,
      resolvedRefs,
      buildDir,
      projectRoot,
      masterPath,
      parameters: enrichedParameters,
      geminiRunner
    });
  }
  if (resolvedRefs.enabled.length > 0) {
    throw new Error(`選択されたアダプター "${selectedAdapter}" は参照画像 (I2I) に非対応です`);
  }
  throw new Error(`未知の生成アダプターです: ${selectedAdapter}`);
}
