import contextlib
import copy
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from builder.pipeline import STAGES, digest, hashes_for, plan, read_json, run_build, validate, visual_plan, write_json, Comfy
from scripts.author_pack import author


class PipelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix='manga-pipeline-')
        cls.base = Path(cls.temp.name)
        cls.master = read_json(ROOT / 'examples/master.json')
        cls.master['locales'] = {'en': {'d001_01': 'Can we talk?', 'd001_02': 'Of course.', 'd001_03': 'I have always…'}}
        cls.source = cls.base / 'master.json'
        write_json(cls.source, cls.master)
        cls.settings = {'mode': 'mock', 'planner': {'enabled': False}, 'workflows': {}}
        cls.output = cls.base / 'build'
        with contextlib.redirect_stdout(io.StringIO()):
            cls.manifest = run_build(cls.source, cls.output, cls.settings, revision='initial')

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def dirty(self, modified):
        graph = plan(modified, self.settings, self.manifest, self.output)
        return {pid: {stage for stage, data in stages.items() if data['status'] == 'dirty'} for pid, stages in graph['panels'].items()}

    def test_mock_outputs_and_source_integrity(self):
        self.assertEqual(read_json(self.source), self.master)
        self.assertEqual(plan(self.master, self.settings, self.manifest, self.output)['dirty_count'], 0)
        self.assertTrue((self.output / 'viewer/index.html').exists())
        for pid, panel in self.manifest['panels'].items():
            stage = panel['stages']['segment']
            png = (self.output / 'assets' / Path(stage['file']).name).read_bytes()
            self.assertEqual(png[:8], b'\x89PNG\r\n\x1a\n')
            self.assertEqual(png[25], 6)
            self.assertTrue(stage['mask'])
            self.assertTrue((self.output / 'assets' / Path(stage['metadata']).name).exists())
            self.assertEqual(stage['source_revision'], 'initial')
        html = (self.output / 'viewer/index.html').read_text(encoding='utf-8')
        self.assertIn('ねえ、蓮。', html)
        self.assertIn('renderer.mjs', html)
        self.assertIn('動きをプレビュー', html)
        self.assertTrue((self.output / 'viewer/interactive.mjs').exists())

    def test_dialogue_only_rebuild_is_local(self):
        modified = copy.deepcopy(self.master)
        modified['pages'][0]['panels'][2]['dialogue'][0]['text'] = 'わたし、ずっと好きでした。'
        dirty = self.dirty(modified)
        self.assertEqual(dirty['p001_03'], {'text', 'render'})
        self.assertFalse(dirty['p001_01'] | dirty['p001_02'])

    def test_dialogue_and_sfx_typography_only_dirty_text_and_render(self):
        modified = copy.deepcopy(self.master)
        modified['pages'][0]['panels'][0]['dialogue'][0]['font_size'] = 36
        modified['pages'][0]['panels'][0]['dialogue'][0]['font_weight'] = 900
        validate(modified)
        dirty = self.dirty(modified)
        self.assertEqual(dirty['p001_01'], {'text', 'render'})
        self.assertFalse(dirty['p001_02'] | dirty['p001_03'])

        # SFX font_size / font_weight build & partial rebuild
        sfx_base = copy.deepcopy(self.master)
        sfx_base['pages'][0]['panels'][1]['sfx'] = [
            {'id': 'sfx_01', 'text': 'ドキッ', 'image': None, 'x': 0.1, 'y': 0.2, 'w': 0.25, 'h': 0.18, 'rotation': -6, 'font_family': 'rock'}
        ]
        sfx_build = self.base / 'sfx-typo-build'
        sfx_src = self.base / 'sfx-typo.json'
        write_json(sfx_src, sfx_base)
        with contextlib.redirect_stdout(io.StringIO()):
            manifest1 = run_build(sfx_src, sfx_build, self.settings, revision='s1')

        sfx_base['pages'][0]['panels'][1]['sfx'][0]['font_size'] = 96
        sfx_base['pages'][0]['panels'][1]['sfx'][0]['font_weight'] = 400
        validate(sfx_base)
        graph = plan(sfx_base, self.settings, manifest1, sfx_build)
        dirty_sfx = {pid: {st for st, d in stages.items() if d['status'] == 'dirty'} for pid, stages in graph['panels'].items()}
        self.assertEqual(dirty_sfx['p001_02'], {'text', 'render'})
        self.assertFalse(dirty_sfx['p001_01'] | dirty_sfx['p001_03'])

        # Global style.text.font_weight affects only text and render across panels
        global_w = copy.deepcopy(self.master)
        global_w['style']['text']['font_weight'] = 700
        validate(global_w)
        dirty_global = self.dirty(global_w)
        for pid in ['p001_01', 'p001_02', 'p001_03']:
            self.assertEqual(dirty_global[pid], {'text', 'render'})

    def test_balloon_shape_and_tail_do_not_trigger_image_generation(self):
        modified = copy.deepcopy(self.master)
        modified['pages'][0]['panels'][0]['dialogue'][0]['balloon']['shape'] = 'jagged'
        modified['pages'][0]['panels'][0]['dialogue'][0]['balloon']['tail'] = {'x': 0.45, 'y': 0.65, 'style': 'curved'}
        validate(modified)
        dirty = self.dirty(modified)
        self.assertEqual(dirty['p001_01'], {'layout', 'text', 'render'})
        self.assertFalse(dirty['p001_02'] | dirty['p001_03'])

    def test_direction_note_does_not_trigger_rebuild_or_visual_prompt(self):
        note = '本心を隠しているため、セリフは丁寧だが吹き出しは小さく圧迫感を出す'
        modified = copy.deepcopy(self.master)
        modified['pages'][0]['panels'][0]['dialogue'][0]['direction_note'] = note
        validate(modified)
        graph = plan(modified, self.settings, self.manifest, self.output)
        self.assertEqual(graph['dirty_count'], 0)
        self.assertFalse(self.dirty(modified)['p001_01'])

        vp_before = visual_plan(self.master, self.master['pages'][0], self.master['pages'][0]['panels'][0], self.settings)
        vp_after = visual_plan(modified, modified['pages'][0], modified['pages'][0]['panels'][0], self.settings)
        self.assertEqual(vp_before, vp_after)
        self.assertNotIn(note, vp_after['visual_prompt'])
        self.assertNotIn(note, vp_after['negative_prompt'])

        note_build_dir = self.base / 'note-build'
        source_note = self.base / 'note-master.json'
        write_json(source_note, self.master)
        with contextlib.redirect_stdout(io.StringIO()):
            first = run_build(source_note, note_build_dir, self.settings, revision='rev1')
        modified['pages'][0]['panels'][0]['dialogue'][0]['direction_note'] = note
        write_json(source_note, modified)
        events_buf = io.StringIO()
        with contextlib.redirect_stdout(events_buf):
            second = run_build(source_note, note_build_dir, self.settings, revision='rev2')
        events = [json.loads(line) for line in events_buf.getvalue().splitlines() if line.strip()]
        self.assertTrue(events)
        self.assertTrue(all(ev['action'] == 'unchanged' for ev in events))
        self.assertEqual(first['panels'], second['panels'])
        self.assertIn(note, (note_build_dir / 'viewer/master.json').read_text(encoding='utf-8'))
        self.assertNotIn(note, (note_build_dir / 'viewer/index.html').read_text(encoding='utf-8'))

    def test_translation_only_rebuild_is_local(self):
        modified = copy.deepcopy(self.master)
        modified['locales']['en']['d001_02'] = 'Sure. What is it?'
        dirty = self.dirty(modified)
        self.assertEqual(dirty['p001_02'], {'text', 'render'})
        self.assertFalse(dirty['p001_01'] | dirty['p001_03'])

    def test_line_and_layout_have_distinct_dependencies(self):
        line = copy.deepcopy(self.master)
        line['pages'][0]['panels'][0]['line']['width'] = 1.5
        self.assertEqual(self.dirty(line)['p001_01'], {'line', 'segment', 'render'})
        layout = copy.deepcopy(self.master)
        layout['pages'][0]['panels'][0]['layout']['x'] = .2
        self.assertEqual(self.dirty(layout)['p001_01'], {'layout', 'render'})
        background = copy.deepcopy(self.master)
        background['pages'][0]['panels'][0]['background']['type'] = 'night'
        self.assertEqual(self.dirty(background)['p001_01'], {'background', 'render'})
        composite = copy.deepcopy(self.master)
        composite['pages'][0]['panels'][0]['background'] = {'type': 'image', 'file': '/assets/gemini_complete.png', 'composite': True}
        self.assertEqual(self.dirty(composite)['p001_01'], {'background', 'render'})

    def test_expression_propagates_without_touching_dialogue(self):
        modified = copy.deepcopy(self.master)
        modified['pages'][0]['panels'][1]['visual']['expression'] = 'smile'
        self.assertEqual(self.dirty(modified)['p001_02'], {'visual', 'raw', 'line', 'segment', 'render'})

    def test_web_motion_is_not_an_image_generation_dependency(self):
        modified = copy.deepcopy(self.master)
        modified['pages'][0]['panels'][0]['motion'] = [{'id': 'motion_breath', 'target': 'character_primary', 'preset': 'breathing', 'duration': 2400, 'loop': True}]
        self.assertEqual(self.dirty(modified)['p001_01'], {'web', 'render'})

    def test_workflow_parameters_and_references_invalidate_generation(self):
        modified = copy.deepcopy(self.master)
        modified['pages'][0]['panels'][0]['visual']['parameters'] = {'lora_name': 'new_character.safetensors'}
        self.assertEqual(self.dirty(modified)['p001_01'], {'raw', 'line', 'segment', 'render'})
        modified['pages'][0]['panels'][0]['visual']['references'] = {'pose_image': '/assets/pose_v2.png'}
        self.assertEqual(self.dirty(modified)['p001_01'], {'raw', 'line', 'segment', 'render'})

    def test_visual_plan_is_per_panel_and_does_not_mutate_source(self):
        original = copy.deepcopy(self.master)
        panel = original['pages'][0]['panels'][0]
        generated = visual_plan(original, original['pages'][0], panel, self.settings)
        self.assertEqual(original, self.master)
        self.assertEqual(generated['panel_id'], panel['id'])
        other = copy.deepcopy(panel)
        other['id'] = 'another_panel'
        self.assertNotEqual(hashes_for(original, original['pages'][0], panel, self.settings), hashes_for(original, original['pages'][0], other, self.settings))

    def test_cache_resume_force_and_locked_assets(self):
        output = self.base / 'resume'
        source = self.base / 'resume.json'
        original = copy.deepcopy(self.master)
        write_json(source, original)
        with contextlib.redirect_stdout(io.StringIO()):
            first = run_build(source, output, self.settings)
            original['pages'][0]['panels'][2]['dialogue'][0]['text'] = '修正した台詞'
            write_json(source, original)
            second = run_build(source, output, self.settings, panel_filter='p001_03')
        for stage in ['raw', 'line', 'segment']:
            self.assertEqual(first['panels']['p001_03']['stages'][stage], second['panels']['p001_03']['stages'][stage])
        self.assertEqual(first['panels']['p001_02'], second['panels']['p001_02'])
        original_cut = first['panels']['p001_01']['stages']['segment']['file']
        original_bytes = (output / 'assets' / Path(original_cut).name).read_bytes()
        original['pages'][0]['panels'][0]['asset'] = {'source': 'manual', 'locked': True, 'file': original_cut}
        original['pages'][0]['panels'][0]['visual']['expression'] = 'smile'
        original['pages'][0]['panels'][0]['line']['width'] = 2.0
        write_json(source, original)
        with contextlib.redirect_stdout(io.StringIO()):
            locked = run_build(source, output, self.settings, panel_filter='p001_01', from_stage='raw', force=True)
        self.assertEqual(locked['panels']['p001_01']['stages']['segment']['file'], original_cut)
        self.assertEqual((output / 'assets' / Path(original_cut).name).read_bytes(), original_bytes)
        self.assertEqual(locked['panels']['p001_01']['stages']['raw'], first['panels']['p001_01']['stages']['raw'])
        self.assertFalse((output / '.build.lock').exists())
        self.assertEqual(plan(original, self.settings, locked, output)['dirty_count'], 0)

    def test_authoring_and_validation(self):
        pack = author((ROOT / 'examples/scenario.md').read_text(encoding='utf-8'))
        validate(pack)
        self.assertEqual(pack['title'], '放課後、まだ言えない。')
        self.assertEqual(len(pack['pages'][0]['panels']), 3)
        self.assertEqual(pack['characters'][0]['name'], '結衣')
        broken = copy.deepcopy(self.master)
        broken['pages'][0]['panels'][0]['layout']['slot'] = 9
        with self.assertRaises(ValueError):
            validate(broken)
        broken = copy.deepcopy(self.master)
        broken['pages'][0]['panels'][0]['dialogue'][0]['balloon']['x'] = 9
        with self.assertRaises(ValueError):
            validate(broken)

    def test_real_failures_are_actionable_and_release_lock(self):
        class Failure(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                result = {'TestNode': {'input': {}}} if self.path == '/object_info' else {'test-prompt': {'status': {'status_str': 'error', 'messages': [['execution_error', {'node_id': '1', 'node_type': 'TestNode', 'exception_message': 'missing model'}]]}}}
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(result).encode())

            def do_POST(self):
                self.rfile.read(int(self.headers['Content-Length']))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"prompt_id":"test-prompt"}')

        server = HTTPServer(('127.0.0.1', 0), Failure)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        output = self.base / 'failure'
        config = copy.deepcopy(self.settings)
        config.update({'mode': 'comfy', 'comfy_url': f'http://127.0.0.1:{server.server_port}', 'workflows': {'raw': {'workflow': {'1': {'class_type': 'TestNode', 'inputs': {}}}, 'bindings': {}, 'outputs': {'image': '1'}}}})
        try:
            with contextlib.redirect_stdout(io.StringIO()), self.assertRaisesRegex(RuntimeError, 'TestNode.*missing model'):
                run_build(self.source, output, config, panel_filter='p001_01')
            self.assertFalse((output / '.build.lock').exists())
            status = read_json(output / 'status.json')
            self.assertFalse(status['running'])
            self.assertEqual(status['stage'], 'raw')
            self.assertIn('missing model', status['error'])
            self.assertTrue(list((output / 'jobs').glob('*.json')))
        finally:
            server.shutdown()
            server.server_close()

    def test_author_pack_cli_forbids_direct_canonical_master_write(self):
        scenario = self.base / 'scenario.md'
        scenario.write_text('# 放課後テスト\n結衣：大丈夫？\n蓮：うん。\n', encoding='utf-8')
        proc = subprocess.run(
            [sys.executable, str(ROOT / 'scripts' / 'author_pack.py'), str(scenario), '--output', str(ROOT / 'master' / 'script.json')],
            capture_output=True,
            text=True,
            encoding='utf-8',
            check=False,
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn('master/script.json', proc.stderr)

        staged = self.base / 'authored' / 'master.json'
        ok_proc = subprocess.run(
            [sys.executable, str(ROOT / 'scripts' / 'author_pack.py'), str(scenario), '--output', str(staged)],
            capture_output=True,
            text=True,
            encoding='utf-8',
            check=False,
        )
        self.assertEqual(ok_proc.returncode, 0, ok_proc.stderr)
        self.assertTrue(staged.exists())


if __name__ == '__main__':
    unittest.main(verbosity=2)
