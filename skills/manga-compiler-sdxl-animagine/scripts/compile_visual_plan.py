#!/usr/bin/env python3
"""CLI helper for skills/manga-compiler-sdxl-animagine.

Inspects canonical Japanese panel intents, checks stale/missing states against
source_visual_hash, and validates/writes compiled visual plans under
build/prompts/<panel_id>.json without touching master/script.json.
"""
import argparse
import json
from pathlib import Path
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
    resolve_target_backend,
    validate_visual_plan,
    visual_source_hash,
    visual_source_payload,
)


def _iter_panels(master):
    for page in master.get('pages', []):
        for panel in page.get('panels', []):
            yield page, panel


def _find_panel(master, panel_id):
    for page, panel in _iter_panels(master):
        if panel.get('id') == panel_id:
            return page, panel
    raise ValueError(f'指定されたコマIDが正本に見つかりません: {panel_id}')


def cmd_status(master, settings, build_dir, as_json=False):
    rows = []
    counts = {'valid': 0, 'stale': 0, 'missing': 0, 'backend_mismatch': 0, 'invalid': 0, 'locked_skip': 0, 'no_figures': 0}
    for page, panel in _iter_panels(master):
        pid = panel['id']
        if (panel.get('asset') or {}).get('locked'):
            status = 'locked_skip'
            info = {'status': status, 'expected_hash': visual_source_hash(master, page, panel), 'target_backend': resolve_target_backend(settings), 'path': None}
        else:
            info = inspect_visual_plan_status(build_dir, master, page, panel, settings=settings)
            status = info['status']
        counts[status] = counts.get(status, 0) + 1
        rows.append({
            'panel_id': pid,
            'status': status,
            'has_japanese_intent': has_japanese_visual_intent(master, panel),
            'expected_hash': info.get('expected_hash'),
            'target_backend': info.get('target_backend'),
            'path': info.get('path'),
            **({'error': info['error']} if info.get('error') else {}),
        })
    result = {'target_backend': resolve_target_backend(settings), 'counts': counts, 'panels': rows}
    if as_json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"Backend: {result['target_backend']} | Counts: {json.dumps(counts, ensure_ascii=False)}")
        for r in rows:
            jp_tag = ' [JP]' if r['has_japanese_intent'] else ''
            print(f"  - {r['panel_id']}: {r['status']}{jp_tag}")
    return result


