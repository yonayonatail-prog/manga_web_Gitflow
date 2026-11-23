"""Restartable deterministic previs -> local ComfyUI orchestration.

The scanner owns inspection_status; this module owns generation jobs. No canonical
source, Draft, planner, LLM, automatic selection, or paid API nodes are involved.
"""
import copy
import hashlib
import io
import ipaddress
import json
from pathlib import Path
import urllib.error
import urllib.parse
import urllib.request
import uuid

from prbz_manager import atomic_write, json_bytes, observation, safe_path, signature, utc, write_json
from prbz_normalize import proof_matches


class WorkflowRejected(RuntimeError):
    pass


class ComfyHTTP:
    def __init__(self, url):
        parsed = urllib.parse.urlsplit(url)
        host = parsed.hostname or ""
        try:
            local = ipaddress.ip_address(host).is_loopback
        except ValueError:
            local = host == "localhost"
        if parsed.scheme not in ("http", "https") or not local or parsed.username or parsed.password:
            raise ValueError("automatic generation requires a loopback ComfyUI URL")
        self.base = url.rstrip("/")

    def request(self, path, payload=None):
        request = urllib.request.Request(self.base + path,
                                         data=None if payload is None else json_bytes(payload),
                                         headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return json.load(response)
        except urllib.error.HTTPError as exc:
            if path == "/prompt" and exc.code in (400, 422):
                raise WorkflowRejected(f"ComfyUI rejected workflow (HTTP {exc.code}); check nodes/models/inputs") from None
            raise RuntimeError(f"ComfyUI HTTP {exc.code}: {path.split('?')[0]}") from None

    def upload(self, path, digest):
        data = Path(path).read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError("input changed after inspection")
        boundary = uuid.uuid4().hex
        body = (f'--{boundary}\r\nContent-Disposition: form-data; name="image"; filename="{digest}.png"\r\n'
                'Content-Type: image/png\r\n\r\n').encode() + data
        body += (f'\r\n--{boundary}\r\nContent-Disposition: form-data; name="overwrite"\r\n\r\nfalse'
                 f'\r\n--{boundary}--\r\n').encode()
        request = urllib.request.Request(self.base + "/upload/image", data=body,
                                         headers={"Content-Type": "multipart/form-data; boundary=" + boundary})
        with urllib.request.urlopen(request, timeout=45) as response:
            result = json.load(response)
        return "/".join(filter(None, [result.get("subfolder"), result["name"]]))

    def image(self, entry):
        query = urllib.parse.urlencode({key: entry[key] for key in ("filename", "subfolder", "type") if key in entry})
        with urllib.request.urlopen(self.base + "/view?" + query, timeout=45) as response:
            return response.read()


def validate_graph(graph, catalog):
    if not isinstance(graph, dict) or not graph or "nodes" in graph:
        raise ValueError("generation requires ComfyUI API-format workflow")
    for node in graph.values():
        kind = node["class_type"]
        if any(word in kind.lower() for word in ("qwen", "ollama", "llm", "openai", "gemini", "anthropic")):
            raise ValueError(f"LLM/API node is excluded: {kind}")
        info = catalog.get(kind)
        if not info:
            raise ValueError(f"missing ComfyUI node: {kind}")
        hidden = info.get("input", {}).get("hidden", {})
        if info.get("api_node") or info.get("is_api_node") or any(k in hidden for k in
                                                                 ("api_key_comfy_org", "auth_token_comfy_org")):
            raise ValueError(f"paid API node is excluded: {kind}")
        schema = {**info.get("input", {}).get("required", {}), **info.get("input", {}).get("optional", {})}
        for field, value in node["inputs"].items():
            allowed = schema.get(field, [None])[0]
            if (field.endswith(("_name", "_file")) and field != "image" and isinstance(allowed, list)
                    and isinstance(value, str) and value not in allowed):
                raise ValueError(f"missing model/unsupported setting: {kind}.{field}={value}")


def bind(graph, bindings, values):
    graph = copy.deepcopy(graph)
    for key, addresses in bindings.items():
        if key not in values:
            raise ValueError(f"unknown generation binding: {key}")
        for address in addresses if isinstance(addresses, list) else [addresses]:
            node, field = address.split(".", 1)
            graph[node]["inputs"][field] = values[key]
    return graph


def input_snapshot(root, row):
    result = {}
    for name in row["required_files"]:
        asset = row["assets"].get(name, {})
        references = asset.get("accepted_references", [])
        if not references or not asset.get("sha256"):
            raise ValueError("required input is not accepted")
        path = safe_path(root, root / references[0])
        current = observation(root, path)
        if current.get("read_error") or current.get("sha256") != asset["sha256"]:
            raise ValueError("input changed after inspection; rescan")
        result[name] = {"path": references[0], "sha256": asset["sha256"]}
    return result


def prepared_inputs(root, row, normalization):
    inputs = input_snapshot(root, row)
    if not normalization or not normalization.get("enabled"):
        return inputs
    proof = row.get("normalization", {})
    if not proof_matches(row, proof):
        raise ValueError("normalized reference is stale or unverified")
    base = Path(normalization["output_dir"])
    for name, value in inputs.items():
        asset = proof["assets"][name]
        path = safe_path(base, base / asset["path"])
        if hashlib.sha256(path.read_bytes()).hexdigest() != asset["sha256"]:
            raise ValueError("normalized reference changed; regenerate cache")
        value["prepared"] = {"path": asset["path"], "sha256": asset["sha256"],
                             "dimensions": asset["dimensions"], "transform": asset["transform"]}
    return inputs


def job_matches_row(job, row):
    if job["panel_id"] != row["panel_id"] or not all(
            row["assets"].get(name, {}).get("sha256") == value["sha256"] for name, value in job["inputs"].items()):
        return False
    proof = row.get("normalization")
    if job.get("normalization_key"):
        return bool(proof and proof_matches(row, proof) and proof.get("key") == job["normalization_key"])
    return not proof


def reference_image(reference, output_root):
    """Optional explicit crop for face conditioning; preserve the supplied sheet unchanged."""
    from PIL import Image
    source = Path(reference["image"])
    source_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    box = reference.get("crop_box")
    if box is None:
        return source, source_hash, {"path": str(source), "sha256": source_hash}
    with Image.open(source) as image:
        if (not isinstance(box, list) or len(box) != 4 or not all(type(n) is int for n in box)
                or not 0 <= box[0] < box[2] <= image.width or not 0 <= box[1] < box[3] <= image.height):
            raise ValueError("reference crop_box must be inside the source sheet")
        buffer = io.BytesIO()
        image.crop(box).convert("RGBA").save(buffer, format="PNG")
    data = buffer.getvalue()
    digest = hashlib.sha256(data).hexdigest()
    path = Path(output_root) / "_references" / (digest + ".png")
    atomic_write(path, data)
    return path, digest, {"path": str(source), "sha256": source_hash, "crop_box": box,
                          "conditioning_path": str(path), "conditioning_sha256": digest}


def check_outputs(client, entry, job, output_root):
    from PIL import Image, ImageChops
    destination = output_root / job["key"]
    files, alpha, mask = {}, None, None
    for role, node in job["output_nodes"].items():
        images = entry.get("outputs", {}).get(str(node), {}).get("images", [])
        if not images:
            raise RuntimeError(f"ComfyUI output missing: {role} (node {node})")
        content = client.image(images[0])
        with Image.open(io.BytesIO(content)) as image:
            if image.format != "PNG":
                raise ValueError("ComfyUI returned non-PNG output")
            image.load()
            if role == "foreground" and image.mode != "RGBA":
                raise ValueError("foreground output must be filled RGBA PNG")
            dimensions = list(image.size)
            if role == "foreground" and not image.getchannel("A").getbbox():
                raise ValueError("foreground output is entirely transparent")
            if role == "foreground":
                alpha = image.getchannel("A").copy()
            if role == "mask":
                mask = image.convert("L").copy()
        path = destination / f"{role}.png"
        atomic_write(path, content)
        files[role] = {"path": str(path), "sha256": hashlib.sha256(content).hexdigest(), "dimensions": dimensions}
    if files["foreground"]["dimensions"] != files["mask"]["dimensions"]:
        raise ValueError("foreground/mask size mismatch")
    if not mask.getbbox() or ImageChops.difference(alpha, mask).getbbox():
        raise ValueError("foreground alpha/mask mismatch or empty mask")
    write_json(destination / "provenance.json", {"panel_id": job["panel_id"], "character": job["character"],
                                                "prompt_id": job["prompt_id"], "workflow_hash": job["workflow_hash"],
                                                "inputs": job["inputs"], "reference": job["reference"], "files": files})
    return files


def tick(root, state, config, now, save, client=None, normalization=None):
    """Perform one bounded poll/submit cycle. Persist intent BEFORE /prompt."""
    if not config.get("enabled"):
        return False
    root = Path(root)
    client = client or ComfyHTTP(config["comfy_url"])
    jobs = state.setdefault("generation", {}).setdefault("jobs", {})
    changed = False
    # Poll previously submitted work first, including an interrupted submission.
    for job in jobs.values():
        if job["phase"] not in ("generating", "submitting", "submission_unknown"):
            continue
        history = client.request("/history/" + job["prompt_id"])
        entry = history.get(job["prompt_id"])
        if not entry:
            if job["phase"] in ("submitting", "submission_unknown"):
                queue = client.request("/queue")
                active = [row[1] for key in ("queue_running", "queue_pending") for row in queue.get(key, [])]
                if job["prompt_id"] in active:
                    job["phase"] = "generating"
                    save()
                else:
                    job["phase"] = "submission_unknown"
                    job["error"] = "submission acknowledgement missing; awaiting reconciliation, never auto-resubmitted"
                    save()
            if now - job["created_epoch"] > config.get("job_timeout_seconds", 1800):
                job.update(phase="failed", error="ComfyUI completion timed out; job may still exist remotely")
                save()
            continue
        status = entry.get("status", {})
        if status.get("status_str") == "error":
            failures = [v for kind, v in status.get("messages", []) if kind == "execution_error"]
            failure = failures[-1] if failures else {}
            job.update(phase="failed", error=f'ComfyUI execution failed: {failure.get("node_type", "unknown")} '
                       f'node={failure.get("node_id", "unknown")} type={failure.get("exception_type", "unknown")}')
        elif status.get("completed"):
            try:
                job["outputs"] = check_outputs(client, entry, job, Path(config["output_dir"]))
                job.update(phase="awaiting_selection", completed_at=utc(now), error=None)
            except (OSError, ValueError, RuntimeError, KeyError) as exc:
                job.update(phase="failed", error=str(exc))
        else:
            continue
        changed = True
        save()
    # Serialize GPU submissions; a lost acknowledgement blocks new work as well.
    if any(j["phase"] in ("generating", "submitting", "submission_unknown") for j in jobs.values()):
        return changed
    max_jobs = config.get("max_jobs_per_cycle", 1)
    if type(max_jobs) is not int or max_jobs < 1:
        raise ValueError("max_jobs_per_cycle must be a positive integer")
    workflow_path = Path(config["workflow"])
    graph = json.loads(workflow_path.read_text(encoding="utf-8"))
    output_nodes = config["outputs"]
    if not {"foreground", "mask"}.issubset(output_nodes):
        raise ValueError("generation outputs require foreground and mask")
    catalog = None
    submitted = 0
    for row in state["panels"]:
        ready = row.get("generation_input_status", row.get("inspection_status"))
        if ready != "ready_for_generation" or row["status"] == "finalized":
            continue
        item = json.loads((root / row["panel_id"] / f'{row["panel_id"]}_meta.json').read_text(encoding="utf-8"))
        inputs = prepared_inputs(root, row, normalization)
        for character in item["characters"]:
            reference = config["characters"].get(character["name"])
            if not reference or not reference.get("tags"):
                raise ValueError(f'missing explicit character reference/tags: {character["name"]}')
            ref_path, ref_hash, reference_record = reference_image(reference, config["output_dir"])
            shape = {"panel_id": row["panel_id"], "character": character, "inputs": inputs,
                     "reference_hash": ref_hash, "tags": reference["tags"], "graph": graph,
                     "bindings": config["bindings"], "outputs": output_nodes,
                     "width": config.get("width", 512), "height": config.get("height", 768),
                     "intent": {k: item.get(k) for k in ("intent", "composition", "acting", "lighting")}}
            if normalization and normalization.get("enabled"):
                shape["normalization_key"] = row["normalization"]["key"]
            key = hashlib.sha256(json_bytes(shape)).hexdigest()
            if key in jobs:
                continue
            if catalog is None:
                catalog = client.request("/object_info")
                validate_graph(graph, catalog)
            for value in inputs.values():
                if hashlib.sha256((root / value["path"]).read_bytes()).hexdigest() != value["sha256"]:
                    raise ValueError("input changed before submission")
            guide_name = f'{row["panel_id"]}_prbz_{character["name"]}_{character["color"]}.png'
            guide = inputs[guide_name]
            if "prepared" in guide:
                prepared = guide["prepared"]
                prepared_path = safe_path(Path(normalization["output_dir"]),
                                          Path(normalization["output_dir"]) / prepared["path"])
                guide_upload = client.upload(prepared_path, prepared["sha256"])
            else:
                guide_upload = client.upload(root / guide["path"], guide["sha256"])
            ref_upload = client.upload(ref_path, ref_hash)
            values = {"guide": guide_upload, "reference": ref_upload, "tags": reference["tags"],
                      "seed": int(key[:12], 16), "width": config.get("width", 512),
                      "height": config.get("height", 768), "prefix": "MangaGitflow/prbz/" + key[:16]}
            resolved = bind(graph, config["bindings"], values)
            validate_graph(resolved, catalog)
            workflow_hash = hashlib.sha256(json_bytes(resolved)).hexdigest()
            job = {"key": key, "panel_id": row["panel_id"], "character": character,
                   "phase": "submitting", "prompt_id": str(uuid.uuid4()), "created_at": utc(now),
                   "created_epoch": now, "inputs": inputs,
                   "reference": reference_record,
                   "workflow_hash": workflow_hash, "output_nodes": output_nodes, "error": None}
            if "normalization_key" in shape:
                job["normalization_key"] = shape["normalization_key"]
            jobs[key] = job
            write_json(Path(config["output_dir"]) / key / "workflow.json", resolved)
            save()
            try:
                response = client.request("/prompt", {"prompt": resolved, "prompt_id": job["prompt_id"],
                                                     "client_id": "manga-prbz-" + key})
                if response.get("node_errors") or response.get("error"):
                    job.update(phase="failed", error="ComfyUI rejected workflow inputs/nodes/models")
                elif response.get("prompt_id") != job["prompt_id"]:
                    job.update(phase="submission_unknown", error="unexpected ComfyUI prompt_id")
                else:
                    job["phase"] = "generating"
            except WorkflowRejected as exc:
                job.update(phase="failed", error=str(exc))
            except (OSError, ValueError, RuntimeError) as exc:
                job.update(phase="submission_unknown", error=f"submission response lost: {type(exc).__name__}")
            save()
            changed = True
            submitted += 1
            if submitted >= max_jobs or job["phase"] in ("generating", "submission_unknown"):
                return changed
    return changed
