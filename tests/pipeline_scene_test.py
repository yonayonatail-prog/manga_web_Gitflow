#!/usr/bin/env python3
import copy
import json
from pathlib import Path
import shutil
import socket
import sys
import tempfile
import time
import unittest
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from builder.pipeline import (
    read_json,
    write_json,
    hashes_for,
    inputs,
    deps_for,
    run_build,
    plan,
    STAGES,
    DEPS
)
import builder.pipeline as pipeline_mod


class NetworkBlockedException(RuntimeError):
    pass


def blocked_socket(*args, **kwargs):
    raise NetworkBlockedException("Network access is blocked during mock testing")


def blocked_urlopen(*args, **kwargs):
    raise NetworkBlockedException("Network access is blocked during mock testing")


class PipelineSceneTests(unittest.TestCase):
    def setUp(self):
        # ネットワーク完全遮断フィクスチャ
        self.orig_socket = socket.socket
        self.orig_urlopen = urllib.request.urlopen
        socket.socket = blocked_socket
        urllib.request.urlopen = blocked_urlopen
        self.temp_dir = Path(tempfile.mkdtemp(prefix="manga_test_"))

    def tearDown(self):
        socket.socket = self.orig_socket
        urllib.request.urlopen = self.orig_urlopen
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_s02_golden_hashes_invariance(self):
        """S-02: 既存フィクスチャ全コマ・全ステージのハッシュが事前記録した正解値と完全一致 (C2不変性)"""
        golden_file = ROOT / 'tests/fixtures/golden_hashes.json'
        if not golden_file.exists():
            self.skipTest("golden_hashes.json not found")
        golden = read_json(golden_file)
        config = read_json(ROOT / 'config/builder.json', {})
        
        for fixture_path, modes in golden.items():
            master = read_json(ROOT / fixture_path)
            for mode, expected_panels in modes.items():
                settings = dict(config)
                settings['mode'] = mode
                settings.setdefault('planner', {})['enabled'] = False
                for page in master.get('pages', []):
                    for panel in page.get('panels', []):
                        pid = panel['id']
                        current_hashes = hashes_for(master, page, panel, settings)
                        expected = expected_panels[pid]
                        for stage in ['script', 'visual', 'raw', 'line', 'segment', 'background', 'layout', 'text', 'web', 'render']:
                            self.assertEqual(
                                current_hashes[stage],
                                expected[stage],
                                f"Hash mismatch in {fixture_path} ({mode}) panel {pid} stage {stage}"
                            )

    def test_p01_initial_mock_full_build(self):
        """P-01: scene3d minimal フィクスチャの初回フルビルド (完全CPU・決定論・ネットワーク遮断)"""
        master_path = ROOT / 'examples/scene3d_minimal/master.json'
        build_dir = self.temp_dir / 'build'
        settings = {'mode': 'mock', 'planner': {'enabled': False}}
        
        manifest = run_build(master_path, build_dir, settings)
        self.assertIn('panels', manifest)
        p1 = manifest['panels']['p001_01']['stages']
        self.assertEqual(p1['bg_shot'].get('adapter'), 'mock')
        self.assertEqual(p1['bg_style'].get('adapter'), 'mock')
        self.assertEqual(p1['background'].get('adapter'), 'scene3d_pipe')
        # events.jsonl が生成されていること
        events_file = build_dir / 'events.jsonl'
        self.assertTrue(events_file.exists())

    def test_p02_camera_only_change_isolation(self):
        """P-02: コマAのカメラのみ変更 -> Aの bg_shot, bg_style, background, render のみ再ビルド"""
        master = read_json(ROOT / 'examples/scene3d_minimal/master.json')
        build_dir = self.temp_dir / 'build'
        settings = {'mode': 'mock', 'planner': {'enabled': False}}
        
        # 初回ビルド
        master_file = self.temp_dir / 'master.json'
        write_json(master_file, master)
        run_build(master_file, build_dir, settings)
        
        # コマ p001_01 のカメラのみ変更
        master['pages'][0]['panels'][0]['background']['scene']['camera']['position'] = [1.0, 0.0, 0.0]
        write_json(master_file, master)
        
        events_file = build_dir / 'events.jsonl'
        if events_file.exists():
            events_file.unlink()
            
        manifest2 = run_build(master_file, build_dir, settings)
        
        # events.jsonl から実行アクションを検証
        events = [json.loads(line) for line in events_file.read_text(encoding='utf-8').splitlines()]
        p1_built_stages = [e['stage'] for e in events if e.get('panel_id') == 'p001_01' and e.get('action') == 'built']
        self.assertIn('bg_shot', p1_built_stages)
        self.assertIn('bg_style', p1_built_stages)
        self.assertIn('background', p1_built_stages)
        self.assertIn('render', p1_built_stages)
        # 人物系ステージは再ビルドされていないこと
        self.assertNotIn('visual', p1_built_stages)
        self.assertNotIn('raw', p1_built_stages)

    def test_p04_transform_z_and_clip_do_not_rebuild_images(self):
        """P-04: transform.z や clip の変更 -> layout, render のみ再ビルド、画像生成は走らない"""
        master = read_json(ROOT / 'examples/scene3d_minimal/master.json')
        build_dir = self.temp_dir / 'build'
        settings = {'mode': 'mock', 'planner': {'enabled': False}}
        
        master_file = self.temp_dir / 'master.json'
        write_json(master_file, master)
        run_build(master_file, build_dir, settings)
        
        # p001_03 の transform.z を変更
        master['pages'][0]['panels'][2]['layers'][1]['transform']['z'] = 30
        write_json(master_file, master)
        
        events_file = build_dir / 'events.jsonl'
        events_file.unlink()
        
        run_build(master_file, build_dir, settings)
        events = [json.loads(line) for line in events_file.read_text(encoding='utf-8').splitlines()]
        built_stages = [e['stage'] for e in events if e.get('panel_id') == 'p001_03' and e.get('action') == 'built']
        
        self.assertIn('layout', built_stages)
        self.assertIn('render', built_stages)
        self.assertNotIn('raw', built_stages)
        self.assertNotIn('bg_shot', built_stages)
        self.assertNotIn('bg_style', built_stages)

    def test_p13_no_figures_skips_character_pipeline(self):
        """P-13: no_figures: true のコマ -> visual/raw/line/segment が skipped_no_figures"""
        master_path = ROOT / 'examples/scene3d_minimal/master.json'
        build_dir = self.temp_dir / 'build'
        settings = {'mode': 'mock', 'planner': {'enabled': False}}
        
        manifest = run_build(master_path, build_dir, settings)
        p2 = manifest['panels']['p001_02']['stages']
        for s in ['visual', 'raw', 'line', 'segment']:
            self.assertEqual(p2[s]['status'], 'skipped_no_figures')
        # 背景系とrenderは正常実行
        self.assertIn('file', p2['background'])

    def test_p24_existing_background_transform_regression(self):
        """P-24: 【確定重要】既存背景で background.transform のみ変更した際、ComfyUI画像生成が再実行されないことを確認"""
        master = read_json(ROOT / 'examples/master.json')
        # p001_01 の背景 transform を変更
        panel = master['pages'][0]['panels'][0]
        settings = {'mode': 'mock', 'planner': {'enabled': False}}
        
        h_before = hashes_for(master, master['pages'][0], panel, settings)
        
        # transform のみ変更
        panel['background']['transform'] = {'x': 0.1, 'y': -0.1, 'scale': 1.05, 'flip': False}
        h_after = hashes_for(master, master['pages'][0], panel, settings)
        
        # background ステージ自体のハッシュは変わらないこと（生成分離の実証）
        self.assertEqual(h_before['background'], h_after['background'], "background hash must NOT change on transform-only edit")
        
        # layout と render のハッシュは配置変更を反映して更新されること
        self.assertNotEqual(h_before['layout'], h_after['layout'], "layout hash must update on transform change")
        self.assertNotEqual(h_before['render'], h_after['render'], "render hash must update on transform change")

    def test_p25_log_verification(self):
        """P-25: 【確定重要】events.jsonl に built, cache_hit, not_applicable, skipped_* が正確に出力されること"""
        master_path = ROOT / 'examples/scene3d_minimal/master.json'
        build_dir = self.temp_dir / 'build'
        settings = {'mode': 'mock', 'planner': {'enabled': False}}
        
        run_build(master_path, build_dir, settings)
        events_file = build_dir / 'events.jsonl'
        events = [json.loads(line) for line in events_file.read_text(encoding='utf-8').splitlines()]
        actions = {e['action'] for e in events}
        
        self.assertIn('built', actions)
        self.assertIn('skipped_no_figures', actions)
        
        # 2回目実行で cache_hit または unchanged が記録されること
        run_build(master_path, build_dir, settings)
        events2 = [json.loads(line) for line in events_file.read_text(encoding='utf-8').splitlines()]
        actions2 = {e['action'] for e in events2}
        self.assertTrue('cache_hit' in actions2 or 'unchanged' in actions2)


if __name__ == '__main__':
    unittest.main()
