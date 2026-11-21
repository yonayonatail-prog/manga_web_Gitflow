/**
 * MangaGitFlow 3DGS Scene Camera calculation module (mgf-camera-1 / mgf-frame-1)
 * Right-handed, +X Right, +Y Up, Camera looks toward -Z.
 */

export function normalizeQuaternion(q) {
  let [x, y, z, w] = q;
  const len = Math.hypot(x, y, z, w);
  if (len < 1e-12) return [0, 0, 0, 1];
  if (Math.abs(len - 1.0) < 1e-4 && w >= 0) {
    return [
      Math.round(x * 1e6) / 1e6,
      Math.round(y * 1e6) / 1e6,
      Math.round(z * 1e6) / 1e6,
      Math.round(w * 1e6) / 1e6
    ];
  }
  x /= len; y /= len; z /= len; w /= len;
  if (w < 0) {
    x = -x; y = -y; z = -z; w = -w;
  }
  return [
    Math.round(x * 1e6) / 1e6,
    Math.round(y * 1e6) / 1e6,
    Math.round(z * 1e6) / 1e6,
    Math.round(w * 1e6) / 1e6
  ];
}

export function normalizeCamera(camera) {
  const position = camera.position.map(v => Math.round(v * 1e6) / 1e6);
  const rotation = normalizeQuaternion(camera.rotation);
  const fov_y_deg = Math.round(camera.fov_y_deg * 1e3) / 1e3;
  return {
    spec: 'mgf-camera-1',
    position,
    rotation,
    fov_y_deg,
    near: camera.near ?? 0.01,
    far: camera.far ?? 1000
  };
}

/**
 * Quaternion [x, y, z, w] to 3x3 rotation matrix (camera to world).
 */
export function quatToMatrix3(q) {
  const [x, y, z, w] = q;
  const x2 = x + x, y2 = y + y, z2 = z + z;
  const xx = x * x2, xy = x * y2, xz = x * z2;
  const yy = y * y2, yz = y * z2, zz = z * z2;
  const wx = w * x2, wy = w * y2, wz = w * z2;

  return [
    [1 - (yy + zz), xy - wz, xz + wy],
    [xy + wz, 1 - (xx + zz), yz - wx],
    [xz - wy, yz + wx, 1 - (xx + yy)]
  ];
}

/**
 * Compute 4x4 View Matrix (world to camera) as column-major or row-major array.
 * We return 16-element row-major array: [R00, R01, R02, T0, ...]
 * V = [ R^T, -R^T * P ]
 */
export function computeViewMatrix(camera) {
  const [x, y, z, w] = camera.rotation;
  const [px, py, pz] = camera.position;
  const R = quatToMatrix3([x, y, z, w]);

  // R_T is transpose of R
  const r00 = R[0][0], r01 = R[1][0], r02 = R[2][0];
  const r10 = R[0][1], r11 = R[1][1], r12 = R[2][1];
  const r20 = R[0][2], r21 = R[1][2], r22 = R[2][2];

  const tx = -(r00 * px + r01 * py + r02 * pz);
  const ty = -(r10 * px + r11 * py + r12 * pz);
  const tz = -(r20 * px + r21 * py + r22 * pz);

  return [
    r00, r01, r02, tx,
    r10, r11, r12, ty,
    r20, r21, r22, tz,
    0,   0,   0,   1
  ];
}

/**
 * Perspective Projection Matrix (OpenGL standard, row-major 16-element array)
 * fov_y in degrees, aspect = width / height
 */
export function computeProjectionMatrix(fov_y_deg, aspect, near = 0.01, far = 1000) {
  const fov_rad = (fov_y_deg * Math.PI) / 180;
  const f = 1.0 / Math.tan(fov_rad / 2);
  const nf = 1.0 / (near - far);

  return [
    f / aspect, 0, 0, 0,
    0, f, 0, 0,
    0, 0, (far + near) * nf, (2 * far * near) * nf,
    0, 0, -1, 0
  ];
}

/**
 * Project 3D point (world coordinates) to screen pixel coordinates [x, y]
 * Top-left is (0, 0), +x right, +y down.
 */
