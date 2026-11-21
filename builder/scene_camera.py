#!/usr/bin/env python3
"""
MangaGitFlow 3DGS Scene Camera calculation module (mgf-camera-1 / mgf-frame-1)
Right-handed, +X Right, +Y Up, Camera looks toward -Z.
Must match shared/scene-camera.mjs within 1e-9 tolerance.
"""
import math
from typing import Dict, List, Tuple


def normalize_quaternion(q: List[float]) -> List[float]:
    x, y, z, w = q
    length = math.hypot(x, y, z, w)
    if length < 1e-12:
        return [0.0, 0.0, 0.0, 1.0]
    if abs(length - 1.0) < 1e-4 and w >= 0:
        return [round(x, 6), round(y, 6), round(z, 6), round(w, 6)]
    x /= length
    y /= length
    z /= length
    w /= length
    if w < 0:
        x, y, z, w = -x, -y, -z, -w
    return [
        round(x, 6),
        round(y, 6),
        round(z, 6),
        round(w, 6)
    ]


def normalize_camera(camera: Dict) -> Dict:
    pos = [round(v, 6) for v in camera['position']]
    rot = normalize_quaternion(camera['rotation'])
    fov = round(camera['fov_y_deg'], 3)
    return {
        'spec': 'mgf-camera-1',
        'position': pos,
        'rotation': rot,
        'fov_y_deg': fov,
        'near': camera.get('near', 0.01),
        'far': camera.get('far', 1000.0)
    }


def quat_to_matrix3(q: List[float]) -> List[List[float]]:
    x, y, z, w = q
    x2, y2, z2 = x + x, y + y, z + z
    xx, xy, xz = x * x2, x * y2, x * z2
    yy, yz, zz = y * y2, y * z2, z * z2
    wx, wy, wz = w * x2, w * y2, w * z2

    return [
        [1.0 - (yy + zz), xy - wz, xz + wy],
        [xy + wz, 1.0 - (xx + zz), yz - wx],
        [xz - wy, yz + wx, 1.0 - (xx + yy)]
    ]


def compute_view_matrix(camera: Dict) -> List[float]:
    x, y, z, w = camera['rotation']
    px, py, pz = camera['position']
    R = quat_to_matrix3([x, y, z, w])

    r00, r01, r02 = R[0][0], R[1][0], R[2][0]
    r10, r11, r12 = R[0][1], R[1][1], R[2][1]
    r20, r21, r22 = R[0][2], R[1][2], R[2][2]

    tx = -(r00 * px + r01 * py + r02 * pz)
    ty = -(r10 * px + r11 * py + r12 * pz)
    tz = -(r20 * px + r21 * py + r22 * pz)

    return [
        r00, r01, r02, tx,
        r10, r11, r12, ty,
        r20, r21, r22, tz,
        0.0, 0.0, 0.0, 1.0
    ]


def compute_projection_matrix(fov_y_deg: float, aspect: float, near: float = 0.01, far: float = 1000.0) -> List[float]:
    fov_rad = math.radians(fov_y_deg)
    f = 1.0 / math.tan(fov_rad / 2.0)
    nf = 1.0 / (near - far)

    return [
        f / aspect, 0.0, 0.0, 0.0,
        0.0, f, 0.0, 0.0,
        0.0, 0.0, (far + near) * nf, (2.0 * far * near) * nf,
        0.0, 0.0, -1.0, 0.0
    ]


def project_point(p: List[float], view_matrix: List[float], proj_matrix: List[float], width: float, height: float) -> Tuple[float, float]:
    x, y, z = p
    vx = view_matrix[0] * x + view_matrix[1] * y + view_matrix[2] * z + view_matrix[3]
    vy = view_matrix[4] * x + view_matrix[5] * y + view_matrix[6] * z + view_matrix[7]
    vz = view_matrix[8] * x + view_matrix[9] * y + view_matrix[10] * z + view_matrix[11]
    vw = view_matrix[12] * x + view_matrix[13] * y + view_matrix[14] * z + view_matrix[15]

    cx = proj_matrix[0] * vx + proj_matrix[1] * vy + proj_matrix[2] * vz + proj_matrix[3] * vw
    cy = proj_matrix[4] * vx + proj_matrix[5] * vy + proj_matrix[6] * vz + proj_matrix[7] * vw
    cw = proj_matrix[12] * vx + proj_matrix[13] * vy + proj_matrix[14] * vz + proj_matrix[15] * vw

    if abs(cw) < 1e-12:
        return width / 2.0, height / 2.0

    ndc_x = cx / cw
    ndc_y = cy / cw

    screen_x = ((ndc_x + 1.0) / 2.0) * width
    screen_y = ((1.0 - ndc_y) / 2.0) * height

    return screen_x, screen_y


def euler_to_quaternion(yaw_deg: float, pitch_deg: float, roll_deg: float) -> List[float]:
    y = math.radians(yaw_deg) / 2.0
    p = math.radians(pitch_deg) / 2.0
    r = math.radians(roll_deg) / 2.0

    cy, sy = math.cos(y), math.sin(y)
    cp, sp = math.cos(p), math.sin(p)
    cr, sr = math.cos(r), math.sin(r)

    qx = cy * sp * cr + sy * cp * sr
    qy = sy * cp * cr - cy * sp * sr
    qz = cy * cp * sr - sy * sp * cr
    qw = cy * cp * cr + sy * sp * sr

    return normalize_quaternion([qx, qy, qz, qw])


def create_orbit_camera(yaw_deg: float, fov_y_deg: float = 60.0) -> Dict:
    rad = math.radians(yaw_deg)
    pos_x = math.sin(rad)
    pos_y = 0.0
    pos_z = -1.0 + math.cos(rad)

    rot = euler_to_quaternion(yaw_deg, 0.0, 0.0)

    return normalize_camera({
        'spec': 'mgf-camera-1',
        'position': [pos_x, pos_y, pos_z],
        'rotation': rot,
        'fov_y_deg': fov_y_deg
    })
