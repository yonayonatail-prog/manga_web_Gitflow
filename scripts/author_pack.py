#!/usr/bin/env python3
"""Deterministic starter pack from SPEAKER：dialogue lines; optional LLM authoring."""
import argparse
import copy
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from builder.pipeline import validate, write_json, request_json


def author(text):
    template = json.loads((ROOT / 'examples/master.json').read_text(encoding='utf-8'))
    lines = []
    for line in text.splitlines():
        match = re.match(r'^([^：:]{1,30})[：:]\s*(.+)$', line.strip())
        if match:
            lines.append(match.groups())
    if not lines:
        raise ValueError('話者：台詞 の行を1つ以上指定してください。自由な脚本の演出判断には同梱Skillを使ってください。')
    heading = re.search(r'^#\s+(.+)$', text, re.MULTILINE)
    template['title'] = heading.group(1) if heading else '新しい漫画'
    template['characters'] = [{'id': f'char_{i + 1:02}', 'name': name, 'prompt': f'manga character named {name}; consistent identity, clean lineart'} for i, name in enumerate(dict.fromkeys(name for name, _ in lines))]
    template['pages'] = []
    for start in range(0, len(lines), 3):
        group = lines[start:start + 3]
        page_num = start // 3 + 1
        page = {'id': f'page_{page_num:03}', 'scene_id': 'after_school', 'layout_id': '3step_emphasis' if len(group) == 3 else '2A' if len(group) == 2 else 'full', 'panels': []}
        for i, (name, dialogue) in enumerate(group):
            panel = copy.deepcopy(json.loads((ROOT / 'examples/master.json').read_text(encoding='utf-8'))['pages'][0]['panels'][i])
            character = next(c for c in template['characters'] if c['name'] == name)
            panel['id'] = f'p{page_num:03}_{i + 1:02}'
            panel['visual']['character'] = character['id']
            panel['direction'] = f'{name}の発話。構図・表情は脚本に合わせて調整。'
            panel['dialogue'][0].update({'id': f'd{page_num:03}_{i + 1:02}', 'speaker': character['id'], 'text': dialogue})
            page['panels'].append(panel)
        template['pages'].append(page)
    return template


def main():
    parser = argparse.ArgumentParser(description='脚本から編集可能な正本JSONの初稿を作成')
    parser.add_argument('scenario')
    parser.add_argument('--output', default='build/authored/master.json')
    parser.add_argument('--allow-canonical-output', action='store_true', help='明示的に master/script.json への出力を許可する')
    parser.add_argument('--api-base', help='Optional OpenAI-compatible authoring endpoint; otherwise deterministic starter')
    parser.add_argument('--model')
    args = parser.parse_args()
    text = Path(args.scenario).read_text(encoding='utf-8-sig')
    if args.api_base:
        if not args.model:
            parser.error('--api-base requires --model')
        example = json.loads((ROOT / 'examples/master.json').read_text(encoding='utf-8'))
        response = request_json(args.api_base.rstrip('/') + '/chat/completions', {'model': args.model, 'temperature': .3, 'messages': [{'role': 'system', 'content': 'Create a complete manga master pack. Return JSON only matching this example contract, stable IDs, no artwork text. Allowed layouts: 3step_emphasis (3), 3_vertical_focus (3), 4_grid (4), 2A (2), full (1), custom. Preserve the story. Example: ' + json.dumps(example, ensure_ascii=False)}, {'role': 'user', 'content': text}]}, timeout=300)
        content = response['choices'][0]['message']['content'].strip().removeprefix('```json').removeprefix('```').removesuffix('```').strip()
        master = json.loads(content)
    else:
        master = author(text)
    validate(master)
    output = Path(args.output)
    canonical_master = (ROOT / 'master' / 'script.json').resolve()
    if output.resolve() == canonical_master and not args.allow_canonical_output:
        raise ValueError('正本 master/script.json への直接出力は禁止されています。build/authored/master.json 等に出力し、Studio の読み込み＋承認コミットで反映してください。')
    if output.exists():
        raise ValueError('既存の正本を上書きしません。別の--outputで初稿を作ってStudioへ読み込んでください。')
    write_json(output, master)
    print(str(output))


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
