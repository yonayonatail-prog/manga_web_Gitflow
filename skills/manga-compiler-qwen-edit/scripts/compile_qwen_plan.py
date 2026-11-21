#!/usr/bin/env python3
"""CLI and safety guard library for skills/manga-compiler-qwen-edit.

Compiles canonical Japanese manga direction intent into safe English prompts
for Qwen-Image-Edit (RunPod vLLM-Omni) and persists validated plans under
build/prompts/qwen_edit/<panel_id>.json without modifying the canonical master JSON.
"""
import argparse
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from builder.pipeline import read_json, resolve_project_root, write_json  # noqa: E402
from builder.visual_compiler import (  # noqa: E402
    contains_japanese,
    has_japanese_visual_intent,
    inspect_visual_plan_status,
    load_compiler_skill_guidance,
    validate_visual_plan,
    visual_source_hash,
    visual_source_payload,
)

SKILL_DIR = Path(__file__).resolve().parents[1]
RULES_PATH = SKILL_DIR / 'references' / 'compiler_rules.json'

# フレーズ内の否定表現（"no color", "zero RGB color", "no red" 等）を取り除いてから禁止語を判定する
NEGATED_CONTEXT_RE = re.compile(
    r'\b(?:no|zero|without|never|remove|erase|ignore)\s+(?:[a-z0-9_-]+\s+){0,3}'
    r'(?:color|colored|rgb|red|pink|crimson|scarlet|led|numbers?|text|Japanese|arrows?|labels?|'
    r'second\s+person|other\s+person|extra\s+arms?|extra\s+hands?|handkerchief|tissue|cloth|'
    r'speech\s+bubbles?|speech\s+balloons?|balloons?|panel\s+borders?|borders?)\b',
    re.IGNORECASE,
)

COLOR_LEAK_RE = re.compile(
    r'\b(red|pink|crimson|scarlet|color|colored|colorful|multicolor)\b',
    re.IGNORECASE,
)

DISPLAY_TEXT_LEAK_RE = re.compile(
    r'\b([0-9]+F|floor\s+display|digital\s+number|led\s+display|floor\s+number)\b',
    re.IGNORECASE,
)

CROSS_CHAR_CONTACT_RE = re.compile(
    r'\b(second\s+person|two\s+people|both\s+characters|another\s+character|'
    r'(?:grab|grabs|grabbing|hold|holds|holding|grip|grips|gripping|pull|pulls|pulling)\s+'
    r'(?:his|her|their|someone\'?s|another\s+person\'?s)\s+'
    r'(?:sleeve|arm|wrist|hand|coat|jacket|shoulder))\b',
    re.IGNORECASE,
)


def load_qwen_rules(project_root=None):
    """Load default Qwen-Image-Edit compiler rules with optional project profile overlay."""
    rules = json.loads(RULES_PATH.read_text(encoding='utf-8-sig'))
    if project_root:
        ov_path = Path(project_root) / 'master' / 'compiler_profiles' / 'qwen_edit.json'
        if ov_path.exists():
            overlay = json.loads(ov_path.read_text(encoding='utf-8-sig'))
            if isinstance(overlay, dict):
                merged = {**rules, **overlay}
                if isinstance(rules.get('characters'), dict) and isinstance(overlay.get('characters'), dict):
                    merged['characters'] = {**rules['characters'], **overlay['characters']}
                rules = merged
    return rules


def _strip_negated_phrases(text):
    return NEGATED_CONTEXT_RE.sub(' ', str(text or ''))


