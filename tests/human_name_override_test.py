import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from builder.pipeline import (
    ROOT,
    inputs,
    hashes_for,
    plan,
    validate,
    validate_human_name_overrides,
    resolve_human_override_path,
    human_override_sha256
)

class TestHumanNameOverride(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(ROOT / 'master' / 'script.json', 'r', encoding='utf-8') as f:
            cls.master = json.load(f)
        cls.settings = {
            'mode': 'mock',
            'workflows': {},
            'planner': {'enabled': False}
        }
        cls.test_override_dir = ROOT / 'master' / 'overrides' / '_test_panel'
        cls.test_override_dir.mkdir(parents=True, exist_ok=True)
        cls.test_png = cls.test_override_dir / 'v001.png'

    def setUp(self):
        self.test_png.write_bytes(b'fake_png_content_version_1')

    @classmethod
    def tearDownClass(cls):
        if cls.test_override_dir.exists():
            shutil.rmtree(cls.test_override_dir, ignore_errors=True)

    def test_path_resolution_and_security(self):
        # 1. 正常パスの解決
        valid_rel = 'master/overrides/_test_panel/v001.png'
        resolved = resolve_human_override_path(valid_rel)
        self.assertEqual(resolved, self.test_png.resolve())

        # 2. パストラバーサルの拒否
        with self.assertRaises(ValueError):
            resolve_human_override_path('master/overrides/_test_panel/../../secret.png')

        # 3. master/overrides 外のパスの拒否
        with self.assertRaises(ValueError):
            resolve_human_override_path('assets/image.png')

        # 4. 存在しないファイルの検知
        with self.assertRaises(FileNotFoundError):
            resolve_human_override_path('master/overrides/_test_panel/non_existent.png')

    def test_stage_input_separation(self):
        page = self.master['pages'][0]
        panel = copy.deepcopy(page['panels'][0])
        panel['human_name_override'] = {
            'image_path': 'master/overrides/_test_panel/v001.png',
            'reference_scope': 'panel',
            'visual_prompt': '主人公を右手前に配置、緊張感のある構図',
            'issue_type': 'staging_and_pacing',
            'reason': '視線誘導の逆流'
        }

        # visual stage: visual_prompt のみを含み、画像SHA-256やパスは含まない
        v_inp = inputs(self.master, page, panel, 'visual', self.settings)
        self.assertIn('human_name_override', v_inp)
        self.assertEqual(v_inp['human_name_override'], {'visual_prompt': '主人公を右手前に配置、緊張感のある構図'})
        self.assertNotIn('image_sha256', v_inp['human_name_override'])

        # raw stage: image_path と image_sha256 を含む
        r_inp = inputs(self.master, page, panel, 'raw', self.settings)
        self.assertIn('human_name_override', r_inp)
        self.assertEqual(r_inp['human_name_override']['image_path'], 'master/overrides/_test_panel/v001.png')
        expected_sha = hashlib.sha256(b'fake_png_content_version_1').hexdigest()
        self.assertEqual(r_inp['human_name_override']['image_sha256'], expected_sha)

    def test_image_change_dirty_isolation(self):
        master = copy.deepcopy(self.master)
        page = master['pages'][0]
        panel = page['panels'][0]
        panel_id = panel['id']
        other_panel = page['panels'][1]
        other_id = other_panel['id']

        # 対象コマに human_name_override を設定
        panel['human_name_override'] = {
            'image_path': 'master/overrides/_test_panel/v001.png',
            'reference_scope': 'panel',
            'visual_prompt': '初期プロンプト',
            'issue_type': 'staging_and_pacing'
        }

        # 初期ハッシュ計算
        self.test_png.write_bytes(b'png_initial_version')
        h1 = hashes_for(master, page, panel, self.settings)
        h1_other = hashes_for(master, page, other_panel, self.settings)

        # PNGの中身を1バイト変更
        self.test_png.write_bytes(b'png_modified_version')
        h2 = hashes_for(master, page, panel, self.settings)
        h2_other = hashes_for(master, page, other_panel, self.settings)

        # 検証1: visualステージ（Planner）のハッシュは不変であること（画像変更だけでPlanner再実行なし）
        self.assertEqual(h1['visual'], h2['visual'], "Visual (Planner) hash MUST NOT change on PNG modification")

        # 検証2: rawステージのハッシュは変化すること（再生成対象になる）
        self.assertNotEqual(h1['raw'], h2['raw'], "Raw stage hash MUST change when PNG content changes")

        # 検証3: 他のコマのハッシュは一切影響を受けないこと
        self.assertEqual(h1_other, h2_other, "Other panels must remain untouched")

        # 検証4: visual_prompt を変更した場合は visual ステージが変化すること
        panel['human_name_override']['visual_prompt'] = '更新プロンプト'
        h3 = hashes_for(master, page, panel, self.settings)
        self.assertNotEqual(h2['visual'], h3['visual'], "Visual hash MUST change when visual_prompt changes")

    def test_asset_locked_isolation(self):
        master = copy.deepcopy(self.master)
        page = master['pages'][0]
        panel = page['panels'][0]
        panel['asset'] = {
            'source': 'manual',
            'locked': True,
            'file': '/assets/ep02_p001_01.png'
        }
        panel['human_name_override'] = {
            'image_path': 'master/overrides/_test_panel/v001.png',
            'reference_scope': 'panel',
            'visual_prompt': 'ロック中コマのプロンプト'
        }

        # plan を生成したときに locked なコマは skipped になること
        manifest = {}
        with tempfile.TemporaryDirectory() as tmp_dir:
            planned = plan(master, self.settings, manifest, tmp_dir)
            p_entry = planned['panels'][panel['id']]
            self.assertEqual(p_entry['visual']['status'], 'skipped')
            self.assertEqual(p_entry['raw']['status'], 'skipped')

if __name__ == '__main__':
    unittest.main()
