"""Visual Compiler contract helpers for Manga Gitflow.

Separates canonical Japanese directional intent (master/script.json) from
model-specific compiled visual plans (build/prompts/<panel_id>.json).
"""
import hashlib
import json
from pathlib import Path
import re

DEFAULT_TARGET_BACKEND = 'sdxl_animagine'
COMPILER_MODES = {'agent_skill', 'llm_planner', 'rule_fallback', 'manual_override'}
SHA256_RE = re.compile(r'^[a-f0-9]{64}$')
SECRET_KEY_RE = re.compile(r'key|token|secret|password|credential', re.IGNORECASE)
JAPANESE_RE = re.compile(r'[\u3040-\u30ff\u4e00-\u9faf]')


def stable_digest(data):
    return hashlib.sha256(
        json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    ).hexdigest()


def contains_japanese(value):
    return isinstance(value, str) and bool(JAPANESE_RE.search(value))


def resolve_target_backend(settings=None):
    settings = settings or {}
    explicit = (settings.get('compiler') or {}).get('target_backend') or settings.get('target_backend')
    if isinstance(explicit, str) and explicit.strip():
        return explicit.strip()
    raw_wf = ((settings.get('workflows') or {}).get('raw') or {}).get('workflow')
    if isinstance(raw_wf, str) and 'klein' in raw_wf.lower():
        return 'flux_klein'
    return DEFAULT_TARGET_BACKEND


def _stage_reference_metadata(panel):
    refs = panel.get('reference_assets') or []
    enabled = [r for r in refs if isinstance(r, dict) and r.get('enabled') is True]
    if not enabled:
        return None
    out = []
    for ref in enabled:
        entry = {
            'id': ref['id'],
            'origin': ref['origin'],
            'purpose': ref['purpose'],
        }
        for opt in ('control_type', 'scope', 'role', 'character_id', 'layer_id', 'underlay_ref_id'):
            if ref.get(opt):
                entry[opt] = ref[opt]
        out.append(entry)
    return out


def visual_source_payload(master, page, panel):
    """Extract canonical visual intent payload matching shared/visual-plan.mjs visualSourcePayload."""
    scenes = master.get('scenes') or []
    characters = master.get('characters') or []
    scene = next((s for s in scenes if s.get('id') == (page or {}).get('scene_id')), None)
    no_figures = panel.get('no_figures') is True
    vis = panel.get('visual') or {}
    char_id = None if no_figures else vis.get('character')
    ch = next((c for c in characters if c.get('id') == char_id), None) if char_id else None
    bg = panel.get('background') or {}

    bg_payload = {'type': bg.get('type', 'white')}
    if 'prompt' in bg and bg['prompt'] is not None:
        bg_payload['prompt'] = bg['prompt']

    payload = {
        'panel_id': panel.get('id', ''),
        'scene_direction': scene.get('direction', '') if scene else '',
        'direction': panel.get('direction', ''),
        'style_visual': (master.get('style') or {}).get('visual', ''),
        'character': (
            {'id': ch['id'], 'name': ch.get('name', ''), 'prompt': ch.get('prompt', '')}
            if ch
            else None
        ),
        'visual': (
            None
            if no_figures
            else {
                'character': vis.get('character', ''),
                'shot': vis.get('shot', ''),
                'pose': vis.get('pose', ''),
                'expression': vis.get('expression', ''),
                'prompt': vis.get('prompt', ''),
            }
        ),
        'background': bg_payload,
    }

    dir_req = str(panel.get('direction_request') or '').strip()
    if dir_req:
        payload['direction_request'] = dir_req

    hno = panel.get('human_name_override') or {}
    if hno.get('visual_prompt'):
        payload['human_name_override'] = {'visual_prompt': hno['visual_prompt']}

    ref_meta = _stage_reference_metadata(panel)
    if ref_meta:
        payload['reference_assets'] = ref_meta

    return payload


def visual_source_hash(master, page, panel):
    return stable_digest(visual_source_payload(master, page, panel))


def has_japanese_visual_intent(master, panel):
    if not panel:
        return False
    if not panel.get('no_figures'):
        vis = panel.get('visual') or {}
        ch = next((c for c in (master.get('characters') or []) if c.get('id') == vis.get('character')), None)
        if ch and contains_japanese(ch.get('prompt')):
            return True
        for k in ('pose', 'expression', 'prompt'):
            if contains_japanese(vis.get(k)):
                return True
        if contains_japanese(panel.get('direction_request')):
            return True
        hno = panel.get('human_name_override') or {}
        if contains_japanese(hno.get('visual_prompt')):
            return True
    bg = panel.get('background') or {}
    if bg.get('type') == 'image' and not bg.get('file') and not bg.get('composite') and contains_japanese(bg.get('prompt')):
        return True
    return False


