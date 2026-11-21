import test from 'node:test';
import assert from 'node:assert/strict';
import {
  normalizeQuaternion,
  normalizeCamera,
  computeViewMatrix,
  computeProjectionMatrix,
  projectPoint,
  eulerToQuaternion,
  quaternionToEuler,
  createOrbitCamera
} from '../shared/scene-camera.mjs';

test('C-02: ホームカメラで点(0, 0, -1)を投影すると画像中心になる', () => {
  const homeCam = {
    position: [0, 0, 0],
    rotation: [0, 0, 0, 1],
    fov_y_deg: 60
  };
  const W = 800, H = 600;
  const V = computeViewMatrix(homeCam);
  const P = computeProjectionMatrix(60, W / H);
  const [sx, sy] = projectPoint([0, 0, -1], V, P, W, H);
  assert.ok(Math.abs(sx - W / 2) < 1e-6, `sx: ${sx}`);
  assert.ok(Math.abs(sy - H / 2) < 1e-6, `sy: ${sy}`);
});

test('C-03: 点(0, tan(fov_y/2), -1)を投影すると画像上端 y=0 になる', () => {
  const fov_y = 60;
  const rad = (fov_y * Math.PI) / 180;
  const targetY = Math.tan(rad / 2);
  const homeCam = { position: [0, 0, 0], rotation: [0, 0, 0, 1], fov_y_deg: fov_y };
  const W = 800, H = 600;
  const V = computeViewMatrix(homeCam);
  const P = computeProjectionMatrix(fov_y, W / H);
  const [sx, sy] = projectPoint([0, targetY, -1], V, P, W, H);
  assert.ok(Math.abs(sx - W / 2) < 1e-6, `sx: ${sx}`);
  assert.ok(Math.abs(sy - 0) < 1e-6, `sy: ${sy}`);
});

test('C-05: クォータニオンとカメラ正規化の冪等性', () => {
  const rawQ = [0.1, 0.2, 0.3, -0.9];
  const q1 = normalizeQuaternion(rawQ);
  const q2 = normalizeQuaternion(q1);
  assert.deepEqual(q1, q2);
  assert.ok(q1[3] >= 0);

  const cam = {
    position: [1.2345678, 2.3456789, 3.4567891],
    rotation: rawQ,
    fov_y_deg: 59.99999
  };
  const norm1 = normalizeCamera(cam);
  const norm2 = normalizeCamera(norm1);
  assert.deepEqual(norm1, norm2);
});

test('C-06: YXZオイラー角 ⇔ クォータニオンの相互変換精度', () => {
  const testAngles = [
    { yaw: 30, pitch: 0, roll: 0 },
    { yaw: -45, pitch: 20, roll: 0 },
    { yaw: 0, pitch: -30, roll: 0 }
  ];
  for (const angle of testAngles) {
    const q = eulerToQuaternion(angle.yaw, angle.pitch, angle.roll);
    const back = quaternionToEuler(q);
    assert.ok(Math.abs(back.yaw - angle.yaw) < 1e-4, `yaw mismatch: ${back.yaw} vs ${angle.yaw}`);
    assert.ok(Math.abs(back.pitch - angle.pitch) < 1e-4, `pitch mismatch: ${back.pitch} vs ${angle.pitch}`);
  }
});

test('C-07: 軌道視点生成の幾何整合性', () => {
  const orbitL = createOrbitCamera(30, 60);
  const orbitR = createOrbitCamera(-30, 60);
  // 半径1、中心(0,0,-1)
  const distL = Math.hypot(orbitL.position[0] - 0, orbitL.position[2] - (-1));
  const distR = Math.hypot(orbitR.position[0] - 0, orbitR.position[2] - (-1));
  assert.ok(Math.abs(distL - 1.0) < 1e-5, `distL: ${distL}`);
  assert.ok(Math.abs(distR - 1.0) < 1e-5, `distR: ${distR}`);
  assert.ok(orbitL.position[0] > 0);
  assert.ok(orbitR.position[0] < 0);
});
