"""Unit and integration tests for previs_director.py and previs_graph.py (mock/CPU-only)."""

import argparse
import json
import shutil
import socket
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import previs_director as pd  # noqa: E402
import previs_graph as pg  # noqa: E402


def _make_mock_work(tmp_path: Path) -> Path:
    work_dir = tmp_path / "作品テスト"
    req_dir = work_dir / "prbz依頼"
    req_dir.mkdir(parents=True)

    overall = np.full((800, 900, 3), 230, dtype=np.uint8)
    cv2.rectangle(overall, (360, 100), (480, 450), (30, 30, 220), -1)   # Red
    cv2.rectangle(overall, (560, 240), (740, 620), (210, 60, 150), -1)  # Purple
    cv2.rectangle(overall, (180, 300), (400, 720), (220, 80, 30), -1)   # Blue
    pd.imwrite_unicode(req_dir / "page001_01_prbz.jpg", overall)

    def make_guide(color_bgr):
        g = np.full((600, 400, 3), 230, dtype=np.uint8)
        cv2.rectangle(g, (100, 60), (300, 520), color_bgr, -1)
        cv2.line(g, (100, 150), (300, 150), (15, 15, 15), 4)
        return g

    pd.imwrite_unicode(req_dir / "page001_01_prbz_好き子_赤.jpg", make_guide((30, 30, 220)))
    pd.imwrite_unicode(req_dir / "page001_01_prbz_先輩_紫.jpg", make_guide((210, 60, 150)))
    pd.imwrite_unicode(req_dir / "page001_01_prbz_男_青.jpg", make_guide((220, 80, 30)))

    dummy = np.full((100, 100, 3), 200, dtype=np.uint8)
    for fname in ["好き子_赤.png", "好き子_顔.png", "先輩_紫.png", "先輩_顔.png", "男_青.png", "男_顔.png"]:
        pd.imwrite_unicode(work_dir / fname, dummy)
    return work_dir


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class PrevisDirectorTests(unittest.TestCase):
    def test_grayscale_levels_and_defringe(self):
        img = np.full((120, 120, 3), (220, 245, 250), dtype=np.uint8)
        cv2.rectangle(img, (30, 20), (90, 100), (10, 8, 12), -1)

        mask = np.zeros((120, 120), dtype=np.uint8)
        cv2.rectangle(mask, (30, 20), (90, 100), 255, -1)
        cv2.rectangle(mask, (5, 5), (7, 7), 255, -1)

        out = pd.process_cutout_opencv(img, mask, black_level=12.0, white_level=242.0, defringe_px=1)
        self.assertEqual(out.shape, (120, 120, 4))
        self.assertTrue(np.array_equal(out[:, :, 0], out[:, :, 1]))
        self.assertTrue(np.array_equal(out[:, :, 1], out[:, :, 2]))
        self.assertEqual(int(out[60, 60, 0]), 0)
        self.assertEqual(int(out[6, 6, 3]), 0)

    def test_discover_and_compose_japanese_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            work_dir = _make_mock_work(tmp_path)
            panel_dir = pd.build_panel_dir(work_dir, "page001_01")
            try:
                info = pd.discover_panels(work_dir, "page001_01")
                pdata = info["panels"]["page001_01"]
                self.assertEqual(pdata["warnings"], [])
                self.assertEqual(pdata["z_order_suggested"], ["好き子_赤", "先輩_紫", "男_青"])

                cand_dir = tmp_path / "out_final"
                (panel_dir / "candidates").mkdir(parents=True, exist_ok=True)
                manifest = {
                    "panel_id": "page001_01",
                    "work_dir": str(work_dir),
                    "overall_previs": pdata["overall_previs"],
                    "z_order_suggested": pdata["z_order_suggested"],
                    "characters": {},
                }
                tones = {"好き子_赤": 180, "先輩_紫": 100, "男_青": 30}
                for c in pdata["characters"]:
                    key = f"{c['char_name']}_{c['color']}"
                    c_img = np.zeros((1152, 832, 4), dtype=np.uint8)
                    sx, sy, sw, sh = c["src_box"]
                    c_img[sy : sy + sh, sx : sx + sw] = (tones[key], tones[key], tones[key], 255)
                    c_path = panel_dir / "candidates" / f"{key}_c1.png"
                    pd.imwrite_unicode(c_path, c_img)
                    manifest["characters"][key] = {
                        **c,
                        "candidates": [{"index": 1, "seed": 123, "raw": "", "mask": "", "rgba": str(c_path)}],
                    }
                (panel_dir / "candidates" / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")

                args = argparse.Namespace(
                    work=str(work_dir),
                    panel="page001_01",
                    picks=["好き子=1,先輩=1,男=1"],
                    z_order=None,
                    offset=None,
                    fit_mode="avg",
                    output_scale=1.0,
                    min_width=0,
                    reprocess_raw=False,
                    black_level=12.0,
                    gamma=1.0,
                    white_level=242.0,
                    defringe=1,
                    out_dir=str(cand_dir),
                )
                pd.cmd_compose(args)

                composed = pd.imread_unicode(cand_dir / "page001_01_composed.png")
                self.assertEqual(composed.shape[:2], (800, 900))
                self.assertLess(int(composed[350, 380, 0]), 60)
                self.assertGreater(int(composed[150, 420, 0]), 150)
                self.assertTrue((cand_dir / "layers" / "01_好き子_赤.png").is_file())
                self.assertTrue((cand_dir / "layers" / "02_先輩_紫.png").is_file())
                self.assertTrue((cand_dir / "layers" / "03_男_青.png").is_file())
            finally:
                shutil.rmtree(panel_dir.parent, ignore_errors=True)

    def test_langgraph_mock_hitl_web_ui(self):
        with tempfile.TemporaryDirectory() as tmp:
            work_dir = _make_mock_work(Path(tmp))
            panel_dir = pd.build_panel_dir(work_dir, "page001_01")
            port = _free_port()
            result_holder = {}

            def runner():
                result_holder["state"] = pg.run_graph_interactive(
                    {
                        "work": str(work_dir),
                        "panel_id": "page001_01",
                        "variants": 2,
                        "mock_mode": True,
                        "black_level": 12.0,
                        "white_level": 242.0,
                        "gamma": 1.0,
                        "defringe": 1,
                        "min_width": 0,
                    },
                    port=port,
                    open_browser=False,
                )

            try:
                t = threading.Thread(target=runner, daemon=True)
                t.start()

                base = f"http://127.0.0.1:{port}"
                # Wait until server is ready and paused at human_review
                for _ in range(50):
                    try:
                        status = json.loads(urllib.request.urlopen(base + "/status", timeout=2).read())
                        if not status["busy"] and status["state"].get("manifest"):
                            break
                    except Exception:
                        pass
                    time.sleep(0.1)

                html_body = urllib.request.urlopen(base + "/", timeout=2).read().decode("utf-8")
                self.assertIn("Manga Previs Director", html_body)

                # Trigger compose_and_done via HTTP POST
                payload = json.dumps({
                    "action": "compose_and_done",
                    "picks": {"好き子_赤": 2, "先輩_紫": 1, "男_青": 2},
                    "z_order": ["好き子_赤", "先輩_紫", "男_青"],
                }).encode("utf-8")
                req = urllib.request.Request(base + "/action", data=payload, headers={"Content-Type": "application/json"})
                res = json.loads(urllib.request.urlopen(req, timeout=5).read())
                self.assertTrue(res["ok"])

                t.join(timeout=10)
                self.assertFalse(t.is_alive())
                composed_white = Path(result_holder["state"]["composed_meta"]["composed_white"])
                self.assertTrue(composed_white.is_file())
            finally:
                shutil.rmtree(panel_dir.parent, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
