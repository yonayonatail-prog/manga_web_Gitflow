#!/usr/bin/env python3
"""Guarded RunPod vLLM-Omni (Qwen-Image-Edit) generation and viewer pipeline.

Reads canonical master JSON and pre-compiled, safety-validated visual plans
(skills/manga-compiler-qwen-edit), invokes RunPod Serverless with pre-flight
prompt guards and post-generation deterministic grayscale enforcement, and
optionally builds a standalone web manga viewer under <build_dir>/viewer/.
Never modifies the canonical master JSON file.
"""
import argparse
import base64
import concurrent.futures
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import requests
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from builder.pipeline import read_json, resolve_project_root, validate, write_json  # noqa: E402
from builder.visual_compiler import inspect_visual_plan_status, stable_digest  # noqa: E402

COMPILER_SCRIPTS = ROOT / 'skills' / 'manga-compiler-qwen-edit' / 'scripts'
if str(COMPILER_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(COMPILER_SCRIPTS))

from compile_qwen_plan import load_qwen_rules, validate_qwen_prompt_safety  # noqa: E402


def load_runpod_credentials():
    """Load RUNPOD_API_KEY and RUNPOD_ENDPOINT_ID from env or workspace .env."""
    env_file = ROOT / '.env'
    if env_file.exists():
        for line in env_file.read_text(encoding='utf-8').splitlines():
            line = line.strip()
            if not line or line.startswith('#') or '=' not in line:
                continue
            k, v = line.split('=', 1)
            k = k.strip()
            v = v.strip().strip('"').strip("'")
            if k and k not in os.environ:
                os.environ[k] = v
    api_key = os.environ.get('RUNPOD_API_KEY', '').strip()
    endpoint_id = os.environ.get('RUNPOD_ENDPOINT_ID', '').strip()
    return api_key, endpoint_id


def measure_max_rgb_chroma(img: Image.Image) -> int:
    rgb = img.convert('RGB')
    data = rgb.get_flattened_data() if hasattr(rgb, 'get_flattened_data') else rgb.getdata()
    return max((max(r, g, b) - min(r, g, b) for r, g, b in data), default=0)


def enforce_grayscale_image(raw_bytes: bytes, apply_guard: bool = True) -> tuple[bytes, int, tuple[int, int]]:
    """Measure raw chroma and optionally convert image to strict grayscale (max_chroma=0)."""
    with Image.open(io.BytesIO(raw_bytes)) as im:
        rgb = im.convert('RGB')
        raw_chroma = measure_max_rgb_chroma(rgb)
        size = rgb.size
        if not apply_guard:
            return raw_bytes, raw_chroma, size
        if raw_chroma > 0:
            gray = rgb.convert('L').convert('RGB')
        else:
            gray = rgb
        buf = io.BytesIO()
        gray.save(buf, format='PNG')
        return buf.getvalue(), raw_chroma, size


def encode_reference_sheet(path: Path, max_dim: int = 1024) -> tuple[str, str]:
    raw_sha = hashlib.sha256(path.read_bytes()).hexdigest()
    with Image.open(path) as im:
        rgb = im.convert('RGB')
        if max(rgb.size) > max_dim:
            rgb.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        rgb.save(buf, format='PNG')
        b64 = base64.b64encode(buf.getvalue()).decode('utf-8')
    return b64, raw_sha


def validate_all_qwen_plans(master, build_dir, project_root=None):
    """Ensure every figure panel has a valid, non-stale, safety-compliant qwen_edit plan."""
    rules = load_qwen_rules(project_root=project_root)
    settings = {'target_backend': 'qwen_edit'}
    plans = {}
    for page in master.get('pages', []):
        for panel in page.get('panels', []):
            if panel.get('no_figures'):
                continue
            pid = panel['id']
            info = inspect_visual_plan_status(build_dir, master, page, panel, settings=settings)
            if info['status'] != 'valid':
                raise ValueError(
                    f'{pid}: qwen_edit visual plan is {info["status"]}. '
                    'Compile and validate plans via skills/manga-compiler-qwen-edit before running generation.'
                )
            plan = info['plan']
            mode = (plan.get('workflow_overrides') or {}).get('mode', 'test_a_single')
            validate_qwen_prompt_safety(
                plan['visual_prompt'],
                negative_prompt=plan.get('negative_prompt', ''),
                background_prompt=plan.get('background_prompt', ''),
                rules=rules,
                mode=mode,
            )
            plans[pid] = {'page': page, 'panel': panel, 'plan': plan}
    return plans


