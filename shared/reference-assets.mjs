export const REFERENCE_ORIGINS = ['sketch', 'blender', 'image'];
export const REFERENCE_PURPOSES = ['composition', 'pose', 'style', 'control'];
export const CONTROL_TYPES = ['canny', 'depth', 'openpose', 'lineart', 'other'];
export const REFERENCE_SCOPES = ['panel', 'character'];
export const REFERENCE_ROLES = ['previs_all', 'previs_char', 'mask', 'sketch_layer', 'merged_ref', 'general'];

export const REFERENCE_ORIGIN_LABELS = {
  sketch: '手描きラフ',
  blender: '3Dプリビズ',
  image: '既存画像'
};

export const REFERENCE_PURPOSE_LABELS = {
  composition: '構図・カメラアングル',
  pose: '人物のポーズ',
  style: '作画スタイル',
  control: '制御画像 (Canny/Depth等)'
};

export const REFERENCE_SCOPE_LABELS = {
  panel: 'コマ全体',
  character: '人物別'
};

export const REFERENCE_ROLE_LABELS = {
  previs_all: '全体3Dプリビズ',
  previs_char: '人物別3Dレイヤー',
  mask: '人物マスク',
  sketch_layer: '手描きラフ層',
  merged_ref: '合成リファレンス',
  general: '一般参照'
};

export const CONTROL_TYPE_LABELS = {
  canny: 'Canny',
  depth: 'Depth',
  openpose: 'OpenPose',
  lineart: '線画',
  other: 'その他'
};

const ID_RE = /^[a-zA-Z0-9_-]{1,80}$/;
const SHA256_RE = /^[a-f0-9]{64}$/;
const IMAGE_EXT_RE = /\.(png|jpe?g|webp)$/i;
const FORBIDDEN_TOP_DIRS = new Set(['.git', '.manga', 'node_modules', 'build']);

export function isSafeProjectRelativeImagePath(value) {
  if (typeof value !== 'string' || !value || value.length > 500) return false;
  if (value.includes('\0') || value.includes('\\') || value.startsWith('/')) return false;
  if (/^[a-zA-Z]:/.test(value) || /^[a-zA-Z][a-zA-Z0-9+.-]*:/.test(value)) return false;
  if (!IMAGE_EXT_RE.test(value)) return false;
  const parts = value.split('/');
  if (parts.some(part => !part || part === '.' || part === '..')) return false;
  const top = parts[0];
  if (FORBIDDEN_TOP_DIRS.has(top) || top.startsWith('.')) return false;
  return true;
}

export function validatePanelReferenceAssets(panel, required = (ok, msg) => { if (!ok) throw new Error(msg); }) {
  if (panel?.reference_assets === undefined) return;
  required(
    Array.isArray(panel.reference_assets) && panel.reference_assets.length <= 50,
    'reference_assets は50件以内の配列にしてください'
  );
  const seenIds = new Set();
  for (const ref of panel.reference_assets) {
    required(ref && typeof ref === 'object' && !Array.isArray(ref), '参照アセットはオブジェクトで指定してください');
    required(typeof ref.id === 'string' && ID_RE.test(ref.id), '参照アセットの id は英数字・_・-の1〜80文字にしてください');
    required(!seenIds.has(ref.id), `コマ内で参照アセット id が重複しています: ${ref.id}`);
    seenIds.add(ref.id);
    required(isSafeProjectRelativeImagePath(ref.path), `参照アセットの path はプロジェクト内の安全な画像相対パスを指定してください: ${ref.path}`);
    required(REFERENCE_ORIGINS.includes(ref.origin), `参照アセットの origin が不正です: ${ref.origin}`);
    required(REFERENCE_PURPOSES.includes(ref.purpose), `参照アセットの purpose が不正です: ${ref.purpose}`);
    required(typeof ref.enabled === 'boolean', '参照アセットの enabled は boolean で指定してください');
    if (ref.control_type !== undefined) {
      required(ref.purpose === 'control', 'control_type は purpose が "control" の場合のみ指定できます');
      required(CONTROL_TYPES.includes(ref.control_type), `参照アセットの control_type が不正です: ${ref.control_type}`);
    }
    if (ref.sha256 !== undefined) {
      required(typeof ref.sha256 === 'string' && SHA256_RE.test(ref.sha256), '参照アセットの sha256 が不正です');
    }
    if (ref.note !== undefined) {
      required(typeof ref.note === 'string' && ref.note.length <= 500, '参照アセットの note は500文字以内の文字列にしてください');
    }
    if (ref.source_pose_commit_id !== undefined) {
      required(typeof ref.source_pose_commit_id === 'string' && ID_RE.test(ref.source_pose_commit_id), 'source_pose_commit_id が不正です');
    }
    if (ref.created_at !== undefined) {
      required(typeof ref.created_at === 'string' && ref.created_at.length <= 64, 'created_at が不正です');
    }
    if (ref.scope !== undefined) {
      required(REFERENCE_SCOPES.includes(ref.scope), `参照アセットの scope が不正です: ${ref.scope}`);
    }
    if (ref.role !== undefined) {
      required(REFERENCE_ROLES.includes(ref.role), `参照アセットの role が不正です: ${ref.role}`);
    }
    if (ref.character_id !== undefined) {
      required(typeof ref.character_id === 'string' && ID_RE.test(ref.character_id), `参照アセットの character_id が不正です: ${ref.character_id}`);
    }
    if (ref.layer_id !== undefined) {
      required(typeof ref.layer_id === 'string' && ID_RE.test(ref.layer_id), `参照アセットの layer_id が不正です: ${ref.layer_id}`);
    }
    if (ref.underlay_ref_id !== undefined) {
      required(typeof ref.underlay_ref_id === 'string' && ID_RE.test(ref.underlay_ref_id), `参照アセットの underlay_ref_id が不正です: ${ref.underlay_ref_id}`);
    }
    if (ref.label !== undefined) {
      required(typeof ref.label === 'string' && ref.label.length <= 160, '参照アセットの label は160文字以内の文字列にしてください');
    }
  }
}