def validate_visual_plan(plan_doc):
    if not isinstance(plan_doc, dict):
        raise ValueError('visual-plan はオブジェクトで指定してください')
    for key in ('panel_id', 'visual_prompt'):
        val = plan_doc.get(key)
        if not isinstance(val, str) or not val.strip():
            raise ValueError(f'visual-plan に空でない {key} が必要です')
    for key in ('negative_prompt', 'pose_hint', 'workflow_id', 'planner'):
        if not isinstance(plan_doc.get(key), str):
            raise ValueError(f'visual-plan の {key} は文字列にしてください')

    if 'schema_version' in plan_doc and plan_doc['schema_version'] not in ('1.0', '2.0'):
        raise ValueError('visual-plan の schema_version は "1.0" または "2.0" が必要です')
    if 'target_backend' in plan_doc:
        tb = plan_doc['target_backend']
        if not isinstance(tb, str) or not tb.strip() or len(tb) > 80:
            raise ValueError('visual-plan の target_backend が不正です')
    if 'source_visual_hash' in plan_doc:
        svh = plan_doc['source_visual_hash']
        if not isinstance(svh, str) or not SHA256_RE.match(svh):
            raise ValueError('source_visual_hash は64桁の16進SHA-256が必要です')
    if 'compiler_skill' in plan_doc:
        cs = plan_doc['compiler_skill']
        if not isinstance(cs, dict):
            raise ValueError('compiler_skill はオブジェクトにしてください')
        if not isinstance(cs.get('id'), str) or not cs['id'].strip() or len(cs['id']) > 120:
            raise ValueError('compiler_skill.id が不正です')
        if not isinstance(cs.get('version'), str) or not cs['version'].strip() or len(cs['version']) > 40:
            raise ValueError('compiler_skill.version が不正です')
        if cs.get('mode') not in COMPILER_MODES:
            raise ValueError(f"compiler_skill.mode が不正です: {cs.get('mode')}")
    if 'background_prompt' in plan_doc and not isinstance(plan_doc['background_prompt'], str):
        raise ValueError('background_prompt は文字列にしてください')
    if 'workflow_overrides' in plan_doc:
        wo = plan_doc['workflow_overrides']
        if not isinstance(wo, dict):
            raise ValueError('workflow_overrides はオブジェクトにしてください')
        for k, v in wo.items():
            if SECRET_KEY_RE.search(str(k)):
                raise ValueError(f'workflow_overrides に秘密情報キーワード "{k}" は使用できません')
            if isinstance(v, bool):
                continue
            if not isinstance(v, (str, int, float)):
                raise ValueError(f'workflow_overrides.{k} は string / number / boolean のみ許可されます')
    if 'compiler_notes' in plan_doc:
        cn = plan_doc['compiler_notes']
        if not isinstance(cn, str) or len(cn) > 2000:
            raise ValueError('compiler_notes は2000文字以内の文字列にしてください')
    if 'manual_edits' in plan_doc:
        me = plan_doc['manual_edits']
        if not isinstance(me, dict):
            raise ValueError('manual_edits はオブジェクトにしてください')
        if 'reason' in me and (not isinstance(me['reason'], str) or len(me['reason']) > 1000):
            raise ValueError('manual_edits.reason は1000文字以内の文字列にしてください')
    return plan_doc


def visual_plan_candidate_paths(build_dir, panel_id, target_backend=None):
    prompts_dir = Path(build_dir) / 'prompts'
    paths = []
    if target_backend:
        paths.append(prompts_dir / target_backend / f'{panel_id}.json')
    paths.append(prompts_dir / f'{panel_id}.json')
    return paths