def build_viewer_derived_master(master, generated_files, assets_dir=None):
    """Return a derived master copy referencing composite generated panel PNGs without altering source."""
    derived = json.loads(json.dumps(master))
    page_w = float((derived.get('page_size') or {}).get('width') or 800)
    page_h = float((derived.get('page_size') or {}).get('height') or 1120)
    img_sizes = {}
    if assets_dir is not None:
        assets_path = Path(assets_dir)
        for pid in generated_files:
            png_path = assets_path / f'{pid}.png'
            if png_path.exists():
                with Image.open(png_path) as im:
                    img_sizes[pid] = im.size

    for page in derived.get('pages', []):
        for panel in page.get('panels', []):
            pid = panel['id']
            if panel.get('no_figures') or pid not in generated_files:
                continue
            scale = 1.0
            rect = (panel.get('layout') or {}).get('rect')
            if rect and pid in img_sizes and rect.get('w') and rect.get('h'):
                box_ratio = (page_w * float(rect['w'])) / max(1.0, page_h * float(rect['h']))
                iw, ih = img_sizes[pid]
                img_ratio = iw / max(1.0, float(ih))
                # renderer.mjs uses object-fit: contain; scale up by aspect ratio mismatch to fill panel edge-to-edge
                scale = round(max(1.0, box_ratio / img_ratio, img_ratio / box_ratio), 3)
                scale = min(scale, 5.0)
            prev_tr = (panel.get('background') or {}).get('transform') or {}
            panel['background'] = {
                'type': 'image',
                'file': f'/assets/{pid}.png',
                'composite': True,
                'transform': {
                    'x': prev_tr.get('x', 0),
                    'y': prev_tr.get('y', 0),
                    'scale': scale,
                    'flip': bool(prev_tr.get('flip', False)),
                },
            }
            panel['effects'] = []
    return derived


def export_derived_viewer(master, build_dir: Path, generated_files: dict):
    """Build a standalone HTML viewer in <build_dir>/viewer using scripts/export.mjs."""
    derived_master = build_viewer_derived_master(master, generated_files, assets_dir=build_dir / 'assets')
    manifest = {
        'schema_version': '1.0',
        'source_revision': 'qwen_test_a_build',
        'updated_at': time.time(),
        'panels': {
            pid: {
                'stages': {
                    'background': {'file': f'/assets/{pid}.png', 'adapter': 'qwen_edit'},
                }
            }
            for pid in generated_files
        },
    }
    viewer_master_path = build_dir / 'viewer_master.json'
    manifest_path = build_dir / 'build_manifest.json'
    viewer_dir = build_dir / 'viewer'
    write_json(viewer_master_path, derived_master)
    write_json(manifest_path, manifest)

    res = subprocess.run(
        ['node', str(ROOT / 'scripts' / 'export.mjs'), str(viewer_master_path), str(manifest_path), str(viewer_dir)],
        text=True,
        encoding='utf-8',
        capture_output=True,
    )
    if res.returncode:
        raise RuntimeError(f'export.mjs failed: {res.stderr}')
    return viewer_dir / 'index.html'


def _request_with_retry(method, url, *, headers, json_payload=None, timeout=60, max_retries=5):
    """Execute HTTP request with backoff retries on transient timeouts/network glitches."""
    last_exc = None
    for attempt in range(max_retries):
        try:
            resp = requests.request(
                method,
                url,
                headers=headers,
                json=json_payload,
                timeout=timeout,
            )
            if resp.status_code in (429, 502, 503, 504) and attempt + 1 < max_retries:
                time.sleep(min(8.0, 1.5 * (attempt + 1)))
                continue
            resp.raise_for_status()
            return resp
        except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as exc:
            last_exc = exc
            if attempt + 1 >= max_retries:
                raise
            time.sleep(min(8.0, 1.5 * (attempt + 1)))
    if last_exc is not None:
        raise last_exc


def _parse_size_dims(size, default=(768, 1024)):
    if isinstance(size, str) and 'x' in size.lower():
        parts = size.lower().split('x', 1)
        try:
            w, h = int(parts[0].strip()), int(parts[1].strip())
            if w > 0 and h > 0:
                return w, h
        except ValueError:
            pass
    return default


