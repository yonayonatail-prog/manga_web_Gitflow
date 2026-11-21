import copy
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
from pathlib import Path
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import urllib.parse
import urllib.request
import zlib

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from builder import pipeline  # noqa: E402
from builder.visual_compiler import (  # noqa: E402
    has_japanese_visual_intent,
    inspect_visual_plan_status,
    load_compiler_skill_guidance,
    resolve_target_backend,
    validate_visual_plan,
    visual_source_hash,
    visual_source_payload,
)


def make_png_bytes(width=16, height=16, rgba=(220, 200, 190, 255)):
    raw = bytearray()
    pixel = bytes(rgba)
    for _ in range(height):
        raw.append(0)
        raw.extend(pixel * width)

    def chunk(tag, data):
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack('!I', len(data)) + tag + data + struct.pack('!I', crc)

    ihdr = struct.pack('!IIBBBBB', width, height, 8, 6, 0, 0, 0)
    idat = zlib.compress(bytes(raw))
    return b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', ihdr) + chunk(b'IDAT', idat) + chunk(b'IEND', b'')


def make_japanese_master(include_locked=True, include_no_figures=False):
    panels = [
        {
            'id': 'p001_01',
            'direction': '夕暮れの屋上、返事をためらいながら視線を逸らす主人公。',
            'visual': {
                'character': 'ren',
                'shot': 'medium',
                'pose': '柵に手をかけて少し背を向け、肩をすくめる',
                'expression': 'ためらいがちに視線を伏せる',
                'prompt': '斜め逆光で輪郭を強調、髪が少し風になびく',
                'seed': 1001,
                'model': 'workflow_default',
                'width': 512,
                'height': 768,
            },
            'line': {'width': 1.2},
            'segment': {'target': 'person', 'invert': False, 'feather': 1.0},
            'layout': {'slot': 1, 'x': 0.0, 'y': 0.0, 'scale': 1.0, 'flip': False, 'rect': {'x': 0.0, 'y': 0.0, 'w': 1.0, 'h': 0.45}},
            'background': {
                'type': 'image',
                'prompt': '夕暮れの学校の屋上、金網と遠くの街並み',
            },
            'effects': [],
            'manual_override': False,
            'sfx': [],
            'asset': {'source': 'generated', 'locked': False, 'file': None},
            'dialogue': [
                {
                    'id': 'd001_01_01',
                    'speaker': 'ren',
                    'text': '……今すぐは、答えられない。',
                    'direction_note': '少し間を置いて小さく',
                    'direction': 'vertical',
                    'type': 'speech',
                    'balloon': {'x': 0.7, 'y': 0.07, 'w': 0.25, 'h': 0.5, 'shape': 'ellipse'},
                }
            ],
        }
    ]
    if include_locked:
        panels.append({
            'id': 'p001_02',
            'direction': '無言で頷き、一歩前に出る相手。',
            'visual': {
                'character': 'aoi',
                'shot': 'closeup',
                'pose': 'まっすぐ見つめて立ち止まる',
                'expression': '静かな決意を秘めた眼差し',
                'prompt': '落ち着いたモノクロトーン',
                'seed': 1002,
                'model': 'workflow_default',
                'width': 512,
                'height': 768,
            },
            'asset': {'source': 'manual', 'locked': True, 'file': '/assets/locked_aoi.png'},
            'line': {'width': 1.2},
            'segment': {'target': 'person', 'invert': False, 'feather': 1.0},
            'layout': {'slot': 2, 'x': 0.0, 'y': 0.0, 'scale': 1.0, 'flip': False, 'rect': {'x': 0.0, 'y': 0.48, 'w': 1.0, 'h': 0.25}},
            'background': {'type': 'tone'},
            'effects': [],
            'manual_override': False,
            'sfx': [],
            'dialogue': [
                {
                    'id': 'd001_02_01',
                    'speaker': 'aoi',
                    'text': '急がないよ。',
                    'direction': 'vertical',
                    'type': 'speech',
                    'balloon': {'x': 0.2, 'y': 0.1, 'w': 0.22, 'h': 0.45, 'shape': 'ellipse'},
                }
            ],
        })
    if include_no_figures:
        panels.append({
            'id': 'p001_03',
            'no_figures': True,
            'direction': '静かな夜空だけの余韻コマ。',
            'line': {'width': 1.0},
            'segment': {'target': 'person', 'invert': False, 'feather': 0.0},
            'layout': {'slot': len(panels) + 1, 'x': 0.0, 'y': 0.0, 'scale': 1.0, 'flip': False, 'rect': {'x': 0.0, 'y': 0.75, 'w': 1.0, 'h': 0.25}},
            'background': {'type': 'night'},
            'effects': [],
            'manual_override': False,
            'sfx': [],
            'asset': {'source': 'generated', 'locked': False, 'file': None},
            'dialogue': [],
        })

    return {
        'schema_version': '1.1',
        'title': 'テスト作品',
        'subtitle': '第一話',
        'page_size': {'width': 800, 'height': 1200},
        'style': {
            'visual': '繊細なペン画の日本のモノクロ青年漫画',
            'text': {'font_family': 'sans-serif', 'font_size': 20, 'line_height': 1.35},
        },
        'characters': [
            {
                'id': 'ren',
                'name': '蓮',
                'prompt': '黒髪短髪の男子高校生、細身の体型、学ランの上に薄手のカーディガン',
            },
            {
                'id': 'aoi',
                'name': '葵',
                'prompt': '肩までの黒髪ボブの女子高校生、落ち着いた目元、ブレザー制服',
            },
        ],
        'scenes': [
            {'id': 's01', 'name': '夕暮れの屋上', 'direction': '静かで切ない放課後の空気感'}
        ],
        'pages': [
            {'id': 'page_001', 'scene_id': 's01', 'layout_id': 'custom', 'panels': panels}
        ],
    }


