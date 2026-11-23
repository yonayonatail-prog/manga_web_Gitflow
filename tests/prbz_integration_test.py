"""Offline integration acceptance for Projects, Git publication and Comfy orchestration."""
from copy import deepcopy
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tools"))
import prbz_generation as generation
import prbz_github as github
import prbz_manager as manager
import prbz_publish as publishing
import prbz_service as service


class FakeGraphQL:
    def __init__(self):
        self.fields, self.items, self.values, self.projects, self.calls = [], [], {}, [], []
        self.lose_ack = False

    def __call__(self, query, variables):
        self.calls.append((query, deepcopy(variables)))
        value = variables.get("input", {})
        if "projectsV2" in query:
            return {"user": {"id": "USER", "projectsV2": {"nodes": deepcopy(self.projects),
                    "pageInfo": {"hasNextPage": False, "endCursor": None}}}}
        if "createProjectV2(" in query:
            project = {"id": "PROJECT", "url": "https://github.com/users/test/projects/1", "title": value["title"]}
            self.projects.append(project)
            return {"createProjectV2": {"projectV2": project}}
        if "fields(first" in query:
            return {"node": {"fields": {"nodes": deepcopy(self.fields), "pageInfo": {"hasNextPage": False}}}}
        if "items(first" in query:
            return {"node": {"items": {"nodes": deepcopy(self.items), "pageInfo": {"hasNextPage": False}}}}
        if "createProjectV2Field(" in query:
            field = {"id": f"FIELD{len(self.fields)}", "name": value["name"], "dataType": value["dataType"]}
            self.fields.append(field)
            return {"createProjectV2Field": {"projectV2Field": field}}
        if "addProjectV2DraftIssue(" in query:
            item = {"id": f"ITEM{len(self.items)}", "content": {"id": f"DRAFT{len(self.items)}",
                    "title": value["title"], "body": value["body"]}}
            self.items.append(item)
            if self.lose_ack:
                self.lose_ack = False
                raise TimeoutError("response lost after remote commit")
            return {"addProjectV2DraftIssue": {"projectItem": deepcopy(item)}}
        if "updateProjectV2DraftIssue(" in query:
            content = next(i["content"] for i in self.items if i["content"]["id"] == value["draftIssueId"])
            content.update(title=value["title"], body=value["body"])
            return {"updateProjectV2DraftIssue": {"draftIssue": {"id": content["id"]}}}
        if "updateProjectV2ItemFieldValue(" in query or "clearProjectV2ItemFieldValue(" in query:
            self.values[(value["itemId"], value["fieldId"])] = value.get("value")
            return {}
        raise AssertionError(query)


class FakeComfy:
    def __init__(self):
        self.submissions, self.uploads = [], []
        self.complete, self.lose_ack, self.reject = False, False, False
        self.saved_before_submit = None

    def request(self, path, payload=None):
        if path == "/object_info":
            return {kind: {"input": {"required": {}}} for kind in
                    ("LoadImage", "SolidMask", "MaskToImage", "JoinImageWithAlpha", "SaveImage")}
        if path == "/prompt":
            if self.saved_before_submit:
                self.saved_before_submit(payload)
            self.submissions.append(deepcopy(payload))
            if self.lose_ack:
                self.lose_ack = False
                raise TimeoutError("ack lost")
            return {"node_errors": {"1": "bad input"}} if self.reject else {"prompt_id": payload["prompt_id"]}
        if path.startswith("/history/"):
            pid = path.rsplit("/", 1)[1]
            if not self.complete:
                return {}
            return {pid: {"status": {"completed": True},
                          "outputs": {"3": {"images": [{"filename": "foreground.png"}]},
                                      "5": {"images": [{"filename": "mask.png"}]}}}}
        if path == "/queue":
            return {"queue_running": [[0, value["prompt_id"]] for value in self.submissions], "queue_pending": []}
        raise AssertionError(path)

    def upload(self, path, digest):
        assert hashlib.sha256(Path(path).read_bytes()).hexdigest() == digest
        self.uploads.append(str(path))
        return digest + ".png"

    def image(self, entry):
        buffer = io.BytesIO()
        Image.new("RGBA" if entry["filename"] == "foreground.png" else "L", (32, 32),
                  (230, 230, 230, 255) if entry["filename"] == "foreground.png" else 255).save(buffer, format="PNG")
        return buffer.getvalue()


class IntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.root = self.base / "Drive"
        self.root.mkdir()
        self.output = self.base / "docs" / "prbz-gantt.md"
        self.item = {"panel_id": "p001_01", "work": "雨", "title": "傘", "status": "directive_ready",
                     "characters": [{"name": "ハル", "color": "青"}, {"name": "ミオ", "color": "赤"}]}
        manager.write_json(self.root / "p001_01" / "p001_01_meta.json", self.item)
        for name in manager.required(self.item):
            Image.new("RGBA", (32, 32), "blue").save(self.root / name)
        self.reference = self.base / "reference.png"
        Image.new("RGBA", (32, 32), "white").save(self.reference)
        self.graph = {"1": {"class_type": "LoadImage", "inputs": {"image": "guide.png"}},
                      "2": {"class_type": "SolidMask", "inputs": {"value": 1, "width": 32, "height": 32}},
                      "3": {"class_type": "SaveImage", "inputs": {"images": ["4", 0], "filename_prefix": "test"}},
                      "4": {"class_type": "JoinImageWithAlpha", "inputs": {"image": ["1", 0], "alpha": ["2", 0]}},
                      "5": {"class_type": "SaveImage", "inputs": {"images": ["6", 0], "filename_prefix": "mask"}},
                      "6": {"class_type": "MaskToImage", "inputs": {"mask": ["2", 0]}}}
        self.workflow = self.base / "workflow.json"
        manager.write_json(self.workflow, self.graph)
        self.config = {"version": 1, "root": str(self.root), "output": str(self.output),
                       "projects": {"enabled": False}, "publish": {"enabled": False},
                       "generation": {"enabled": False, "comfy_url": "http://127.0.0.1:8188",
                          "workflow": str(self.workflow), "output_dir": str(self.base / "generated"),
                          "characters": {name: {"image": str(self.reference), "tags": "adult, solo"}
                                         for name in ("ハル", "ミオ")},
                          "bindings": {"guide": "1.image", "width": "2.width", "height": "2.height"},
                          "outputs": {"foreground": "3", "mask": "5"}}}
        manager.scan_root(self.root, self.output, now=100)
        manager.scan_root(self.root, self.output, now=103)

    def tearDown(self):
        self.temp.cleanup()

    def test_flat_drive_exports_and_explicit_copy_aliases(self):
        original = self.root / manager.required(self.item)[1]
        copy = original.with_name(original.stem + " (1).png")
        original.rename(copy)
        state = manager.scan_root(self.root, self.output, now=106)
        self.assertEqual(state["panels"][0]["inspection_status"], "prbz_partial")
        aliases = {copy.name: original.name}
        state = manager.scan_root(self.root, self.output, now=109, aliases=aliases)
        self.assertEqual(state["panels"][0]["inspection_status"], "ready_for_generation")
        self.assertEqual(state["panels"][0]["assets"][original.name]["references"], [copy.name])
        self.assertTrue(copy.exists())
        with self.assertRaises(ValueError):
            manager.scan_root(self.root, self.output, now=112, aliases={copy.name: "p002_01_prbz.png"})

    def test_projects_create_then_upsert_without_duplicates_preserving_manual_text(self):
        fake = FakeGraphQL()
        adapter = github.GitHubProjects({"project_id": "PROJECT", "work_id": "rain"}, api=fake)
        payload = manager.load_state(self.root)["projects"]["payload"]
        adapter.sync(payload)
        self.assertEqual(len(fake.items), 1)
        self.assertEqual(len(fake.fields), 6)
        fake.items[0]["content"]["body"] += "\nHuman note: keep this"
        payload["panels"][0]["status"] = "invalid_assets"
        adapter.sync(payload)
        self.assertEqual(len(fake.items), 1)
        self.assertIn("Human note: keep this", fake.items[0]["content"]["body"])
        self.assertIn("invalid_assets", fake.items[0]["content"]["body"])
        self.assertIsNone(fake.values[("ITEM0", "FIELD3")])

    def test_projects_lost_create_ack_reconciles_remote_marker(self):
        fake = FakeGraphQL()
        fake.lose_ack = True
        adapter = github.GitHubProjects({"project_id": "PROJECT", "work_id": "rain"}, api=fake)
        payload = manager.load_state(self.root)["projects"]["payload"]
        with self.assertRaises(TimeoutError):
            adapter.sync(payload)
        adapter.sync(payload)
        self.assertEqual(len(fake.items), 1)

    def test_project_provision_is_idempotent(self):
        fake = FakeGraphQL()
        first = github.provision("test", api=fake)
        second = github.provision("test", api=fake)
        self.assertEqual(first, second)
        self.assertEqual(len(fake.projects), 1)

    def test_projects_pagination_and_field_type_mismatch(self):
        fake = FakeGraphQL()
        pages = []
        def api(query, variables):
            if "items(first" in query:
                pages.append(variables["cursor"])
                return {"node": {"items": {"nodes": [{"id": str(len(pages))}],
                        "pageInfo": {"hasNextPage": len(pages) == 1, "endCursor": "next"}}}}
            return fake(query, variables)
        adapter = github.GitHubProjects({"project_id": "PROJECT", "work_id": "rain"}, api=api)
        self.assertEqual(len(adapter.connection("items")), 2)
        self.assertEqual(pages, [None, "next"])
        fake.fields = [{"id": "WRONG", "name": "PRBZ State", "dataType": "NUMBER"}]
        with self.assertRaises(ValueError):
            adapter.fields()

    def test_generation_jobs_resume_without_duplicate_submission(self):
        self.config["generation"]["enabled"] = True
        client = FakeComfy()
        def check_persisted(payload):
            jobs = manager.load_state(self.root)["generation"]["jobs"].values()
            self.assertTrue(any(j["prompt_id"] == payload["prompt_id"] and j["phase"] == "submitting" for j in jobs))
        client.saved_before_submit = check_persisted
        state = service.cycle(self.config, now=106, client=client)
        self.assertEqual(len(client.submissions), 1)
        self.assertEqual(state["panels"][0]["status"], "generating")
        service.cycle(self.config, now=109, client=client)
        self.assertEqual(len(client.submissions), 1)
        client.complete = True
        service.cycle(self.config, now=112, client=client)
        state = service.cycle(self.config, now=115, client=client)
        self.assertEqual(len(client.submissions), 2)
        self.assertEqual(state["panels"][0]["status"], "awaiting_selection")
        jobs = list(state["generation"]["jobs"].values())
        for job in jobs:
            self.assertTrue((Path(self.config["generation"]["output_dir"]) / job["key"] / "provenance.json").is_file())
        before = (self.root / ".prbz" / "state.json").read_bytes()
        service.cycle(self.config, now=118, client=client)
        self.assertEqual(len(client.submissions), 2)
        self.assertEqual(before, (self.root / ".prbz" / "state.json").read_bytes())

    def test_lost_comfy_ack_never_resubmits(self):
        self.config["generation"]["enabled"] = True
        client = FakeComfy()
        client.lose_ack = True
        state = service.cycle(self.config, now=106, client=client)
        self.assertEqual(next(iter(state["generation"]["jobs"].values()))["phase"], "submission_unknown")
        state = service.cycle(self.config, now=109, client=client)
        self.assertEqual(next(iter(state["generation"]["jobs"].values()))["phase"], "generating")
        self.assertEqual(len(client.submissions), 1)

    def test_invalid_real_style_sizes_never_call_comfy(self):
        self.config["generation"]["enabled"] = True
        Image.new("RGBA", (64, 32)).save(self.root / manager.required(self.item)[0])
        client = FakeComfy()
        service.cycle(self.config, now=106, client=client)
        state = service.cycle(self.config, now=109, client=client)
        self.assertEqual(state["panels"][0]["inspection_status"], "invalid_assets")
        self.assertEqual(client.submissions, [])
        self.assertEqual(client.uploads, [])

    def test_missing_nodes_models_paid_nodes_and_llms_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "missing ComfyUI node"):
            generation.validate_graph(self.graph, {})
        for kind, info in (("PaidNode", {"api_node": True}), ("QwenVL", {}),
                           ("CheckpointLoaderSimple", {"input": {"required": {"ckpt_name": [["installed.safetensors"]]}}})):
            graph = {"1": {"class_type": kind, "inputs": {"ckpt_name": "missing.safetensors"}}}
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                generation.validate_graph(graph, {kind: info})

    def test_generation_network_targets_are_local_only(self):
        for url in ("https://api.example.com", "http://user:secret@localhost:8188", "file:///tmp/comfy"):
            with self.assertRaises(ValueError):
                generation.ComfyHTTP(url)
        generation.ComfyHTTP("http://127.0.0.1:8188")

    def test_reference_crop_preserves_original_and_is_bounded(self):
        before = self.reference.read_bytes()
        target, digest, provenance = generation.reference_image(
            {"image": str(self.reference), "crop_box": [1, 2, 20, 24]}, self.base / "output")
        with Image.open(target) as image:
            self.assertEqual(image.size, (19, 22))
        self.assertEqual(hashlib.sha256(target.read_bytes()).hexdigest(), digest)
        self.assertEqual(self.reference.read_bytes(), before)
        self.assertEqual(provenance["sha256"], hashlib.sha256(before).hexdigest())
        with self.assertRaises(ValueError):
            generation.reference_image({"image": str(self.reference), "crop_box": [-1, 0, 20, 20]}, self.base)

    def test_known_submission_rejection_is_failed_and_never_retried(self):
        self.config["generation"]["enabled"] = True
        client = FakeComfy()
        client.reject = True
        state = service.cycle(self.config, now=106, client=client)
        first = next(iter(state["generation"]["jobs"].values()))
        self.assertEqual(first["phase"], "failed")
        service.cycle(self.config, now=109, client=client)
        self.assertEqual(len(client.submissions), 2)  # one per character; neither is retried
        service.cycle(self.config, now=112, client=client)
        self.assertEqual(len(client.submissions), 2)
        self.assertIn("ComfyUI rejected", self.output.read_text("utf-8"))

    def test_foreground_and_mask_semantics_are_validated(self):
        client = FakeComfy()
        job = {"key": "fixture", "panel_id": "p001_01", "character": self.item["characters"][0],
               "prompt_id": "prompt", "workflow_hash": "hash", "inputs": {}, "reference": {},
               "output_nodes": {"foreground": "3", "mask": "5"}}
        entry = {"outputs": {"3": {"images": [{"filename": "foreground.png"}]},
                             "5": {"images": [{"filename": "mask.png"}]}}}
        original = client.image
        def empty_mask(value):
            if value["filename"] == "mask.png":
                buffer = io.BytesIO()
                Image.new("L", (32, 32), 0).save(buffer, format="PNG")
                return buffer.getvalue()
            return original(value)
        client.image = empty_mask
        with self.assertRaisesRegex(ValueError, "mask mismatch"):
            generation.check_outputs(client, entry, job, self.base / "outputs")

    def test_remote_failures_are_independent_durable_and_backed_off(self):
        self.config["projects"] = {"enabled": True}
        self.config["publish"] = {"enabled": True}
        sends, pushes = [], []
        def failed(payload):
            sends.append(payload)
            raise RuntimeError("project scope missing")
        def pushed(*_):
            pushes.append(True)
            return {"changed": True, "commit": "abc"}
        state = service.cycle(self.config, now=106, projects_sender=failed, publisher=pushed)
        self.assertEqual(state["panels"][0]["inspection_status"], "ready_for_generation")
        self.assertTrue(state["projects"]["pending"])
        service.cycle(self.config, now=109, projects_sender=failed, publisher=pushed)
        self.assertEqual(len(sends), 1)
        self.assertEqual(len(pushes), 1)
        state = service.cycle(self.config, now=170, projects_sender=lambda payload: sends.append(payload), publisher=pushed)
        self.assertFalse(state["projects"]["pending"])
        self.assertEqual(sends[0]["idempotency_key"], sends[-1]["idempotency_key"])

    def test_publication_limits_repository_and_branch(self):
        for config in ({"repository": "https://token@github.com/test/repo", "branch": "feature/progress"},
                       {"repository": "https://github.com/test/repo.git", "branch": "master"}):
            with self.assertRaises(ValueError):
                publishing.publish(self.output, config)

    def test_real_git_publication_isolated_only_reports_and_idempotent(self):
        def local_git(args, cwd):
            result = subprocess.run(["git", *args], cwd=cwd, capture_output=True, encoding="utf-8")
            self.assertEqual(result.returncode, 0, result.stderr)
            return result.stdout.strip()
        remote, seed = self.base / "remote.git", self.base / "seed"
        seed.mkdir()
        local_git(["init", "--bare", str(remote)], self.base)
        local_git(["init", "--initial-branch=feature/progress"], seed)
        (seed / "unrelated.txt").write_text("initial", encoding="utf-8")
        local_git(["add", "."], seed)
        local_git(["-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "-m", "initial"], seed)
        local_git(["remote", "add", "origin", str(remote)], seed)
        local_git(["push", "origin", "feature/progress"], seed)
        (seed / "unrelated.txt").write_text("user's staged work", encoding="utf-8")
        local_git(["add", "unrelated.txt"], seed)
        index_before = (seed / ".git" / "index").read_bytes()
        original = publishing.git
        def redirected(args, cwd, check=True):
            args = list(args)
            if args[0] == "clone":
                args[-2] = str(remote)
            return original(args, cwd, check)
        config = {"repository": "https://github.com/test/repo.git", "branch": "feature/progress",
                  "author_name": "Test", "author_email": "test@example.com"}
        with patch.object(publishing, "git", side_effect=redirected):
            first = publishing.publish(self.output, config)
            second = publishing.publish(self.output, config)
        self.assertTrue(first["changed"])
        self.assertFalse(second["changed"])
        self.assertEqual(first["commit"], second["commit"])
        self.assertEqual(index_before, (seed / ".git" / "index").read_bytes())
        files = local_git(["--git-dir", str(remote), "diff-tree", "--no-commit-id", "--name-only", "-r", first["commit"]], self.base)
        self.assertEqual(set(files.splitlines()), {"docs/prbz-gantt.md", "docs/prbz-gantt.json"})


if __name__ == "__main__":
    unittest.main()