def _extract_runpod_image_b64(st, job_id):
    output = st.get('output')
    if st.get('status') != 'COMPLETED' or not isinstance(output, dict):
        raise RuntimeError(f'RunPod job {job_id} failed: {st}')

    if isinstance(output.get('data'), list) and output['data']:
        b64_res = output['data'][0].get('b64_json', '')
        if b64_res:
            return b64_res.split(',', 1)[1] if ',' in b64_res else b64_res

    for choice in output.get('choices') or []:
        msg = choice.get('message') or {}
        content = msg.get('content')
        if isinstance(content, list):
            for part in content:
                if isinstance(part, dict) and part.get('type') == 'image_url':
                    url_val = (part.get('image_url') or {}).get('url', '')
                    if 'base64,' in url_val:
                        return url_val.split('base64,', 1)[1]

    raise RuntimeError(f'RunPod job {job_id} returned no image payload: {st}')


def invoke_runpod_qwen_edit(api_key, endpoint_id, prompt, neg_prompt, image_b64, seed, steps=30, cfg=4.5, size=None, previs_image_b64=None, extra_images_b64=None):
    headers = {
        'Authorization': f'Bearer {api_key}',
        'Content-Type': 'application/json',
    }
    additional_images = [img for img in (extra_images_b64 or []) if img]
    if previs_image_b64:
        additional_images.append(previs_image_b64)

    if additional_images:
        # Verified multi-image format on vLLM-Omni: /v1/chat/completions with multiple image_url entries.
        width, height = _parse_size_dims(size)
        content_blocks = [{'type': 'text', 'text': prompt}]
        for b64_img in [image_b64, *additional_images]:
            content_blocks.append({'type': 'image_url', 'image_url': {'url': f'data:image/png;base64,{b64_img}'}})
        payload = {
            'input': {
                'openai_route': '/v1/chat/completions',
                'openai_input': {
                    'model': 'Qwen/Qwen-Image-Edit-2511',
                    'messages': [{'role': 'user', 'content': content_blocks}],
                    'width': int(width),
                    'height': int(height),
                    'num_inference_steps': int(steps),
                    'true_cfg_scale': float(cfg),
                    'negative_prompt': neg_prompt,
                    'seed': int(seed),
                },
            }
        }
    else:
        openai_input = {
            'model': 'Qwen/Qwen-Image-Edit-2511',
            'prompt': prompt,
            'image_b64': image_b64,
            'negative_prompt': neg_prompt,
            'num_inference_steps': int(steps),
            'true_cfg_scale': float(cfg),
            'seed': int(seed),
            'response_format': 'b64_json',
        }
        if size:
            openai_input['size'] = size

        payload = {
            'input': {
                'openai_route': '/v1/images/edits',
                'openai_input': openai_input,
            }
        }

    t0 = time.time()
    submit = _request_with_retry(
        'POST',
        f'https://api.runpod.ai/v2/{endpoint_id}/run',
        headers=headers,
        json_payload=payload,
        timeout=60,
    )
    job_id = submit.json()['id']

    while True:
        time.sleep(2.5)
        r = _request_with_retry(
            'GET',
            f'https://api.runpod.ai/v2/{endpoint_id}/status/{job_id}',
            headers=headers,
            timeout=60,
        )
        st = r.json()
        if st.get('status') in ('COMPLETED', 'FAILED', 'CANCELLED'):
            break

    elapsed = round(time.time() - t0, 2)
    b64_res = _extract_runpod_image_b64(st, job_id)
    return base64.b64decode(b64_res), {
        'job_id': job_id,
        'worker_id': st.get('workerId'),
        'delay_time_ms': st.get('delayTime'),
        'execution_time_ms': st.get('executionTime'),
        'wall_elapsed_s': elapsed,
    }


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8', errors='replace')

    ap = argparse.ArgumentParser(description='Guarded Qwen-Image-Edit RunPod Pipeline')
    ap.add_argument('master')
    ap.add_argument('--build', default='build')
    ap.add_argument('--sheets', required=True, help='JSON mapping {character_id: path_to_sheet_png}')
    ap.add_argument('--previs-map', help='Optional JSON mapping {panel_id: path_to_3d_previs_png} for Test B')
    ap.add_argument('--max-workers', type=int, default=3)
    ap.add_argument('--force', action='store_true')
    ap.add_argument('--no-grayscale-guard', action='store_true')
    ap.add_argument('--use-panel-size', action='store_true', help='Pass visual.width x visual.height as size')
    ap.add_argument('--sync-assets-dir', help='Optional additional folder to mirror generated PNGs and log')
    ap.add_argument('--export-viewer', action='store_true')
    ap.add_argument('--dry-run', action='store_true')
    args = ap.parse_args()

    master_path = Path(args.master)
    master = read_json(master_path)
    if master is None:
        raise ValueError(f'正本JSONが見つかりません: {args.master}')
    project_root = resolve_project_root(master_path=args.master)
    validate(master, project_root=project_root)

    build_dir = Path(args.build)
    assets_dir = build_dir / 'assets'
    assets_dir.mkdir(parents=True, exist_ok=True)

    # 1. 送信前ガード：全人物コマが検証済み qwen_edit プランを持っていることを検証
    plans = validate_all_qwen_plans(master, build_dir, project_root=project_root)

    sheet_map_raw = json.loads(Path(args.sheets).read_text(encoding='utf-8-sig'))
    sheet_cache = {}
    for cid, spath in sheet_map_raw.items():
        p = Path(spath)
        if not p.is_absolute():
            p = (master_path.parent / p).resolve()
        if not p.exists():
            raise FileNotFoundError(f'キャラシが見つかりません ({cid}): {p}')
        sheet_cache[cid] = encode_reference_sheet(p)

    gen_log_path = build_dir / 'qwen_generation_log.json'
    prev_log = read_json(gen_log_path, {'items': {}})
    prev_items = prev_log.get('items', {}) if isinstance(prev_log.get('items'), dict) else {}

    previs_map_raw = json.loads(Path(args.previs_map).read_text(encoding='utf-8-sig')) if args.previs_map else {}
    previs_cache = {}

    def _resolve_previs(pid, panel, plan):
        ov = plan.get('workflow_overrides') or {}
        rel = previs_map_raw.get(pid) or ov.get('previs_image')
        if not rel and ov.get('mode') == 'test_b_previs':
            rel = (panel.get('pose_control') or {}).get('composite_previs')
        if not rel:
            return None, None, None
        p = Path(rel)
        if not p.is_absolute():
            cand = (master_path.parent / p).resolve()
            if not cand.exists() and project_root is not None:
                cand2 = (Path(project_root) / p).resolve()
                cand = cand2 if cand2.exists() else cand
            p = cand
        if not p.exists():
            raise FileNotFoundError(f'{pid}: previs image not found: {p}')
        key = str(p)
        if key not in previs_cache:
            previs_cache[key] = encode_reference_sheet(p)
        b64_p, sha_p = previs_cache[key]
        return b64_p, sha_p, str(rel)

    pending = []
    cached = {}
    for pid, entry in plans.items():
        panel = entry['panel']
        plan = entry['plan']
        ov = plan.get('workflow_overrides') or {}
        ref_raw = ov.get('reference_characters') or ''
        char_ids = [c.strip() for c in str(ref_raw).split(',') if c.strip()] or [panel['visual']['character']]
        for cid in char_ids:
            if cid not in sheet_cache:
                raise KeyError(f'{pid}: character "{cid}" missing from --sheets mapping')
        char_id = char_ids[0]
        b64_sheet, sheet_sha = sheet_cache[char_id]
        extra_b64s = [sheet_cache[cid][0] for cid in char_ids[1:]]
        extra_shas = [sheet_cache[cid][1] for cid in char_ids[1:]]
        b64_previs, previs_sha, previs_rel = _resolve_previs(pid, panel, plan)
        digest_input = {
            'visual_prompt': plan['visual_prompt'],
            'negative_prompt': plan['negative_prompt'],
            'seed': panel['visual']['seed'],
            'overrides': plan.get('workflow_overrides', {}),
            'sheet_sha256': sheet_sha,
            'size': f"{panel['visual']['width']}x{panel['visual']['height']}" if args.use_panel_size else None,
        }
        if previs_sha:
            digest_input['previs_sha256'] = previs_sha
        if extra_shas:
            digest_input['extra_sheet_sha256s'] = extra_shas
        plan_digest = stable_digest(digest_input)
        out_png = assets_dir / f'{pid}.png'
        prev = prev_items.get(pid)
        if not args.force and prev and prev.get('plan_digest') == plan_digest and out_png.exists():
            cached[pid] = prev
        else:
            pending.append((pid, panel, plan, char_ids, b64_sheet, sheet_sha, extra_b64s, extra_shas, b64_previs, previs_sha, previs_rel, plan_digest))

    print(json.dumps({
        'total_figure_panels': len(plans),
        'cached': len(cached),
        'pending': len(pending),
        'dry_run': args.dry_run,
    }, ensure_ascii=False))

    if args.dry_run:
        return

    api_key, endpoint_id = load_runpod_credentials()
    if pending and (not api_key or not endpoint_id):
        raise RuntimeError('RUNPOD_API_KEY and RUNPOD_ENDPOINT_ID must be set in environment or .env')

    apply_guard = not args.no_grayscale_guard
    results = dict(cached)
    log_lock = threading.Lock()

    def _build_log_doc():
        return {
            'pipeline': 'qwen_runpod_pipeline',
            'endpoint_id': endpoint_id,
            'model': 'Qwen/Qwen-Image-Edit-2511',
            'grayscale_guard_applied': apply_guard,
            'items': {pid: results[pid] for pid in plans if pid in results},
        }

    def _run_item(item):
        pid, panel, plan, char_ids, b64_sheet, sheet_sha, extra_b64s, extra_shas, b64_previs, previs_sha, previs_rel, plan_digest = item
        char_id = char_ids[0]
        ov = plan.get('workflow_overrides') or {}
        size_str = f"{panel['visual']['width']}x{panel['visual']['height']}" if args.use_panel_size else None
        raw_bytes, meta = invoke_runpod_qwen_edit(
            api_key=api_key,
            endpoint_id=endpoint_id,
            prompt=plan['visual_prompt'],
            neg_prompt=plan['negative_prompt'],
            image_b64=b64_sheet,
            seed=panel['visual']['seed'],
            steps=ov.get('num_inference_steps', 30),
            cfg=ov.get('true_cfg_scale', 4.5),
            size=size_str,
            previs_image_b64=b64_previs,
            extra_images_b64=extra_b64s,
        )
        final_bytes, raw_chroma, out_size = enforce_grayscale_image(raw_bytes, apply_guard=apply_guard)
        out_png = assets_dir / f'{pid}.png'
        out_png.write_bytes(final_bytes)
        rec = {
            'panel_id': pid,
            'character': char_id,
            'reference_characters': char_ids,
            'seed': panel['visual']['seed'],
            'plan_digest': plan_digest,
            'sheet_sha256': sheet_sha,
            'reference_sheet_sha256s': [sheet_sha, *extra_shas],
            'previs_image': previs_rel,
            'previs_sha256': previs_sha,
            'openai_route': '/v1/chat/completions' if (b64_previs or extra_b64s) else '/v1/images/edits',
            'output_file': out_png.name,
            'output_size': list(out_size),
            'raw_max_rgb_chroma_before_grayscale_guard': raw_chroma,
            'grayscale_guard_applied': apply_guard,
            'prompt': plan['visual_prompt'],
            'negative_prompt': plan['negative_prompt'],
            **meta,
        }
        with log_lock:
            results[pid] = rec
            write_json(gen_log_path, _build_log_doc())
        print(f"[OK] {pid} ({char_id}) in {meta['wall_elapsed_s']}s (exec={meta['execution_time_ms']}ms, raw_chroma={raw_chroma}, size={out_size})", flush=True)
        return pid, rec

    if pending:
        with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, args.max_workers)) as pool:
            for _ in pool.map(_run_item, pending):
                pass

    log_doc = _build_log_doc()
    write_json(gen_log_path, log_doc)

    if args.sync_assets_dir:
        sync_dir = Path(args.sync_assets_dir)
        sync_dir.mkdir(parents=True, exist_ok=True)
        for pid in plans:
            src_png = assets_dir / f'{pid}.png'
            if src_png.exists():
                (sync_dir / f'{pid}.png').write_bytes(src_png.read_bytes())
        write_json(sync_dir / 'qwen_generation_log.json', log_doc)

    generated_files = {pid: f'/assets/{pid}.png' for pid in plans if (assets_dir / f'{pid}.png').exists()}
    if args.export_viewer:
        viewer_index = export_derived_viewer(master, build_dir, generated_files)
        print(json.dumps({'action': 'viewer_exported', 'viewer': str(viewer_index), 'panels': len(generated_files)}, ensure_ascii=False))


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(1)
