import { execFile } from 'node:child_process';
import { createHash, randomUUID } from 'node:crypto';
import { existsSync, readdirSync } from 'node:fs';
import { mkdir, readFile, rename, stat, writeFile } from 'node:fs/promises';
import { dirname, isAbsolute, join, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { promisify } from 'node:util';
import {
  collectPanelReferenceAssets,
  isSafeProjectRelativeImagePath
} from '../shared/reference-assets.mjs';

const execFileAsync = promisify(execFile);
const ROOT_DIR = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const MAX_REF_BYTES = 24 * 1024 * 1024;

export function detectImageFormat(bytes) {
  if (!Buffer.isBuffer(bytes) || bytes.length < 12) {
    throw new Error('画像ファイルが空または破損しています');
  }
  if (bytes.subarray(0, 8).equals(Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]))) {
    return { ext: '.png', mime: 'image/png' };
  }
  if (bytes[0] === 0xff && bytes[1] === 0xd8 && bytes[2] === 0xff) {
    return { ext: '.jpg', mime: 'image/jpeg' };
  }
  if (bytes.subarray(0, 4).toString('ascii') === 'RIFF' && bytes.subarray(8, 12).toString('ascii') === 'WEBP') {
    return { ext: '.webp', mime: 'image/webp' };
  }
  throw new Error('PNG / JPEG / WebP 形式の画像を選択してください');
}

export async function resolveProjectAssetPath(relPath, projectRoot) {
  if (!isSafeProjectRelativeImagePath(relPath)) {
    const err = new Error(`参照画像のパスが不正です: ${String(relPath ?? '')}`);
    err.code = 'INVALID_REFERENCE_PATH';
    throw err;
  }
  const root = resolve(projectRoot);
  const resolved = resolve(root, relPath);
  const rel = relative(root, resolved);
  if (!rel || rel.startsWith('..') || isAbsolute(rel)) {
    const err = new Error(`参照画像のパスがプロジェクト外を指しています: ${relPath}`);
    err.code = 'INVALID_REFERENCE_PATH';
    throw err;
  }
  let info;
  try {
    info = await stat(resolved);
  } catch (error) {
    if (error.code === 'ENOENT') {
      const err = new Error(`参照画像が見つかりません: ${relPath}`);
      err.code = 'MISSING_REFERENCE_ASSET';
      throw err;
    }
    throw error;
  }
  if (!info.isFile()) {
    const err = new Error(`参照画像のパスがファイルではありません: ${relPath}`);
    err.code = 'INVALID_REFERENCE_PATH';
    throw err;
  }
  return resolved;
}

export async function saveUploadedReferenceAsset(projectRoot, panelId, bytes, { refId } = {}) {
  if (!panelId || typeof panelId !== 'string' || !/^[a-zA-Z0-9_-]{1,80}$/.test(panelId)) {
    throw new Error('有効なコマIDが必要です');
  }
  if (!Buffer.isBuffer(bytes) || bytes.length === 0 || bytes.length > MAX_REF_BYTES) {
    throw new Error('参照画像は1バイト以上24MB以内にしてください');
  }
  const fmt = detectImageFormat(bytes);
  const sha256 = createHash('sha256').update(bytes).digest('hex');
  const id = (refId && /^[a-zA-Z0-9_-]{1,80}$/.test(refId))
    ? refId
    : `ref_${randomUUID().replace(/-/g, '').slice(0, 12)}`;
  const fileName = `${id}_${sha256.slice(0, 8)}${fmt.ext}`;
  const relPath = `master/references/${panelId}/${fileName}`;
  const fullPath = resolve(projectRoot, relPath);
  await mkdir(dirname(fullPath), { recursive: true });
  await writeFile(fullPath, bytes);
  return {
    id,
    path: relPath,
    sha256,
    mime: fmt.mime,
    url: `/api/reference-asset?path=${encodeURIComponent(relPath)}`
  };
}

