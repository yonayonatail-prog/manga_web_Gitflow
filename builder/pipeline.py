import copy
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

from builder.pose_previs import composite_underlay_and_sketch, extract_camera_summary
from builder.scene_camera import (
    compute_view_matrix,
    compute_projection_matrix,
    project_point,
    normalize_camera
)
from builder.visual_compiler import (
    contains_japanese,
    has_japanese_visual_intent,
    inspect_visual_plan_status,
    is_external_compiled_override,
    load_compiler_skill_guidance,
    load_valid_visual_plan,
    resolve_target_backend,
    validate_visual_plan,
    visual_plan_character_digest,
    visual_source_hash,
    visual_source_payload,
)

ROOT = Path(__file__).resolve().parents[1]
STAGES = ['script', 'visual', 'raw', 'line', 'segment', 'bg_shot', 'bg_style', 'background', 'layout', 'text', 'web', 'render']
ASSET_STAGES = ['scene_gen']
DEPS = {
    'script': [],
    'visual': ['script'],
    'raw': ['visual'],
    'line': ['raw'],
    'segment': ['line'],
    'bg_shot': [],
    'bg_style': ['bg_shot'],
    'background': [],
    'layout': [],
    'text': [],
    'web': [],
    'render': ['segment', 'background', 'layout', 'text', 'web']
}


def deps_for(panel, stage):
    if stage == 'segment' and panel.get('asset', {}).get('locked'):
        return []
    if stage == 'bg_shot':
        return []
    if stage == 'bg_style':
        return ['bg_shot'] if panel.get('background', {}).get('type') == 'scene3d' else []
    if stage == 'background':
        if panel.get('background', {}).get('scene', {}).get('lock'):
            return []
        return ['bg_style'] if panel.get('background', {}).get('type') == 'scene3d' else []
    if stage == 'render':
        deps = []
        if not panel.get('no_figures'):
            deps.append('segment')
        deps.extend(['background', 'layout', 'text', 'web'])
        return deps
    return DEPS.get(stage, [])


def read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8-sig'))
    except FileNotFoundError:
        return copy.deepcopy(default)


def write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    for attempt in range(8):
        try:
            os.replace(temporary, path)
            break
        except PermissionError:
            if attempt == 7:
                temporary.unlink(missing_ok=True)
                raise
            time.sleep(0.01 * (2 ** attempt))


def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()


