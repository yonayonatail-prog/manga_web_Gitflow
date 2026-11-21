#!/usr/bin/env python3
"""
MangaGitFlow v0.3 Phase 0: 既存フィクスチャの全コマ・全ステージのハッシュ正解値を記録する。
変更前に記録し、v0.3実装後（新機能を使わない既存文書）で1ビットも変わらないことを保証する (S-02 / C2)。
"""
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from builder.pipeline import read_json, hashes_for

FIXTURES = [
    ROOT / 'examples/master.json',
    ROOT / 'examples/live/master.json',
]

OUTPUT = ROOT / 'tests/fixtures/golden_hashes.json'


def main():
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    results = {}
    config = read_json(ROOT / 'config/builder.json', {})
    
    for fixture in FIXTURES:
        if not fixture.exists():
            continue
        rel = str(fixture.relative_to(ROOT)).replace('\\', '/')
        master = read_json(fixture)
        results[rel] = {'mock': {}, 'comfy': {}}
        
        for mode in ['mock', 'comfy']:
            settings = dict(config)
            settings['mode'] = mode
            settings.setdefault('planner', {})['enabled'] = False
            
            for page in master.get('pages', []):
                for panel in page.get('panels', []):
                    panel_id = panel['id']
                    h = hashes_for(master, page, panel, settings)
                    results[rel][mode][panel_id] = h

    OUTPUT.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding='utf-8')
    print(f"Recorded golden hashes for {len(results)} fixtures to {OUTPUT.relative_to(ROOT)}")


if __name__ == '__main__':
    main()