def make_test_workflows(wf_dir):
    wf_dir = Path(wf_dir)
    wf_dir.mkdir(parents=True, exist_ok=True)
    raw_wf = {
        '1': {'class_type': 'CheckpointLoaderSimple', 'inputs': {'ckpt_name': 'animagine-xl-4.0-opt.safetensors'}},
        '2': {'class_type': 'CLIPTextEncode', 'inputs': {'text': '', 'clip': ['8', 1]}},
        '3': {'class_type': 'CLIPTextEncode', 'inputs': {'text': '', 'clip': ['8', 1]}},
        '4': {'class_type': 'EmptyLatentImage', 'inputs': {'width': 512, 'height': 768, 'batch_size': 1}},
        '5': {'class_type': 'KSampler', 'inputs': {'seed': 1, 'steps': 20, 'cfg': 7.0, 'sampler_name': 'euler', 'scheduler': 'normal', 'denoise': 1.0, 'model': ['8', 0], 'positive': ['2', 0], 'negative': ['3', 0], 'latent_image': ['4', 0]}},
        '6': {'class_type': 'VAEDecode', 'inputs': {'samples': ['5', 0], 'vae': ['1', 2]}},
        '7': {'class_type': 'SaveImage', 'inputs': {'filename_prefix': 'test', 'images': ['6', 0]}},
        '8': {'class_type': 'LoraLoaderModelOnly', 'inputs': {'lora_name': 'test.safetensors', 'strength_model': 0.8, 'model': ['1', 0]}},
    }
    line_wf = {
        '1': {'class_type': 'LoadImage', 'inputs': {'image': 'input.png'}},
        '2': {'class_type': 'AnylineDetector', 'inputs': {'image': ['1', 0]}},
        '3': {'class_type': 'SaveImage', 'inputs': {'filename_prefix': 'line', 'images': ['2', 0]}},
    }
    seg_wf = {
        '1': {'class_type': 'LoadImage', 'inputs': {'image': 'input.png'}},
        '3': {'class_type': 'CLIPTextEncode', 'inputs': {'text': 'person'}},
        '7': {'class_type': 'SaveImage', 'inputs': {'filename_prefix': 'seg', 'images': ['1', 0]}},
        '9': {'class_type': 'SaveImage', 'inputs': {'filename_prefix': 'mask', 'images': ['1', 0]}},
    }
    (wf_dir / 'raw.json').write_text(json.dumps(raw_wf), encoding='utf-8')
    (wf_dir / 'line.json').write_text(json.dumps(line_wf), encoding='utf-8')
    (wf_dir / 'seg.json').write_text(json.dumps(seg_wf), encoding='utf-8')
    return {
        'raw': {
            'workflow': str(wf_dir / 'raw.json'),
            'bindings': {
                'visual_prompt': '2.text',
                'negative_prompt': '3.text',
                'seed': '5.seed',
                'width': '4.width',
                'height': '4.height',
                'filename_prefix': '7.filename_prefix',
            },
            'outputs': {'image': '7'},
        },
        'line': {
            'workflow': str(wf_dir / 'line.json'),
            'bindings': {'input_image': '1.image', 'filename_prefix': '3.filename_prefix'},
            'outputs': {'image': '3'},
        },
        'segment': {
            'workflow': str(wf_dir / 'seg.json'),
            'bindings': {'input_image': '1.image', 'segment_target': '3.text', 'filename_prefix': '7.filename_prefix'},
            'outputs': {'image': '7', 'mask': '9'},
        },
        'background': {
            'workflow': str(wf_dir / 'raw.json'),
            'bindings': {
                'background_prompt': '2.text',
                'seed': '5.seed',
                'width': '4.width',
                'height': '4.height',
                'filename_prefix': '7.filename_prefix',
            },
            'outputs': {'image': '7'},
        },
    }