def inspect_visual_plan_status(build_dir, master, page, panel, settings=None):
    bg = panel.get('background') or {}
    needs_bg_compile = bg.get('type') == 'image' and not bg.get('file') and not bg.get('composite') and bool(bg.get('prompt'))
    if panel.get('no_figures') and not needs_bg_compile:
        return {'status': 'no_figures', 'path': None, 'plan': None, 'expected_hash': None, 'target_backend': resolve_target_backend(settings)}
    expected_hash = visual_source_hash(master, page, panel)
    target_backend = resolve_target_backend(settings)
    for path in visual_plan_candidate_paths(build_dir, panel['id'], target_backend):
        if not path.exists():
            continue
        try:
            plan_doc = json.loads(path.read_text(encoding='utf-8-sig'))
            validate_visual_plan(plan_doc)
        except Exception as exc:
            return {'status': 'invalid', 'path': str(path), 'plan': None, 'error': str(exc), 'expected_hash': expected_hash, 'target_backend': target_backend}
        if plan_doc.get('panel_id') != panel['id']:
            return {'status': 'invalid', 'path': str(path), 'plan': plan_doc, 'error': 'panel_id mismatch', 'expected_hash': expected_hash, 'target_backend': target_backend}
        plan_backend = plan_doc.get('target_backend')
        if plan_backend and plan_backend != target_backend:
            return {'status': 'backend_mismatch', 'path': str(path), 'plan': plan_doc, 'expected_hash': expected_hash, 'target_backend': target_backend}
        plan_hash = plan_doc.get('source_visual_hash')
        if not plan_hash or plan_hash != expected_hash:
            return {'status': 'stale', 'path': str(path), 'plan': plan_doc, 'expected_hash': expected_hash, 'target_backend': target_backend}
        return {'status': 'valid', 'path': str(path), 'plan': plan_doc, 'expected_hash': expected_hash, 'target_backend': target_backend}
    return {'status': 'missing', 'path': None, 'plan': None, 'expected_hash': expected_hash, 'target_backend': target_backend}


def load_valid_visual_plan(build_dir, master, page, panel, settings=None):
    if not build_dir:
        return None
    info = inspect_visual_plan_status(build_dir, master, page, panel, settings=settings)
    if info['status'] == 'valid':
        return info['plan']
    return None


def is_external_compiled_override(plan_doc):
    if not isinstance(plan_doc, dict):
        return False
    mode = (plan_doc.get('compiler_skill') or {}).get('mode')
    return mode in ('agent_skill', 'manual_override') or bool(plan_doc.get('manual_edits'))


def visual_plan_character_digest(plan_doc):
    return stable_digest({
        'visual_prompt': plan_doc.get('visual_prompt', ''),
        'negative_prompt': plan_doc.get('negative_prompt', ''),
        'pose_hint': plan_doc.get('pose_hint', ''),
        'workflow_id': plan_doc.get('workflow_id', ''),
        'workflow_overrides': plan_doc.get('workflow_overrides', {}),
        'target_backend': plan_doc.get('target_backend', ''),
        'compiler_skill': plan_doc.get('compiler_skill'),
        'source_visual_hash': plan_doc.get('source_visual_hash', ''),
        'planner': plan_doc.get('planner', ''),
    })


def load_compiler_skill_guidance(root_dir, settings=None, project_root=None):
    """Load backend compiler SKILL.md + rules + optional project overlay for LLM Planner."""
    settings = settings or {}
    backend = resolve_target_backend(settings)
    compiler_cfg = settings.get('compiler') or {}
    skill_dir_rel = compiler_cfg.get('skill_dir') or f"skills/manga-compiler-{backend.replace('_', '-')}"
    skill_dir = Path(skill_dir_rel)
    if not skill_dir.is_absolute():
        skill_dir = Path(root_dir) / skill_dir

    parts = []
    skill_md = skill_dir / 'SKILL.md'
    if skill_md.exists():
        parts.append(skill_md.read_text(encoding='utf-8'))

    rules_file = skill_dir / 'references' / 'compiler_rules.json'
    rules = {}
    if rules_file.exists():
        rules = json.loads(rules_file.read_text(encoding='utf-8-sig'))

    proj = Path(project_root) if project_root else Path(root_dir)
    overlay_candidates = []
    if compiler_cfg.get('profile_path'):
        ov = Path(compiler_cfg['profile_path'])
        overlay_candidates.append(ov if ov.is_absolute() else proj / ov)
    overlay_candidates.append(proj / 'master' / 'compiler_profiles' / f'{backend}.json')
    for ov_path in overlay_candidates:
        if ov_path.exists():
            overlay = json.loads(ov_path.read_text(encoding='utf-8-sig'))
            if isinstance(overlay, dict):
                merged = {**rules, **overlay}
                if isinstance(rules.get('characters'), dict) and isinstance(overlay.get('characters'), dict):
                    merged['characters'] = {**rules['characters'], **overlay['characters']}
                rules = merged
            break

    return {
        'backend': backend,
        'skill_id': rules.get('compiler_skill_id') or skill_dir.name,
        'version': rules.get('version') or '1.0.0',
        'instructions': '\n\n'.join(parts),
        'rules': rules,
    }