export async function resolveAndHashPanelReferences(
  panel,
  projectRoot,
  { includeDisabled = false, targetScope = 'panel', characterId = null, layerId = null } = {}
) {
  const collected = collectPanelReferenceAssets(panel, { targetScope, characterId, layerId });
  const targets = includeDisabled ? collected.all : collected.enabled;
  const resolvedItems = [];
  const referenceHashes = {};

  for (const ref of targets) {
    const fullPath = await resolveProjectAssetPath(ref.path, projectRoot);
    const bytes = await readFile(fullPath);
    const sha256 = createHash('sha256').update(bytes).digest('hex');
    const item = {
      ...ref,
      resolved_path: fullPath,
      actual_sha256: sha256
    };
    resolvedItems.push(item);
    if (ref.enabled === true) {
      referenceHashes[ref.id] = sha256;
    }
  }

  const enabledResolved = resolvedItems.filter(item => item.enabled === true);
  return {
    all: resolvedItems,
    enabled: enabledResolved,
    regular: enabledResolved.filter(item => item.purpose !== 'control'),
    control: enabledResolved.filter(item => item.purpose === 'control'),
    reference_asset_ids: enabledResolved.map(item => item.id),
    reference_hashes: referenceHashes,
    previs_asset_ids: enabledResolved.filter(item => item.role === 'previs_all' || item.role === 'previs_char').map(item => item.id),
    sketch_asset_ids: enabledResolved.filter(item => item.role === 'sketch_layer').map(item => item.id),
    mask_asset_ids: (panel?.reference_assets ?? [])
      .filter(item => item && (item.role === 'mask' || (item.enabled && item.purpose === 'control')))
      .filter(item => !characterId || !item.character_id || item.character_id === characterId)
      .map(item => item.id)
  };
}

export function resolvePythonExecutable() {
  if (process.env.PYTHON) return process.env.PYTHON;
  if (process.platform === 'win32') {
    const bundled = process.env.USERPROFILE && join(process.env.USERPROFILE, '.cache/codex-runtimes/codex-primary-runtime/dependencies/python/python.exe');
    if (bundled && existsSync(bundled)) return bundled;
    const home = process.env.LOCALAPPDATA;
    const parent = home && join(home, 'Python');
    if (parent && existsSync(parent)) {
      for (const dir of readdirSync(parent).sort().reverse()) {
        const candidate = join(parent, dir, 'python.exe');
        if (existsSync(candidate)) return candidate;
      }
    }
    return 'python';
  }
  return 'python3';
}

function hasImageSignature(bytes) {
  if (!Buffer.isBuffer(bytes) || bytes.length < 12) return false;
  const isPng = bytes.subarray(0, 8).equals(Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]));
  const isJpg = bytes[0] === 0xff && bytes[1] === 0xd8 && bytes[2] === 0xff;
  const isWebp = bytes.subarray(0, 4).toString('ascii') === 'RIFF' && bytes.subarray(8, 12).toString('ascii') === 'WEBP';
  return isPng || isJpg || isWebp;
}

export async function buildPanelTraceProvenance(panel, projectRoot, { targetScope = 'panel', characterId = null, layerId = null, resolvedRefs } = {}) {
  const sceneRel = panel?.pose_control?.scene_file ?? null;
  let sourceCamera = null;
  if (sceneRel && projectRoot) {
    try {
      const fullScenePath = resolve(projectRoot, sceneRel);
      if (existsSync(fullScenePath)) {
        const sceneJson = JSON.parse(await readFile(fullScenePath, 'utf8'));
        sourceCamera = {
          frame: sceneJson?.frame ?? null,
          render_resolution: sceneJson?.render_resolution ?? null,
          ...(sceneJson?.camera ? {
            camera: {
              name: sceneJson.camera.name ?? null,
              focal_length: sceneJson.camera.focal_length ?? null,
              location: sceneJson.camera.location ?? null,
              rotation_euler: sceneJson.camera.rotation_euler ?? null
            }
          } : {})
        };
      }
    } catch {
      sourceCamera = null;
    }
  }
  const effectiveCharId = targetScope === 'character' ? (characterId ?? panel?.visual?.character ?? null) : null;
  return {
    target_scope: targetScope === 'character' ? 'character' : 'panel',
    target_character_id: effectiveCharId,
    target_layer_id: targetScope === 'character' ? (layerId ?? null) : null,
    source_pose_commit_id: panel?.pose_control?.commit_id ?? null,
    source_scene_file: sceneRel,
    source_camera: sourceCamera,
    previs_asset_ids: resolvedRefs?.previs_asset_ids ?? [],
    sketch_asset_ids: resolvedRefs?.sketch_asset_ids ?? [],
    mask_asset_ids: resolvedRefs?.mask_asset_ids ?? []
  };
}