def start_mock_server(handler_cls):
    server = ThreadingHTTPServer(('127.0.0.1', 0), handler_cls)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread


class VisualCompilerContractTests(unittest.TestCase):
    def test_japanese_detection_and_hash_invariance(self):
        master = make_japanese_master(include_locked=False, include_no_figures=True)
        page = master['pages'][0]
        p1 = page['panels'][0]
        p_nof = page['panels'][1]

        self.assertTrue(has_japanese_visual_intent(master, p1))
        self.assertFalse(has_japanese_visual_intent(master, p_nof))

        base_hash = visual_source_hash(master, page, p1)

        # Dialogue, direction_note, layout, bg transform, seed, and line width must NOT change visual_source_hash
        m_nonvisual = copy.deepcopy(master)
        np1 = m_nonvisual['pages'][0]['panels'][0]
        np1['dialogue'][0]['text'] = '別の台詞に変更した'
        np1['dialogue'][0]['direction_note'] = 'さらに間を詰める'
        np1['layout']['x'] = 0.25
        np1['layout']['scale'] = 1.4
        np1['background']['transform'] = {'x': 0.1, 'y': -0.1, 'scale': 1.2, 'flip': True}
        np1['visual']['seed'] = 999999
        np1['line']['width'] = 2.5
        self.assertEqual(visual_source_hash(m_nonvisual, m_nonvisual['pages'][0], np1), base_hash)

        # Changes to canonical directional/visual intent MUST change visual_source_hash
        mutations = [
            ('pose', lambda m: m['pages'][0]['panels'][0]['visual'].__setitem__('pose', '後ろを振り返る')),
            ('expression', lambda m: m['pages'][0]['panels'][0]['visual'].__setitem__('expression', '切なげに微笑む')),
            ('prompt', lambda m: m['pages'][0]['panels'][0]['visual'].__setitem__('prompt', '強いコントラスト')),
            ('direction', lambda m: m['pages'][0]['panels'][0].__setitem__('direction', '風が強く吹く屋上')),
            ('char_prompt', lambda m: m['characters'][0].__setitem__('prompt', '黒髪短髪、制服のジャケット姿')),
            ('bg_prompt', lambda m: m['pages'][0]['panels'][0]['background'].__setitem__('prompt', '夜の屋上に変更')),
            ('hno', lambda m: m['pages'][0]['panels'][0].__setitem__('human_name_override', {'visual_prompt': '少し伏し目にする'})),
        ]
        for label, mutate in mutations:
            m2 = copy.deepcopy(master)
            mutate(m2)
            self.assertNotEqual(
                visual_source_hash(m2, m2['pages'][0], m2['pages'][0]['panels'][0]),
                base_hash,
                f'Expected hash change on {label}',
            )

    def test_validate_visual_plan_rejects_secrets_and_invalid_modes(self):
        with self.assertRaises(ValueError):
            validate_visual_plan({
                'panel_id': 'p1',
                'visual_prompt': '1boy',
                'negative_prompt': 'text',
                'pose_hint': 'stand',
                'workflow_id': 'ren',
                'planner': 'skill:test',
                'workflow_overrides': {'api_key': 'secret-123'},
            })
        with self.assertRaises(ValueError):
            validate_visual_plan({
                'panel_id': 'p1',
                'visual_prompt': '1boy',
                'negative_prompt': 'text',
                'pose_hint': 'stand',
                'workflow_id': 'ren',
                'planner': 'skill:test',
                'compiler_skill': {'id': 'test', 'version': '1.0.0', 'mode': 'unknown_mode'},
            })

    def test_skill_cli_status_inspect_write_and_guards(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp)
            (proj / 'master' / 'compiler_profiles').mkdir(parents=True)
            (proj / 'config').mkdir(parents=True)
            (proj / 'build').mkdir(parents=True)

            master = make_japanese_master(include_locked=True)
            master_path = proj / 'master' / 'script.json'
            raw_master_bytes = json.dumps(master, ensure_ascii=False, indent=2).encode('utf-8')
            master_path.write_bytes(raw_master_bytes)

            cfg_path = proj / 'config' / 'local.json'
            cfg_path.write_text(json.dumps({'mode': 'comfy', 'target_backend': 'sdxl_animagine'}), encoding='utf-8')

            overlay = {
                'version': '1.2.0',
                'characters': {'ren': {'tags': '1boy, dark short hair, school cardigan'}},
            }
            (proj / 'master' / 'compiler_profiles' / 'sdxl_animagine.json').write_text(
                json.dumps(overlay, ensure_ascii=False), encoding='utf-8'
            )

            cli = str(ROOT / 'skills' / 'manga-compiler-sdxl-animagine' / 'scripts' / 'compile_visual_plan.py')

            # 1. status --json
            st = subprocess.run(
                [sys.executable, cli, 'status', str(master_path), '--build', str(proj / 'build'), '--config', str(cfg_path), '--json'],
                capture_output=True, text=True, encoding='utf-8', check=True,
            )
            st_json = json.loads(st.stdout)
            self.assertEqual(st_json['counts']['missing'], 1)
            self.assertEqual(st_json['counts']['locked_skip'], 1)

            # 2. inspect merges overlay
            insp = subprocess.run(
                [sys.executable, cli, 'inspect', str(master_path), '--panel', 'p001_01', '--build', str(proj / 'build'), '--config', str(cfg_path)],
                capture_output=True, text=True, encoding='utf-8', check=True,
            )
            insp_json = json.loads(insp.stdout)
            self.assertEqual(insp_json['character_profile']['tags'], '1boy, dark short hair, school cardigan')
            self.assertEqual(insp_json['source_intent']['visual']['expression'], 'ためらいがちに視線を伏せる')

            # 3. reject Japanese output without --allow-ja
            bad_ja = proj / 'bad_ja.json'
            bad_ja.write_text(json.dumps({'visual_prompt': 'ためらいながら視線を逸らす'}, ensure_ascii=False), encoding='utf-8')
            r_ja = subprocess.run(
                [sys.executable, cli, 'write', str(master_path), '--panel', 'p001_01', '--input', str(bad_ja), '--build', str(proj / 'build'), '--config', str(cfg_path)],
                capture_output=True, text=True, encoding='utf-8',
            )
            self.assertNotEqual(r_ja.returncode, 0)

            # 4. reject forbidden foreground token 'silhouette'
            bad_tok = proj / 'bad_tok.json'
            bad_tok.write_text(json.dumps({'visual_prompt': '1boy, isolated subject silhouette, monochrome'}), encoding='utf-8')
            r_tok = subprocess.run(
                [sys.executable, cli, 'write', str(master_path), '--panel', 'p001_01', '--input', str(bad_tok), '--build', str(proj / 'build'), '--config', str(cfg_path)],
                capture_output=True, text=True, encoding='utf-8',
            )
            self.assertNotEqual(r_tok.returncode, 0)

            # 5. valid write writes build/prompts/p001_01.json without touching master
            good_in = proj / 'good.json'
            good_in.write_text(json.dumps({
                'visual_prompt': '1boy, dark short hair, looking down hesitantly, back lighting, white background, clean manga ink lineart',
                'negative_prompt': 'text, speech balloons, colored',
                'background_prompt': 'sunset rooftop fence, monochrome screentone',
                'workflow_overrides': {'cfg': 5.5, 'steps': 25},
                'compiler_notes': 'Compiled Japanese hesitation into gaze direction and back lighting',
            }), encoding='utf-8')
            subprocess.run(
                [sys.executable, cli, 'write', str(master_path), '--panel', 'p001_01', '--input', str(good_in), '--build', str(proj / 'build'), '--config', str(cfg_path)],
                capture_output=True, text=True, encoding='utf-8', check=True,
            )
            self.assertEqual(master_path.read_bytes(), raw_master_bytes)
            written = json.loads((proj / 'build' / 'prompts' / 'p001_01.json').read_text(encoding='utf-8'))
            self.assertEqual(written['schema_version'], '2.0')
            self.assertEqual(written['compiler_skill']['mode'], 'agent_skill')
            self.assertEqual(written['source_visual_hash'], insp_json['source_visual_hash'])

            # 6. status now valid; mutate pose -> stale
            st2 = subprocess.run(
                [sys.executable, cli, 'status', str(master_path), '--build', str(proj / 'build'), '--config', str(cfg_path), '--json'],
                capture_output=True, text=True, encoding='utf-8', check=True,
            )
            self.assertEqual(json.loads(st2.stdout)['counts']['valid'], 1)

            master['pages'][0]['panels'][0]['visual']['pose'] = '振り返って立ち上がる'
            master_path.write_text(json.dumps(master, ensure_ascii=False, indent=2), encoding='utf-8')
            st3 = subprocess.run(
                [sys.executable, cli, 'status', str(master_path), '--build', str(proj / 'build'), '--config', str(cfg_path), '--json'],
                capture_output=True, text=True, encoding='utf-8', check=True,
            )
            self.assertEqual(json.loads(st3.stdout)['counts']['stale'], 1)


