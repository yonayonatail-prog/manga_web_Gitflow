import copy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

ROOT = Path(__file__).resolve().parents[1]
STAGES = ['script', 'visual', 'raw', 'line', 'segment', 'background', 'layout', 'text', 'web', 'render']
DEPS = {'script': [], 'visual': ['script'], 'raw': ['visual'], 'line': ['raw'], 'segment': ['line'], 'background': [], 'layout': [], 'text': [], 'web': [], 'render': ['segment', 'background', 'layout', 'text', 'web']}


def read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8-sig'))
    except FileNotFoundError:
        return copy.deepcopy(default)


def write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    # Windows can briefly deny a replace while the Studio is polling the
    # destination. Keep the atomic write, but allow that transient reader to
    # release its handle instead of turning a successful build into an error.
    for attempt in range(8):
        try:
            os.replace(temporary, path)
            break
        except PermissionError:
            if attempt == 7:
                temporary.unlink(missing_ok=True)
                raise
            time.sleep(0.01 * (2 ** attempt))


def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()


def request_json(url, body=None, timeout=30, headers=None):
    req = urllib.request.Request(url, data=None if body is None else json.dumps(body).encode(), headers={'Content-Type': 'application/json', **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        raise RuntimeError(f'HTTP {error.code}: {error.read().decode(errors="replace")[:2000]}') from error


def validate(master):
    # Share the authoritative validator with the browser/Studio; Node is also used
    # for the portable viewer, never for the real GPU/planner pipeline.
    result = subprocess.run(['node', str(ROOT / 'scripts/validate.mjs')], input=json.dumps(master, ensure_ascii=False), text=True, encoding='utf-8', capture_output=True)
    if result.returncode:
        raise ValueError(result.stderr.strip())


def workflow_for(settings, stage, panel):
    if stage == 'raw':
        return settings.get('characters', {}).get(panel['visual']['character'], settings.get('workflows', {}).get(stage))
    return settings.get('workflows', {}).get(stage)


def workflow_signature(settings, stage, panel):
    spec = workflow_for(settings, stage, panel)
    if not spec:
        return None
    result = copy.deepcopy(spec)
    if isinstance(spec.get('workflow'), str):
        file = Path(spec['workflow'])
        if not file.is_absolute():
            file = ROOT / file
        result['file_hash'] = hashlib.sha256(file.read_bytes()).hexdigest() if file.exists() else 'missing'
    return result


def inputs(master, page, panel, stage, settings):
    scene = next(s for s in master['scenes'] if s['id'] == page['scene_id'])
    visual = panel['visual']
    if stage == 'script':
        return {'direction': panel['direction'], 'scene': scene['direction']}
    if stage == 'visual':
        return {'character': next(c for c in master['characters'] if c['id'] == visual['character']), **{k: visual[k] for k in ['shot', 'pose', 'expression', 'prompt']}, 'style': master['style']['visual'], 'planner': settings.get('planner', {})}
    if stage == 'raw':
        return {**{k: visual[k] for k in ['seed', 'model', 'width', 'height']}, 'parameters': visual.get('parameters', {}), 'references': visual.get('references', {}), 'mode': settings['mode'], 'workflow': workflow_signature(settings, stage, panel)}
    if stage == 'line':
        return {'line': panel['line'], 'mode': settings['mode'], 'workflow': workflow_signature(settings, stage, panel)}
    if stage == 'segment':
        if panel.get('asset', {}).get('locked'):
            return {'manual': panel['asset']}
        return {'segment': panel['segment'], 'mode': settings['mode'], 'workflow': workflow_signature(settings, stage, panel)}
    if stage == 'background':
        return {'background': panel['background'], 'mode': settings['mode'], 'workflow': workflow_signature(settings, stage, panel) if panel['background']['type'] == 'image' or panel['background'].get('prompt') else None}
    if stage == 'layout':
        return {**({'composition': page['composition']} if 'composition' in page else {}), 'layout_id': page['layout_id'], 'layout': panel['layout'], 'layers': panel.get('layers'), 'background_transform': panel.get('background', {}).get('transform'), 'legacy_effect': panel.get('effects') if isinstance(panel.get('effects'), str) else None, 'manual_override': panel.get('manual_override', False), 'balloons': [{'id': d['id'], 'balloon': d['balloon']} for d in panel['dialogue']], 'sfx': [{k: s[k] for k in ['id', 'x', 'y', 'w', 'h', 'rotation']} for s in panel.get('sfx', [])]}
    if stage == 'text':
        text_items = panel['dialogue'] + panel.get('sfx', [])
        dialogue_inputs = [{k: v for k, v in d.items() if k != 'direction_note'} for d in panel['dialogue']]
        sfx_inputs = [{**{k: s.get(k) for k in ['id', 'text', 'image', 'font_family', 'color']}, **{k: s[k] for k in ['font_size', 'font_weight'] if s.get(k) is not None}} for s in panel.get('sfx', [])]
        return {'dialogue': dialogue_inputs, 'sfx': sfx_inputs, 'style': master['style']['text'], 'locales': {language: {item['id']: translations[item['id']] for item in text_items if item['id'] in translations} for language, translations in master.get('locales', {}).items()}}
    if stage == 'web':
        return {'motion': panel.get('motion', []), 'effects': panel.get('effects', []) if isinstance(panel.get('effects', []), list) else []}
    return {'renderer_version': 3, 'page_size': master['page_size']}


def hashes_for(master, page, panel, settings):
    hashes = {}
    for stage in STAGES:
        deps = [] if stage == 'segment' and panel.get('asset', {}).get('locked') else DEPS[stage]
        hashes[stage] = digest({'version': 1, 'panel_id': panel['id'], 'input': inputs(master, page, panel, stage, settings), 'dependencies': {s: hashes[s] for s in deps}})
    return hashes


def descendants(stage):
    result = {stage}
    for current in STAGES:
        if any(s in result for s in DEPS[current]):
            result.add(current)
    return result


def file_from_url(path, build_dir):
    name = Path(urllib.parse.urlparse(path).path).name
    if not name or name in ('.', '..'):
        raise ValueError('Invalid asset path')
    return Path(build_dir) / 'assets' / name


def entry_valid(entry, build_dir):
    if not entry:
        return False
    return all(file_from_url(entry[key], build_dir).exists() for key in ['file', 'mask'] if entry.get(key))


def plan(master, settings, manifest, build_dir):
    panels = {}
    for page in master['pages']:
        for panel in page['panels']:
            hashes = hashes_for(master, page, panel, settings)
            entries = manifest.get('panels', {}).get(panel['id'], {}).get('stages', {})
            stages = {}
            locked = panel.get('asset', {}).get('locked', False)
            for stage in STAGES:
                old = entries.get(stage)
                status = 'clean' if old and old['hash'] == hashes[stage] and entry_valid(old, build_dir) else 'dirty'
                if locked and stage in ['script', 'visual', 'raw', 'line']:
                    status = 'skipped'
                stages[stage] = {'status': status, 'hash': hashes[stage], 'entry': old}
            panels[panel['id']] = stages
    return {'panels': panels, 'dirty_count': sum(s['status'] == 'dirty' for p in panels.values() for s in p.values())}


def visual_plan(master, page, panel, settings):
    char = next(c for c in master['characters'] if c['id'] == panel['visual']['character'])
    v = panel['visual']
    default_negative = 'colored, green clothes, chromatic, colorful, center part, parted bangs, exposed forehead, thick frame glasses, round glasses, anime eyes, big eyes, sparkling eyes, shoujo manga, bishounen, 3d, realistic, photorealistic, heavy shadows, hatching, worst quality, low quality, normal quality, text, lettering, speech balloons, watermark, extra people, blurry, panel borders'
    char_settings = settings.get('characters', {}).get(char['id'], {})
    custom_negative = char_settings.get('workflow', {}).get('3', {}).get('inputs', {}).get('text')
    neg_prompt = custom_negative if custom_negative else default_negative
    prompt_parts = [v['prompt']] if v.get('prompt') else [char['prompt'], v['shot'], v['pose'], v['expression'], master['style']['visual']]
    result = {'panel_id': panel['id'], 'visual_prompt': ', '.join(dict.fromkeys(p.strip() for p in ', '.join(prompt_parts).split(',') if p.strip())), 'negative_prompt': neg_prompt, 'pose_hint': v['pose'], 'workflow_id': char['id'], 'planner': 'deterministic'}
    planner = settings.get('planner', {})
    if planner.get('enabled'):
        endpoint = planner['api_base'].rstrip('/') + '/chat/completions'
        headers = {'Authorization': 'Bearer ' + os.environ[planner['key_env']]} if planner.get('key_env') else {}
        response = request_json(endpoint, {'model': planner['model'], 'temperature': 0.3, 'messages': [{'role': 'system', 'content': 'You are a manga visual planner. Return only JSON with string visual_prompt, negative_prompt, pose_hint. Preserve character identity, shot and emotion. Never add dialogue, text or balloons to images. Do not modify the source script.'}, {'role': 'user', 'content': json.dumps({'input': inputs(master, page, panel, 'visual', settings), 'direction': inputs(master, page, panel, 'script', settings)}, ensure_ascii=False)}]}, timeout=300, headers=headers)
        content = response['choices'][0]['message']['content'].strip()
        if '<think>' in content:
            content = content.split('</think>')[-1].strip()
        content = content.removeprefix('```json').removeprefix('```').removesuffix('```').strip()
        generated = json.loads(content)
        for key in ['visual_prompt', 'negative_prompt', 'pose_hint']:
            if not isinstance(generated.get(key), str) or not generated[key].strip():
                raise ValueError('Planner returned invalid ' + key)
            result[key] = generated[key]
        result['planner'] = planner['model']
    return result


class Comfy:
    def __init__(self, settings):
        self.base = settings.get('comfy_url', 'http://127.0.0.1:8188').rstrip('/')
        self.timeout = settings.get('timeout_seconds', 900)
        self.catalog = None

    def upload(self, path):
        boundary = uuid.uuid4().hex
        data = Path(path).read_bytes()
        name = Path(path).name
        body = (f'--{boundary}\r\nContent-Disposition: form-data; name="image"; filename="{name}"\r\nContent-Type: image/png\r\n\r\n'.encode() + data + f'\r\n--{boundary}\r\nContent-Disposition: form-data; name="overwrite"\r\n\r\nfalse\r\n--{boundary}--\r\n'.encode())
        req = urllib.request.Request(self.base + '/upload/image', data=body, headers={'Content-Type': 'multipart/form-data; boundary=' + boundary})
        with urllib.request.urlopen(req, timeout=30) as response:
            result = json.load(response)
        return '/'.join(filter(None, [result.get('subfolder'), result['name']]))

    def execute(self, spec, values, output_dir, prefix):
        workflow = spec['workflow']
        if isinstance(workflow, str):
            file = Path(workflow)
            workflow = read_json(file if file.is_absolute() else ROOT / file)
        workflow = copy.deepcopy(workflow)
        if not workflow or 'nodes' in workflow:
            raise ValueError('ComfyUIの「Export (API)」形式のworkflowを指定してください')
        for key, target in spec.get('bindings', {}).items():
            if key not in values:
                raise ValueError('Unknown workflow binding: ' + key)
            for address in target if isinstance(target, list) else [target]:
                node, field = address.split('.', 1)
                workflow[node]['inputs'][field] = values[key]
        if self.catalog is None:
            self.catalog = request_json(self.base + '/object_info')
        for node in workflow.values():
            kind = node.get('class_type')
            if kind not in self.catalog:
                raise ValueError('ComfyUIにノードがありません: ' + str(kind))
            info = self.catalog[kind]
            if info.get('api_node') or info.get('is_api_node') or any(k in info.get('input', {}).get('hidden', {}) for k in ['api_key_comfy_org', 'auth_token_comfy_org']):
                raise ValueError('このビルダーはローカルノード専用です。外部の有料APIノードを取り除いてください: ' + kind)
        job = {'schema_version': '1.0', 'panel_id': values['panel_id'], 'stage': values['stage'], 'source_revision': values['source_revision'], 'prompt': workflow, 'outputs': spec.get('outputs', {'image': spec.get('output_node')}), 'workflow_hash': digest(workflow)}
        write_json(Path(output_dir).parent / 'jobs' / (prefix + '.json'), job)
        submitted = request_json(self.base + '/prompt', {'prompt': workflow, 'client_id': uuid.uuid4().hex})
        if not submitted.get('prompt_id') or submitted.get('node_errors'):
            raise RuntimeError(json.dumps(submitted, ensure_ascii=False))
        prompt_id = submitted['prompt_id']
        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            history = request_json(self.base + '/history/' + prompt_id)
            entry = history.get(prompt_id)
            if entry:
                if entry.get('status', {}).get('status_str') == 'error':
                    failure = next((data for kind, data in entry.get('status', {}).get('messages', []) if kind == 'execution_error'), {})
                    raise RuntimeError(f"ComfyUI {failure.get('node_type', '')} (node {failure.get('node_id', '')}): {failure.get('exception_message', 'execution failed')} / prompt_id={prompt_id}")
                if not entry.get('status', {}).get('completed', True):
                    time.sleep(1)
                    continue
                results = {}
                for role, output_node in spec.get('outputs', {'image': spec.get('output_node')}).items():
                    images = entry['outputs'].get(str(output_node), {}).get('images', [])
                    if not images:
                        raise RuntimeError(f'Output node {output_node} に画像がありません ({role})')
                    image = images[0]
                    with urllib.request.urlopen(self.base + '/view?' + urllib.parse.urlencode(image), timeout=60) as response:
                        content = response.read()
                    file = Path(output_dir) / (prefix + ('_mask' if role == 'mask' else '') + '.png')
                    file.write_bytes(content)
                    results[role] = file
                return {'files': results, 'prompt_id': prompt_id, 'workflow_hash': digest(workflow)}
            time.sleep(1)
        raise TimeoutError(f'ComfyUI timeout ({self.timeout}s); prompt_id={prompt_id}. GPU側のジョブは継続している可能性があります。/historyで確認してください。')


def is_process_alive(pid):
    if pid <= 0:
        return False
    try:
        if os.name == 'nt':
            import ctypes
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(0x1000, False, pid)
            if not handle:
                return False
            exit_code = ctypes.c_ulong()
            kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code))
            kernel32.CloseHandle(handle)
            return exit_code.value == 259
        else:
            os.kill(pid, 0)
            return True
    except Exception:
        return False