def validate_qwen_prompt_safety(visual_prompt, negative_prompt='', background_prompt='', rules=None, mode='test_a_single'):
    """Enforce the 4 zero-human-intervention defense rules on a compiled Qwen prompt."""
    rules = rules or load_qwen_rules()
    if not isinstance(visual_prompt, str) or not visual_prompt.strip():
        raise ValueError('visual_prompt must be a non-empty string')

    for field_name, val in (
        ('visual_prompt', visual_prompt),
        ('negative_prompt', negative_prompt),
        ('background_prompt', background_prompt),
    ):
        if val and contains_japanese(val):
            raise ValueError(f'{field_name} contains uncompiled Japanese text')

    vp_lower = visual_prompt.lower()
    # ルール2: キャラシ文字・矢印・多面図の除去強制とモノクロ/無文字指示の確認
    if 'remove' not in vp_lower and 'erase' not in vp_lower and 'ignore' not in vp_lower:
        raise ValueError('visual_prompt must explicitly instruct removing text/labels/layout from Image 1')
    if 'monochrome' not in vp_lower and 'grayscale' not in vp_lower:
        raise ValueError('visual_prompt must explicitly enforce monochrome/grayscale style')

    # 肯定文脈のみを抽出して禁止トークン・色・LED表示・他者接触をチェック
    positive_only = _strip_negated_phrases(visual_prompt)
    positive_lower = positive_only.lower()
    for token in rules.get('forbidden_foreground_tokens', []):
        if token.lower() in positive_lower:
            raise ValueError(f'visual_prompt contains forbidden token: {token}')
    color_match = COLOR_LEAK_RE.search(positive_only)
    if color_match:
        raise ValueError(f'visual_prompt contains color-inducing term "{color_match.group(0)}"')

    display_match = DISPLAY_TEXT_LEAK_RE.search(positive_only)
    if display_match:
        raise ValueError(f'visual_prompt contains display/number-inducing term "{display_match.group(0)}"')

    # ルール4: Test A 単体モードでは他者との直接接触・複数人描画をブロック
    if mode == 'test_a_single':
        if 'only the single character' not in vp_lower and 'single character only' not in vp_lower:
            raise ValueError('Test A visual_prompt must constrain output to a single character')
        contact_match = CROSS_CHAR_CONTACT_RE.search(positive_only)
        if contact_match:
            raise ValueError(
                f'Test A visual_prompt contains multi-character contact phrase "{contact_match.group(0)}"; '
                'convert to a solo off-screen gesture for single-sheet generation'
            )
    elif mode in ('test_b_previs', 'test_c_multi'):
        if 'image 1' not in vp_lower or 'image 2' not in vp_lower:
            raise ValueError(f'{mode} visual_prompt must assign at least Image 1 and Image 2')


TEST_B_POSITIVE_PREFIX = (
    'Create a monochrome black-and-white Japanese manga panel. '
    'Image 1: Character identity reference (use ONLY the character\'s face, hairstyle, and outfit from Image 1; '
    'completely ignore all Japanese text labels, arrows, multi-view layout, and character sheet borders in Image 1). '
    'Image 2: Strict 3D clay previs composition, camera angle, and body pose reference. '
    'Preserve the character\'s exact facial features, hairstyle, and clothing from Image 1 while following '
    'the exact camera perspective, spatial layout, and limb positions of Image 2. '
    'Transform the 3D clay mannequin and environment in Image 2 cleanly into crisp black-and-white manga ink line art with screentone shading.'
)
TEST_B_EXTRA_NEGATIVE = '3d clay render, plastic mannequin, character sheet labels, arrows'
TEST_C_POSITIVE_PREFIX = (
    'Create a monochrome black-and-white Japanese manga panel featuring multiple distinct characters from their reference sheets '
    '(Image 1, Image 2, and any additional reference images). Preserve each character\'s exact facial features, hairstyle, '
    'clothing, and accessories faithfully without blending traits between characters; completely ignore all Japanese text labels, '
    'arrows, palette squares, and multi-view character sheet borders in every reference image.'
)
TEST_C_EXTRA_NEGATIVE = 'fused bodies, merged faces, extra arms, extra heads, character sheet labels, arrows'