class VisualCompilerPipelineTests(unittest.TestCase):
    def test_mock_mode_builds_japanese_master_offline_without_network(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp)
            (proj / 'master').mkdir()
            (proj / 'build' / 'assets').mkdir(parents=True)
            (proj / 'build' / 'assets' / 'locked_aoi.png').write_bytes(make_png_bytes())
            master = make_japanese_master(include_locked=True, include_no_figures=True)
            master_path = proj / 'master' / 'script.json'
            raw_before = json.dumps(master, ensure_ascii=False, indent=2)
            master_path.write_text(raw_before, encoding='utf-8')

            settings = {'mode': 'mock', 'characters': {}, 'workflows': {'raw': {}, 'line': {}, 'segment': {}, 'background': {}}}

            def forbid_network(*_args, **_kwargs):
                raise AssertionError('Network access is strictly forbidden in mock mode')

            with patch.object(socket, 'socket', side_effect=forbid_network), \
                 patch.object(urllib.request, 'urlopen', side_effect=forbid_network):
                manifest = pipeline.run_build(master_path, proj / 'build', settings, project_root=proj)

            self.assertIn('p001_01', manifest['panels'])
            self.assertEqual(manifest['panels']['p001_02']['stages']['segment']['file'], '/assets/locked_aoi.png')
            self.assertEqual(master_path.read_text(encoding='utf-8'), raw_before)

            # Mutate Japanese expression/pose on locked p001_02: locked panel survives without re-running raw/line
            master2 = copy.deepcopy(master)
            master2['pages'][0]['panels'][1]['visual']['pose'] = '大きく手を振る'
            master2['pages'][0]['panels'][1]['visual']['expression'] = '満面の笑顔'
            # Mutate dialogue on p001_01: dialogue-only edit keeps visual/raw/line/segment clean
            master2['pages'][0]['panels'][0]['dialogue'][0]['text'] = '……もう遅いよ。'
            plan_after = pipeline.plan(master2, settings, manifest, proj / 'build', project_root=proj)
            self.assertEqual(plan_after['panels']['p001_01']['visual']['status'], 'clean')
            self.assertEqual(plan_after['panels']['p001_01']['raw']['status'], 'clean')
            self.assertEqual(plan_after['panels']['p001_01']['text']['status'], 'dirty')
            self.assertEqual(plan_after['panels']['p001_02']['visual']['status'], 'skipped')
            self.assertEqual(plan_after['panels']['p001_02']['segment']['status'], 'clean')

    def test_comfy_mode_requires_compiled_plan_when_canonical_is_japanese(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp)
            (proj / 'master').mkdir()
            (proj / 'build').mkdir()
            master = make_japanese_master(include_locked=False)
            master_path = proj / 'master' / 'script.json'
            master_path.write_text(json.dumps(master, ensure_ascii=False, indent=2), encoding='utf-8')
            workflows = make_test_workflows(proj / 'wf')
            settings = {'mode': 'comfy', 'target_backend': 'sdxl_animagine', 'comfy_url': 'http://127.0.0.1:9', 'workflows': workflows, 'characters': {}}

            # Uncompiled Japanese raises explicit ValueError
            with self.assertRaises(ValueError) as ctx:
                pipeline.visual_plan(master, master['pages'][0], master['pages'][0]['panels'][0], settings, build_dir=proj / 'build', project_root=proj)
            self.assertIn('未コンパイル', str(ctx.exception))

            # Stale compiled plan raises explicit stale error
            stale_plan = {
                'schema_version': '2.0',
                'panel_id': 'p001_01',
                'target_backend': 'sdxl_animagine',
                'source_visual_hash': '0' * 64,
                'compiler_skill': {'id': 'manga-compiler-sdxl-animagine', 'version': '1.0.0', 'mode': 'agent_skill'},
                'visual_prompt': '1boy, old prompt',
                'negative_prompt': 'text',
                'pose_hint': 'stand',
                'workflow_id': 'ren',
                'planner': 'skill:manga-compiler-sdxl-animagine@1.0.0',
            }
            (proj / 'build' / 'prompts').mkdir(parents=True)
            (proj / 'build' / 'prompts' / 'p001_01.json').write_text(json.dumps(stale_plan), encoding='utf-8')
            with self.assertRaises(ValueError) as ctx2:
                pipeline.visual_plan(master, master['pages'][0], master['pages'][0]['panels'][0], settings, build_dir=proj / 'build', project_root=proj)
            self.assertIn('stale', str(ctx2.exception))

    def test_comfy_build_adopts_precompiled_skill_plan_and_dirty_propagation(self):
        captured_prompts = []
        png_bytes = make_png_bytes()

        class MockComfyHandler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def do_GET(self):
                if self.path == '/object_info':
                    info = {
                        k: {'input': {'required': {}}}
                        for k in ('CheckpointLoaderSimple', 'LoraLoaderModelOnly', 'CLIPTextEncode', 'EmptyLatentImage', 'KSampler', 'VAEDecode', 'SaveImage', 'LoadImage', 'AnylineDetector')
                    }
                    self.send_response(200)
                    self.send_header('Content-Type', 'application/json')
                    self.end_headers()
                    self.wfile.write(json.dumps(info).encode('utf-8'))
                    return
                if self.path.startswith('/history/'):
                    pid = self.path.split('/')[-1]
                    body = {
                        pid: {
                            'status': {'completed': True, 'status_str': 'success', 'messages': []},
                            'outputs': {
                                '3': {'images': [{'filename': f'{pid}_3.png', 'subfolder': '', 'type': 'output'}]},
                                '7': {'images': [{'filename': f'{pid}_7.png', 'subfolder': '', 'type': 'output'}]},
                                '9': {'images': [{'filename': f'{pid}_9.png', 'subfolder': '', 'type': 'output'}]},
                            },
                        }
                    }
                    self.send_response(200)
                    self.send_header('Content-Type', 'application/json')
                    self.end_headers()
                    self.wfile.write(json.dumps(body).encode('utf-8'))
                    return
                if self.path.startswith('/view?'):
                    self.send_response(200)
                    self.send_header('Content-Type', 'image/png')
                    self.end_headers()
                    self.wfile.write(png_bytes)
                    return
                self.send_response(404)
                self.end_headers()

            def do_POST(self):
                length = int(self.headers.get('Content-Length', '0'))
                raw = self.rfile.read(length)
                if self.path == '/upload/image':
                    self.send_response(200)
                    self.send_header('Content-Type', 'application/json')
                    self.end_headers()
                    self.wfile.write(json.dumps({'name': 'uploaded.png', 'subfolder': ''}).encode('utf-8'))
                    return
                if self.path == '/prompt':
                    payload = json.loads(raw.decode('utf-8'))
                    captured_prompts.append(payload['prompt'])
                    pid = f'job_{len(captured_prompts)}'
                    self.send_response(200)
                    self.send_header('Content-Type', 'application/json')
                    self.end_headers()
                    self.wfile.write(json.dumps({'prompt_id': pid}).encode('utf-8'))
                    return
                self.send_response(404)
                self.end_headers()

        server, _thread = start_mock_server(MockComfyHandler)
        try:
            port = server.server_address[1]
            with tempfile.TemporaryDirectory() as tmp:
                proj = Path(tmp)
                (proj / 'master').mkdir()
                (proj / 'build' / 'prompts').mkdir(parents=True)
                master = make_japanese_master(include_locked=False)
                master_path = proj / 'master' / 'script.json'
                master_path.write_text(json.dumps(master, ensure_ascii=False, indent=2), encoding='utf-8')

                workflows = make_test_workflows(proj / 'wf')
                settings = {
                    'mode': 'comfy',
                    'target_backend': 'sdxl_animagine',
                    'comfy_url': f'http://127.0.0.1:{port}',
                    'timeout_seconds': 30,
                    'workflows': workflows,
                    'characters': {},
                }

                page = master['pages'][0]
                panel = page['panels'][0]
                src_hash = visual_source_hash(master, page, panel)
                precompiled = {
                    'schema_version': '2.0',
                    'panel_id': 'p001_01',
                    'target_backend': 'sdxl_animagine',
                    'source_visual_hash': src_hash,
                    'compiler_skill': {'id': 'manga-compiler-sdxl-animagine', 'version': '1.0.0', 'mode': 'agent_skill'},
                    'visual_prompt': '1boy, dark short hair, leaning on railing, averting gaze, white background, clean manga ink lineart',
                    'negative_prompt': 'colored, text, speech balloons, blurry',
                    'background_prompt': 'sunset rooftop wire fence, orange gradient sky converted to monochrome screentone',
                    'pose_hint': 'shoulders slightly hunched',
                    'workflow_id': 'ren',
                    'workflow_overrides': {'cfg': 5.2, 'steps': 28, 'sampler_name': 'euler_ancestral', 'lora_strength_model': 0.65},
                    'planner': 'skill:manga-compiler-sdxl-animagine@1.0.0',
                }
                prompt_path = proj / 'build' / 'prompts' / 'p001_01.json'
                precompiled_text = json.dumps(precompiled, ensure_ascii=False, indent=2)
                prompt_path.write_text(precompiled_text, encoding='utf-8')

                manifest = pipeline.run_build(master_path, proj / 'build', settings, project_root=proj)

                # run_build MUST NOT overwrite external agent_skill file
                self.assertEqual(prompt_path.read_text(encoding='utf-8'), precompiled_text)

                # Verify Comfy received English compiled prompts and workflow_overrides without Japanese
                raw_job = captured_prompts[0]
                self.assertEqual(raw_job['2']['inputs']['text'], precompiled['visual_prompt'])
                self.assertEqual(raw_job['3']['inputs']['text'], precompiled['negative_prompt'])
                self.assertAlmostEqual(raw_job['5']['inputs']['cfg'], 5.2)
                self.assertEqual(raw_job['5']['inputs']['steps'], 28)
                self.assertEqual(raw_job['5']['inputs']['sampler_name'], 'euler_ancestral')
                self.assertAlmostEqual(raw_job['8']['inputs']['strength_model'], 0.65)

                # Verify background workflow received compiled English background_prompt
                bg_job = next(p for p in captured_prompts if 'sunset rooftop wire fence' in str(p.get('2', {}).get('inputs', {}).get('text', '')))
                self.assertEqual(bg_job['2']['inputs']['text'], precompiled['background_prompt'])

                # Verify clean state on immediate second plan()
                p_clean = pipeline.plan(master, settings, manifest, proj / 'build', project_root=proj)
                self.assertEqual(p_clean['panels']['p001_01']['visual']['status'], 'clean')
                self.assertEqual(p_clean['panels']['p001_01']['raw']['status'], 'clean')

                # Editing ONLY the compiled visual-plan marks visual->raw->line->segment->render dirty, leaving script/text/layout clean
                edited = copy.deepcopy(precompiled)
                edited['compiler_skill']['mode'] = 'manual_override'
                edited['visual_prompt'] = '1boy, dark short hair, side glance, tense shoulders, clean manga ink lineart'
                prompt_path.write_text(json.dumps(edited, ensure_ascii=False, indent=2), encoding='utf-8')

                p_dirty = pipeline.plan(master, settings, manifest, proj / 'build', project_root=proj)
                stages = p_dirty['panels']['p001_01']
                self.assertEqual(stages['script']['status'], 'clean')
                self.assertEqual(stages['text']['status'], 'clean')
                self.assertEqual(stages['layout']['status'], 'clean')
                self.assertEqual(stages['visual']['status'], 'dirty')
                self.assertEqual(stages['raw']['status'], 'dirty')
                self.assertEqual(stages['line']['status'], 'dirty')
                self.assertEqual(stages['segment']['status'], 'dirty')
                self.assertEqual(stages['render']['status'], 'dirty')
        finally:
            server.shutdown()
            server.server_close()

    def test_llm_planner_receives_skill_guidance_and_writes_v2_plan(self):
        planner_requests = []

        class MockPlannerHandler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def do_POST(self):
                length = int(self.headers.get('Content-Length', '0'))
                body = json.loads(self.rfile.read(length).decode('utf-8'))
                planner_requests.append(body)
                reply = {
                    'choices': [
                        {
                            'message': {
                                'content': json.dumps({
                                    'visual_prompt': '1boy, school cardigan, hesitating expression, back lighting, white background, clean monochrome manga ink lineart',
                                    'negative_prompt': 'text, speech balloons, colored, 3d',
                                    'background_prompt': 'rooftop wire fence at dusk, monochrome screentone',
                                    'pose_hint': 'leaning on railing looking away',
                                    'workflow_overrides': {'cfg': 5.5, 'steps': 25},
                                    'compiler_notes': 'Translated Japanese hesitation intent to gaze aversion and lighting cues',
                                })
                            }
                        }
                    ]
                }
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps(reply).encode('utf-8'))

        server, _thread = start_mock_server(MockPlannerHandler)
        try:
            port = server.server_address[1]
            with tempfile.TemporaryDirectory() as tmp:
                proj = Path(tmp)
                (proj / 'master' / 'compiler_profiles').mkdir(parents=True)
                (proj / 'build').mkdir()
                (proj / 'master' / 'compiler_profiles' / 'sdxl_animagine.json').write_text(
                    json.dumps({'characters': {'ren': {'tags': '1boy, dark short hair, spring cardigan'}}}),
                    encoding='utf-8',
                )
                master = make_japanese_master(include_locked=False)
                master_path = proj / 'master' / 'script.json'
                master_path.write_text(json.dumps(master, ensure_ascii=False, indent=2), encoding='utf-8')

                settings = {
                    'mode': 'mock',
                    'target_backend': 'sdxl_animagine',
                    'planner': {
                        'enabled': True,
                        'api_base': f'http://127.0.0.1:{port}/v1',
                        'model': 'mock-compiler-llm',
                    },
                    'workflows': {'raw': {}, 'line': {}, 'segment': {}, 'background': {}},
                    'characters': {},
                }
                pipeline.run_build(master_path, proj / 'build', settings, planner_only=True, project_root=proj)

                self.assertEqual(len(planner_requests), 1)
                req = planner_requests[0]
                sys_prompt = req['messages'][0]['content']
                user_msg = json.loads(req['messages'][1]['content'])
                self.assertIn('manga-compiler-sdxl-animagine', sys_prompt)
                self.assertEqual(user_msg['target_backend'], 'sdxl_animagine')
                self.assertEqual(user_msg['source_intent']['visual']['expression'], 'ためらいがちに視線を伏せる')
                self.assertEqual(user_msg['compiler_rules']['characters']['ren']['tags'], '1boy, dark short hair, spring cardigan')

                out_plan = json.loads((proj / 'build' / 'prompts' / 'p001_01.json').read_text(encoding='utf-8'))
                self.assertEqual(out_plan['schema_version'], '2.0')
                self.assertEqual(out_plan['compiler_skill']['mode'], 'llm_planner')
                self.assertEqual(out_plan['source_visual_hash'], visual_source_hash(master, master['pages'][0], master['pages'][0]['panels'][0]))
        finally:
            server.shutdown()
            server.server_close()


if __name__ == '__main__':
    unittest.main()