def cmd_inspect(master, settings, build_dir, panel_id, project_root):
    page, panel = _find_panel(master, panel_id)
    guidance = load_compiler_skill_guidance(ROOT, settings, project_root=project_root)
    info = inspect_visual_plan_status(build_dir, master, page, panel, settings=settings)
    char_id = (panel.get('visual') or {}).get('character')
    char_profile = (guidance.get('rules', {}).get('characters') or {}).get(char_id)
    out = {
        'panel_id': panel_id,
        'target_backend': guidance['backend'],
        'skill_id': guidance['skill_id'],
        'skill_version': guidance['version'],
        'status': info['status'],
        'source_visual_hash': visual_source_hash(master, page, panel),
        'source_intent': visual_source_payload(master, page, panel),
        'character_profile': char_profile,
        'compiler_rules': guidance.get('rules', {}),
        'existing_plan': info.get('plan'),
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return out


def _prepare_and_write_panel(master, settings, build_dir, panel_id, raw_item, project_root, mode='agent_skill', allow_ja=False, allow_forbidden=False):
    page, panel = _find_panel(master, panel_id)
    guidance = load_compiler_skill_guidance(ROOT, settings, project_root=project_root)
    rules = guidance.get('rules', {})
    expected_hash = visual_source_hash(master, page, panel)

    if not isinstance(raw_item, dict):
        raise ValueError(f'{panel_id}: コンパイル結果JSONはオブジェクトが必要です')

    for field in ('visual_prompt', 'negative_prompt', 'background_prompt'):
        val = raw_item.get(field)
        if val and not allow_ja and contains_japanese(val):
            raise ValueError(f'{panel_id}: {field} に日本語が残っています（英語/タグへコンパイルしてください。許容する場合は --allow-ja）')

    vp_lower = str(raw_item.get('visual_prompt') or '').lower()
    if not allow_forbidden:
        for bad in rules.get('forbidden_foreground_tokens', []):
            if bad.lower() in vp_lower:
                raise ValueError(f'{panel_id}: visual_prompt に禁止トークン "{bad}" が含まれています')

    vis = panel.get('visual') or {}
    default_wf = vis.get('character') or 'default'
    compiled = {
        'schema_version': '2.0',
        'panel_id': panel_id,
        'target_backend': raw_item.get('target_backend') or guidance['backend'],
        'source_visual_hash': expected_hash,
        'compiler_skill': {
            'id': guidance['skill_id'],
            'version': guidance['version'],
            'mode': mode,
        },
        'visual_prompt': raw_item['visual_prompt'],
        'negative_prompt': raw_item.get('negative_prompt', rules.get('default_negative_prompt', '')),
        'pose_hint': raw_item.get('pose_hint', vis.get('pose', '')),
        'workflow_id': raw_item.get('workflow_id') or default_wf,
        'planner': raw_item.get('planner') or f"skill:{guidance['skill_id']}@{guidance['version']}",
    }
    if 'background_prompt' in raw_item and raw_item['background_prompt'] is not None:
        compiled['background_prompt'] = raw_item['background_prompt']
    if isinstance(raw_item.get('workflow_overrides'), dict):
        compiled['workflow_overrides'] = raw_item['workflow_overrides']
    if raw_item.get('compiler_notes'):
        compiled['compiler_notes'] = str(raw_item['compiler_notes'])[:2000]
    if isinstance(raw_item.get('manual_edits'), dict):
        compiled['manual_edits'] = raw_item['manual_edits']

    validate_visual_plan(compiled)
    out_path = Path(build_dir) / 'prompts' / f'{panel_id}.json'
    write_json(out_path, compiled)
    return out_path, compiled


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8', errors='replace')

    ap = argparse.ArgumentParser(description='MangaGitFlow SDXL Visual Compiler Skill CLI')
    sub = ap.add_subparsers(dest='cmd', required=True)

    for name in ('status', 'inspect', 'write', 'batch-write'):
        p = sub.add_parser(name)
        p.add_argument('master')
        p.add_argument('--build', default='build')
        p.add_argument('--config', default='config/local.json')
        if name == 'status':
            p.add_argument('--json', action='store_true')
        if name in ('inspect', 'write'):
            p.add_argument('--panel', required=True)
        if name in ('write', 'batch-write'):
            p.add_argument('--input', required=True)
            p.add_argument('--mode', choices=['agent_skill', 'manual_override'], default='agent_skill')
            p.add_argument('--allow-ja', action='store_true')
            p.add_argument('--allow-forbidden', action='store_true')

    args = ap.parse_args()
    project_root = resolve_project_root(master_path=args.master)
    master = read_json(args.master)
    if master is None:
        raise ValueError(f'正本JSONが見つかりません: {args.master}')
    settings = read_json(args.config, {'mode': 'comfy'})

    if args.cmd == 'status':
        cmd_status(master, settings, args.build, as_json=args.json)
    elif args.cmd == 'inspect':
        cmd_inspect(master, settings, args.build, args.panel, project_root)
    elif args.cmd == 'write':
        raw = sys.stdin.read() if args.input == '-' else Path(args.input).read_text(encoding='utf-8-sig')
        item = json.loads(raw)
        out_path, _ = _prepare_and_write_panel(
            master, settings, args.build, args.panel, item, project_root,
            mode=args.mode, allow_ja=args.allow_ja, allow_forbidden=args.allow_forbidden,
        )
        print(str(out_path))
    elif args.cmd == 'batch-write':
        raw = sys.stdin.read() if args.input == '-' else Path(args.input).read_text(encoding='utf-8-sig')
        bundle = json.loads(raw)
        items = bundle.items() if isinstance(bundle, dict) else [(x['panel_id'], x) for x in bundle]
        written = []
        for pid, item in items:
            out_path, _ = _prepare_and_write_panel(
                master, settings, args.build, pid, item, project_root,
                mode=args.mode, allow_ja=args.allow_ja, allow_forbidden=args.allow_forbidden,
            )
            written.append(str(out_path))
        print(json.dumps({'written': written, 'count': len(written)}, ensure_ascii=False))


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(1)