def build_qwen_prompt_fields(
    pose_en,
    expression_en,
    shot='medium',
    background_en='',
    rules=None,
    extra_neg='',
    mode='test_a_single',
):
    """Assemble uniform positive and negative prompts from compiled English visual fields."""
    rules = rules or load_qwen_rules()
    shot_desc = (rules.get('shot_tags') or {}).get(shot, f'{shot} shot')
    if mode == 'test_b_previs':
        prefix = rules.get('test_b_positive_prefix', TEST_B_POSITIVE_PREFIX)
    elif mode == 'test_c_multi':
        prefix = rules.get('test_c_positive_prefix', TEST_C_POSITIVE_PREFIX)
    else:
        prefix = rules['default_positive_prefix']
    parts = [
        prefix,
        f'Shot and framing: {shot_desc}.',
        f'Pose and action: {pose_en.strip().rstrip(".")}.',
        f'Facial expression: {expression_en.strip().rstrip(".")}.',
    ]
    if background_en and background_en.strip():
        parts.append(f'Background: {background_en.strip().rstrip(".")}.')
    parts.append(rules['default_positive_suffix'])
    visual_prompt = ' '.join(parts)

    neg_parts = [rules['default_negative_prompt']]
    if mode == 'test_b_previs':
        neg_parts.append(rules.get('test_b_extra_negative', TEST_B_EXTRA_NEGATIVE))
    elif mode == 'test_c_multi':
        neg_parts.append(rules.get('test_c_extra_negative', TEST_C_EXTRA_NEGATIVE))
    if extra_neg and extra_neg.strip():
        neg_parts.append(extra_neg.strip().lstrip(',').strip())
    negative_prompt = ', '.join(neg_parts)

    validate_qwen_prompt_safety(
        visual_prompt,
        negative_prompt=negative_prompt,
        background_prompt=background_en,
        rules=rules,
        mode=mode,
    )
    return visual_prompt, negative_prompt


def _iter_panels(master):
    for page in master.get('pages', []):
        for panel in page.get('panels', []):
            yield page, panel


def _find_panel(master, panel_id):
    for page, panel in _iter_panels(master):
        if panel.get('id') == panel_id:
            return page, panel
    raise ValueError(f'指定されたコマIDが正本に見つかりません: {panel_id}')


def _qwen_settings(settings=None):
    merged = dict(settings or {})
    merged['target_backend'] = 'qwen_edit'
    return merged


def cmd_status(master, settings, build_dir, as_json=False):
    q_settings = _qwen_settings(settings)
    rows = []
    counts = {'valid': 0, 'stale': 0, 'missing': 0, 'backend_mismatch': 0, 'invalid': 0, 'locked_skip': 0, 'no_figures': 0}
    for page, panel in _iter_panels(master):
        pid = panel['id']
        if (panel.get('asset') or {}).get('locked'):
            status = 'locked_skip'
            info = {'status': status, 'expected_hash': visual_source_hash(master, page, panel), 'target_backend': 'qwen_edit', 'path': None}
        else:
            info = inspect_visual_plan_status(build_dir, master, page, panel, settings=q_settings)
            status = info['status']
        counts[status] = counts.get(status, 0) + 1
        rows.append({
            'panel_id': pid,
            'status': status,
            'has_japanese_intent': has_japanese_visual_intent(master, panel),
            'expected_hash': info.get('expected_hash'),
            'target_backend': 'qwen_edit',
            'path': info.get('path'),
            **({'error': info['error']} if info.get('error') else {}),
        })
    result = {'target_backend': 'qwen_edit', 'counts': counts, 'panels': rows}
    if as_json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"Backend: qwen_edit | Counts: {json.dumps(counts, ensure_ascii=False)}")
        for r in rows:
            jp_tag = ' [JP]' if r['has_japanese_intent'] else ''
            print(f"  - {r['panel_id']}: {r['status']}{jp_tag}")
    return result


