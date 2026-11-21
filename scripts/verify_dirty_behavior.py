import copy
import hashlib
import json
from pathlib import Path
import shutil
import sys

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from builder.pipeline import (
    ROOT,
    hashes_for,
    inputs,
    plan
)

def run_verification():
    with open(ROOT / 'master' / 'script.json', 'r', encoding='utf-8') as f:
        master = json.load(f)

    settings = {
        'mode': 'mock',
        'workflows': {},
        'planner': {'enabled': False}
    }

    override_dir = ROOT / 'master' / 'overrides' / '_demo_p001_03'
    override_dir.mkdir(parents=True, exist_ok=True)
    img_file = override_dir / 'v001.png'

    try:
        # Step 1: 初期ネーム画像作成
        img_file.write_bytes(b'initial_human_sketch_bytes_v1')
        sha_v1 = hashlib.sha256(b'initial_human_sketch_bytes_v1').hexdigest()

        page = master['pages'][0]
        panel = copy.deepcopy(page['panels'][0])
        panel['id'] = 'p001_01'
        panel['human_name_override'] = {
            'image_path': 'master/overrides/_demo_p001_03/v001.png',
            'reference_scope': 'panel',
            'visual_prompt': '主人公を右手前に大きく、相手を左奥に配置',
            'issue_type': 'staging_and_pacing',
            'reason': '視線誘導の逆流'
        }

        h_step1 = hashes_for(master, page, panel, settings)
        print("=== Step 1: Initial Override Registered ===")
        print(f"Image SHA-256: {sha_v1}")
        print(f"Visual Stage Hash (Planner Input): {h_step1['visual']}")
        print(f"Raw Stage Hash (Comfy Input):      {h_step1['raw']}")

        # Step 2: PNG画像のみ差し替え (v2)
        img_file.write_bytes(b'revised_human_sketch_bytes_v2')
        sha_v2 = hashlib.sha256(b'revised_human_sketch_bytes_v2').hexdigest()

        h_step2 = hashes_for(master, page, panel, settings)
        print("\n=== Step 2: PNG Image Modified (v1 -> v2) ===")
        print(f"New Image SHA-256: {sha_v2}")
        print(f"Visual Stage Hash: {h_step2['visual']}")
        print(f"Raw Stage Hash:    {h_step2['raw']}")
        print(f"-> Visual Hash Unchanged? {h_step1['visual'] == h_step2['visual']} (Planner NOT re-executed)")
        print(f"-> Raw Hash Changed?     {h_step1['raw'] != h_step2['raw']} (Dirty detected)")

        # Step 3: visual_prompt のみを変更
        panel['human_name_override']['visual_prompt'] = '主人公を中央にクローズアップ、背景に相手の影'
        h_step3 = hashes_for(master, page, panel, settings)
        print("\n=== Step 3: visual_prompt Modified ===")
        print(f"Visual Stage Hash: {h_step3['visual']}")
        print(f"Raw Stage Hash:    {h_step3['raw']}")
        print(f"-> Visual Hash Changed? {h_step2['visual'] != h_step3['visual']} (Planner re-run required)")

    finally:
        if override_dir.exists():
            shutil.rmtree(override_dir, ignore_errors=True)

if __name__ == '__main__':
    run_verification()
