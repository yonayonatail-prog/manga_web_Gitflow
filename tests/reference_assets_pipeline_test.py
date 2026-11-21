import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from builder.pipeline import (
    collect_panel_reference_assets,
    generate_panel_candidate,
    hashes_for,
    plan,
    read_json,
    run_build,
    validate,
)
from builder.pose_previs import apply_character_mask_to_candidate, composite_underlay_and_sketch
from tools.blender_pose_exporter import (
    compute_camera_z_orders,
    compute_id_color_palette,
    separate_characters_by_id_matte,
    write_rgba_png,
)


def make_rgba_png(path: Path, size=(64, 64), color=(180, 60, 60, 255)):
    path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new('RGBA', size, color)
    img.save(path, 'PNG')
    return path


class _MockComfyHandler(BaseHTTPRequestHandler):
    catalog = {
        'CheckpointLoaderSimple': {'input': {'hidden': {}}},
        'CLIPTextEncode': {'input': {'hidden': {}}},
        'LoadImage': {'input': {'hidden': {}}},
        'ImageScale': {'input': {'hidden': {}}},
        'VAEEncode': {'input': {'hidden': {}}},
        'EmptyLatentImage': {'input': {'hidden': {}}},
        'KSampler': {'input': {'hidden': {}}},
        'VAEDecode': {'input': {'hidden': {}}},
        'SaveImage': {'input': {'hidden': {}}},
    }
    captured_prompts = []
    uploaded_names = []
    out_png = None

    def log_message(self, fmt, *args):
        return

    def do_GET(self):
        if self.path == '/object_info':
            self._send_json(200, self.catalog)
        elif self.path.startswith('/history/'):
            pid = self.path.split('/')[-1]
            self._send_json(200, {
                pid: {
                    'status': {'status_str': 'success', 'completed': True},
                    'outputs': {'7': {'images': [{'filename': 'out.png', 'subfolder': '', 'type': 'output'}]}},
                }
            })
        elif self.path.startswith('/view'):
            self.send_response(200)
            self.send_header('Content-Type', 'image/png')
            self.end_headers()
            self.wfile.write(self.out_png)
        else:
            self.send_error(404)

    def do_POST(self):
        length = int(self.headers.get('Content-Length', 0))
        body = self.rfile.read(length)
        if self.path == '/upload/image':
            idx = len(self.uploaded_names) + 1
            name = f'ref_{idx}.png'
            self.uploaded_names.append(name)
            self._send_json(200, {'name': name, 'subfolder': ''})
        elif self.path == '/prompt':
            payload = json.loads(body.decode('utf-8'))
            self.captured_prompts.append(payload)
            self._send_json(200, {'prompt_id': 'mock_pid_1'})
        else:
            self.send_error(404)

    def _send_json(self, code, data):
        raw = json.dumps(data).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


class BlenderPrevisAndReferencePipelineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='manga_py_ref_'))
        self.master_src = ROOT / 'examples/master.json'
        self.master = json.loads(self.master_src.read_text(encoding='utf-8'))
        self.master_path = self.tmp / 'master/script.json'
        self.master_path.parent.mkdir(parents=True, exist_ok=True)
        self.master_path.write_text(json.dumps(self.master, ensure_ascii=False, indent=2), encoding='utf-8')
        self.build_dir = self.tmp / 'build'

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_01_blender_occlusion_id_matte_separation_and_z_order(self):
        palette = compute_id_color_palette(3)
        self.assertEqual(len(palette), 3)
        self.assertEqual(len(set(palette)), 3)

        z_orders = compute_camera_z_orders({'ren': 5.2, 'sakura': 2.1, 'mio': 3.4})
        self.assertEqual(z_orders, {'ren': 1, 'mio': 2, 'sakura': 3})

        # Create synthetic 20x20 overlapping scene: ren on left/middle occluded by mio on middle/right
        h, w = 20, 20
        previs = np.zeros((h, w, 4), dtype=np.uint8)
        id_matte = np.zeros((h, w, 4), dtype=np.uint8)
        c_ren, c_mio = palette[0], palette[1]
        previs[4:16, 2:10] = [200, 120, 120, 255]
        id_matte[4:16, 2:10] = [*c_ren, 255]
        # Front character mio overlaps cols 8..16
        previs[4:16, 8:16] = [100, 110, 220, 255]
        id_matte[4:16, 8:16] = [*c_mio, 255]

        sep = separate_characters_by_id_matte(previs, id_matte, {'ren': c_ren, 'mio': c_mio})
        self.assertTrue(sep['ren']['has_occlusion'])
        self.assertTrue(sep['mio']['has_occlusion'])
        # Occluded region (cols 8..10) must NOT remain in ren's cutout or mask
        self.assertEqual(int(sep['ren']['mask'][8, 9]), 0)
        self.assertEqual(int(sep['mio']['mask'][8, 9]), 255)
        self.assertEqual(sep['ren']['pixel_count'] + sep['mio']['pixel_count'], 12 * 14)

        png_out = self.tmp / 'out_cut.png'
        write_rgba_png(png_out, sep['ren']['cutout_rgba'])
        with Image.open(png_out) as reloaded:
            self.assertEqual(reloaded.mode, 'RGBA')
            self.assertEqual(reloaded.size, (20, 20))

    def test_02_composite_sketch_over_underlay_and_apply_mask(self):
        underlay = make_rgba_png(self.tmp / 'underlay.png', (32, 32), (210, 80, 90, 255))
        sketch = self.tmp / 'sketch.png'
        sk_img = Image.new('RGBA', (32, 32), (0, 0, 0, 0))
        for x in range(8, 24):
            sk_img.putpixel((x, 16), (10, 10, 10, 255))
        sk_img.save(sketch, 'PNG')

        combined = self.tmp / 'combined.png'
        composite_underlay_and_sketch(underlay, sketch, combined, underlay_opacity=0.6)
        self.assertTrue(combined.exists())
        with Image.open(combined) as c_img:
            self.assertEqual(c_img.getpixel((12, 16))[:3], (10, 10, 10))
        with Image.open(sketch) as sk_chk:
            self.assertEqual(sk_chk.getpixel((0, 0))[3], 0)

        # Mask cutout leaves masked pixels opaque and zeros alpha outside
        mask_path = self.tmp / 'mask.png'
        mask = Image.new('L', (32, 32), 0)
        for y in range(5, 15):
            for x in range(5, 15):
                mask.putpixel((x, y), 255)
        mask.save(mask_path, 'PNG')
        masked_out = self.tmp / 'masked_out.png'
        apply_character_mask_to_candidate(combined, mask_path, masked_out)
        with Image.open(masked_out) as m_res:
            self.assertEqual(m_res.getpixel((10, 10))[3], 255)
            self.assertEqual(m_res.getpixel((0, 0))[3], 0)

    def test_02b_composite_preserves_contain_alignment_for_different_aspect_ratios(self):
        # 80x40 wide underlay placed inside a 100x100 square sketch canvas (editor uses object-fit: contain).
        # Underlay occupies y=[25..74], x=[0..99]; top/bottom 25px remain white margins.
        underlay = make_rgba_png(self.tmp / 'wide_underlay.png', (80, 40), (200, 100, 100, 255))
        sketch = self.tmp / 'square_sketch.png'
        sk_img = Image.new('RGBA', (100, 100), (0, 0, 0, 0))
        # Mark a stroke along the top edge of the contained underlay (y=25) and bottom edge (y=74)
        for x in range(20, 80):
            sk_img.putpixel((x, 25), (12, 12, 12, 255))
            sk_img.putpixel((x, 74), (12, 12, 12, 255))
        sk_img.save(sketch, 'PNG')

        combined = self.tmp / 'combined_diff_aspect.png'
        res = composite_underlay_and_sketch(underlay, sketch, combined, underlay_opacity=1.0)
        self.assertEqual((res['width'], res['height']), (100, 100))
        with Image.open(combined) as c_img:
            # Top/bottom letterbox margins remain white, not stretched underlay color
            self.assertEqual(c_img.getpixel((50, 10))[:3], (255, 255, 255))
            self.assertEqual(c_img.getpixel((50, 90))[:3], (255, 255, 255))
            # Interior of underlay is rendered at expected contained region
            self.assertEqual(c_img.getpixel((50, 50))[:3], (200, 100, 100))
            # Strokes stay aligned to the exact top/bottom edges of the contained underlay
            self.assertEqual(c_img.getpixel((50, 25))[:3], (12, 12, 12))
            self.assertEqual(c_img.getpixel((50, 74))[:3], (12, 12, 12))

    def test_03_acceptance_items_1_to_9_python_pipeline(self):
        settings = {'mode': 'mock', 'planner': {'enabled': False}}
        panel = self.master['pages'][0]['panels'][0]
        pid = panel['id']

        # Item 1 & 9: existing JSON validates & builds cleanly in mock mode with no refs
        run_build(self.master_path, self.build_dir, settings, project_root=self.tmp)
        baseline_hashes = hashes_for(self.master, self.master['pages'][0], panel, settings, project_root=self.tmp)

        # Create real PNG refs (3D previs + transparent sketch + second char + mask)
        previs_all = make_rgba_png(self.tmp / 'master/poses' / pid / 'all.png', (64, 64), (180, 90, 90, 255))
        char1 = self.master['characters'][0]['id']
        char2 = self.master['characters'][1]['id']
        previs_c1 = make_rgba_png(self.tmp / 'master/poses' / pid / f'{char1}.png', (64, 64), (228, 48, 72, 255))
        previs_c2 = make_rgba_png(self.tmp / 'master/poses' / pid / f'{char2}.png', (64, 64), (116, 68, 224, 255))
        sketch_c1 = make_rgba_png(self.tmp / 'master/references' / pid / 'sk1.png', (64, 64), (15, 15, 15, 220))
        mask_c1 = make_rgba_png(self.tmp / 'master/poses' / pid / f'{char1}_mask.png', (64, 64), (255, 255, 255, 255))
        scene_file = self.tmp / 'master/poses' / pid / 'scene.json'
        scene_file.write_text(json.dumps({'frame': 3, 'camera': {'name': 'Cam', 'focal_length': 50}}), encoding='utf-8')

        # Item 3 & 5: Multi-reference assets saved cleanly
        panel['pose_control'] = {'mode': 'blender', 'commit_id': 'cmt_py_1', 'scene_file': f'master/poses/{pid}/scene.json'}
        panel['layers'] = [
            {'id': f'char_{char1}', 'type': 'character', 'character_id': char1, 'source': 'primary', 'frame_aligned': True, 'transform': {'x': 0.5, 'y': 0, 'scale': 1, 'flip': False, 'z': 2}},
            {'id': f'char_{char2}', 'type': 'character', 'character_id': char2, 'source': 'manual', 'frame_aligned': True, 'transform': {'x': 0.5, 'y': 0, 'scale': 1, 'flip': False, 'z': 1}},
        ]
        panel['reference_assets'] = [
            {'id': 'ref_all', 'path': f'master/poses/{pid}/all.png', 'origin': 'blender', 'purpose': 'composition', 'scope': 'panel', 'role': 'previs_all', 'enabled': True},
            {'id': 'ref_c1', 'path': f'master/poses/{pid}/{char1}.png', 'origin': 'blender', 'purpose': 'pose', 'scope': 'character', 'role': 'previs_char', 'character_id': char1, 'layer_id': f'char_{char1}', 'enabled': True},
            {'id': 'ref_sk1', 'path': f'master/references/{pid}/sk1.png', 'origin': 'sketch', 'purpose': 'pose', 'scope': 'character', 'role': 'sketch_layer', 'character_id': char1, 'layer_id': f'char_{char1}', 'underlay_ref_id': 'ref_c1', 'enabled': True},
            {'id': 'ref_c2', 'path': f'master/poses/{pid}/{char2}.png', 'origin': 'blender', 'purpose': 'pose', 'scope': 'character', 'role': 'previs_char', 'character_id': char2, 'layer_id': f'char_{char2}', 'enabled': True},
            {'id': 'ref_disabled', 'path': f'master/poses/{pid}/{char1}_mask.png', 'origin': 'blender', 'purpose': 'control', 'control_type': 'other', 'scope': 'character', 'role': 'mask', 'character_id': char1, 'layer_id': f'char_{char1}', 'enabled': False},
        ]
        self.master_path.write_text(json.dumps(self.master, ensure_ascii=False, indent=2), encoding='utf-8')
        validate(self.master, project_root=self.tmp)

        # Item 2 & character isolation: character-scoped candidate generation + provenance history
        cand = generate_panel_candidate(
            self.master_path,
            self.build_dir,
            settings,
            pid,
            project_root=self.tmp,
            target_scope='character',
            character_id=char1,
            layer_id=f'char_{char1}',
        )
        self.assertIn('ref_sk1', cand['reference_asset_ids'])
        self.assertNotIn('ref_c2', cand['reference_asset_ids'])
        self.assertNotIn('ref_disabled', cand['reference_asset_ids'])
        self.assertEqual(cand['source_pose_commit_id'], 'cmt_py_1')
        self.assertEqual(cand['source_camera']['camera']['focal_length'], 50)
        self.assertEqual(cand['target_character_id'], char1)
        self.assertTrue(Path(cand['file_path']).exists())
        # Verify canonical master script was NEVER overwritten
        disk_master = json.loads(self.master_path.read_text(encoding='utf-8'))
        self.assertIsNone(disk_master['pages'][0]['panels'][0]['asset']['file'])

        # Item 6: Dialogue-only edit preserves panel.id/references and marks text/render dirty, NOT raw!
        p_plan_before = hashes_for(self.master, self.master['pages'][0], panel, settings, project_root=self.tmp)
        panel['dialogue'][0]['text'] = 'セリフだけ書き換え'
        self.master_path.write_text(json.dumps(self.master, ensure_ascii=False, indent=2), encoding='utf-8')
        p_plan_after = hashes_for(self.master, self.master['pages'][0], panel, settings, project_root=self.tmp)
        self.assertEqual(p_plan_before['raw'], p_plan_after['raw'])
        self.assertNotEqual(p_plan_before['text'], p_plan_after['text'])

        # Item 4: Disable all refs -> raw hash returns to baseline!
        for r in panel['reference_assets']:
            r['enabled'] = False
        panel['layers'] = None
        panel.pop('pose_control', None)
        no_ref_hashes = hashes_for(self.master, self.master['pages'][0], panel, settings, project_root=self.tmp)
        self.assertEqual(no_ref_hashes['raw'], baseline_hashes['raw'])

        # Item 2 real-mode mock ComfyUI test: Animagine I2I workflow composited guide upload!
        _MockComfyHandler.captured_prompts = []
        _MockComfyHandler.uploaded_names = []
        buf = self.tmp / 'mock_out.png'
        make_rgba_png(buf, (32, 32), (50, 50, 50, 255))
        _MockComfyHandler.out_png = buf.read_bytes()
        srv = ThreadingHTTPServer(('127.0.0.1', 0), _MockComfyHandler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            panel['reference_assets'][1]['enabled'] = True  # previs_char
            panel['reference_assets'][2]['enabled'] = True  # sketch_layer
            self.master_path.write_text(json.dumps(self.master, ensure_ascii=False, indent=2), encoding='utf-8')
            i2i_settings = {
                'mode': 'comfy',
                'comfy_url': f'http://127.0.0.1:{srv.server_port}',
                'planner': {'enabled': False},
                'workflows': {
                    'raw': {
                        'workflow': 'workflows/character_animagine_i2i.api.json',
                        'bindings': {
                            'visual_prompt': '2.text',
                            'negative_prompt': '3.text',
                            'reference_image': '9.image',
                            'seed': '5.seed',
                            'width': '10.width',
                            'height': '10.height',
                            'denoise': '5.denoise',
                            'filename_prefix': '7.filename_prefix',
                        },
                        'outputs': {'image': '7'},
                    }
                },
            }
            comfy_cand = generate_panel_candidate(
                self.master_path,
                self.build_dir,
                i2i_settings,
                pid,
                project_root=self.tmp,
                target_scope='character',
                character_id=char1,
            )
            self.assertEqual(comfy_cand['generation_adapter'], 'comfy_i2i')
            self.assertEqual(len(_MockComfyHandler.uploaded_names), 1)
            self.assertEqual(_MockComfyHandler.captured_prompts[0]['prompt']['9']['inputs']['image'], 'ref_1.png')

            # Item 8: Unsupported T2I workflow (no reference_image binding) & control image fail explicitly!
            t2i_settings = {
                **i2i_settings,
                'workflows': {
                    'raw': {
                        'workflow': 'workflows/character_animagine.api.json',
                        'bindings': {'visual_prompt': '2.text', 'negative_prompt': '3.text', 'seed': '5.seed'},
                        'outputs': {'image': '7'},
                    }
                },
            }
            with self.assertRaises(ValueError):
                generate_panel_candidate(self.master_path, self.build_dir, t2i_settings, pid, project_root=self.tmp)
        finally:
            srv.shutdown()
            srv.server_close()

        # Item 8 in mock mode: control image enabled fails explicitly
        panel['reference_assets'][4]['enabled'] = True  # mask control image
        self.master_path.write_text(json.dumps(self.master, ensure_ascii=False, indent=2), encoding='utf-8')
        with self.assertRaises(ValueError):
            generate_panel_candidate(self.master_path, self.build_dir, settings, pid, project_root=self.tmp)

        # Item 7: Missing reference image file raises explicit FileNotFoundError
        panel['reference_assets'] = [
            {'id': 'bad_missing', 'path': 'master/references/p001_01/missing_file.png', 'origin': 'image', 'purpose': 'style', 'enabled': True}
        ]
        with self.assertRaises(FileNotFoundError):
            collect_panel_reference_assets(panel, project_root=self.tmp)

        # Check build.py CLI --candidate flag end-to-end
        panel['reference_assets'] = [
            {'id': 'cli_ref', 'path': f'master/references/{pid}/sk1.png', 'origin': 'sketch', 'purpose': 'pose', 'role': 'sketch_layer', 'enabled': True}
        ]
        self.master_path.write_text(json.dumps(self.master, ensure_ascii=False, indent=2), encoding='utf-8')
        cli = subprocess.run(
            [sys.executable, str(ROOT / 'build.py'), str(self.master_path), '--output', str(self.build_dir), '--mock', '--candidate', '--panel', pid],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            encoding='utf-8',
        )
        self.assertEqual(cli.returncode, 0, cli.stderr)
        cli_json = json.loads(cli.stdout)
        self.assertEqual(cli_json['panel_id'], pid)
        self.assertEqual(cli_json['reference_asset_ids'], ['cli_ref'])
        hist = read_json(self.build_dir / 'generation_history.json')
        self.assertTrue(any(h.get('output_asset_id') == cli_json['output_asset_id'] for h in hist))


if __name__ == '__main__':
    unittest.main()