export function projectPoint(p, viewMatrix, projMatrix, width, height) {
  const [x, y, z] = p;
  // Apply View Matrix
  const vx = viewMatrix[0] * x + viewMatrix[1] * y + viewMatrix[2] * z + viewMatrix[3];
  const vy = viewMatrix[4] * x + viewMatrix[5] * y + viewMatrix[6] * z + viewMatrix[7];
  const vz = viewMatrix[8] * x + viewMatrix[9] * y + viewMatrix[10] * z + viewMatrix[11];
  const vw = viewMatrix[12] * x + viewMatrix[13] * y + viewMatrix[14] * z + viewMatrix[15];

  // Apply Projection Matrix
  const cx = projMatrix[0] * vx + projMatrix[1] * vy + projMatrix[2] * vz + projMatrix[3] * vw;
  const cy = projMatrix[4] * vx + projMatrix[5] * vy + projMatrix[6] * vz + projMatrix[7] * vw;
  const cw = projMatrix[12] * vx + projMatrix[13] * vy + projMatrix[14] * vz + projMatrix[15] * vw;

  if (Math.abs(cw) < 1e-12) return [width / 2, height / 2];

  // NDC (-1 to +1)
  const ndcX = cx / cw;
  const ndcY = cy / cw;

  // Screen coordinates (top-left 0,0, y-down)
  const screenX = ((ndcX + 1) / 2) * width;
  const screenY = ((1 - ndcY) / 2) * height;

  return [screenX, screenY];
}

/**
 * Convert YXZ Euler angles (degrees: yaw, pitch, roll) to Quaternion [x, y, z, w].
 */
export function eulerToQuaternion(yawDeg, pitchDeg, rollDeg) {
  const degToRad = Math.PI / 180;
  const y = (yawDeg * degToRad) / 2;
  const p = (pitchDeg * degToRad) / 2;
  const r = (rollDeg * degToRad) / 2;

  const cy = Math.cos(y), sy = Math.sin(y);
  const cp = Math.cos(p), sp = Math.sin(p);
  const cr = Math.cos(r), sr = Math.sin(r);

  // YXZ intrinsic rotation: R = R_y * R_x * R_z
  const qx = cy * sp * cr + sy * cp * sr;
  const qy = sy * cp * cr - cy * sp * sr;
  const qz = cy * cp * sr - sy * sp * cr;
  const qw = cy * cp * cr + sy * sp * sr;

  return normalizeQuaternion([qx, qy, qz, qw]);
}

/**
 * Convert Quaternion to YXZ Euler angles in degrees.
 */
export function quaternionToEuler(q) {
  const [x, y, z, w] = q;
  // Sin of pitch
  const sinp = 2 * (w * x - y * z);
  let pitch, yaw, roll;

  if (Math.abs(sinp) >= 1) {
    pitch = (Math.sign(sinp) * Math.PI) / 2;
    yaw = 2 * Math.atan2(y, w);
    roll = 0;
  } else {
    pitch = Math.asin(sinp);
    yaw = Math.atan2(2 * (w * y + x * z), 1 - 2 * (x * x + y * y));
    roll = Math.atan2(2 * (w * z + x * y), 1 - 2 * (x * x + z * z));
  }

  const radToDeg = 180 / Math.PI;
  return {
    yaw: yaw * radToDeg,
    pitch: pitch * radToDeg,
    roll: roll * radToDeg
  };
}

/**
 * Create orbit camera around center (0, 0, -1) with radius 1 and yaw offset in degrees.
 */
export function createOrbitCamera(yawDeg, fov_y_deg = 60) {
  const rad = (yawDeg * Math.PI) / 180;
  // Center is (0, 0, -1). At yaw 0, camera is at (0, 0, 0) looking at (0, 0, -1).
  // Distance is 1. Position = Center + [sin(rad), 0, cos(rad)]
  const posX = Math.sin(rad);
  const posY = 0;
  const posZ = -1 + Math.cos(rad);

  const rot = eulerToQuaternion(yawDeg, 0, 0);

  return normalizeCamera({
    spec: 'mgf-camera-1',
    position: [posX, posY, posZ],
    rotation: rot,
    fov_y_deg
  });
}