export function matchesReferenceTarget(ref, { targetScope = 'panel', characterId = null, layerId = null } = {}) {
  if (!ref) return false;
  if (targetScope !== 'character' || (!characterId && !layerId)) return true;
  if (ref.scope === 'character') {
    if (layerId && ref.layer_id) return ref.layer_id === layerId;
    if (characterId && ref.character_id) return ref.character_id === characterId;
    return false;
  }
  if (ref.role === 'previs_all') return true;
  return ref.scope !== 'character' && !ref.character_id && !ref.layer_id;
}

export function collectPanelReferenceAssets(panel, options = {}) {
  const all = Array.isArray(panel?.reference_assets) ? panel.reference_assets : [];
  const enabledAll = all.filter(item => item && item.enabled === true);
  const disabledAll = all.filter(item => item && item.enabled !== true);
  const hasFilter = options?.targetScope === 'character' && (options.characterId || options.layerId);
  const enabled = hasFilter ? enabledAll.filter(item => matchesReferenceTarget(item, options)) : enabledAll;
  const disabled = hasFilter ? disabledAll.filter(item => matchesReferenceTarget(item, options)) : disabledAll;
  const regular = enabled.filter(item => item.purpose !== 'control');
  const control = enabled.filter(item => item.purpose === 'control');
  return {
    all,
    enabledAll,
    enabled,
    disabled,
    regular,
    control,
    previsAll: enabledAll.filter(item => item.role === 'previs_all'),
    previsChars: enabledAll.filter(item => item.role === 'previs_char'),
    sketches: enabledAll.filter(item => item.role === 'sketch_layer'),
    masks: all.filter(item => item && (item.role === 'mask' || item.control_type === 'other')),
    assetIds: enabled.map(item => item.id),
    regularIds: regular.map(item => item.id),
    controlIds: control.map(item => item.id)
  };
}

export function stageReferenceMetadata(panel, { includePathAndHash = false } = {}) {
  const { enabled } = collectPanelReferenceAssets(panel);
  if (!enabled.length) return undefined;
  return enabled.map(ref => ({
    id: ref.id,
    origin: ref.origin,
    purpose: ref.purpose,
    ...(ref.control_type ? { control_type: ref.control_type } : {}),
    ...(ref.scope ? { scope: ref.scope } : {}),
    ...(ref.role ? { role: ref.role } : {}),
    ...(ref.character_id ? { character_id: ref.character_id } : {}),
    ...(ref.layer_id ? { layer_id: ref.layer_id } : {}),
    ...(ref.underlay_ref_id ? { underlay_ref_id: ref.underlay_ref_id } : {}),
    ...(includePathAndHash ? { path: ref.path, ...(ref.sha256 ? { sha256: ref.sha256 } : {}) } : {})
  }));
}

export function buildReferencePromptGuidance(panel, options = {}) {
  const { regular } = collectPanelReferenceAssets(panel, options);
  if (!regular.length) return '';
  const purposeInstruction = {
    composition: '構図・カメラアングル・画面内の配置バランスをこの画像に合わせてください',
    pose: '人物の姿勢・手足の動き・体の向きをこの画像に合わせてください',
    style: '線のタッチ・トーンの密度・作画の雰囲気をこの画像に合わせてください'
  };
  const lines = ['【添付リファレンス画像（I2I参照）】'];
  let hasBlenderRef = false;
  regular.forEach((ref, index) => {
    if (ref.origin === 'blender') hasBlenderRef = true;
    const fileName = String(ref.path ?? '').split('/').pop() || ref.id;
    const originLabel = REFERENCE_ORIGIN_LABELS[ref.origin] ?? ref.origin;
    const purposeLabel = REFERENCE_PURPOSE_LABELS[ref.purpose] ?? ref.purpose;
    const roleLabel = ref.role ? ` / 種別: ${REFERENCE_ROLE_LABELS[ref.role] ?? ref.role}` : '';
    const charLabel = ref.character_id ? ` / 対象人物: ${ref.character_id}` : '';
    const guide = purposeInstruction[ref.purpose] ?? '内容を参照してください';
    const note = ref.note ? `（メモ: ${ref.note}）` : '';
    lines.push(`${index + 1}. [${purposeLabel} / 出自: ${originLabel}${roleLabel}${charLabel}] ${fileName} — ${guide}${note}`);
  });
  if (hasBlenderRef) {
    lines.push('※3Dプリビズの人物別カラー（識別色）は位置・重なり・遮蔽関係を示す目印です。色情報を最終作画へそのまま塗らず、モノクロ漫画原稿のペン入れとスクリーントーンで仕上げてください。');
  }
  return lines.join('\n');
}