def run_build(master_path, build_dir, settings, panel_filter=None, from_stage=None, force=False, planner_only=False, revision=None):
    master_path, build_dir = Path(master_path), Path(build_dir)
    master = read_json(master_path)
    validate(master)
    build_dir.mkdir(parents=True, exist_ok=True)
    lock = build_dir / '.build.lock'
    if lock.exists():
        try:
            old_pid = int(lock.read_text(encoding='utf-8').strip())
            if not is_process_alive(old_pid):
                lock.unlink(missing_ok=True)
        except Exception:
            pass
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError as error:
        raise RuntimeError('別のビルドが実行中です。プロセスを確認し、停止済みならbuild/.build.lockを削除してください。') from error
    os.write(fd, str(os.getpid()).encode())
    os.close(fd)
    manifest_path = build_dir / 'build_manifest.json'
    manifest = read_json(manifest_path, {'schema_version': '1.0', 'panels': {}})
    assets = build_dir / 'assets'
    assets.mkdir(exist_ok=True)
    cache_dir = build_dir / 'cache'
    cache_dir.mkdir(exist_ok=True)
    manifest['source_revision'] = revision or digest(master)[:12]
    manifest['source_hash'] = digest(master)
    manifest['mode'] = settings['mode']
    comfy = Comfy(settings) if settings['mode'] == 'comfy' else None
    selected = [(page, p) for page in master['pages'] for p in page['panels'] if not panel_filter or p['id'] == panel_filter]
    if panel_filter and not selected:
        lock.unlink()
        raise ValueError('Panel not found: ' + panel_filter)
    log = []
    status = {'running': True, 'started_at': time.time(), 'events': log, 'error': None}

    def event(panel_id, stage, action, **extra):
        item = {'time': time.time(), 'panel_id': panel_id, 'stage': stage, 'action': action, **extra}
        log.append(item)
        status.update({'panel_id': panel_id, 'stage': stage})
        write_json(build_dir / 'status.json', status)
        with (build_dir / 'events.jsonl').open('a', encoding='utf-8') as output:
            output.write(json.dumps(item, ensure_ascii=False) + '\n')
        print(json.dumps(item, ensure_ascii=False), flush=True)

    try:
        for page, panel in selected:
            pid = panel['id']
            hashes = hashes_for(master, page, panel, settings)
            state = manifest['panels'].setdefault(pid, {'stages': {}})
            entries = state['stages']
            invalidated = descendants(from_stage) if from_stage else set()
            locked = panel.get('asset', {}).get('locked')
            for stage in STAGES:
                if planner_only and stage not in ['script', 'visual']:
                    continue
                if locked and stage in ['script', 'visual', 'raw', 'line']:
                    event(pid, stage, 'locked_skip')
                    continue
                key = hashes[stage]
                cached = read_json(cache_dir / (key + '.json'))
                rebuild = force or stage in invalidated
                existing = entries.get(stage)
                if not rebuild and existing and existing['hash'] == key and entry_valid(existing, build_dir):
                    event(pid, stage, 'unchanged')
                    continue
                if not rebuild and cached and entry_valid(cached, build_dir):
                    entries[stage] = cached
                    event(pid, stage, 'cache_hit')
                    continue
                event(pid, stage, 'started')
                result = {'hash': key, 'source_revision': manifest['source_revision'], 'source_hash': digest(master), 'built_at': time.time(), 'input': inputs(master, page, panel, stage, settings), 'dependencies': {s: hashes[s] for s in DEPS[stage]} if not (stage == 'segment' and locked) else {}}
                # Forced runs receive immutable filenames even when the inputs
                # repeat. Earlier revision artifacts can never be overwritten.
                prefix = pid + '_' + stage + '_' + key[:12] + '_' + uuid.uuid4().hex[:8]
                if stage == 'script':
                    result['data'] = {'panel_id': pid, **result['input']}
                elif stage == 'visual':
                    result['data'] = visual_plan(master, page, panel, settings)
                    write_json(build_dir / 'prompts' / (pid + '.json'), result['data'])
                elif stage == 'segment' and locked:
                    file = file_from_url(panel['asset']['file'], build_dir)
                    if not file.exists():
                        raise FileNotFoundError('ロックされた素材がありません: ' + str(file))
                    result.update({'file': panel['asset']['file'], 'source': panel['asset']['source'], 'locked': True})
                elif stage in ['raw', 'line', 'segment', 'background']:
                    if stage == 'background' and panel['background']['type'] == 'image' and panel['background'].get('file'):
                        file = file_from_url(panel['background']['file'], build_dir)
                        if not file.exists():
                            raise FileNotFoundError('背景素材がありません: ' + str(file))
                        result['file'] = panel['background']['file']
                    elif settings['mode'] == 'mock' or (stage == 'background' and not panel['background'].get('prompt')):
                        generated = subprocess.run(['node', str(ROOT / 'scripts/mock_asset.mjs'), str(assets / (prefix + '.png')), stage], input=json.dumps(panel), text=True, encoding='utf-8', capture_output=True)
                        if generated.returncode:
                            raise RuntimeError(generated.stderr)
                        result.update(json.loads(generated.stdout))
                        result['adapter'] = 'mock' if settings['mode'] == 'mock' else 'css_background_fixture'
                    else:
                        spec = workflow_for(settings, stage, panel)
                        if not spec:
                            raise ValueError('ワークフロー未設定: ' + stage)
                        values = {**panel['visual'], **panel['visual'].get('parameters', {}), 'panel_id': pid, 'stage': stage, 'source_revision': manifest['source_revision'], 'line_width': panel['line']['width'], 'segment_target': panel['segment']['target'], 'segment_invert': panel['segment']['invert'], 'segment_feather': panel['segment']['feather'], 'background_prompt': panel['background'].get('prompt', 'empty school classroom, monochrome manga background, no people, no text'), 'filename_prefix': 'MangaGitflow/' + prefix}
                        if stage in ['raw', 'background']:
                            values.update(entries['visual']['data'] if stage == 'raw' else {})
                            if panel['visual']['model'] != 'workflow_default':
                                values['model'] = panel['visual']['model']
                            else:
                                values.pop('model', None)
                            if stage == 'raw':
                                for name, asset in panel['visual'].get('references', {}).items():
                                    values[name] = comfy.upload(file_from_url(asset, build_dir))
                        if stage in ['line', 'segment']:
                            source = entries['raw' if stage == 'line' else 'line']['file']
                            values['input_image'] = comfy.upload(file_from_url(source, build_dir))
                        generated = comfy.execute(spec, values, assets, prefix)
                        if stage == 'line' and spec.get('composite_lines'):
                            from builder.image_ops import style_lines
                            style_lines(file_from_url(entries['raw']['file'], build_dir), generated['files']['image'], panel['line']['width'])
                        if stage == 'segment':
                            from builder.image_ops import finish_cut
                            finish_cut(generated['files']['image'], generated['files'].get('mask'), panel['segment']['invert'], panel['segment']['feather'])
                        result.update({'prompt_id': generated['prompt_id'], 'workflow_hash': generated['workflow_hash'], 'adapter': 'comfy'})
                        for role, path in generated['files'].items():
                            result['file' if role == 'image' else role] = '/assets/' + path.name
                        if stage == 'segment':
                            image = generated['files']['image'].read_bytes()
                            if image[:8] != b'\x89PNG\r\n\x1a\n' or image[25] not in [4, 6]:
                                raise ValueError('SAM成果物にアルファがありません。RGBA PNGを保存するノードに接続してください')
                else:
                    result['data'] = result['input']
                if stage == 'segment':
                    result['metadata'] = '/assets/' + prefix + '.json'
                    write_json(assets / (prefix + '.json'), {'panel_id': pid, 'asset_id': pid + '_character', 'seed': panel['visual']['seed'], 'source_revision': result['source_revision'], 'file': result.get('file'), 'mask': result.get('mask'), 'source': panel['asset']['source'] if locked else 'generated', 'locked': bool(locked), 'provenance': result})
                entries[stage] = result
                write_json(cache_dir / (key + '.json'), result)
                write_json(manifest_path, manifest)
                event(pid, stage, 'built', hash=key[:12])
            state['panel_id'] = pid
            state['seed'] = panel['visual']['seed']
            state['character'] = panel['visual']['character']
            write_json(assets / (pid + '.json'), state)
        # Removed source panels must not appear in the current manifest.
        valid_ids = {p['id'] for pg in master['pages'] for p in pg['panels']}
        manifest['panels'] = {k: v for k, v in manifest['panels'].items() if k in valid_ids}
        manifest['updated_at'] = time.time()
        write_json(manifest_path, manifest)
        write_json(build_dir / 'compiled.json', {'master': master, 'manifest': manifest})
        if not planner_only:
            rendered = subprocess.run(['node', str(ROOT / 'scripts/export.mjs'), str(master_path), str(manifest_path), str(build_dir / 'viewer')], text=True, encoding='utf-8', capture_output=True)
            if rendered.returncode:
                raise RuntimeError(rendered.stderr)
        return manifest
    except Exception as error:
        status['error'] = str(error)
        event(status.get('panel_id'), status.get('stage'), 'failed', error=str(error))
        raise
    finally:
        status['running'] = False
        status['finished_at'] = time.time()
        write_json(build_dir / 'status.json', status)
        lock.unlink(missing_ok=True)
