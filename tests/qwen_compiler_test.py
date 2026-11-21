import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import requests
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
COMPILER_SCRIPTS = ROOT / 'skills' / 'manga-compiler-qwen-edit' / 'scripts'
if str(COMPILER_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(COMPILER_SCRIPTS))
SCRIPTS_DIR = ROOT / 'scripts'
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from compile_qwen_plan import (  # noqa: E402
    build_qwen_prompt_fields,
    load_qwen_rules,
    prepare_and_write_panel,
    validate_qwen_prompt_safety,
)
from qwen_runpod_pipeline import (  # noqa: E402
    build_viewer_derived_master,
    enforce_grayscale_image,
    invoke_runpod_qwen_edit,
    measure_max_rgb_chroma,
    validate_all_qwen_plans,
)


def _sample_master():
    return {
        'schema_version': '1.1',
        'title': 'テスト作品',
        'page_size': {'width': 800, 'height': 1120},
        'style': {'visual': 'モノクロ漫画', 'text': {'font_size': 21, 'line_height': 1.3, 'font_family': 'sans-serif'}},
        'characters': [
            {'id': 'ore', 'name': '俺', 'prompt': '黒髪スーツの男性'},
            {'id': 'sukareko', 'name': '好かれ子', 'prompt': 'ショートボブ女性'},
        ],
        'scenes': [{'id': 'sc1', 'name': 'エレベーター', 'direction': '密室'}],
        'pages': [
            {
                'id': 'page_001',
                'scene_id': 'sc1',
                'layout_id': '2A',
                'panels': [
                    {
                        'id': 'p1',
                        'direction': '表示[7]。袖を握る好かれ子の手を見た俺が焦る。',
                        'visual': {
                            'character': 'ore',
                            'shot': 'closeup',
                            'pose': '顔を真っ赤にして咳払いする',
                            'expression': '焦り顔',
                            'prompt': 'テスト',
                            'seed': 1001,
                            'model': 'workflow_default',
                            'width': 768,
                            'height': 1024,
                        },
                        'line': {'width': 1.15},
                        'segment': {'target': 'person', 'invert': False, 'feather': 1.2},
                        'layout': {'slot': 1, 'x': 0.5, 'y': 0.0, 'scale': 1.4, 'flip': False},
                        'background': {'type': 'image', 'prompt': 'エレベーター内部', 'transform': {'x': 0, 'y': 0, 'scale': 1.6, 'flip': False}},
                        'dialogue': [],
                        'sfx': [],
                        'asset': {'source': 'generated', 'locked': False, 'file': None},
                    },
                    {
                        'id': 'p2',
                        'direction': '無人物音',
                        'no_figures': True,
                        'layout': {'slot': 2, 'x': 0.5, 'y': 0.0, 'scale': 1.0, 'flip': False},
                        'background': {'type': 'tone'},
                        'dialogue': [],
                        'sfx': [],
                    },
                ],
            }
        ],
    }