export function mergeCompositePreviewLayers(panel, { includeAdopted = true, assetUrlResolver = p => p, refUrlResolver = p => `/api/reference-asset?path=${encodeURIComponent(p)}` } = {}) {
  const layersOut = [];
  const enabledRefs = (panel?.reference_assets ?? []).filter(r => r && r.enabled === true);
  const panelLayers = Array.isArray(panel?.layers) ? panel.layers : [];
  const charLayerByCid = new Map();
  const charLayerById = new Map();
  for (const layer of panelLayers) {
    if (layer?.type !== 'character') continue;
    charLayerById.set(layer.id, layer);
    if (layer.character_id && !charLayerByCid.has(layer.character_id)) {
      charLayerByCid.set(layer.character_id, layer);
    }
  }
  const resolveZ = (ref, fallbackZ = 1) => {
    const matched = (ref.layer_id && charLayerById.get(ref.layer_id))
      || (ref.character_id && charLayerByCid.get(ref.character_id));
    const z = matched?.transform?.z;
    return typeof z === 'number' && Number.isFinite(z) ? z : fallbackZ;
  };

  for (const ref of enabledRefs) {
    if (ref.purpose === 'control' || ref.role === 'mask') continue;
    if (ref.role === 'previs_all') {
      layersOut.push({
        id: ref.id,
        kind: 'previs_all',
        src: refUrlResolver(ref.path),
        z: 0,
        opacity: 0.32,
        characterId: null,
        layerId: null,
        frameAligned: true,
        label: ref.label || '3D全体プリビズ'
      });
    } else if (ref.role === 'previs_char') {
      layersOut.push({
        id: ref.id,
        kind: 'previs_char',
        src: refUrlResolver(ref.path),
        z: resolveZ(ref, 1),
        opacity: 0.48,
        characterId: ref.character_id ?? null,
        layerId: ref.layer_id ?? null,
        frameAligned: true,
        label: ref.label || ref.character_id || '3D人物'
      });
    } else if (ref.role === 'sketch_layer') {
      layersOut.push({
        id: ref.id,
        kind: 'sketch_layer',
        src: refUrlResolver(ref.path),
        z: resolveZ(ref, 2) + 0.1,
        opacity: 0.96,
        characterId: ref.character_id ?? null,
        layerId: ref.layer_id ?? null,
        frameAligned: true,
        label: ref.label || '手描きラフ'
      });
    } else {
      layersOut.push({
        id: ref.id,
        kind: 'general_ref',
        src: refUrlResolver(ref.path),
        z: resolveZ(ref, 0.5),
        opacity: 0.4,
        characterId: ref.character_id ?? null,
        layerId: ref.layer_id ?? null,
        frameAligned: true,
        label: ref.label || ref.id
      });
    }
  }

  if (includeAdopted) {
    if (panel?.background?.composite && panel?.background?.file) {
      layersOut.push({
        id: 'adopted_composite',
        kind: 'generated_asset',
        src: assetUrlResolver(panel.background.file),
        z: 100,
        opacity: 1,
        characterId: null,
        layerId: null,
        frameAligned: true,
        label: '採用済み完成コマ'
      });
    } else {
      for (const layer of panelLayers) {
        if (layer?.type !== 'character') continue;
        const assetPath = layer.source === 'primary' ? (panel?.asset?.file || layer.asset) : layer.asset;
        if (!assetPath) continue;
        layersOut.push({
          id: `adopted_${layer.id}`,
          kind: 'generated_asset',
          src: assetUrlResolver(assetPath),
          z: (layer.transform?.z ?? 1) + 0.2,
          opacity: 1,
          characterId: layer.character_id ?? null,
          layerId: layer.id,
          frameAligned: Boolean(layer.frame_aligned),
          transform: layer.transform ?? null,
          label: layer.character_id || layer.id
        });
      }
      if (!panelLayers.length && panel?.asset?.file) {
        layersOut.push({
          id: 'adopted_primary',
          kind: 'generated_asset',
          src: assetUrlResolver(panel.asset.file),
          z: 1.2,
          opacity: 1,
          characterId: panel.visual?.character ?? null,
          layerId: 'character_primary',
          frameAligned: false,
          transform: panel.layout ?? null,
          label: panel.visual?.character ?? 'character'
        });
      }
    }
  }

  layersOut.sort((a, b) => a.z - b.z);
  return layersOut;
}