def request_json(url, body=None, timeout=30, headers=None):
    req = urllib.request.Request(url, data=None if body is None else json.dumps(body).encode(), headers={'Content-Type': 'application/json', **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        raise RuntimeError(f'HTTP {error.code}: {error.read().decode(errors="replace")[:2000]}') from error


def resolve_human_override_path(image_path):
    if not isinstance(image_path, str) or not image_path:
        raise ValueError(f"Invalid image_path: {image_path}")
    import re
    if not re.match(r"^master/overrides/[a-zA-Z0-9_-]+/[a-zA-Z0-9_.-]+\.(png|jpg|jpeg|webp)$", image_path):
        raise ValueError(f"Invalid human_name_override image_path format: {image_path}")
    if ".." in image_path.replace("\\", "/").split("/"):
        raise ValueError(f"Path traversal detected in image_path: {image_path}")
    
    target_path = (ROOT / image_path).resolve()
    overrides_root = (ROOT / 'master' / 'overrides').resolve()
    
    try:
        target_path.relative_to(overrides_root)
    except ValueError:
        raise ValueError(f"Human name override image is outside master/overrides: {image_path}")
    
    if not target_path.exists():
        raise FileNotFoundError(f"Human name override image not found: {image_path}")
    if not target_path.is_file():
        raise ValueError(f"Human name override image path is not a file: {image_path}")
    return target_path


def human_override_sha256(image_path):
    target = resolve_human_override_path(image_path)
    return hashlib.sha256(target.read_bytes()).hexdigest()


def validate_human_name_overrides(master):
    for page in master.get('pages', []):
        for panel in page.get('panels', []):
            hno = panel.get('human_name_override')
            if hno:
                if 'reference_scope' in hno and hno['reference_scope'] != 'panel':
                    raise ValueError(f"Invalid reference_scope: {hno['reference_scope']} (only 'panel' is permitted)")
                resolve_human_override_path(hno.get('image_path'))


REFERENCE_ORIGINS = {'sketch', 'blender', 'image'}
REFERENCE_PURPOSES = {'composition', 'pose', 'style', 'control'}
CONTROL_TYPES = {'canny', 'depth', 'openpose', 'lineart', 'other'}
FORBIDDEN_REF_TOP_DIRS = {'.git', '.manga', 'node_modules', 'build'}
REF_IMAGE_EXT_RE = re.compile(r'\.(png|jpe?g|webp)$', re.IGNORECASE)


def resolve_project_root(master_path=None, project_root=None):
    if project_root is not None:
        return Path(project_root).resolve()
    env_dir = os.environ.get('MANGA_PROJECT_DIR')
    if env_dir:
        return Path(env_dir).resolve()
    if master_path is not None:
        mp = Path(master_path).resolve()
        try:
            mp.relative_to(ROOT)
            return ROOT
        except ValueError:
            return (mp.parent.parent if mp.parent.name == 'master' else mp.parent).resolve()
    return ROOT


def resolve_reference_asset_path(rel_path, project_root=None):
    if not isinstance(rel_path, str) or not rel_path or len(rel_path) > 500:
        raise ValueError(f"Invalid reference asset path: {rel_path}")
    if '\0' in rel_path or '\\' in rel_path or rel_path.startswith('/'):
        raise ValueError(f"Invalid reference asset path format: {rel_path}")
    if re.match(r'^[a-zA-Z]:', rel_path) or re.match(r'^[a-zA-Z][a-zA-Z0-9+.-]*:', rel_path):
        raise ValueError(f"URL or drive path is not allowed for reference asset: {rel_path}")
    if not REF_IMAGE_EXT_RE.search(rel_path):
        raise ValueError(f"Unsupported reference image extension: {rel_path}")
    parts = rel_path.split('/')
    if any(not p or p in ('.', '..') for p in parts):
        raise ValueError(f"Path traversal detected in reference asset path: {rel_path}")
    if parts[0] in FORBIDDEN_REF_TOP_DIRS or parts[0].startswith('.'):
        raise ValueError(f"Forbidden directory in reference asset path: {rel_path}")

    root = resolve_project_root(project_root=project_root)
    target = (root / rel_path).resolve()
    try:
        target.relative_to(root)
    except ValueError:
        raise ValueError(f"Reference asset path escapes project root: {rel_path}")
    if not target.exists():
        raise FileNotFoundError(f"参照画像が見つかりません: {rel_path}")
    if not target.is_file():
        raise ValueError(f"参照画像パスがファイルではありません: {rel_path}")
    return target


def reference_asset_sha256(rel_path, project_root=None):
    target = resolve_reference_asset_path(rel_path, project_root=project_root)
    return hashlib.sha256(target.read_bytes()).hexdigest()


def _matches_reference_target(ref, target_scope='panel', character_id=None, layer_id=None):
    if target_scope != 'character' or (not character_id and not layer_id):
        return True
    if ref.get('scope') == 'character':
        if layer_id and ref.get('layer_id'):
            return ref.get('layer_id') == layer_id
        if character_id and ref.get('character_id'):
            return ref.get('character_id') == character_id
        return False
    if ref.get('role') == 'previs_all':
        return True
    return ref.get('scope') != 'character' and not ref.get('character_id') and not ref.get('layer_id')


def collect_panel_reference_assets(panel, project_root=None, include_disabled=False, target_scope='panel', character_id=None, layer_id=None):
    refs = panel.get('reference_assets') or []
    enabled_items = []
    regular_items = []
    control_items = []
    reference_hashes = {}
    serializable_enabled = []

    for ref in refs:
        if not isinstance(ref, dict):
            continue
        if not _matches_reference_target(ref, target_scope=target_scope, character_id=character_id, layer_id=layer_id):
            continue
        is_enabled = bool(ref.get('enabled', False))
        if not is_enabled and not include_disabled:
            continue
        resolved = resolve_reference_asset_path(ref.get('path'), project_root=project_root)
        sha = hashlib.sha256(resolved.read_bytes()).hexdigest()
        item = {
            **ref,
            'resolved_path': resolved,
            'actual_sha256': sha,
        }
        if is_enabled:
            enabled_items.append(item)
            reference_hashes[ref['id']] = sha
            entry_meta = {
                'id': ref['id'],
                'path': ref['path'],
                'origin': ref['origin'],
                'purpose': ref['purpose'],
                **({'control_type': ref['control_type']} if ref.get('control_type') else {}),
                **({'scope': ref['scope']} if ref.get('scope') else {}),
                **({'role': ref['role']} if ref.get('role') else {}),
                **({'character_id': ref['character_id']} if ref.get('character_id') else {}),
                **({'layer_id': ref['layer_id']} if ref.get('layer_id') else {}),
                **({'underlay_ref_id': ref['underlay_ref_id']} if ref.get('underlay_ref_id') else {}),
                'sha256': sha,
            }
            serializable_enabled.append(entry_meta)
            if ref.get('purpose') == 'control':
                control_items.append(item)
            else:
                regular_items.append(item)

    return {
        'all': refs,
        'enabled': enabled_items,
        'regular': regular_items,
        'control': control_items,
        'previs_asset_ids': [item['id'] for item in enabled_items if item.get('role') in ('previs_all', 'previs_char')],
        'sketch_asset_ids': [item['id'] for item in enabled_items if item.get('role') == 'sketch_layer'],
        'mask_asset_ids': [
            r['id'] for r in refs
            if isinstance(r, dict)
            and (r.get('role') == 'mask' or (r.get('enabled') and r.get('purpose') == 'control'))
            and (not character_id or not r.get('character_id') or r.get('character_id') == character_id)
        ],
        'asset_ids': [item['id'] for item in enabled_items],
        'reference_hashes': reference_hashes,
        'serializable_enabled': serializable_enabled,
    }


def validate_reference_assets(master, project_root=None):
    for page in master.get('pages', []):
        for panel in page.get('panels', []):
            collect_panel_reference_assets(panel, project_root=project_root, include_disabled=False)


def build_comfy_reference_values(spec, collected, comfy, panel_id=''):
    regular = collected.get('regular', [])
    control = collected.get('control', [])
    if not regular and not control:
        return {}

    bindings = spec.get('bindings', {}) if isinstance(spec, dict) else {}
    values = {}
    used_slots = set()

    if control:
        for item in control:
            ctype = item.get('control_type') or 'other'
            slot = None
            for cand in [f'{ctype}_image', 'control_image']:
                if cand in bindings and cand not in used_slots:
                    slot = cand
                    break
            if not slot:
                raise ValueError(
                    f"ComfyUIワークフローは制御画像形式 ({ctype}) に非対応です "
                    f"(panel={panel_id}): bindings に '{ctype}_image' または 'control_image' がありません"
                )
            values[slot] = comfy.upload(item['resolved_path'])
            used_slots.add(slot)

    if regular:
        remaining = []
        for item in regular:
            purpose_slot = f"{item.get('purpose')}_image"
            if purpose_slot in bindings and purpose_slot not in used_slots:
                values[purpose_slot] = comfy.upload(item['resolved_path'])
                used_slots.add(purpose_slot)
            else:
                remaining.append(item)

        if remaining:
            if 'reference_images' in bindings:
                values['reference_images'] = [comfy.upload(item['resolved_path']) for item in remaining]
                used_slots.add('reference_images')
            else:
                numbered_slots = [
                    f'reference_image_{idx}'
                    for idx in range(1, len(remaining) + 1)
                    if f'reference_image_{idx}' in bindings and f'reference_image_{idx}' not in used_slots
                ]
                if len(numbered_slots) == len(remaining):
                    for slot, item in zip(numbered_slots, remaining):
                        values[slot] = comfy.upload(item['resolved_path'])
                        used_slots.add(slot)
                else:
                    single_slots = [
                        s for s in ['reference_image', 'input_image', 'init_image']
                        if s in bindings and s not in used_slots
                    ]
                    if len(remaining) == 1 and single_slots:
                        values[single_slots[0]] = comfy.upload(remaining[0]['resolved_path'])
                        used_slots.add(single_slots[0])
                    elif len(remaining) > 1 and single_slots:
                        raise ValueError(
                            f"ComfyUIワークフローは単一の参照画像にのみ対応しており、複数参照（{len(remaining)}件）には非対応です (panel={panel_id})"
                        )
                    else:
                        purposes = ', '.join(sorted({item.get('purpose', 'image') for item in remaining}))
                        raise ValueError(
                            f"ComfyUIワークフローは参照画像入力（I2I: {purposes}）に非対応です (panel={panel_id}): "
                            f"bindings に reference_image 等の画像入力がありません"
                        )

    return values


def record_generation_history(build_dir, entry):
    history_path = Path(build_dir) / 'generation_history.json'
    records = read_json(history_path, [])
    if not isinstance(records, list):
        records = []
    records.append(entry)
    write_json(history_path, records[-500:])
    return entry


def validate(master, project_root=None):
    result = subprocess.run(['node', str(ROOT / 'scripts/validate.mjs')], input=json.dumps(master, ensure_ascii=False), text=True, encoding='utf-8', capture_output=True)
    if result.returncode:
        raise ValueError(result.stderr.strip())
    validate_human_name_overrides(master)
    validate_reference_assets(master, project_root=project_root)


def workflow_for(settings, stage, panel):
    if stage == 'raw':
        return settings.get('characters', {}).get(panel['visual']['character'], settings.get('workflows', {}).get(stage))
    return settings.get('workflows', {}).get(stage)


def workflow_signature(settings, stage, panel):
    spec = workflow_for(settings, stage, panel)
    if not spec:
        return None
    result = copy.deepcopy(spec)
    if isinstance(spec.get('workflow'), str):
        file = Path(spec['workflow'])
        if not file.is_absolute():
            file = ROOT / file
        result['file_hash'] = hashlib.sha256(file.read_bytes()).hexdigest() if file.exists() else 'missing'
    return result


def inputs(master, page, panel, stage, settings, project_root=None, build_dir=None):
    scene = next(s for s in master['scenes'] if s['id'] == page['scene_id'])
    visual = panel.get('visual', {})
    
    if stage == 'script':
        inp = {'direction': panel['direction'], 'scene': scene['direction']}
        dir_req = str(panel.get('direction_request') or '').strip()
        if dir_req:
            inp['direction_request'] = dir_req
        return inp
        
    if stage == 'visual':
        if panel.get('no_figures'):
            return {'skipped_no_figures': True}
        inp = {'character': next(c for c in master['characters'] if c['id'] == visual['character']), **{k: visual[k] for k in ['shot', 'pose', 'expression', 'prompt']}, 'style': master['style']['visual'], 'planner': settings.get('planner', {})}
        dir_req = str(panel.get('direction_request') or '').strip()
        if dir_req:
            inp['direction_request'] = dir_req
        if panel.get('human_name_override'):
            hno = panel['human_name_override']
            inp['human_name_override'] = {
                'visual_prompt': hno['visual_prompt']
            }
        enabled_refs = [r for r in (panel.get('reference_assets') or []) if isinstance(r, dict) and r.get('enabled') is True]
        if enabled_refs:
            inp['reference_assets'] = [
                {
                    'id': r['id'],
                    'origin': r['origin'],
                    'purpose': r['purpose'],
                    **({'control_type': r['control_type']} if r.get('control_type') else {}),
                }
                for r in enabled_refs
            ]
        if build_dir is not None:
            precompiled = load_valid_visual_plan(build_dir, master, page, panel, settings=settings)
            if precompiled and is_external_compiled_override(precompiled):
                inp['compiled_plan_hash'] = visual_plan_character_digest(precompiled)
        return inp
        
    if stage == 'raw':
        if panel.get('no_figures'):
            return {'skipped_no_figures': True}
        inp = {**{k: visual[k] for k in ['seed', 'model', 'width', 'height']}, 'parameters': visual.get('parameters', {}), 'references': visual.get('references', {}), 'mode': settings['mode'], 'workflow': workflow_signature(settings, stage, panel)}
        if panel.get('human_name_override'):
            hno = panel['human_name_override']
            inp['human_name_override'] = {
                'image_path': hno['image_path'],
                'image_sha256': human_override_sha256(hno['image_path'])
            }
        if panel.get('pose_control'):
            pc = panel['pose_control']
            inp['pose_control'] = {
                'mode': pc.get('mode'),
                'commit_id': pc.get('commit_id'),
                'bundle_sha256': pc.get('bundle_sha256')
            }
        enabled_refs = [r for r in (panel.get('reference_assets') or []) if isinstance(r, dict) and r.get('enabled') is True]
        if enabled_refs:
            collected = collect_panel_reference_assets(panel, project_root=project_root)
            inp['reference_assets'] = collected['serializable_enabled']
        return inp
        
    if stage == 'line':
        if panel.get('no_figures'):
            return {'skipped_no_figures': True}
        inp = {'line': panel['line'], 'mode': settings['mode'], 'workflow': workflow_signature(settings, stage, panel)}
        if panel.get('pose_control'):
            pc = panel['pose_control']
            inp['pose_control'] = {
                'mode': pc.get('mode'),
                'commit_id': pc.get('commit_id'),
                'bundle_sha256': pc.get('bundle_sha256')
            }
        return inp
        
    if stage == 'segment':
        if panel.get('no_figures'):
            return {'skipped_no_figures': True}
        if panel.get('asset', {}).get('locked'):
            return {'manual': panel['asset']}
        return {'segment': panel['segment'], 'mode': settings['mode'], 'workflow': workflow_signature(settings, stage, panel)}

    if stage == 'bg_shot':
        if panel.get('background', {}).get('type') != 'scene3d':
            return {'not_applicable': True}
        sbg = panel['background']['scene']
        asset = next((a for a in master.get('scene_assets', []) if a['id'] == sbg['asset_id']), None)
        rev = next((r for r in asset.get('revisions', []) if r['scene_rev'] == sbg['scene_rev']), None) if asset else None
        return {
            'asset_id': sbg['asset_id'],
            'scene_rev': sbg['scene_rev'],
            'artifact_sha256': rev.get('artifact_sha256') if rev else None,
            'camera': sbg['camera'],
            'outputs': ['rgb', 'depth'],
            'renderer': settings.get('renderer', {'id': 'default_renderer', 'version': '1.0'}),
            'mode': settings['mode']
        }

    if stage == 'bg_style':
        if panel.get('background', {}).get('type') != 'scene3d':
            return {'not_applicable': True}
        sbg = panel['background']['scene']
        return {
            'style_id': sbg['style']['id'],
            'seed': sbg['style']['seed'],
            'workflow': workflow_signature(settings, stage, panel),
            'mode': settings['mode']
        }
        
    if stage == 'background':
        if panel.get('background', {}).get('type') == 'scene3d':
            if panel.get('background', {}).get('scene', {}).get('lock'):
                return {'manual': panel['background']['scene']['lock']}
            return {'type': 'scene3d'}
        # P-24 確定仕様: transform の変更だけで ComfyUI が再実行されないよう、生成入力から transform を除外
        bg_clean = {k: v for k, v in panel['background'].items() if k != 'transform'}
        res = {'background': bg_clean, 'mode': settings['mode'], 'workflow': workflow_signature(settings, stage, panel) if panel['background']['type'] == 'image' or panel['background'].get('prompt') else None}
        if build_dir is not None and panel['background'].get('type') == 'image' and not panel['background'].get('file') and not panel['background'].get('composite'):
            precompiled = load_valid_visual_plan(build_dir, master, page, panel, settings=settings)
            if precompiled and is_external_compiled_override(precompiled) and precompiled.get('background_prompt'):
                res['compiled_background_prompt'] = precompiled['background_prompt']
        return res
        
    if stage == 'layout':
        inp = {
            **({'composition': page['composition']} if 'composition' in page else {}),
            'layout_id': page['layout_id'],
            'layout': panel['layout'],
            'layers': panel.get('layers'),
            'background_transform': panel.get('background', {}).get('transform'),
            'legacy_effect': panel.get('effects') if isinstance(panel.get('effects'), str) else None,
            'manual_override': panel.get('manual_override', False),
            'balloons': [{'id': d['id'], 'balloon': d['balloon']} for d in panel['dialogue']],
            'sfx': [{k: s[k] for k in ['id', 'x', 'y', 'w', 'h', 'rotation']} for s in panel.get('sfx', [])]
        }
        if panel.get('bleed'):
            inp['bleed'] = panel['bleed']
        if page.get('trim'):
            inp['trim'] = page['trim']
        if page.get('bleed_mm') is not None:
            inp['bleed_mm'] = page['bleed_mm']
        if panel.get('screen_text'):
            inp['screen_text_pos'] = [{'id': t['id'], 'anchor': t['anchor'], 'rect': t.get('rect'), 'quad': t.get('quad'), 'rotation': t.get('rotation')} for t in panel['screen_text']]
        return inp
        
    if stage == 'text':
        text_items = panel['dialogue'] + panel.get('sfx', [])
        dialogue_inputs = [{k: v for k, v in d.items() if k != 'direction_note'} for d in panel['dialogue']]
        sfx_inputs = [{**{k: s.get(k) for k in ['id', 'text', 'image', 'font_family', 'color']}, **{k: s[k] for k in ['font_size', 'font_weight'] if s.get(k) is not None}} for s in panel.get('sfx', [])]
        inp = {
            'dialogue': dialogue_inputs,
            'sfx': sfx_inputs,
            'style': master['style']['text'],
            'locales': {language: {item['id']: translations[item['id']] for item in text_items if item['id'] in translations} for language, translations in master.get('locales', {}).items()}
        }
        if panel.get('screen_text'):
            inp['screen_text'] = [{'id': t['id'], 'text': t['text'], 'font_family': t.get('font_family'), 'font_size': t.get('font_size'), 'color': t.get('color')} for t in panel['screen_text']]
        return inp
        
    if stage == 'web':
        return {'motion': panel.get('motion', []), 'effects': panel.get('effects', []) if isinstance(panel.get('effects', []), list) else []}
        
    return {'renderer_version': 3, 'page_size': master['page_size']}


def hashes_for(master, page, panel, settings, project_root=None, build_dir=None):
    hashes = {}
    for stage in STAGES:
        deps = deps_for(panel, stage)
        hashes[stage] = digest({'version': 1, 'panel_id': panel['id'], 'input': inputs(master, page, panel, stage, settings, project_root=project_root, build_dir=build_dir), 'dependencies': {s: hashes[s] for s in deps}})
    return hashes


def descendants(stage, panel=None):
    result = {stage}
    for current in STAGES:
        deps = deps_for(panel, current) if panel else DEPS.get(current, [])
        if any(s in result for s in deps):
            result.add(current)
    return result


def file_from_url(path, build_dir):
    name = Path(urllib.parse.urlparse(path).path).name
    if not name or name in ('.', '..'):
        raise ValueError('Invalid asset path')
    return Path(build_dir) / 'assets' / name


def entry_valid(entry, build_dir):
    if not entry:
        return False
    return all(file_from_url(entry[key], build_dir).exists() for key in ['file', 'mask'] if entry.get(key))


def plan(master, settings, manifest, build_dir, project_root=None):
    panels = {}
    for page in master['pages']:
        for panel in page['panels']:
            hashes = hashes_for(master, page, panel, settings, project_root=project_root, build_dir=build_dir)
            entries = manifest.get('panels', {}).get(panel['id'], {}).get('stages', {})
            stages = {}
            locked = panel.get('asset', {}).get('locked', False)
            no_figures = panel.get('no_figures', False)
            is_scene3d = panel.get('background', {}).get('type') == 'scene3d'
            scene_locked = panel.get('background', {}).get('scene', {}).get('lock') is not None
            
            for stage in STAGES:
                old = entries.get(stage)
                status = 'clean' if old and old['hash'] == hashes[stage] and entry_valid(old, build_dir) else 'dirty'
                
                if locked and stage in ['script', 'visual', 'raw', 'line']:
                    status = 'skipped'
                elif no_figures and stage in ['visual', 'raw', 'line', 'segment']:
                    status = 'skipped_no_figures'
                elif not is_scene3d and stage in ['bg_shot', 'bg_style']:
                    status = 'not_applicable'
                elif is_scene3d and scene_locked and stage in ['bg_shot', 'bg_style']:
                    status = 'skipped_locked'
                    
                stages[stage] = {'status': status, 'hash': hashes[stage], 'entry': old}
            panels[panel['id']] = stages
    return {'panels': panels, 'dirty_count': sum(s['status'] == 'dirty' for p in panels.values() for s in p.values())}


def _uncompiled_japanese_error(master, page, panel, build_dir, settings):
    pid = panel['id']
    if build_dir is not None:
        info = inspect_visual_plan_status(build_dir, master, page, panel, settings=settings)
        status = info['status']
        expected = (info.get('expected_hash') or '')[:12]
        backend = info.get('target_backend') or resolve_target_backend(settings)
        if status == 'stale':
            return (
                f"コマ {pid} の派生 visual-plan ({info.get('path')}) は古い状態 (stale) です "
                f"(期待ハッシュ={expected}, backend={backend})。正本の日本語演出に合わせて再コンパイルしてください。"
            )
        if status == 'backend_mismatch':
            return (
                f"コマ {pid} の派生 visual-plan は別バックエンド向けです "
                f"(期待 backend={backend})。対象モデル向けコンパイラ Skill で再コンパイルしてください。"
            )
        if status == 'invalid':
            return f"コマ {pid} の派生 visual-plan が不正です: {info.get('error')}"
    return (
        f"コマ {pid} の正本ビジュアル項目が日本語のまま未コンパイルです。"
        f"モデル別コンパイラ Skill（例: skills/manga-compiler-sdxl-animagine/）で build/prompts/{pid}.json を生成するか、"
        f"planner.enabled を true にしてください。"
    )


def visual_plan(master, page, panel, settings, target_scope='panel', character_id=None, build_dir=None, project_root=None):
    vis = panel.get('visual') or {}
    target_char_id = character_id if (target_scope == 'character' and character_id) else vis.get('character')
    char = next((c for c in master['characters'] if c['id'] == target_char_id), None)
    if char is None and vis.get('character'):
        char = next((c for c in master['characters'] if c['id'] == vis['character']), None)
    if char is None:
        char = {'id': target_char_id or 'unknown', 'name': '', 'prompt': ''}
    char_settings = settings.get('characters', {}).get(char['id'], {})
    custom_negative = char_settings.get('workflow', {}).get('3', {}).get('inputs', {}).get('text')
    default_negative = 'colored, green clothes, chromatic, colorful, center part, parted bangs, exposed forehead, thick frame glasses, round glasses, anime eyes, big eyes, sparkling eyes, shoujo manga, bishounen, 3d, realistic, photorealistic, heavy shadows, hatching, worst quality, low quality, normal quality, text, speech balloons, watermark, extra people, blurry, panel borders'
    negative_prompt = custom_negative if custom_negative else default_negative
    target_backend = resolve_target_backend(settings)
    source_hash = visual_source_hash(master, page, panel)

    # 1. 有効な事前コンパイル済み visual-plan が存在すれば優先採用（LLM 再呼び出しなし）
    if build_dir is not None and (target_scope != 'character' or not character_id or character_id == vis.get('character')):
        precompiled = load_valid_visual_plan(build_dir, master, page, panel, settings=settings)
        if precompiled is not None:
            return copy.deepcopy(precompiled)

    # 2. 自動 LLM Planner コンパイル
    planner = settings.get('planner', {})
    if planner.get('enabled'):
        guidance = load_compiler_skill_guidance(ROOT, settings, project_root=project_root)
        endpoint = planner.get('api_base', 'http://127.0.0.1:8080/v1').rstrip('/') + '/chat/completions'
        headers = {'Authorization': f'Bearer {os.environ[planner["key_env"]]}'} if planner.get('key_env') else None
        system_msg = (
            'You are a manga visual compiler. Compile the canonical Japanese directional intent into '
            f'prompts for target backend "{target_backend}". Return ONLY JSON with string visual_prompt, '
            'negative_prompt, background_prompt, pose_hint, compiler_notes, and optional object workflow_overrides. '
            'Never include text, dialogue, speech balloons, or panel borders in generated imagery. '
            'Do not modify the canonical source script.'
        )
        if guidance.get('instructions'):
            system_msg += '\n\n# Compiler Skill Rules\n' + guidance['instructions'][:6000]
        user_payload = {
            'target_backend': target_backend,
            'target_scope': target_scope,
            'source_intent': visual_source_payload(master, page, panel),
            'compiler_rules': guidance.get('rules', {}),
            'input': inputs(master, page, panel, 'visual', settings, project_root=project_root),
            'direction': inputs(master, page, panel, 'script', settings, project_root=project_root),
        }
        response = request_json(
            endpoint,
            {
                'model': planner['model'],
                'temperature': 0.3,
                'messages': [
                    {'role': 'system', 'content': system_msg},
                    {'role': 'user', 'content': json.dumps(user_payload, ensure_ascii=False)},
                ],
            },
            timeout=300,
            headers=headers,
        )
        generated = json.loads(response['choices'][0]['message']['content'])
        compiled = {
            'schema_version': '2.0',
            'panel_id': panel['id'],
            'target_backend': target_backend,
            'source_visual_hash': source_hash,
            'compiler_skill': {
                'id': guidance['skill_id'],
                'version': guidance['version'],
                'mode': 'llm_planner',
            },
            'visual_prompt': generated['visual_prompt'],
            'negative_prompt': generated.get('negative_prompt', negative_prompt),
            'background_prompt': generated.get('background_prompt', ''),
            'pose_hint': generated.get('pose_hint', vis.get('pose', '')),
            'workflow_id': char['id'],
            'planner': planner['model'],
            **(
                {'workflow_overrides': generated['workflow_overrides']}
                if isinstance(generated.get('workflow_overrides'), dict)
                else {}
            ),
            **(
                {'compiler_notes': str(generated['compiler_notes'])[:2000]}
                if generated.get('compiler_notes')
                else {}
            ),
        }
        return validate_visual_plan(compiled)

    # 3. 実生成モードで日本語未コンパイルの場合はサイレント通過を禁止して明示エラー
    if settings.get('mode') != 'mock' and has_japanese_visual_intent(master, panel):
        raise ValueError(_uncompiled_japanese_error(master, page, panel, build_dir, settings))

    # 4. オフライン / Mock / 従来英語パックの決定的組み立て
    extra_prompt = (vis.get('prompt') or '').strip()
    extra_clause = f", {extra_prompt}" if extra_prompt and not extra_prompt.startswith('TODO(') else ''
    base_prompt = (
        f"Foreground subject only ({char['prompt']}), {vis.get('shot', 'medium')} shot, "
        f"{vis.get('pose', '')}, {vis.get('expression', '')}{extra_clause}, "
        f"isolated subject silhouette, clean Japanese monochrome manga ink lineart, no text, no balloons, no panel borders, no baked background"
    )
    if panel.get('human_name_override', {}).get('visual_prompt'):
        base_prompt = f"{base_prompt}, {panel['human_name_override']['visual_prompt']}"
    return {
        'schema_version': '2.0',
        'panel_id': panel['id'],
        'target_backend': target_backend,
        'source_visual_hash': source_hash,
        'compiler_skill': {
            'id': f"manga-compiler-{target_backend.replace('_', '-')}",
            'version': '1.0.0',
            'mode': 'rule_fallback',
        },
        'visual_prompt': base_prompt,
        'negative_prompt': negative_prompt,
        'pose_hint': vis.get('pose', ''),
        'workflow_id': char['id'],
        'planner': 'deterministic',
    }


class Comfy:
    def __init__(self, settings):
        self.base = settings.get('comfy_url', 'http://127.0.0.1:8188').rstrip('/')
        self.timeout = settings.get('timeout_seconds', 900)
        self.catalog = None

    def upload(self, path):
        boundary = uuid.uuid4().hex
        data = Path(path).read_bytes()
        name = Path(path).name
        body = (f'--{boundary}\r\nContent-Disposition: form-data; name="image"; filename="{name}"\r\nContent-Type: image/png\r\n\r\n'.encode() + data + f'\r\n--{boundary}\r\nContent-Disposition: form-data; name="overwrite"\r\n\r\nfalse\r\n--{boundary}--\r\n'.encode())
        req = urllib.request.Request(self.base + '/upload/image', data=body, headers={'Content-Type': 'multipart/form-data; boundary=' + boundary})
        with urllib.request.urlopen(req, timeout=30) as response:
            result = json.load(response)
        return '/'.join(filter(None, [result.get('subfolder'), result['name']]))

    def execute(self, spec, values, output_dir, prefix):
        workflow = spec['workflow']
        if isinstance(workflow, str):
            file = Path(workflow)
            workflow = read_json(file if file.is_absolute() else ROOT / file)
        workflow = copy.deepcopy(workflow)
        if not workflow or 'nodes' in workflow:
            raise ValueError('ComfyUIの「Export (API)」形式のworkflowを指定してください')
        bindings = spec.get('bindings', {})
        for key, target in bindings.items():
            if key not in values:
                raise ValueError('Unknown workflow binding: ' + key)
            for address in target if isinstance(target, list) else [target]:
                node, field = address.split('.', 1)
                workflow[node]['inputs'][field] = values[key]
        overrides = values.get('_workflow_overrides') or {}
        if isinstance(overrides, dict) and overrides:
            sampler_keys = {'cfg', 'steps', 'sampler_name', 'scheduler', 'denoise'}
            lora_field_map = {
                'lora_name': 'lora_name',
                'lora_strength_model': 'strength_model',
                'strength_model': 'strength_model',
                'strength_clip': 'strength_clip',
            }
            for okey, oval in overrides.items():
                if okey in bindings or oval is None:
                    continue
                if '.' in okey:
                    node_id, field = okey.split('.', 1)
                    if node_id in workflow and isinstance(workflow[node_id].get('inputs'), dict):
                        workflow[node_id]['inputs'][field] = oval
                elif okey in sampler_keys:
                    for node in workflow.values():
                        if node.get('class_type') in ('KSampler', 'KSamplerAdvanced') and isinstance(node.get('inputs'), dict):
                            if okey in node['inputs'] or node.get('class_type') == 'KSampler':
                                node['inputs'][okey] = oval
                elif okey in lora_field_map:
                    tfield = lora_field_map[okey]
                    for node in workflow.values():
                        if node.get('class_type') in ('LoraLoader', 'LoraLoaderModelOnly') and isinstance(node.get('inputs'), dict):
                            if tfield in node['inputs']:
                                node['inputs'][tfield] = oval
        if self.catalog is None:
            self.catalog = request_json(self.base + '/object_info')
        for node in workflow.values():
            kind = node.get('class_type')
            if kind not in self.catalog:
                raise ValueError('ComfyUIにノードがありません: ' + str(kind))
            info = self.catalog[kind]
            if info.get('api_node') or info.get('is_api_node') or any(k in info.get('input', {}).get('hidden', {}) for k in ['api_key_comfy_org', 'auth_token_comfy_org']):
                raise ValueError('このビルダーはローカルノード専用です。外部の有料APIノードを取り除いてください: ' + kind)
        job = {'schema_version': '1.0', 'panel_id': values['panel_id'], 'stage': values['stage'], 'source_revision': values['source_revision'], 'prompt': workflow, 'outputs': spec.get('outputs', {'image': spec.get('output_node')}), 'workflow_hash': digest(workflow)}
        write_json(Path(output_dir).parent / 'jobs' / (prefix + '.json'), job)
        submitted = request_json(self.base + '/prompt', {'prompt': workflow, 'client_id': uuid.uuid4().hex})
        if not submitted.get('prompt_id') or submitted.get('node_errors'):
            raise RuntimeError(json.dumps(submitted, ensure_ascii=False))
        prompt_id = submitted['prompt_id']
        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            history = request_json(self.base + '/history/' + prompt_id)
            entry = history.get(prompt_id)
            if entry:
                if entry.get('status', {}).get('status_str') == 'error':
                    failure = next((data for kind, data in entry.get('status', {}).get('messages', []) if kind == 'execution_error'), {})
                    raise RuntimeError(f"ComfyUI {failure.get('node_type', '')} (node {failure.get('node_id', '')}): {failure.get('exception_message', 'execution failed')} / prompt_id={prompt_id}")
                if not entry.get('status', {}).get('completed', True):
                    time.sleep(1)
                    continue
                results = {}
                for role, output_node in spec.get('outputs', {'image': spec.get('output_node')}).items():
                    images = entry['outputs'].get(str(output_node), {}).get('images', [])
                    if not images:
                        raise RuntimeError(f'Output node {output_node} に画像がありません ({role})')
                    image = images[0]
                    with urllib.request.urlopen(self.base + '/view?' + urllib.parse.urlencode(image), timeout=60) as response:
                        content = response.read()
                    file = Path(output_dir) / (prefix + ('_mask' if role == 'mask' else '') + '.png')
                    file.write_bytes(content)
                    results[role] = file
                return {'files': results, 'prompt_id': prompt_id, 'workflow_hash': digest(workflow)}
            time.sleep(1)
        raise TimeoutError('ComfyUI execution timed out')


def _raw_generation_params(panel, settings, spec=None, workflow_hash=None):
    visual = panel.get('visual', {})
    params = {
        'seed': visual.get('seed'),
        'model': visual.get('model'),
        'width': visual.get('width'),
        'height': visual.get('height'),
        'parameters': copy.deepcopy(visual.get('parameters', {})),
    }
    if workflow_hash:
        params['workflow_hash'] = workflow_hash
    elif isinstance(spec, dict) and isinstance(spec.get('workflow'), str):
        params['workflow'] = spec['workflow']
    return params


def _prepare_composite_references_for_comfy(collected, work_dir):
    regular = list(collected.get('regular') or [])
    sketches = [item for item in regular if item.get('role') == 'sketch_layer']
    if not sketches:
        return regular
    all_refs = collected.get('enabled') or []
    previs_list = [item for item in all_refs if item.get('role') in ('previs_char', 'previs_all')]
    composited_items = []
    for sk in sketches:
        underlay = None
        uid = sk.get('underlay_ref_id')
        if uid:
            underlay = next((p for p in previs_list if p.get('id') == uid), None)
        if underlay is None and sk.get('character_id'):
            underlay = next((p for p in previs_list if p.get('role') == 'previs_char' and p.get('character_id') == sk.get('character_id')), None)
        if underlay is None:
            underlay = next((p for p in previs_list if p.get('role') == 'previs_all'), None)
        if underlay and underlay.get('resolved_path') and sk.get('resolved_path'):
            out_path = Path(work_dir) / f"_comfy_i2i_{sk['id']}_{sk['actual_sha256'][:8]}.png"
            try:
                composite_underlay_and_sketch(underlay['resolved_path'], sk['resolved_path'], out_path, underlay_opacity=0.85)
                composited_items.append({
                    'id': f"{sk['id']}_composite",
                    'purpose': sk.get('purpose') or 'composition',
                    'origin': 'sketch',
                    'role': 'merged_ref',
                    'resolved_path': out_path,
                })
            except Exception:
                pass
    if composited_items:
        non_paired = [item for item in regular if item.get('role') not in ('sketch_layer', 'previs_char', 'previs_all')]
        return composited_items + non_paired
    return regular


def _execute_raw_stage(
    panel,
    visual_data,
    settings,
    output_dir,
    prefix,
    build_dir,
    source_revision,
    comfy=None,
    project_root=None,
    target_scope='panel',
    character_id=None,
    layer_id=None,
):
    pid = panel['id']
    collected = collect_panel_reference_assets(
        panel,
        project_root=project_root,
        target_scope=target_scope,
        character_id=character_id,
        layer_id=layer_id,
    )
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    mode = settings.get('mode', 'mock')

    if mode == 'mock':
        if collected['control'] and not settings.get('mock_allow_control', False):
            ctypes = ', '.join(sorted({c.get('control_type') or 'other' for c in collected['control']}))
            raise ValueError(f"Mockアダプターは制御画像形式 ({ctypes}) に非対応です（未対応のControlNet形式）")
        panel_payload = {**panel, '_resolved_reference_assets': collected['serializable_enabled']} if collected['serializable_enabled'] else panel
        out_png = output_dir / (prefix + '.png')
        generated = subprocess.run(
            ['node', str(ROOT / 'scripts/mock_asset.mjs'), str(out_png), 'raw'],
            input=json.dumps(panel_payload, ensure_ascii=False),
            text=True,
            encoding='utf-8',
            capture_output=True,
        )
        if generated.returncode:
            raise RuntimeError(generated.stderr)
        res_json = json.loads(generated.stdout)
        gen_adapter = 'mock_i2i' if collected['regular'] else 'mock'
        output_asset_id = prefix
        gen_params = _raw_generation_params(panel, settings)
        return {
            'raw_result': {
                **res_json,
                'adapter': 'mock',
                'panel_id': pid,
                'reference_asset_ids': collected['asset_ids'],
                'reference_hashes': collected['reference_hashes'],
                'generation_adapter': gen_adapter,
                'generation_parameters': gen_params,
                'output_asset_id': output_asset_id,
            },
            'output_file_path': out_path if False else out_png,
            'collected': collected,
        }

    spec = workflow_for(settings, 'raw', panel)
    if not spec:
        raise ValueError('ワークフロー未設定: raw')
    if comfy is None:
        comfy = Comfy(settings)
    comfy_collected = {
        **collected,
        'regular': _prepare_composite_references_for_comfy(collected, output_dir),
    }
    ref_values = build_comfy_reference_values(spec, comfy_collected, comfy, panel_id=pid)
    values = {
        'denoise': 0.72,
        **panel['visual'],
        **((visual_data or {}).get('workflow_overrides') or {}),
        '_workflow_overrides': dict((visual_data or {}).get('workflow_overrides') or {}),
        **panel['visual'].get('parameters', {}),
        'panel_id': pid,
        'stage': 'raw',
        'source_revision': source_revision,
        'line_width': panel['line']['width'],
        'segment_target': panel['segment']['target'],
        'segment_invert': panel['segment']['invert'],
        'segment_feather': panel['segment']['feather'],
        'background_prompt': (visual_data or {}).get('background_prompt') or panel.get('background', {}).get('prompt', 'empty school classroom, monochrome manga background, no people, no text'),
        'filename_prefix': 'MangaGitflow/' + prefix,
    }
    values.update(visual_data or {})
    if panel['visual']['model'] != 'workflow_default':
        values['model'] = panel['visual']['model']
    else:
        values.pop('model', None)
    for name, asset in panel['visual'].get('references', {}).items():
        values[name] = comfy.upload(file_from_url(asset, build_dir))
    values.update(ref_values)

    generated = comfy.execute(spec, values, output_dir, prefix)
    gen_adapter = 'comfy_i2i' if (collected['regular'] or collected['control']) else 'comfy'
    output_asset_id = prefix
    gen_params = _raw_generation_params(panel, settings, spec=spec, workflow_hash=generated['workflow_hash'])
    raw_result = {
        'prompt_id': generated['prompt_id'],
        'workflow_hash': generated['workflow_hash'],
        'adapter': 'comfy',
        'panel_id': pid,
        'reference_asset_ids': collected['asset_ids'],
        'reference_hashes': collected['reference_hashes'],
        'generation_adapter': gen_adapter,
        'generation_parameters': gen_params,
        'output_asset_id': output_asset_id,
    }
    for role, path in generated['files'].items():
        raw_result['file' if role == 'image' else role] = '/assets/' + path.name
    return {
        'raw_result': raw_result,
        'output_file_path': generated['files']['image'],
        'collected': collected,
    }


def generate_panel_candidate(
    master_path,
    build_dir,
    settings,
    panel_id,
    output_dir=None,
    project_root=None,
    revision=None,
    target_scope='panel',
    character_id=None,
    layer_id=None,
):
    project_root = resolve_project_root(master_path=master_path, project_root=project_root)
    master = read_json(master_path)
    if master is None:
        raise ValueError(f'正本JSONが見つかりません: {master_path}')
    validate(master, project_root=project_root)

    target_page = None
    target_panel = None
    for page in master.get('pages', []):
        for panel in page.get('panels', []):
            if panel.get('id') == panel_id:
                target_page = page
                target_panel = panel
                break
        if target_panel is not None:
            break
    if target_panel is None:
        raise ValueError(f'指定されたコマIDが正本に見つかりません: {panel_id}')
    if target_panel.get('no_figures'):
        raise ValueError(f'no_figures コマは人物生成の対象外です: {panel_id}')

    scope = 'character' if target_scope == 'character' else 'panel'
    eff_layer_id = layer_id if scope == 'character' else None
    matched_layer = None
    if eff_layer_id:
        matched_layer = next((l for l in (target_panel.get('layers') or []) if l.get('id') == eff_layer_id), None)
    eff_char_id = None
    if scope == 'character':
        eff_char_id = character_id or (matched_layer.get('character_id') if matched_layer else None) or target_panel.get('visual', {}).get('character')

    build_dir = Path(build_dir)
    candidates_dir = Path(output_dir) if output_dir else (build_dir / 'candidates' / panel_id)
    candidates_dir.mkdir(parents=True, exist_ok=True)
    source_revision = revision or digest(master)[:12]
    visual_data = visual_plan(master, target_page, target_panel, settings, target_scope=scope, character_id=eff_char_id, build_dir=build_dir, project_root=project_root)
    collected = collect_panel_reference_assets(
        target_panel,
        project_root=project_root,
        target_scope=scope,
        character_id=eff_char_id,
        layer_id=eff_layer_id,
    )
    if collected['regular']:
        ref_note = '; '.join(
            f"{item.get('role') or item['purpose']}({item['origin']}): {Path(item['path']).name}"
            for item in collected['regular']
        )
        visual_data['reference_guidance'] = ref_note
        if visual_data.get('visual_prompt'):
            visual_data['visual_prompt'] = f"{visual_data['visual_prompt']}, reference guidance [{ref_note}]"

    candidate_id = f"cand_{panel_id}_{int(time.time())}_{uuid.uuid4().hex[:8]}"
    comfy = Comfy(settings) if settings.get('mode') == 'comfy' else None
    executed = _execute_raw_stage(
        target_panel,
        visual_data,
        settings,
        candidates_dir,
        candidate_id,
        build_dir,
        source_revision,
        comfy=comfy,
        project_root=project_root,
        target_scope=scope,
        character_id=eff_char_id,
        layer_id=eff_layer_id,
    )
    raw_res = executed['raw_result']
    out_path = executed['output_file_path']
    try:
        rel_out = '/' + out_path.relative_to(build_dir).as_posix()
    except ValueError:
        rel_out = '/candidates/' + panel_id + '/' + out_path.name

    scene_rel = (target_panel.get('pose_control') or {}).get('scene_file')
    camera_summary = extract_camera_summary(project_root / scene_rel) if scene_rel else None

    history_entry = {
        'candidate_id': candidate_id,
        'panel_id': panel_id,
        'source_revision': source_revision,
        'reference_asset_ids': raw_res['reference_asset_ids'],
        'reference_hashes': raw_res['reference_hashes'],
        'generation_adapter': raw_res['generation_adapter'],
        'generation_parameters': raw_res['generation_parameters'],
        'output_asset_id': candidate_id,
        'output_file': rel_out,
        'target_scope': scope,
        'target_character_id': eff_char_id,
        'target_layer_id': eff_layer_id,
        'source_pose_commit_id': (target_panel.get('pose_control') or {}).get('commit_id'),
        'source_scene_file': scene_rel,
        'source_camera': camera_summary,
        'previs_asset_ids': collected['previs_asset_ids'],
        'sketch_asset_ids': collected['sketch_asset_ids'],
        'mask_asset_ids': collected['mask_asset_ids'],
        'prompt': visual_data.get('visual_prompt', ''),
        'status': 'success',
        'adopted': False,
        'created_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
    }
    record_generation_history(build_dir, history_entry)
    return {
        **history_entry,
        'file_path': str(out_path),
    }


def run_build(master_path, build_dir, settings, panel_filter=None, from_stage=None, force=False, planner_only=False, revision=None, project_root=None):
    project_root = resolve_project_root(master_path=master_path, project_root=project_root)
    master = read_json(master_path)
    validate(master, project_root=project_root)
    build_dir = Path(build_dir)
    assets = build_dir / 'assets'
    cache_dir = build_dir / 'cache'
    assets.mkdir(parents=True, exist_ok=True)
    cache_dir.mkdir(parents=True, exist_ok=True)
    (build_dir / 'prompts').mkdir(parents=True, exist_ok=True)
    (build_dir / 'events').mkdir(parents=True, exist_ok=True)
    (build_dir / 'jobs').mkdir(parents=True, exist_ok=True)
    
    lock = build_dir / '.lock'
    if lock.exists():
        age = time.time() - lock.stat().st_mtime
        if age < 1800:
            raise RuntimeError(f'別のビルドが実行中です (age={int(age)}s): {lock}')
    lock.write_text(str(os.getpid()), encoding='utf-8')
    
    status = {'running': True, 'started_at': time.time(), 'panel_id': None, 'stage': None, 'error': None}
    events_file = build_dir / 'events.jsonl'
    log = []
    
    def event(panel_id, stage, action, **extra):
        record = {'time': time.time(), 'panel_id': panel_id, 'stage': stage, 'action': action, **extra}
        log.append(record)
        status.update({'panel_id': panel_id, 'stage': stage})
        write_json(build_dir / 'status.json', status)
        with open(events_file, 'a', encoding='utf-8') as f:
            f.write(json.dumps(record, ensure_ascii=False) + '\n')
        print(json.dumps(record, ensure_ascii=False), flush=True)
            
    try:
        manifest_path = build_dir / 'build_manifest.json'
        manifest = read_json(manifest_path, {'schema_version': '1.0', 'panels': {}})
        manifest['source_revision'] = revision or digest(master)[:12]
        manifest['source_hash'] = digest(master)
        manifest['mode'] = settings['mode']
        comfy = Comfy(settings) if settings['mode'] == 'comfy' else None
        
        for page in master['pages']:
            for panel in page['panels']:
                pid = panel['id']
                if panel_filter and pid != panel_filter:
                    continue
                status['panel_id'] = pid
                state = manifest['panels'].setdefault(pid, {'stages': {}})
                entries = state['stages']
                invalidated = descendants(from_stage, panel) if from_stage else set()
                locked = panel.get('asset', {}).get('locked')
                no_figures = panel.get('no_figures', False)
                is_scene3d = panel.get('background', {}).get('type') == 'scene3d'
                scene_locked = panel.get('background', {}).get('scene', {}).get('lock') is not None
                
                hashes = hashes_for(master, page, panel, settings, project_root=project_root, build_dir=build_dir)
                
                for stage in STAGES:
                    status['stage'] = stage
                    if planner_only and stage not in ['script', 'visual']:
                        continue
                        
                    if locked and stage in ['script', 'visual', 'raw', 'line']:
                        event(pid, stage, 'locked_skip')
                        continue

                    if no_figures and stage in ['visual', 'raw', 'line', 'segment']:
                        event(pid, stage, 'skipped_no_figures')
                        entries[stage] = {'status': 'skipped_no_figures', 'hash': hashes[stage]}
                        continue

                    if not is_scene3d and stage in ['bg_shot', 'bg_style']:
                        continue

                    if is_scene3d and scene_locked and stage in ['bg_shot', 'bg_style']:
                        event(pid, stage, 'skipped_locked')
                        entries[stage] = {'status': 'skipped_locked', 'hash': hashes[stage]}
                        continue

                    key = hashes[stage]
                    cached = read_json(cache_dir / (key + '.json'))
                    rebuild = force or stage in invalidated
                    existing = entries.get(stage)
                    
                    if not rebuild and existing and existing.get('hash') == key and entry_valid(existing, build_dir):
                        event(pid, stage, 'unchanged')
                        continue
                        
                    if not rebuild and cached and entry_valid(cached, build_dir):
                        entries[stage] = cached
                        event(pid, stage, 'cache_hit')
                        continue
                        
                    event(pid, stage, 'started')
                    deps = deps_for(panel, stage)
                    result = {
                        'hash': key,
                        'source_revision': manifest['source_revision'],
                        'source_hash': digest(master),
                        'built_at': time.time(),
                        'input': inputs(master, page, panel, stage, settings, project_root=project_root, build_dir=build_dir),
                        'dependencies': {s: hashes[s] for s in deps}
                    }
                    prefix = pid + '_' + stage + '_' + key[:12] + '_' + uuid.uuid4().hex[:8]
                    
                    if stage == 'script':
                        result['data'] = {'panel_id': pid, **result['input']}
                    elif stage == 'visual':
                        result['data'] = visual_plan(master, page, panel, settings, build_dir=build_dir, project_root=project_root)
                        if not is_external_compiled_override(result['data']):
                            write_json(build_dir / 'prompts' / (pid + '.json'), result['data'])
                    elif stage == 'segment' and locked:
                        file = file_from_url(panel['asset']['file'], build_dir)
                        if not file.exists():
                            raise FileNotFoundError('ロックされた素材がありません: ' + str(file))
                        result.update({'file': panel['asset']['file'], 'source': panel['asset']['source'], 'locked': True})
                    elif stage == 'bg_shot':
                        # 3DGS撮影ステージ
                        sbg = panel['background']['scene']
                        shot_file = assets / (prefix + '.png')
                        # mockモードの場合、決定論的なモック画像を生成
                        node_cmd = ['node', str(ROOT / 'scripts/mock_asset.mjs'), str(shot_file), 'bg_shot']
                        generated = subprocess.run(node_cmd, input=json.dumps(panel), text=True, encoding='utf-8', capture_output=True)
                        if generated.returncode:
                            raise RuntimeError(generated.stderr)
                        res_json = json.loads(generated.stdout)
                        result.update(res_json)
                        result['adapter'] = 'mock' if settings['mode'] == 'mock' else 'infinisplat_v1'
                        result['camera_matrix'] = compute_view_matrix(sbg['camera'])
                        result['projection_matrix'] = compute_projection_matrix(sbg['camera']['fov_y_deg'], 1.0)
                    elif stage == 'bg_style':
                        # 3DGS i2i漫画調スタイライズ
                        style_file = assets / (prefix + '.png')
                        node_cmd = ['node', str(ROOT / 'scripts/mock_asset.mjs'), str(style_file), 'bg_style']
                        generated = subprocess.run(node_cmd, input=json.dumps(panel), text=True, encoding='utf-8', capture_output=True)
                        if generated.returncode:
                            raise RuntimeError(generated.stderr)
                        res_json = json.loads(generated.stdout)
                        result.update(res_json)
                        result['adapter'] = 'mock' if settings['mode'] == 'mock' else 'comfy'
                    elif stage == 'background' and is_scene3d:
                        if scene_locked:
                            result.update({'file': panel['background']['scene']['lock']['file'], 'locked': True})
                        else:
                            # bg_style の出力ファイルをそのまま background.file として採用
                            style_res = entries.get('bg_style', {})
                            result['file'] = style_res.get('file')
                            result['adapter'] = 'scene3d_pipe'
                    elif stage == 'raw':
                        visual_data = entries.get('visual', {}).get('data', {})
                        executed = _execute_raw_stage(
                            panel,
                            visual_data,
                            settings,
                            assets,
                            prefix,
                            build_dir,
                            manifest['source_revision'],
                            comfy=comfy,
                            project_root=project_root,
                        )
                        raw_res = executed['raw_result']
                        result.update(raw_res)
                        record_generation_history(build_dir, {
                            'panel_id': pid,
                            'source_revision': result['source_revision'],
                            'reference_asset_ids': raw_res['reference_asset_ids'],
                            'reference_hashes': raw_res['reference_hashes'],
                            'generation_adapter': raw_res['generation_adapter'],
                            'generation_parameters': raw_res['generation_parameters'],
                            'output_asset_id': raw_res['output_asset_id'],
                            'output_file': raw_res.get('file'),
                            'status': 'success',
                            'adopted': False,
                            'created_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
                        })
                    elif stage in ['line', 'segment', 'background']:
                        if stage == 'background' and panel['background']['type'] == 'image' and panel['background'].get('file'):
                            file = file_from_url(panel['background']['file'], build_dir)
                            if not file.exists():
                                raise FileNotFoundError('背景素材がありません: ' + str(file))
                            result['file'] = panel['background']['file']
                        elif settings['mode'] == 'mock' or (stage == 'background' and not panel['background'].get('prompt')):
                            generated = subprocess.run(['node', str(ROOT / 'scripts/mock_asset.mjs'), str(assets / (prefix + '.png')), stage], input=json.dumps(panel), text=True, encoding='utf-8', capture_output=True)
                            if generated.returncode:
                                raise RuntimeError(generated.stderr)
                            result.update(json.loads(generated.stdout))
                            result['adapter'] = 'mock' if settings['mode'] == 'mock' else 'css_background_fixture'
                        else:
                            spec = workflow_for(settings, stage, panel)
                            if not spec:
                                raise ValueError('ワークフロー未設定: ' + stage)
                            compiled_bg_prompt = None
                            if stage == 'background':
                                compiled_bg_prompt = (entries.get('visual', {}).get('data') or {}).get('background_prompt')
                                if not compiled_bg_prompt:
                                    pre_bg = load_valid_visual_plan(build_dir, master, page, panel, settings=settings)
                                    if pre_bg:
                                        compiled_bg_prompt = pre_bg.get('background_prompt')
                                if not compiled_bg_prompt and contains_japanese(panel.get('background', {}).get('prompt')):
                                    if settings.get('planner', {}).get('enabled'):
                                        bg_compiled = visual_plan(master, page, panel, settings, build_dir=build_dir, project_root=project_root)
                                        write_json(build_dir / 'prompts' / (pid + '.json'), bg_compiled)
                                        compiled_bg_prompt = bg_compiled.get('background_prompt')
                                    if not compiled_bg_prompt:
                                        raise ValueError(_uncompiled_japanese_error(master, page, panel, build_dir, settings))
                            vis_dict = panel.get('visual') or {}
                            line_dict = panel.get('line') or {}
                            seg_dict = panel.get('segment') or {}
                            values = {
                                **vis_dict,
                                **vis_dict.get('parameters', {}),
                                'panel_id': pid,
                                'stage': stage,
                                'source_revision': manifest['source_revision'],
                                'line_width': line_dict.get('width', 1.15),
                                'segment_target': seg_dict.get('target', 'person'),
                                'segment_invert': seg_dict.get('invert', False),
                                'segment_feather': seg_dict.get('feather', 1.2),
                                'background_prompt': compiled_bg_prompt or panel.get('background', {}).get('prompt', 'empty school classroom, monochrome manga background, no people, no text'),
                                'filename_prefix': 'MangaGitflow/' + prefix,
                            }
                            if stage == 'raw':
                                values.update(entries['visual']['data'])
                            if vis_dict.get('model') and vis_dict.get('model') != 'workflow_default':
                                values['model'] = vis_dict['model']
                            else:
                                values.pop('model', None)
                            if stage in ['line', 'segment']:
                                source = entries['raw' if stage == 'line' else 'line']['file']
                                values['input_image'] = comfy.upload(file_from_url(source, build_dir))
                            generated = comfy.execute(spec, values, assets, prefix)
                            if stage == 'line' and spec.get('composite_lines'):
                                from builder.image_ops import style_lines
                                style_lines(file_from_url(entries['raw']['file'], build_dir), generated['files']['image'], panel['line']['width'])
                            if stage == 'segment':
                                from builder.image_ops import finish_cut
                                finish_cut(generated['files']['image'], generated['files'].get('mask'), panel['segment']['invert'], panel['segment']['feather'])
                            result.update({'prompt_id': generated['prompt_id'], 'workflow_hash': generated['workflow_hash'], 'adapter': 'comfy'})
                            for role, path in generated['files'].items():
                                result['file' if role == 'image' else role] = '/assets/' + path.name
                            if stage == 'segment':
                                image = generated['files']['image'].read_bytes()
                                if image[:8] != b'\x89PNG\r\n\x1a\n' or image[25] not in [4, 6]:
                                    raise ValueError('SAM成果物にアルファがありません。RGBA PNGを保存するノードに接続してください')
                    else:
                        result['data'] = result['input']
                        
                    if stage == 'segment':
                        result['metadata'] = '/assets/' + prefix + '.json'
                        write_json(assets / (prefix + '.json'), {'panel_id': pid, 'asset_id': pid + '_character', 'seed': panel['visual']['seed'], 'source_revision': result['source_revision'], 'file': result.get('file'), 'mask': result.get('mask'), 'source': panel['asset']['source'] if locked else 'generated', 'locked': bool(locked), 'provenance': result})
                        
                    entries[stage] = result
                    write_json(cache_dir / (key + '.json'), result)
                    write_json(manifest_path, manifest)
                    event(pid, stage, 'built', hash=key[:12])
                    
                state['panel_id'] = pid
                if not no_figures:
                    state['seed'] = panel['visual']['seed']
                    state['character'] = panel['visual']['character']
                write_json(assets / (pid + '.json'), state)
                
        valid_ids = {p['id'] for pg in master['pages'] for p in pg['panels']}
        manifest['panels'] = {k: v for k, v in manifest['panels'].items() if k in valid_ids}
        manifest['updated_at'] = time.time()
        write_json(manifest_path, manifest)
        write_json(build_dir / 'compiled.json', {'master': master, 'manifest': manifest})
        if not planner_only:
            rendered = subprocess.run(['node', str(ROOT / 'scripts/export.mjs'), str(master_path), str(manifest_path), str(build_dir / 'viewer')], text=True, encoding='utf-8', capture_output=True)
            if rendered.returncode:
                raise RuntimeError(rendered.stderr)
        return manifest
    except Exception as error:
        status['error'] = str(error)
        event(status.get('panel_id'), status.get('stage'), 'failed', error=str(error))
        raise
    finally:
        status['running'] = False
        status['finished_at'] = time.time()
        write_json(build_dir / 'status.json', status)
        lock.unlink(missing_ok=True)