export async function prepareI2IAttachmentsWithComposite(panel, resolvedRefs, workDir) {
  const regular = resolvedRefs?.regular ?? [];
  if (!regular.length || !workDir) return regular;
  const sketches = regular.filter(item => item.role === 'sketch_layer');
  if (!sketches.length) return regular;

  const previsList = (resolvedRefs?.all ?? []).filter(item => item.role === 'previs_char' || item.role === 'previs_all');
  const pythonBin = resolvePythonExecutable();
  const composites = [];
  for (const sketch of sketches) {
    const underlay = (sketch.underlay_ref_id && previsList.find(p => p.id === sketch.underlay_ref_id))
      || (sketch.character_id && previsList.find(p => p.role === 'previs_char' && p.character_id === sketch.character_id))
      || previsList.find(p => p.role === 'previs_all');
    if (!underlay?.resolved_path || !sketch.resolved_path) continue;
    try {
      const [uBytes, sBytes] = await Promise.all([readFile(underlay.resolved_path), readFile(sketch.resolved_path)]);
      if (!hasImageSignature(uBytes) || !hasImageSignature(sBytes)) continue;
      await mkdir(workDir, { recursive: true });
      const outPath = join(workDir, `_i2i_guide_${sketch.id}_${sketch.actual_sha256.slice(0, 8)}.png`);
      await execFileAsync(pythonBin, [
        '-m', 'builder.pose_previs', 'composite',
        '--underlay', underlay.resolved_path,
        '--sketch', sketch.resolved_path,
        '--out', outPath,
        '--underlay-opacity', '0.85'
      ], { cwd: ROOT_DIR, windowsHide: true });
      composites.push({
        id: `${sketch.id}_composite`,
        path: outPath,
        resolved_path: outPath,
        origin: 'sketch',
        purpose: sketch.purpose,
        role: 'merged_ref',
        character_id: sketch.character_id ?? underlay.character_id,
        actual_sha256: sketch.actual_sha256
      });
    } catch {
      // Keep original regular attachments if image decoding is unavailable
    }
  }
  return composites.length ? [...composites, ...regular] : regular;
}

export async function applyMaskCutoutWithPython({ candidatePath, maskPath, outPath, feather = 0 }) {
  const pythonBin = resolvePythonExecutable();
  await execFileAsync(pythonBin, [
    '-m', 'builder.pose_previs', 'mask-cutout',
    '--candidate', candidatePath,
    '--mask', maskPath,
    '--out', outPath,
    '--feather', String(feather)
  ], { cwd: ROOT_DIR, windowsHide: true });
  return outPath;
}

export async function validateMasterReferenceFiles(master, projectRoot) {
  for (const page of master?.pages ?? []) {
    for (const panel of page.panels ?? []) {
      await resolveAndHashPanelReferences(panel, projectRoot, { includeDisabled: true });
    }
  }
}

