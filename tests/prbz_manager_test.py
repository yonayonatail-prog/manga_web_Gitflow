"""Offline acceptance tests for mobile previs v0.2; no planner/GPU/network calls."""
import argparse
from copy import deepcopy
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

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import prbz_manager as manager
import prbz_projects as projects
from prbz_script_adapter import extract


def panel(pid="p001_01", count=2, **extra):
    return {"panel_id": pid, "work": "テスト作品", "title": "演出|タイトル",
            "characters": [{"name": "ハル", "color": "青"}, {"name": "ミオ", "color": "赤"},
                           {"name": "名_前", "color": "purple"}][:count], **extra}


class PrevisTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.root = self.base / "Drive" / "作品" / "prbz依頼"
        self.root.mkdir(parents=True)
        (self.root / "inbox").mkdir()
        self.out = self.base / "docs" / "prbz-gantt.md"
        self.now = 100.0

    def tearDown(self):
        self.temp.cleanup()

    def meta(self, item):
        pid = item["panel_id"]
        path = self.root / pid / f"{pid}_meta.json"
        manager.write_json(path, {**item, "status": "directive_ready"})
        return path

    def image(self, name, size=(48, 64), color="blue", folder="inbox", format="PNG"):
        path = self.root / folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGBA", size, color).save(path, format=format)
        return path

    def all_images(self, item, **kwargs):
        return [self.image(name, **kwargs) for name in manager.required(item)]

    def scan(self, seconds=3, output=None):
        self.now += seconds
        return manager.scan_root(self.root, output or self.out, now=self.now)

    def stable(self):
        self.scan()
        return self.scan()

    def test_two_and_three_people_inbox_isolation_and_complete_milestone(self):
        a, b = panel(), panel("p002_03", 3)
        self.meta(a)
        self.meta(b)
        self.all_images(a)
        self.all_images(b)
        first = self.scan()
        self.assertTrue(all(r["status"] == "sync_pending" for r in first["panels"]))
        state = self.scan()
        for item, row in zip((a, b), state["panels"]):
            self.assertEqual(row["status"], "ready_for_generation")
            self.assertEqual(row["required_count"], len(item["characters"]) + 1)
            self.assertEqual(set(row["assets"]), set(manager.required(item)))
            self.assertTrue(all(ref.startswith("inbox/") for asset in row["assets"].values()
                                for ref in asset["references"]))
            history = [e["after"] for e in state["events"]
                       if e["kind"] == "state_changed" and e["panel_id"] == item["panel_id"]]
            self.assertIn("prbz_complete", history)
            meta = json.loads((self.root / item["panel_id"] / f'{item["panel_id"]}_meta.json').read_text("utf-8"))
            self.assertEqual(meta["assets"], row["assets"])

    def test_waiting_partial_missing_overall_never_ready(self):
        item = panel(count=3)
        self.meta(item)
        self.assertEqual(self.scan()["panels"][0]["status"], "waiting_prbz")
        for name in manager.required(item)[1:]:
            self.image(name)
        row = self.stable()["panels"][0]
        self.assertEqual(row["status"], "prbz_partial")
        self.assertEqual(row["missing"], ["p001_01_prbz.png"])
        self.assertEqual(row["arrived_count"], 3)

    def test_partial_character_set(self):
        item = panel(count=3)
        self.meta(item)
        self.image(manager.required(item)[0])
        self.image(manager.required(item)[1])
        row = self.stable()["panels"][0]
        self.assertEqual(row["status"], "prbz_partial")
        self.assertEqual(len(row["missing"]), 2)

    def test_corrupt_empty_truncated_and_disguised_png(self):
        for mode in ("corrupt", "empty", "truncated", "JPEG"):
            with self.subTest(mode=mode):
                pid = f"p00{['corrupt', 'empty', 'truncated', 'JPEG'].index(mode)+1}_01"
                item = panel(pid)
                self.meta(item)
                paths = self.all_images(item)
                if mode == "JPEG":
                    Image.new("RGB", (48, 64)).save(paths[0], format="JPEG")
                else:
                    paths[0].write_bytes(b"broken" if mode == "corrupt" else b"" if mode == "empty"
                                        else paths[0].read_bytes()[:40])
                state = self.stable()
                row = next(r for r in state["panels"] if r["panel_id"] == pid)
                self.assertEqual(row["status"], "invalid_assets")
                self.assertTrue(any("PNG decode" in e for e in row["errors"]))

    def test_size_and_declared_canvas_mismatch(self):
        item = panel(canvas={"width": 48, "height": 64})
        self.meta(item)
        self.all_images(item)
        self.image(manager.required(item)[-1], size=(64, 48))
        row = self.stable()["panels"][0]
        self.assertEqual(row["status"], "invalid_assets")
        self.assertTrue(any("canvas size mismatch" in e for e in row["errors"]))
        other = panel("p002_01", canvas={"width": 100, "height": 100})
        self.meta(other)
        self.all_images(other)
        self.assertEqual(self.stable()["panels"][1]["status"], "invalid_assets")

    def test_legacy_directories_identical_duplicates_and_no_op_restart(self):
        item = panel()
        self.meta(item)
        paths = self.all_images(item, folder=item["panel_id"])
        for path in paths:
            (self.root / "inbox" / path.name).write_bytes(path.read_bytes())
        state = self.stable()
        self.assertEqual(state["panels"][0]["arrived_count"], 3)
        self.assertTrue(all(len(a["references"]) == 2 for a in state["panels"][0]["assets"].values()))
        before = (self.root / ".prbz" / "state.json").read_bytes()
        report = self.out.read_bytes()
        # scan_root loads from disk each call, including when a different report is requested.
        with patch.object(Image, "open", side_effect=AssertionError("unchanged asset decoded")):
            self.scan(output=self.base / "other.md")
        self.assertEqual(before, (self.root / ".prbz" / "state.json").read_bytes())
        self.assertEqual(report, self.out.read_bytes())
        self.assertEqual(report, (self.base / "other.md").read_bytes())
        self.assertEqual(len(state["files"]), 6)

    def test_sync_stability_and_changed_during_read(self):
        item = panel()
        self.meta(item)
        self.all_images(item)
        self.scan()
        self.assertEqual(self.scan(seconds=.5)["panels"][0]["status"], "sync_pending")
        self.assertEqual(self.scan(seconds=2)["panels"][0]["status"], "ready_for_generation")
        with patch.object(Path, "open", side_effect=PermissionError("sync locked")):
            record = manager.observation(self.root, self.root / "inbox" / manager.required(item)[0])
        self.assertIn("read_error", record)

    def test_overwrite_same_size_and_mtime_conflicts_until_explicit_resolution(self):
        item = panel()
        self.meta(item)
        paths = self.all_images(item)
        self.stable()
        oldstat = paths[0].stat()
        self.image(paths[0].name, color="red")
        os.utime(paths[0], ns=(oldstat.st_atime_ns, oldstat.st_mtime_ns))
        self.assertEqual(self.scan()["panels"][0]["status"], "sync_pending")
        row = self.scan()["panels"][0]
        self.assertEqual(row["status"], "invalid_assets")
        self.assertTrue(any("conflict" in e for e in row["errors"]))
        content = paths[0].read_bytes()
        args = argparse.Namespace(root=str(self.root), output=str(self.out), settle_seconds=2,
                                  panel_id=item["panel_id"], filename=paths[0].name,
                                  use_path=f"inbox/{paths[0].name}")
        manager.resolve(args)
        self.assertEqual(manager.load_state(self.root)["panels"][0]["status"], "ready_for_generation")
        self.assertEqual(content, paths[0].read_bytes())

    def test_initial_conflicting_duplicates_are_not_auto_adopted(self):
        item = panel()
        self.meta(item)
        self.all_images(item)
        self.image(manager.required(item)[0], folder=item["panel_id"], color="red")
        state = self.stable()
        self.assertEqual(state["panels"][0]["status"], "invalid_assets")
        self.assertNotIn(f'{item["panel_id"]}/{manager.required(item)[0]}', state["identities"])
        args = argparse.Namespace(root=str(self.root), output=str(self.out), settle_seconds=2,
                                  panel_id=item["panel_id"], filename=manager.required(item)[0],
                                  use_path=f'inbox/{manager.required(item)[0]}')
        manager.resolve(args)
        self.assertEqual(self.scan()["panels"][0]["status"], "ready_for_generation")

    def test_unknown_characters_colors_panels_and_misplaced_files_warn(self):
        item = panel()
        self.meta(item)
        self.all_images(item)
        for name in ("p001_01_prbz_未登録_青.png", "p001_01_prbz_ハル_緑.png", "p009_01_prbz.png",
                     "page001_01_prbz.png"):
            self.image(name)
        self.image("p002_01_prbz.png", folder="p001_01")
        state = self.stable()
        self.assertEqual(state["panels"][0]["status"], "ready_for_generation")
        self.assertEqual(state["panels"][0]["arrived_count"], 3)
        self.assertEqual(len(state["warnings"]), 5)

    def test_removal_regresses_state_and_is_logged_once(self):
        item = panel()
        self.meta(item)
        paths = self.all_images(item)
        self.stable()
        paths[0].unlink()
        state = self.scan()
        self.assertEqual(state["panels"][0]["status"], "prbz_partial")
        events = [e for e in state["events"] if e["kind"] == "file_removed"]
        self.assertEqual(len(events), 1)
        self.assertEqual(len(self.scan()["events"]), len(state["events"]))

    def test_reports_dates_fields_escaping_and_no_invented_schedule(self):
        self.meta(panel(start="2026-11-21", due="2026-11-23"))
        self.meta(panel("p002_01", start="2026-11-21"))
        self.scan()
        md = self.out.read_text("utf-8")
        self.assertIn("演出&#124;タイトル", md)
        self.assertIn("テスト作品", md)
        self.assertIn("最終検知日時", md)
        gantt = md.split("```mermaid")[1].split("```")[0]
        self.assertIn("p001_01", gantt)
        self.assertIn("3d", gantt)
        self.assertNotIn("p002_01", gantt)
        data = json.loads(self.out.with_suffix(".json").read_text("utf-8"))
        self.assertIsNone(data["panels"][1]["due"])

    def test_invalid_metadata_isolated_no_ready_and_state_corruption_not_reset(self):
        item = panel()
        meta = self.meta(item)
        self.meta(panel("p002_01"))
        meta.write_text('{"partial":', encoding="utf-8")
        state = self.scan()
        self.assertEqual(state["panels"][0]["status"], "invalid_assets")
        self.assertEqual(state["panels"][1]["status"], "waiting_prbz")
        path = self.root / ".prbz" / "state.json"
        path.write_text("incomplete", encoding="utf-8")
        with self.assertRaises(ValueError):
            self.scan()
        self.assertEqual(path.read_text("utf-8"), "incomplete")

    def test_metadata_panel_folder_mismatch_rejected(self):
        path = self.meta(panel())
        manager.write_json(path, panel("p002_01"))
        state = self.scan()
        self.assertEqual(state["panels"][0]["status"], "invalid_assets")
        self.assertIn("differs from folder", state["panels"][0]["errors"][0])

    def test_prepare_png_txt_parity_skip_force_and_no_asset_modification(self):
        item = panel(count=3, intent="演出意図" * 50, notes="補足\n視線を確認")
        manifest = self.base / "manifest.json"
        manager.write_json(manifest, {"panels": [item]})
        args = argparse.Namespace(manifest=manifest, root=self.root, force=False)
        manager.prepare(args)
        folder = self.root / item["panel_id"]
        txt = folder / f'{item["panel_id"]}_directive.txt'
        png = folder / f'{item["panel_id"]}_directive.png'
        with Image.open(png) as image:
            self.assertEqual(image.info["directive"], txt.read_text("utf-8"))
        txt.write_text("manual", encoding="utf-8")
        manager.prepare(args)
        self.assertEqual(txt.read_text("utf-8"), "manual")
        asset = self.image(manager.required(item)[0])
        content = asset.read_bytes()
        args.force = True
        manager.prepare(args)
        self.assertEqual(txt.read_text("utf-8"), manager.card_text(item))
        self.assertEqual(asset.read_bytes(), content)

    def test_validation_precedes_prepare_writes(self):
        bad_values = [panel("page001_01"), panel(characters=[]), panel(due="2026-11-31"),
                      panel(start="2026-11-23", due="2026-11-21"),
                      panel(canvas={"width": True, "height": 1}), panel(title={}),
                      panel(characters=[{"name": "a", "color": "../x"}])]
        for item in bad_values:
            with self.subTest(item=item), self.assertRaises(ValueError):
                manager.validate(item)
        manifest = self.base / "manifest.json"
        manager.write_json(manifest, {"panels": [panel(), panel()]})
        with self.assertRaises(ValueError):
            manager.prepare(argparse.Namespace(root=self.root, manifest=manifest, force=False))
        self.assertFalse((self.root / "p001_01").exists())

    def test_writer_lock_and_state_output_protection(self):
        with manager.root_lock(self.root):
            with self.assertRaises(RuntimeError):
                self.scan()
        with self.assertRaises(ValueError):
            self.scan(output=self.root / ".prbz" / "state.md")
        with self.assertRaises(ValueError):
            manager.scan_root(self.root, self.out, settle=0)

    def test_future_orchestrator_state_is_retained(self):
        item = panel(status="finalized")
        path = self.meta(item)
        manager.write_json(path, item)
        row = self.scan()["panels"][0]
        self.assertEqual(row["status"], "finalized")
        self.assertEqual(row["inspection_status"], "waiting_prbz")

    def test_orchestrator_state_can_arrive_after_inspection_started(self):
        item = panel()
        path = self.meta(item)
        self.scan()
        item = json.loads(path.read_text("utf-8"))
        item["status"] = "generating"
        manager.write_json(path, item)
        self.assertEqual(self.scan()["panels"][0]["status"], "generating")

    def test_decode_race_returns_pending_and_is_not_accepted(self):
        item = panel()
        self.meta(item)
        path = self.all_images(item)[0]
        self.scan()
        old = manager.load_state(self.root)["files"][f"inbox/{path.name}"]
        original = manager.observation
        first = original(self.root, path)
        changed = {**first, "sha256": "changed"}
        with patch.object(manager, "observation", side_effect=[first, changed]):
            result = manager.inspect_file(self.root, path, old, self.now + 3, 2)
        self.assertEqual(result["validation"], "sync_pending")
        self.assertEqual(result["error"], "file changed during validation")

    def test_read_error_retries_after_unlock(self):
        item = panel()
        self.meta(item)
        path = self.all_images(item)[0]
        original = manager.observation
        def locked(root, candidate):
            result = original(root, candidate)
            if candidate == path:
                result.pop("sha256", None)
                result["read_error"] = "upload still locked"
            return result
        with patch.object(manager, "observation", side_effect=locked):
            self.assertEqual(self.scan()["panels"][0]["status"], "sync_pending")
            self.assertEqual(self.scan()["panels"][0]["status"], "sync_pending")
        self.assertEqual(self.scan()["panels"][0]["status"], "sync_pending")
        self.assertEqual(self.scan()["panels"][0]["status"], "ready_for_generation")

    def test_report_write_failure_keeps_inspection_and_recovers(self):
        item = panel()
        self.meta(item)
        self.all_images(item)
        self.scan()
        original = manager.atomic_write
        def failing(path, content):
            if Path(path) == self.out:
                raise OSError("report destination temporarily locked")
            original(path, content)
        with patch.object(manager, "atomic_write", side_effect=failing), self.assertRaises(OSError):
            self.scan()
        state = manager.load_state(self.root)
        self.assertEqual(state["panels"][0]["status"], "ready_for_generation")
        event_count = len(state["events"])
        self.scan()
        self.assertIn("ready_for_generation", self.out.read_text("utf-8"))
        self.assertEqual(len(manager.load_state(self.root)["events"]), event_count)

    def test_watch_polls_only_changed_or_pending_then_resumes(self):
        item = panel()
        self.meta(item)
        self.all_images(item)
        self.stable()
        args = argparse.Namespace(root=str(self.root), output=str(self.out), settle_seconds=2, interval=60)
        with patch.object(manager, "scan", wraps=manager.scan) as scan, \
             patch.object(manager.time, "sleep", side_effect=[None, None, KeyboardInterrupt]):
            self.assertEqual(manager.watch(args), 0)
        self.assertEqual(scan.call_count, 1)

    def test_watch_detects_upload_during_scan(self):
        item = panel()
        self.meta(item)
        self.stable()
        args = argparse.Namespace(root=str(self.root), output=str(self.out), settle_seconds=2, interval=60)
        original = manager.scan
        calls = []
        def scanning(options):
            original(options)
            calls.append(True)
            if len(calls) == 1:
                self.image(manager.required(item)[0])
        with patch.object(manager, "scan", side_effect=scanning), \
             patch.object(manager.time, "sleep", side_effect=[None, KeyboardInterrupt]):
            manager.watch(args)
        self.assertEqual(len(calls), 2)
        self.assertEqual(manager.load_state(self.root)["panels"][0]["status"], "sync_pending")

    def test_projects_failure_retains_inspection_and_retries_same_key(self):
        self.meta(panel())
        state = self.scan()
        before = deepcopy(state["panels"])
        key = state["projects"]["idempotency_key"]
        with patch.dict(os.environ, {"NO_NETWORK": "1"}):
            self.assertFalse(projects.deliver(state, lambda _: (_ for _ in ()).throw(RuntimeError("offline"))))
        manager.write_json(self.root / ".prbz" / "state.json", state)
        state = self.scan()
        self.assertEqual(before, state["panels"])
        self.assertEqual(key, state["projects"]["idempotency_key"])
        self.assertEqual(state["projects"]["attempts"], 1)
        sent = []
        self.assertTrue(projects.deliver(state, sent.append))
        self.assertEqual(sent[0]["idempotency_key"], key)
        self.assertFalse(state["projects"]["pending"])
        self.assertTrue(projects.deliver(state, sent.append))
        self.assertEqual(len(sent), 1)

    def test_cli_scan_and_projects_command_failure_is_durable(self):
        self.meta(panel())
        cmd = [sys.executable, str(ROOT / "tools" / "prbz_manager.py")]
        env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
        result = subprocess.run([*cmd, "scan", "--root", str(self.root), "--output", str(self.out)],
                                capture_output=True, encoding="utf-8", env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        result = subprocess.run([*cmd, "sync-projects", "--root", str(self.root), "--adapter-command",
                                 sys.executable, "-c", "import sys; sys.exit(3)"], capture_output=True, encoding="utf-8", env=env)
        self.assertEqual(result.returncode, 1, result.stderr)
        state = manager.load_state(self.root)
        self.assertTrue(state["projects"]["pending"])
        self.assertEqual(state["panels"][0]["status"], "waiting_prbz")

    def test_script_adapter_real_source_readonly_explicit_colors_and_cast(self):
        path = ROOT / "examples" / "master.json"
        source = path.read_bytes()
        script = json.loads(source)
        original = deepcopy(script)
        result = extract(script, {"colors": {"yui": "青", "ren": "赤"},
                                  "panels": {"p001_01": {"character_ids": ["yui", "ren"],
                                                          "lighting": "夕日"}}})
        self.assertEqual(len(result["panels"]), 3)
        self.assertEqual(len(result["panels"][0]["characters"]), 2)
        self.assertEqual(result["panels"][0]["lighting"], "夕日")
        self.assertEqual(script, original)
        self.assertEqual(path.read_bytes(), source)
        with self.assertRaises(ValueError):
            extract(script, {"colors": {}})
        with self.assertRaises(ValueError):
            extract(script, {"colors": {"yui": "青", "ren": "赤"}, "panels": {"p999_01": {}}})


if __name__ == "__main__":
    unittest.main()
