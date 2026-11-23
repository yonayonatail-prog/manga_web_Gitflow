"""Reference normalization acceptance. Synthetic geometry, plus exact mobile dimensions."""
from copy import deepcopy
import hashlib
import io
import json
import struct
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from PIL import Image, ImageChops, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import prbz_manager as manager
import prbz_normalize as normalize
import prbz_generation as generation
import prbz_service as service
import prbz_integration_test as fixtures


class NormalizeTests(unittest.TestCase):
    def setUp(self):
        fixtures.IntegrationTests.setUp(self)
        self.case = 0

    def tearDown(self):
        fixtures.IntegrationTests.tearDown(self)

    def make(self, sizes=((246, 478), (186, 362), (186, 362)), count=2, canvas=None):
        self.case += 1
        self.root = self.base / f"case-{self.case}"
        self.root.mkdir()
        self.output = self.base / f"case-{self.case}.md"
        item = {**self.item, "characters": [{"name": "ハル", "color": "青"},
                {"name": "ミオ", "color": "赤"}, {"name": "三人目", "color": "緑"}][:count]}
        if canvas:
            item["canvas"] = canvas
        manager.write_json(self.root / "p001_01" / "p001_01_meta.json", item)
        for name, size in zip(manager.required(item), sizes):
            image = Image.new("RGBA", size, (255, 255, 255, 0))
            draw = ImageDraw.Draw(image)
            draw.rectangle((size[0] // 4, size[1] // 4, size[0] * 3 // 4, size[1] * 3 // 4), fill="blue")
            image.save(self.root / name)
        self.item = item
        manager.scan_root(self.root, self.output, now=100)
        manager.scan_root(self.root, self.output, now=103)
        self.config.update(root=str(self.root), output=str(self.output), normalization={
            "enabled": True, "width": 128, "height": 192, "max_aspect_delta": .01,
            "output_dir": str(self.base / "normalized")})
        self.config["generation"].update(width=128, height=192)
        for character in item["characters"]:
            self.config["generation"]["characters"].setdefault(character["name"],
                {"image": str(self.reference), "tags": "adult, solo"})
        return manager.load_state(self.root)["panels"][0]

    def run_normalize(self, row=None, previous=None):
        return normalize.normalize_panel(self.root, row or manager.load_state(self.root)["panels"][0],
                                         self.item, self.config["normalization"], previous)

    def test_exact_mobile_dimensions_normalize_without_changing_originals(self):
        self.make(((2461, 4782), (1863, 3621), (1863, 3621)))
        self.config["normalization"].update(width=512, height=768)
        original = {p.name: p.read_bytes() for p in self.root.glob("*.png")}
        result = self.run_normalize()
        self.assertEqual(result["status"], "ready")
        self.assertLess(result["aspect_delta"], .001)
        self.assertEqual({tuple(v["dimensions"]) for v in result["assets"].values()}, {(512, 768)})
        self.assertEqual({tuple(v["transform"]["resized"]) for v in result["assets"].values()}, {(395, 768)})
        self.assertEqual(original, {p.name: p.read_bytes() for p in self.root.glob("*.png")})
        self.assertEqual(result["alignment"], "not_verified")

    def test_full_frame_markers_keep_relative_position_and_white_padding(self):
        self.make(((200, 400), (100, 200), (100, 200)))
        result = self.run_normalize()
        centers = []
        for asset in result["assets"].values():
            with Image.open(Path(self.config["normalization"]["output_dir"]) / asset["path"]) as image:
                self.assertEqual(image.getpixel((0, 0)), (255, 255, 255))
                mask = ImageChops.subtract(image.getchannel("B"), image.getchannel("R")).point(lambda v: 255 if v > 100 else 0)
                box = mask.getbbox()
                centers.append(((box[0] + box[2]) / 2, (box[1] + box[3]) / 2))
        self.assertLessEqual(max(x for x, y in centers) - min(x for x, y in centers), 1)
        self.assertLessEqual(max(y for x, y in centers) - min(y for x, y in centers), 1)

    def test_mixed_small_and_large_sources_share_one_box_without_upscale(self):
        self.make(((200, 400), (20, 40), (100, 200)))
        result = self.run_normalize()
        self.assertEqual({tuple(a["transform"]["resized"]) for a in result["assets"].values()}, {(20, 40)})
        self.assertTrue(all(max(a["transform"]["scale_xy"]) <= 1 for a in result["assets"].values()))

    def test_aspect_mismatch_requires_review_and_cannot_trigger_generation(self):
        self.make(((200, 400), (400, 200), (200, 400)))
        self.config["generation"]["enabled"] = True
        client = fixtures.FakeComfy()
        state = service.cycle(self.config, now=106, client=client)
        self.assertEqual(state["panels"][0]["normalization"]["status"], "needs_review")
        self.assertEqual(client.submissions, [])
        before = (self.root / ".prbz" / "state.json").read_bytes()
        service.cycle(self.config, now=109, client=client)
        self.assertEqual(before, (self.root / ".prbz" / "state.json").read_bytes())

    def test_declared_canvas_aspect_is_not_silently_overridden(self):
        self.make(canvas={"width": 400, "height": 300})
        self.assertEqual(self.run_normalize()["status"], "needs_review")

    def test_three_person_panels_and_effective_status_keep_raw_inspection(self):
        self.make(((200, 400), (100, 200), (150, 300), (250, 500)), count=3)
        state = service.cycle(self.config, now=106)
        row = state["panels"][0]
        self.assertEqual(row["inspection_status"], "invalid_assets")
        self.assertEqual(row["generation_input_status"], "ready_for_generation")
        self.assertEqual(row["status"], "ready_for_generation")
        self.assertEqual(len(row["normalization"]["assets"]), 4)
        self.assertIn("原本検収", self.output.read_text("utf-8"))
        self.assertIn("ready 128×192", self.output.read_text("utf-8"))

    def test_unchanged_cycle_is_idempotent_and_does_not_decode_originals(self):
        self.make()
        state = service.cycle(self.config, now=106)
        before = (self.root / ".prbz" / "state.json").read_bytes()
        image_open = Image.open
        def guarded(value, *args, **kwargs):
            if isinstance(value, io.BytesIO):
                self.assertEqual(struct.unpack(">II", value.getbuffer()[16:24]), (128, 192))
            return image_open(value, *args, **kwargs)
        with patch.object(Image, "open", side_effect=guarded):
            service.cycle(self.config, now=109)
        self.assertEqual(before, (self.root / ".prbz" / "state.json").read_bytes())
        self.assertEqual(state["projects"]["idempotency_key"], manager.load_state(self.root)["projects"]["idempotency_key"])

    def test_missing_or_modified_cache_is_rebuilt_from_unchanged_originals(self):
        self.make()
        first = self.run_normalize()
        asset = next(iter(first["assets"].values()))
        path = Path(self.config["normalization"]["output_dir"]) / asset["path"]
        path.write_bytes(b"tampered cache")
        second = self.run_normalize(previous=first)
        self.assertEqual(first, second)
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), asset["sha256"])
        path.unlink()
        self.assertEqual(first, self.run_normalize(previous=first))
        self.assertTrue(path.exists())

    def test_new_source_conflict_or_missing_file_never_reuses_old_proof(self):
        self.make()
        state = service.cycle(self.config, now=106)
        original_proof = state["panels"][0]["normalization"]
        name = manager.required(self.item)[1]
        Image.new("RGBA", (186, 362), "red").save(self.root / name)
        pending = service.cycle(self.config, now=109)
        self.assertEqual(pending["panels"][0]["status"], "sync_pending")
        conflicted = service.cycle(self.config, now=112)
        self.assertEqual(conflicted["panels"][0]["normalization"]["status"], "blocked")
        self.assertFalse(normalize.proof_matches(conflicted["panels"][0], original_proof))
        (self.root / name).unlink()
        missing = service.cycle(self.config, now=115)
        self.assertNotEqual(missing["panels"][0]["generation_input_status"], "ready_for_generation")

    def test_exif_orientation_is_applied_once_and_recorded(self):
        self.make(((200, 400), (400, 200), (200, 400)))
        path = self.root / manager.required(self.item)[1]
        with Image.open(path) as source:
            image = source.copy()
        exif = Image.Exif()
        exif[274] = 6
        image.save(path, exif=exif)
        state = manager.load_state(self.root)
        state["identities"] = {}  # Establish a new synthetic fixture before accepting its first revision.
        manager.write_json(self.root / ".prbz" / "state.json", state)
        manager.scan_root(self.root, self.output, now=106)
        row = manager.scan_root(self.root, self.output, now=109)["panels"][0]
        result = self.run_normalize(row=row)
        self.assertEqual(result["status"], "ready")
        asset = result["assets"][path.name]
        self.assertEqual(asset["exif_orientation"], 6)
        self.assertEqual(asset["oriented_dimensions"], [200, 400])

    def test_generation_uploads_copies_and_keeps_raw_hash_provenance(self):
        self.make()
        self.config["generation"]["enabled"] = True
        client = fixtures.FakeComfy()
        state = service.cycle(self.config, now=106, client=client)
        self.assertEqual(len(client.submissions), 1)
        self.assertTrue(client.uploads[0].startswith(self.config["normalization"]["output_dir"]))
        job = next(iter(state["generation"]["jobs"].values()))
        self.assertEqual(job["normalization_key"], state["panels"][0]["normalization"]["key"])
        self.assertTrue(all("prepared" in value for value in job["inputs"].values()))
        self.assertTrue(generation.job_matches_row(job, state["panels"][0]))
        altered = deepcopy(state["panels"][0])
        altered["normalization"]["key"] = "changed policy"
        self.assertFalse(generation.job_matches_row(job, altered))
        service.cycle(self.config, now=109, client=client)
        self.assertEqual(len(client.submissions), 1)

    def test_invalid_policy_is_rejected(self):
        for config in ({"width": 0}, {"height": True}, {"max_aspect_delta": 1}, {"max_aspect_delta": float("nan")}):
            with self.subTest(config=config), self.assertRaises(ValueError):
                normalize.policy(config)


if __name__ == "__main__":
    unittest.main()