export function syncBlenderPoseReferences(panel, characters, panelId, commitId, stagingFiles, extra = {}) {
  if (!panel || !Array.isArray(characters) || !characters.length) return;
  panel.reference_assets ??= [];
  const now = new Date().toISOString();

  const upsertRef = (record) => {
    const existing = panel.reference_assets.find(item => item.id === record.id);
    if (existing) {
      Object.assign(existing, {
        path: record.path,
        origin: record.origin,
        ...(record.role ? { role: record.role } : {}),
        ...(record.scope ? { scope: record.scope } : {}),
        ...(record.character_id ? { character_id: record.character_id } : {}),
        ...(record.layer_id ? { layer_id: record.layer_id } : {}),
        ...(record.sha256 ? { sha256: record.sha256 } : {}),
        source_pose_commit_id: commitId
      });
    } else {
      panel.reference_assets.push({
        ...record,
        source_pose_commit_id: commitId,
        created_at: now
      });
    }
  };

  if (extra.compositePrevis) {
    const compName = extra.compositePrevis.split('/').pop();
    const compBuf = stagingFiles?.[compName];
    const compSha = compBuf ? createHash('sha256').update(compBuf).digest('hex') : undefined;
    upsertRef({
      id: 'blender_previs_all',
      path: `master/poses/${panelId}/${compName}`,
      origin: 'blender',
      purpose: 'composition',
      scope: 'panel',
      role: 'previs_all',
      label: '3D全体プリビズ',
      enabled: true,
      ...(compSha ? { sha256: compSha } : {})
    });
  }

  for (const char of characters) {
    const cid = char?.character_id;
    const poseFile = char?.assets?.pose;
    if (!cid || !poseFile) continue;
    const fileName = poseFile.split('/').pop();
    const relPath = `master/poses/${panelId}/${fileName}`;
    const rawBuf = stagingFiles?.[fileName];
    const sha256 = rawBuf ? createHash('sha256').update(rawBuf).digest('hex') : undefined;
    const refId = `blender_pose_${cid}`.replace(/[^a-zA-Z0-9_-]/g, '_').slice(0, 80);
    const layerId = `char_${cid}`;
    upsertRef({
      id: refId,
      path: relPath,
      origin: 'blender',
      purpose: 'pose',
      scope: 'character',
      role: 'previs_char',
      character_id: cid,
      layer_id: layerId,
      label: `3D人物 (${cid})`,
      enabled: true,
      ...(sha256 ? { sha256 } : {})
    });

    const maskFile = char?.assets?.mask;
    if (maskFile) {
      const maskName = maskFile.split('/').pop();
      const maskRel = `master/poses/${panelId}/${maskName}`;
      const maskBuf = stagingFiles?.[maskName];
      const maskSha = maskBuf ? createHash('sha256').update(maskBuf).digest('hex') : undefined;
      const maskRefId = `blender_mask_${cid}`.replace(/[^a-zA-Z0-9_-]/g, '_').slice(0, 80);
      upsertRef({
        id: maskRefId,
        path: maskRel,
        origin: 'blender',
        purpose: 'control',
        control_type: 'other',
        scope: 'character',
        role: 'mask',
        character_id: cid,
        layer_id: layerId,
        label: `遮蔽マスク (${cid})`,
        enabled: false,
        note: '人物別遮蔽済みマスク（ID分離由来・ControlNet未対応ルートでは無効のまま領域抽出に利用）',
        ...(maskSha ? { sha256: maskSha } : {})
      });
    }
  }
}

export async function readGenerationHistory(buildDir, panelId = null) {
  const historyFile = join(buildDir, 'generation_history.json');
  if (!existsSync(historyFile)) return [];
  const data = JSON.parse(await readFile(historyFile, 'utf8'));
  const list = Array.isArray(data) ? data : [];
  return panelId ? list.filter(item => item?.panel_id === panelId) : list;
}

export async function recordGenerationHistory(buildDir, entry) {
  const historyFile = join(buildDir, 'generation_history.json');
  await mkdir(buildDir, { recursive: true });
  let list = [];
  if (existsSync(historyFile)) {
    try {
      const parsed = JSON.parse(await readFile(historyFile, 'utf8'));
      if (Array.isArray(parsed)) list = parsed;
    } catch {
      list = [];
    }
  }
  const normalized = {
    panel_id: entry.panel_id,
    reference_asset_ids: Array.isArray(entry.reference_asset_ids) ? entry.reference_asset_ids : [],
    reference_hashes: entry.reference_hashes && typeof entry.reference_hashes === 'object' ? entry.reference_hashes : {},
    generation_adapter: entry.generation_adapter,
    generation_parameters: entry.generation_parameters && typeof entry.generation_parameters === 'object' ? entry.generation_parameters : {},
    output_asset_id: entry.output_asset_id ?? null,
    ...entry
  };
  list.push(normalized);
  const next = list.slice(-500);
  const tmp = `${historyFile}.${randomUUID()}.tmp`;
  await writeFile(tmp, JSON.stringify(next, null, 2), 'utf8');
  await rename(tmp, historyFile);
  return normalized;
}
