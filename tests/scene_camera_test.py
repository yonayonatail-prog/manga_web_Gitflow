#!/usr/bin/env python3
import json
import math
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from builder.scene_camera import (
    normalize_quaternion,
    normalize_camera,
    compute_view_matrix,
    compute_projection_matrix,
    project_point,
    create_orbit_camera
)

ROOT = Path(__file__).resolve().parents[1]


class SceneCameraTests(unittest.TestCase):
    def test_c01_js_python_matrix_exact_match(self):
        """C-01: 6種類のカメラでJSとPythonのビュー行列・プロジェクション行列の一致 (誤差 1e-9 以下)"""
        test_cameras = [
            {'position': [0.0, 0.0, 0.0], 'rotation': [0.0, 0.0, 0.0, 1.0], 'fov_y_deg': 60.0},
            {'position': [1.0, 2.0, -3.0], 'rotation': [0.1, 0.2, 0.3, 0.9], 'fov_y_deg': 45.0},
            {'position': [-0.5, 1.5, 2.0], 'rotation': [0.0, 0.707107, 0.0, 0.707107], 'fov_y_deg': 75.0},
            {'position': [0.0, 0.0, -1.0], 'rotation': [0.382683, 0.0, 0.0, 0.92388], 'fov_y_deg': 90.0},
            create_orbit_camera(30.0, 60.0),
            create_orbit_camera(-30.0, 50.0)
        ]
        
        # JS側で計算した行列を取得
        js_code = """
        import { normalizeCamera, computeViewMatrix, computeProjectionMatrix } from './shared/scene-camera.mjs';
        let raw = '';
        for await (const chunk of process.stdin) raw += chunk;
        const cameras = JSON.parse(raw);
        const results = cameras.map(cam => {
            const nc = normalizeCamera(cam);
            return {
                view: computeViewMatrix(nc),
                proj: computeProjectionMatrix(nc.fov_y_deg, 800 / 600, nc.near ?? 0.01, nc.far ?? 1000)
            };
        });
        console.log(JSON.stringify(results));
        """
        proc = subprocess.run(
            ['node', '--input-type=module', '-e', js_code],
            input=json.dumps(test_cameras),
            text=True,
            capture_output=True,
            cwd=str(ROOT)
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        js_results = json.loads(proc.stdout)
        
        for i, cam in enumerate(test_cameras):
            norm_cam = normalize_camera(cam)
            py_view = compute_view_matrix(norm_cam)
            py_proj = compute_projection_matrix(norm_cam['fov_y_deg'], 800.0 / 600.0, norm_cam['near'], norm_cam['far'])
            
            js_view = js_results[i]['view']
            js_proj = js_results[i]['proj']
            
            for elem_idx in range(16):
                self.assertAlmostEqual(py_view[elem_idx], js_view[elem_idx], places=9, msg=f"View matrix diff at cam {i}, idx {elem_idx}")
                self.assertAlmostEqual(py_proj[elem_idx], js_proj[elem_idx], places=9, msg=f"Proj matrix diff at cam {i}, idx {elem_idx}")

    def test_c02_home_camera_center_projection(self):
        """C-02: ホームカメラで点 (0, 0, -1) を投影すると画像中心"""
        cam = normalize_camera({'position': [0, 0, 0], 'rotation': [0, 0, 0, 1], 'fov_y_deg': 60.0})
        v = compute_view_matrix(cam)
        p = compute_projection_matrix(60.0, 800.0 / 600.0)
        sx, sy = project_point([0.0, 0.0, -1.0], v, p, 800.0, 600.0)
        self.assertAlmostEqual(sx, 400.0, places=6)
        self.assertAlmostEqual(sy, 300.0, places=6)

    def test_c03_home_camera_top_projection(self):
        """C-03: 点 (0, tan(fov_y/2), -1) を投影すると画像上端 y=0"""
        fov = 60.0
        target_y = math.tan(math.radians(fov) / 2.0)
        cam = normalize_camera({'position': [0, 0, 0], 'rotation': [0, 0, 0, 1], 'fov_y_deg': fov})
        v = compute_view_matrix(cam)
        p = compute_projection_matrix(fov, 800.0 / 600.0)
        sx, sy = project_point([0.0, target_y, -1.0], v, p, 800.0, 600.0)
        self.assertAlmostEqual(sx, 400.0, places=6)
        self.assertAlmostEqual(sy, 0.0, places=6)

    def test_c05_idempotent_normalization(self):
        """C-05: クォータニオンとカメラ正規化の冪等性"""
        raw_q = [0.1, 0.2, 0.3, -0.9]
        q1 = normalize_quaternion(raw_q)
        q2 = normalize_quaternion(q1)
        self.assertEqual(q1, q2)
        self.assertGreaterEqual(q1[3], 0)

        cam = {
            'position': [1.2345678, 2.3456789, 3.4567891],
            'rotation': raw_q,
            'fov_y_deg': 59.99999
        }
        c1 = normalize_camera(cam)
        c2 = normalize_camera(c1)
        self.assertEqual(c1, c2)


if __name__ == '__main__':
    unittest.main()
