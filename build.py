#!/usr/bin/env python3
"""python build.py master/script.json --mock [--panel p001_03 --from line]"""
import argparse
import json
from pathlib import Path
import sys
from builder.pipeline import ROOT, STAGES, read_json, run_build, plan, validate


def main():
    parser = argparse.ArgumentParser(description='JSON台本 → Qwen/ComfyUI → 透過漫画アセット → Web成果物')
    parser.add_argument('master', nargs='?', default='master/script.json')
    parser.add_argument('--output', default='build')
    parser.add_argument('--config', default='config/builder.json')
    parser.add_argument('--mock', action='store_true')
    parser.add_argument('--panel')
    parser.add_argument('--from', dest='from_stage', choices=STAGES)
    parser.add_argument('--force', action='store_true')
    parser.add_argument('--planner-only', action='store_true')
    parser.add_argument('--plan', action='store_true', help='Print dirty graph as JSON without building')
    parser.add_argument('--validate', action='store_true')
    parser.add_argument('--revision')
    args = parser.parse_args()
    settings = read_json(args.config, {'mode': 'mock', 'planner': {'enabled': False}})
    if args.mock:
        settings['mode'] = 'mock'
        settings.setdefault('planner', {})['enabled'] = False
    master = read_json(args.master)
    if master is None:
        raise ValueError('正本JSONが見つかりません: ' + args.master)
    validate(master)
    if args.validate:
        print('Valid master pack')
    elif args.plan:
        manifest = read_json(Path(args.output) / 'build_manifest.json', {'panels': {}})
        print(json.dumps(plan(master, settings, manifest, args.output), ensure_ascii=False))
    else:
        run_build(args.master, args.output, settings, args.panel, args.from_stage, args.force, args.planner_only, args.revision)
        print(json.dumps({'action': 'complete', 'viewer': str(Path(args.output) / 'viewer/index.html')}, ensure_ascii=False))


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