class QwenCompilerTest(unittest.TestCase):
    def test_valid_compiled_prompt_passes_all_guards(self):
        rules = load_qwen_rules()
        vp, neg = build_qwen_prompt_fields(
            pose_en='raising one bare fist near chin while looking flustered and coughing awkwardly',
            expression_en='tense nervous smile with diagonal ink blush hatching lines on cheeks',
            shot='closeup',
            background_en='inside a modern Japanese office elevator with unlit neutral metal wall panel',
            rules=rules,
        )
        validate_qwen_prompt_safety(vp, neg, mode='test_a_single')
        self.assertIn('Completely erase, ignore, and remove', vp)
        self.assertIn('ONLY the single character', vp)

    def test_blocks_japanese_leak(self):
        with self.assertRaisesRegex(ValueError, 'Japanese'):
            build_qwen_prompt_fields(
                pose_en='顔を赤くする',
                expression_en='nervous',
            )

    def test_blocks_color_leak_while_allowing_flustered_and_negated_phrases(self):
        with self.assertRaisesRegex(ValueError, 'color-inducing'):
            build_qwen_prompt_fields(
                pose_en='standing stiffly',
                expression_en='bright red cheeks and pink ears',
            )

    def test_blocks_floor_display_numbers_and_cross_character_contact(self):
        with self.assertRaisesRegex(ValueError, 'display/number-inducing'):
            build_qwen_prompt_fields(
                pose_en='standing beside glowing 7F display',
                expression_en='panicked face',
            )
        with self.assertRaisesRegex(ValueError, 'multi-character contact'):
            build_qwen_prompt_fields(
                pose_en="grabbing someone's sleeve urgently",
                expression_en='angry flustered face',
            )

    def test_grayscale_guard_eliminates_red_chroma(self):
        img = Image.new('RGB', (16, 16), (220, 40, 40))
        buf = io.BytesIO()
        img.save(buf, format='PNG')
        out_bytes, raw_chroma, size = enforce_grayscale_image(buf.getvalue(), apply_guard=True)
        self.assertGreater(raw_chroma, 150)
        self.assertEqual(size, (16, 16))
        with Image.open(io.BytesIO(out_bytes)) as out_im:
            self.assertEqual(measure_max_rgb_chroma(out_im), 0)

    def test_batch_write_and_pipeline_prevalidation_never_touch_source(self):
        master = _sample_master()
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            master_path = tmp_dir / 'master.json'
            master_path.write_text(json.dumps(master, ensure_ascii=False, indent=2), encoding='utf-8')
            before_bytes = master_path.read_bytes()

            build_dir = tmp_dir / 'build'
            # 未コンパイル時はパイプライン前段で即拒否されること
            with self.assertRaisesRegex(ValueError, 'missing'):
                validate_all_qwen_plans(master, build_dir)

            out_path, plan = prepare_and_write_panel(
                master,
                build_dir,
                'p1',
                {
                    'pose_en': 'raising one empty closed bare fist near chin awkwardly',
                    'expression_en': 'nervous grin with monochrome ink hatching lines on cheeks and sweat drop',
                    'background_en': 'inside a modern office elevator with unlit neutral metal panels',
                },
            )
            self.assertTrue(out_path.exists())
            self.assertEqual(plan['target_backend'], 'qwen_edit')

            plans = validate_all_qwen_plans(master, build_dir)
            self.assertIn('p1', plans)
            self.assertNotIn('p2', plans)

            derived = build_viewer_derived_master(master, {'p1': '/assets/p1.png'})
            self.assertTrue(derived['pages'][0]['panels'][0]['background']['composite'])
            self.assertEqual(derived['pages'][0]['panels'][0]['background']['transform']['scale'], 1.0)
            self.assertEqual(derived['pages'][0]['panels'][1]['background']['type'], 'tone')
            self.assertEqual(master_path.read_bytes(), before_bytes)

    def test_viewer_derived_master_computes_cover_scale_for_wide_panels(self):
        master = _sample_master()
        master['pages'][0]['layout_id'] = 'custom'
        master['pages'][0]['panels'][0]['layout']['rect'] = {'x': 0.0, 'y': 0.0, 'w': 1.0, 'h': 0.24}
        master['pages'][0]['panels'][1]['layout']['rect'] = {'x': 0.0, 'y': 0.255, 'w': 1.0, 'h': 0.745}
        with tempfile.TemporaryDirectory() as tmp:
            assets_dir = Path(tmp) / 'assets'
            assets_dir.mkdir()
            Image.new('RGB', (1024, 512), (255, 255, 255)).save(assets_dir / 'p1.png')
            derived = build_viewer_derived_master(master, {'p1': '/assets/p1.png'}, assets_dir=assets_dir)
            scale = derived['pages'][0]['panels'][0]['background']['transform']['scale']
            self.assertGreater(scale, 1.45)
            self.assertLess(scale, 1.55)

    def test_invoke_runpod_retries_on_transient_timeout(self):
        png_buf = io.BytesIO()
        Image.new('RGB', (8, 8), (128, 128, 128)).save(png_buf, format='PNG')
        import base64
        b64_ok = base64.b64encode(png_buf.getvalue()).decode('utf-8')
        calls = {'count': 0}

        class FakeResp:
            def __init__(self, status_code, data):
                self.status_code = status_code
                self._data = data

            def raise_for_status(self):
                if self.status_code >= 400:
                    raise requests.HTTPError(f'HTTP {self.status_code}')

            def json(self):
                return self._data

        def fake_request(method, url, **kwargs):
            calls['count'] += 1
            if method == 'POST':
                return FakeResp(200, {'id': 'job_123'})
            if calls['count'] == 2:
                raise requests.exceptions.ReadTimeout('transient timeout')
            return FakeResp(200, {
                'status': 'COMPLETED',
                'workerId': 'w1',
                'delayTime': 10,
                'executionTime': 20,
                'output': {'data': [{'b64_json': b64_ok}]},
            })

        with patch('qwen_runpod_pipeline.requests.request', side_effect=fake_request), patch('qwen_runpod_pipeline.time.sleep'):
            raw, meta = invoke_runpod_qwen_edit('k', 'ep', 'vp', 'neg', b64_ok, seed=1)
        self.assertEqual(meta['job_id'], 'job_123')
        self.assertEqual(calls['count'], 3)
        self.assertEqual(raw, png_buf.getvalue())

    def test_test_b_previs_mode_prompt_rules_and_plan_overrides(self):
        with self.assertRaisesRegex(ValueError, 'Image 1'):
            validate_qwen_prompt_safety(
                'Monochrome manga panel, ignore text labels from sheet.',
                mode='test_b_previs',
            )

        master = _sample_master()
        with tempfile.TemporaryDirectory() as tmp:
            build_dir = Path(tmp) / 'build'
            out_path, plan = prepare_and_write_panel(
                master,
                build_dir,
                'p1',
                {
                    'generation_mode': 'test_b_previs',
                    'previs_image': 'previs/p1.png',
                    'pose_en': 'standing left of center reaching right arm to elevator panel',
                    'expression_en': 'panicked sweat drop expression',
                    'background_en': 'inside an office elevator matching 3D previs geometry',
                },
            )
            self.assertTrue(out_path.exists())
            self.assertEqual(plan['workflow_overrides']['mode'], 'test_b_previs')
            self.assertEqual(plan['workflow_overrides']['previs_image'], 'previs/p1.png')
            self.assertEqual(plan['workflow_overrides']['openai_route'], '/v1/chat/completions')
            self.assertIn('Image 1:', plan['visual_prompt'])
            self.assertIn('Image 2:', plan['visual_prompt'])
            plans = validate_all_qwen_plans(master, build_dir)
            self.assertIn('p1', plans)

    def test_invoke_runpod_test_b_chat_completions_two_images(self):
        png_buf = io.BytesIO()
        Image.new('RGB', (8, 8), (64, 64, 64)).save(png_buf, format='PNG')
        import base64
        b64_ok = base64.b64encode(png_buf.getvalue()).decode('utf-8')
        seen_payload = {}

        class FakeResp:
            def __init__(self, status_code, data):
                self.status_code = status_code
                self._data = data

            def raise_for_status(self):
                if self.status_code >= 400:
                    raise requests.HTTPError(f'HTTP {self.status_code}')

            def json(self):
                return self._data

        def fake_request(method, url, **kwargs):
            if method == 'POST':
                seen_payload.update(kwargs.get('json') or {})
                return FakeResp(200, {'id': 'job_test_b'})
            return FakeResp(200, {
                'status': 'COMPLETED',
                'workerId': 'w_chat',
                'delayTime': 12,
                'executionTime': 45,
                'output': {
                    'choices': [
                        {
                            'message': {
                                'content': [
                                    {
                                        'type': 'image_url',
                                        'image_url': {'url': f'data:image/png;base64,{b64_ok}'},
                                    }
                                ]
                            }
                        }
                    ]
                },
            })

        with patch('qwen_runpod_pipeline.requests.request', side_effect=fake_request), patch('qwen_runpod_pipeline.time.sleep'):
            raw, meta = invoke_runpod_qwen_edit(
                'k', 'ep', 'vp', 'neg', b64_ok, seed=77, steps=30, cfg=4.5, size='768x1024', previs_image_b64=b64_ok,
            )
        self.assertEqual(meta['job_id'], 'job_test_b')
        self.assertEqual(raw, png_buf.getvalue())
        self.assertEqual(seen_payload['input']['openai_route'], '/v1/chat/completions')
        oi = seen_payload['input']['openai_input']
        self.assertEqual(oi['width'], 768)
        self.assertEqual(oi['height'], 1024)
        self.assertEqual(len(oi['messages'][0]['content']), 3)
        self.assertEqual(oi['messages'][0]['content'][1]['type'], 'image_url')
        self.assertEqual(oi['messages'][0]['content'][2]['type'], 'image_url')

    def test_test_c_multi_mode_allows_contact_and_sends_multiple_sheets_without_previs(self):
        master = _sample_master()
        with tempfile.TemporaryDirectory() as tmp:
            build_dir = Path(tmp) / 'build'
            out_path, plan = prepare_and_write_panel(
                master,
                build_dir,
                'p1',
                {
                    'characters': ['hero', 'other_char', 'third_char'],
                    'pose_en': 'petite woman from Image 2 holding the man sleeve from Image 1 inside elevator',
                    'expression_en': 'flustered cheeks with monochrome ink hatching lines',
                    'background_en': 'narrow stainless office elevator with blank panel',
                },
            )
            self.assertTrue(out_path.exists())
            self.assertEqual(plan['workflow_overrides']['mode'], 'test_c_multi')
            self.assertEqual(plan['workflow_overrides']['reference_characters'], 'hero,other_char,third_char')
            self.assertEqual(plan['workflow_overrides']['openai_route'], '/v1/chat/completions')
            plans = validate_all_qwen_plans(master, build_dir)
            self.assertIn('p1', plans)

        png_buf = io.BytesIO()
        Image.new('RGB', (8, 8), (64, 64, 64)).save(png_buf, format='PNG')
        import base64
        b64_ok = base64.b64encode(png_buf.getvalue()).decode('utf-8')
        seen_payload = {}

        class FakeResp:
            def __init__(self, status_code, data):
                self.status_code = status_code
                self._data = data

            def raise_for_status(self):
                if self.status_code >= 400:
                    raise requests.HTTPError(f'HTTP {self.status_code}')

            def json(self):
                return self._data

        def fake_request(method, url, **kwargs):
            if method == 'POST':
                seen_payload.update(kwargs.get('json') or {})
                return FakeResp(200, {'id': 'job_test_c'})
            return FakeResp(200, {
                'status': 'COMPLETED',
                'workerId': 'w_chat',
                'delayTime': 10,
                'executionTime': 55,
                'output': {
                    'choices': [{'message': {'content': [{'type': 'image_url', 'image_url': {'url': f'data:image/png;base64,{b64_ok}'}}]}}]
                },
            })

        with patch('qwen_runpod_pipeline.requests.request', side_effect=fake_request), patch('qwen_runpod_pipeline.time.sleep'):
            raw, meta = invoke_runpod_qwen_edit(
                'k', 'ep', 'vp', 'neg', b64_ok, seed=88, size='768x1024', extra_images_b64=[b64_ok, b64_ok],
            )
        self.assertEqual(meta['job_id'], 'job_test_c')
        self.assertEqual(raw, png_buf.getvalue())
        oi = seen_payload['input']['openai_input']
        self.assertEqual(seen_payload['input']['openai_route'], '/v1/chat/completions')
        self.assertEqual(len(oi['messages'][0]['content']), 4)  # text + 3 sheets


if __name__ == '__main__':
    unittest.main()