def cmd_inspect(master, settings, build_dir, panel_id, project_root):
    q_settings = _qwen_settings(settings)
    page, panel = _find_panel(master, panel_id)
    guidance = load_compiler_skill_guidance(ROOT, q_settings, project_root=project_root)
    info = inspect_visual_plan_status(build_dir, master, page, panel, settings=q_settings)
    source_intent = visual_source_payload(master, page, panel)
    # ルール1: コンパイラ検査出力では direction を作画入力から分離して明示する
    isolated_visual_intent = {
        'panel_id': source_intent['panel_id'],
        'character': source_intent.get('character'),
        'visual': source_intent.get('visual'),
        'background': source_intent.get('background'),
    }
    out = {
        'panel_id': panel_id,
        'target_backend': 'qwen_edit',
        'skill_id': guidance['skill_id'],
        'skill_version': guidance['version'],
        'status': info['status'],
        'source_visual_hash': visual_source_hash(master, page, panel),
        'isolated_visual_intent': isolated_visual_intent,
        'ignored_direction_note': 'panel.direction is intentionally excluded from Qwen prompt compilation (Rule 1)',
        'compiler_rules': load_qwen_rules(project_root=project_root),
        'existing_plan': info.get('plan'),
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return out


def _resolve_panel_previs_rel(panel, raw_item, gen_mode):
    if raw_item.get('previs_image'):
        return str(raw_item['previs_image'])
    if gen_mode == 'test_b_previs':
        pc = panel.get('pose_control') or {}
        if pc.get('composite_previs'):
            return str(pc['composite_previs'])
        for ref in panel.get('reference_assets') or []:
            if isinstance(ref, dict) and ref.get('enabled') is not False and ref.get('role') == 'previs_all' and ref.get('path'):
                return str(ref['path'])
    return None


def _normalize_ref_characters(raw_chars, default_char=None):
    if isinstance(raw_chars, str):
        items = [c.strip() for c in raw_chars.split(',') if c.strip()]
    elif isinstance(raw_chars, list):
        items = [str(c).strip() for c in raw_chars if str(c).strip()]
    else:
        items = []
    if not items and default_char:
        items = [str(default_char).strip()]
    return items


def prepare_and_write_panel(master, build_dir, panel_id, raw_item, project_root=None, mode='agent_skill'):
    page, panel = _find_panel(master, panel_id)
    rules = load_qwen_rules(project_root=project_root)
    expected_hash = visual_source_hash(master, page, panel)

    if not isinstance(raw_item, dict):
        raise ValueError(f'{panel_id}: コンパイル結果JSONはオブジェクトが必要です')

    vis = panel.get('visual') or {}
    ref_chars = _normalize_ref_characters(
        raw_item.get('characters') or raw_item.get('reference_characters'),
        default_char=vis.get('character'),
    )
    if raw_item.get('generation_mode'):
        gen_mode = raw_item['generation_mode']
    elif raw_item.get('previs_image'):
        gen_mode = 'test_b_previs'
    elif len(ref_chars) >= 2:
        gen_mode = 'test_c_multi'
    else:
        gen_mode = 'test_a_single'
    previs_rel = _resolve_panel_previs_rel(panel, raw_item, gen_mode)

    if 'visual_prompt' in raw_item and raw_item['visual_prompt']:
        visual_prompt = raw_item['visual_prompt']
        negative_prompt = raw_item.get('negative_prompt') or rules['default_negative_prompt']
        background_prompt = raw_item.get('background_prompt') or ''
        validate_qwen_prompt_safety(
            visual_prompt,
            negative_prompt=negative_prompt,
            background_prompt=background_prompt,
            rules=rules,
            mode=gen_mode,
        )
    else:
        visual_prompt, negative_prompt = build_qwen_prompt_fields(
            pose_en=raw_item['pose_en'],
            expression_en=raw_item['expression_en'],
            shot=raw_item.get('shot') or vis.get('shot', 'medium'),
            background_en=raw_item.get('background_en', ''),
            rules=rules,
            extra_neg=raw_item.get('extra_negative', ''),
            mode=gen_mode,
        )
        background_prompt = raw_item.get('background_en', '')

    overrides = dict(rules.get('default_workflow_overrides') or {})
    overrides['mode'] = gen_mode
    if len(ref_chars) >= 2 or raw_item.get('characters') or raw_item.get('reference_characters'):
        overrides['reference_characters'] = ','.join(ref_chars)
    if previs_rel:
        overrides['previs_image'] = previs_rel
    if previs_rel or gen_mode in ('test_b_previs', 'test_c_multi') or len(ref_chars) >= 2:
        overrides['openai_route'] = '/v1/chat/completions'
    if isinstance(raw_item.get('workflow_overrides'), dict):
        overrides.update(raw_item['workflow_overrides'])

    compiled = {
        'schema_version': '2.0',
        'panel_id': panel_id,
        'target_backend': 'qwen_edit',
        'source_visual_hash': expected_hash,
        'compiler_skill': {
            'id': rules.get('compiler_skill_id', 'manga-compiler-qwen-edit'),
            'version': rules.get('version', '1.0.0'),
            'mode': mode,
        },
        'visual_prompt': visual_prompt,
        'negative_prompt': negative_prompt,
        'pose_hint': raw_item.get('pose_hint') or raw_item.get('pose_en') or vis.get('pose', ''),
        'workflow_id': raw_item.get('workflow_id') or vis.get('character') or 'default',
        'workflow_overrides': overrides,
        'planner': raw_item.get('planner') or f"skill:manga-compiler-qwen-edit@{rules.get('version', '1.0.0')}",
    }
    if background_prompt:
        compiled['background_prompt'] = background_prompt
    if raw_item.get('compiler_notes'):
        compiled['compiler_notes'] = str(raw_item['compiler_notes'])[:2000]

    validate_visual_plan(compiled)
    out_path = Path(build_dir) / 'prompts' / 'qwen_edit' / f'{panel_id}.json'
    write_json(out_path, compiled)
    return out_path, compiled


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8', errors='replace')

    ap = argparse.ArgumentParser(description='MangaGitFlow Qwen-Image-Edit Visual Compiler Skill CLI')
    sub = ap.add_subparsers(dest='cmd', required=True)

    for name in ('status', 'inspect', 'write', 'batch-write', 'validate-plan'):
        p = sub.add_parser(name)
        p.add_argument('master')
        p.add_argument('--build', default='build')
        p.add_argument('--config', default='config/builder.json')
        if name == 'status':
            p.add_argument('--json', action='store_true')
        if name in ('inspect', 'write'):
            p.add_argument('--panel', required=True)
        if name in ('write', 'batch-write'):
            p.add_argument('--input', required=True)
            p.add_argument('--mode', default='agent_skill')

    args = ap.parse_args()
    master = read_json(args.master)
    if master is None:
        raise ValueError(f'正本JSONが見つかりません: {args.master}')
    project_root = resolve_project_root(master_path=args.master)
    settings = read_json(args.config, {'mode': 'mock', 'target_backend': 'qwen_edit'})

    if args.cmd == 'status':
        cmd_status(master, settings, args.build, as_json=args.json)
    elif args.cmd == 'inspect':
        cmd_inspect(master, settings, args.build, args.panel, project_root)
    elif args.cmd == 'write':
        raw_item = read_json(args.input)
        out_path, _ = prepare_and_write_panel(master, args.build, args.panel, raw_item, project_root=project_root, mode=args.mode)
        print(json.dumps({'action': 'written', 'panel_id': args.panel, 'path': str(out_path)}, ensure_ascii=False))
    elif args.cmd == 'batch-write':
        bundle = read_json(args.input)
        items = bundle.get('panels', bundle) if isinstance(bundle, dict) else bundle
        if isinstance(items, dict):
            pairs = list(items.items())
        elif isinstance(items, list):
            pairs = [(it['panel_id'], it) for it in items]
        else:
            raise ValueError('batch-write input must be a list or {panel_id: {...}} object')
        written = []
        for pid, item in pairs:
            out_path, _ = prepare_and_write_panel(master, args.build, pid, item, project_root=project_root, mode=args.mode)
            written.append({'panel_id': pid, 'path': str(out_path)})
        print(json.dumps({'action': 'batch_written', 'count': len(written), 'items': written}, ensure_ascii=False))
    elif args.cmd == 'validate-plan':
        rules = load_qwen_rules(project_root=project_root)
        checked = 0
        for page, panel in _iter_panels(master):
            if panel.get('no_figures'):
                continue
            info = inspect_visual_plan_status(args.build, master, page, panel, settings=_qwen_settings(settings))
            if info['status'] != 'valid':
                raise ValueError(f"{panel['id']}: invalid/stale qwen_edit plan ({info['status']})")
            plan = info['plan']
            validate_qwen_prompt_safety(
                plan['visual_prompt'],
                negative_prompt=plan.get('negative_prompt', ''),
                background_prompt=plan.get('background_prompt', ''),
                rules=rules,
                mode=(plan.get('workflow_overrides') or {}).get('mode', 'test_a_single'),
            )
            checked += 1
        print(json.dumps({'action': 'validated', 'checked': checked}, ensure_ascii=False))


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(1)
