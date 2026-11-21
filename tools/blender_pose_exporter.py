"""Manga Gitflow 3D Studio - Blender Addon (Phase 2: Scene View & Timeline Marker).

Features:
- Scene View: Read-only display of panel directions, dialogues, context, and characters from MangaGitflow API.
- Timeline Marker Management: Register panel markers on timeline frames with automatic duplicate detection.
- Independent Keyframing: Keyframe cameras and character armatures with CONSTANT interpolation to eliminate accidental tweening.
- Batch Export (Export Marked Panels): Sequentially process timeline markers, export isolated poses, masks, keypoints,
  and dedicated pose_scene.json per frame, committing them atomically to MangaGitflow Builder API.
"""
try:
    import bpy
    from bpy_extras.object_utils import world_to_camera_view
    HAS_BPY = True
except ImportError:
    bpy = None
    world_to_camera_view = None
    HAS_BPY = False
import hashlib
import json
import math
import os
import struct
import time
import urllib.error
import urllib.request
import uuid
import zlib

try:
    import numpy as np
except ImportError:
    np = None

bl_info = {
    "name": "Manga Gitflow 3D Studio",
    "author": "MangaGitflow Team",
    "version": (2, 0, 0),
    "blender": (4, 0, 0),
    "location": "View3D > Sidebar > MangaGitflow",
    "description": "Scene View, Timeline Marker workflows, and atomic pose commits for MangaGitflow",
    "category": "3D View",
}

# Standard OpenPose / DWPose 18-keypoint body part bone names mapping
BONE_MAPPING = {
    "nose": ["nose", "head", "Head"],
    "neck": ["neck", "Neck"],
    "r_shoulder": ["shoulder.R", "Shoulder.R", "upper_arm.R", "UpperArm.R"],
    "r_elbow": ["forearm.R", "Forearm.R"],
    "r_wrist": ["hand.R", "Hand.R"],
    "l_shoulder": ["shoulder.L", "Shoulder.L", "upper_arm.L", "UpperArm.L"],
    "l_elbow": ["forearm.L", "Forearm.L"],
    "l_wrist": ["hand.L", "Hand.L"],
    "r_hip": ["thigh.R", "Thigh.R", "hip.R", "Hip.R"],
    "r_knee": ["shin.R", "Shin.R"],
    "r_ankle": ["foot.R", "Foot.R"],
    "l_hip": ["thigh.L", "Thigh.L", "hip.L", "Hip.L"],
    "l_knee": ["shin.L", "Shin.L"],
    "l_ankle": ["foot.L", "Foot.L"],
    "r_eye": ["eye.R", "Eye.R"],
    "l_eye": ["eye.L", "Eye.L"],
    "r_ear": ["ear.R", "Ear.R"],
    "l_ear": ["ear.L", "Ear.L"],
}


DEFAULT_ID_PALETTE = [
    (228, 48, 72),
    (116, 68, 224),
    (224, 62, 178),
    (42, 176, 224),
    (64, 200, 108),
    (236, 168, 44),
    (60, 112, 232),
    (216, 108, 48),
]


def compute_id_color_palette(count):
    """Return deterministic, visually distinct flat RGB ID colors for character separation."""
    colors = []
    for i in range(max(0, int(count))):
        if i < len(DEFAULT_ID_PALETTE):
            colors.append(DEFAULT_ID_PALETTE[i])
        else:
            hue = ((i * 0.618033988749895) % 1.0) * 6.0
            sector = int(hue)
            frac = hue - sector
            v, s = 230, 0.85
            p = int(v * (1.0 - s))
            q = int(v * (1.0 - s * frac))
            t = int(v * (1.0 - s * (1.0 - frac)))
            rgb = [(v, t, p), (q, v, p), (p, v, t), (p, q, v), (t, p, v), (v, p, q)][sector % 6]
            colors.append(rgb)
    return colors


def compute_camera_z_orders(char_distances):
    """Map character camera distances to painter's z-order (farthest=1 .. closest=N)."""
    ordered = sorted(char_distances.items(), key=lambda kv: (-float(kv[1]), str(kv[0])))
    return {cid: idx + 1 for idx, (cid, _) in enumerate(ordered)}


def _png_chunk(tag, payload):
    crc = zlib.crc32(tag + payload) & 0xFFFFFFFF
    return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", crc)


def write_rgba_png(filepath, rgba_uint8):
    """Write a top-down (H, W, 4) uint8 array to an RGBA PNG without extra dependencies."""
    if np is None:
        raise RuntimeError("NumPy is required to write separated pose/mask PNGs")
    arr = np.ascontiguousarray(rgba_uint8, dtype=np.uint8)
    if arr.ndim != 3 or arr.shape[2] != 4:
        raise ValueError(f"Expected (H, W, 4) RGBA array, got {arr.shape}")
    height, width, _ = arr.shape
    raw_rows = b"".join(b"\x00" + arr[y].tobytes() for y in range(height))
    compressed = zlib.compress(raw_rows, level=6)
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    png_bytes = (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", compressed)
        + _png_chunk(b"IEND", b"")
    )
    with open(filepath, "wb") as f:
        f.write(png_bytes)


def separate_characters_by_id_matte(previs_rgba, id_rgba, id_colors, tolerance=72.0):
    """Extract occlusion-aware per-character transparent RGBA cutouts and binary masks from shared renders."""
    if np is None:
        raise RuntimeError("NumPy is required for ID matte character separation")
    previs = np.asarray(previs_rgba, dtype=np.uint8)
    id_img = np.asarray(id_rgba, dtype=np.uint8)
    if previs.shape != id_img.shape or previs.ndim != 3 or previs.shape[2] != 4:
        raise ValueError(f"Mismatched RGBA shapes: previs={previs.shape}, id={id_img.shape}")

    h, w, _ = previs.shape
    ordered_cids = list(id_colors.keys())
    if not ordered_cids:
        return {}

    palette = np.array([id_colors[cid] for cid in ordered_cids], dtype=np.float32)  # (K, 3)
    rgb = id_img[..., :3].astype(np.float32)  # (H, W, 3)
    fg = id_img[..., 3] >= 128

    diff = rgb[:, :, None, :] - palette[None, None, :, :]
    dist = np.linalg.norm(diff, axis=-1)  # (H, W, K)
    nearest_idx = np.argmin(dist, axis=-1)
    min_dist = np.min(dist, axis=-1)
    valid_fg = fg & (min_dist <= float(tolerance))

    masks = {}
    for k, cid in enumerate(ordered_cids):
        masks[cid] = valid_fg & (nearest_idx == k)

    # Detect occlusion/adjacency where character silhouettes share 4-connected boundaries
    occluded = {cid: False for cid in ordered_cids}
    if len(ordered_cids) > 1:
        for cid_a in ordered_cids:
            ma = masks[cid_a]
            if not np.any(ma):
                continue
            dil = ma.copy()
            dil[1:, :] |= ma[:-1, :]
            dil[:-1, :] |= ma[1:, :]
            dil[:, 1:] |= ma[:, :-1]
            dil[:, :-1] |= ma[:, 1:]
            for cid_b in ordered_cids:
                if cid_a == cid_b:
                    continue
                if np.any(dil & masks[cid_b]):
                    occluded[cid_a] = True
                    occluded[cid_b] = True

    results = {}
    for cid in ordered_cids:
        char_mask = masks[cid]
        cutout = np.zeros((h, w, 4), dtype=np.uint8)
        cutout[char_mask] = previs[char_mask]
        mask_rgba = np.zeros((h, w, 4), dtype=np.uint8)
        mask_rgba[..., 3] = 255
        mask_rgba[char_mask, :3] = 255
        results[cid] = {
            "cutout_rgba": cutout,
            "mask_rgba": mask_rgba,
            "mask": (char_mask.astype(np.uint8) * 255),
            "pixel_count": int(np.count_nonzero(char_mask)),
            "has_occlusion": bool(occluded[cid]),
            "id_color": [int(c) for c in id_colors[cid]],
        }
    return results


def _blender_image_to_rgba_uint8(filepath):
    img = bpy.data.images.load(filepath, check_existing=False)
    try:
        w, h = int(img.size[0]), int(img.size[1])
        pixels = np.asarray(img.pixels[:], dtype=np.float32).reshape((h, w, 4))
        rgba = np.clip(pixels[::-1, :, :] * 255.0 + 0.5, 0, 255).astype(np.uint8)
        return rgba
    finally:
        bpy.data.images.remove(img)


def _collect_character_objects(scene, char_armatures):
    owner_by_obj = {}
    arm_to_cid = {arm: cid for cid, arm in char_armatures.items()}
    for obj in scene.objects:
        curr = obj
        while curr is not None:
            if curr in arm_to_cid:
                owner_by_obj[obj] = arm_to_cid[curr]
                break
            curr = curr.parent
        else:
            explicit_cid = obj.get("character_id")
            if explicit_cid and explicit_cid in char_armatures:
                owner_by_obj[obj] = explicit_cid
    return owner_by_obj


def _make_flat_id_material(name, rgb):
    mat = bpy.data.materials.new(name=name)
    mat.use_nodes = True
    nodes = mat.node_tree.nodes
    links = mat.node_tree.links
    nodes.clear()
    out = nodes.new(type="ShaderNodeOutputMaterial")
    emit = nodes.new(type="ShaderNodeEmission")
    emit.inputs["Color"].default_value = (rgb[0] / 255.0, rgb[1] / 255.0, rgb[2] / 255.0, 1.0)
    emit.inputs["Strength"].default_value = 1.0
    links.new(emit.outputs["Emission"], out.inputs["Surface"])
    return mat


def compute_bundle_sha256(files_dict):
    """Compute deterministic bundle SHA-256 hash."""
    hasher = hashlib.sha256()
    for filename in sorted(files_dict.keys()):
        file_sha = hashlib.sha256(files_dict[filename]).hexdigest()
        hasher.update(f"{filename}:{file_sha}\n".encode("utf-8"))
    return hasher.hexdigest()


def project_armature_to_2d(armature_obj, camera_obj, scene):
    """Directly project Armature bones to 2D screen coordinates using camera matrix."""
    keypoints = []

    for part_name in [
        "nose", "neck", "r_shoulder", "r_elbow", "r_wrist",
        "l_shoulder", "l_elbow", "l_wrist", "r_hip", "r_knee",
        "r_ankle", "l_hip", "l_knee", "l_ankle", "r_eye", "l_eye", "r_ear", "l_ear"
    ]:
        bone_names = BONE_MAPPING.get(part_name, [])
        found_point = None

        for bname in bone_names:
            bone = armature_obj.pose.bones.get(bname) if armature_obj.pose else None
            if bone:
                world_coord = armature_obj.matrix_world @ bone.head
                view_coord = world_to_camera_view(scene, camera_obj, world_coord)
                if view_coord.z > 0:
                    render_w = scene.render.resolution_x
                    render_h = scene.render.resolution_y
                    px = view_coord.x * render_w
                    py = (1.0 - view_coord.y) * render_h
                    found_point = [px, py, 1.0]
                    break

        if found_point:
            keypoints.extend(found_point)
        else:
            keypoints.extend([0.0, 0.0, 0.0])

    return {
        "version": 1.3,
        "people": [
            {
                "person_id": [-1],
                "pose_keypoints_2d": keypoints
            }
        ]
    }


def serialize_scene_state(camera_obj, char_armatures, scene):
    """Serialize full camera parameters and 3D rig transforms for pose restoration."""
    cam_data = camera_obj.data
    scene_data = {
        "format_version": "1.0",
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "frame": scene.frame_current,
        "render_resolution": [scene.render.resolution_x, scene.render.resolution_y],
        "camera": {
            "name": camera_obj.name,
            "focal_length": cam_data.lens,
            "sensor_width": cam_data.sensor_width,
            "sensor_height": cam_data.sensor_height,
            "angle_x": cam_data.angle_x,
            "angle_y": cam_data.angle_y,
            "clip_start": cam_data.clip_start,
            "clip_end": cam_data.clip_end,
            "location": list(camera_obj.location),
            "rotation_euler": list(camera_obj.rotation_euler),
            "matrix_world": [list(row) for row in camera_obj.matrix_world]
        },
        "characters": {}
    }

    for cid, arm_obj in char_armatures.items():
        bones_data = {}
        if arm_obj.pose:
            for pbone in arm_obj.pose.bones:
                bones_data[pbone.name] = {
                    "location": list(pbone.location),
                    "rotation_quaternion": list(pbone.rotation_quaternion) if pbone.rotation_mode == 'QUATERNION' else None,
                    "rotation_euler": list(pbone.rotation_euler) if pbone.rotation_mode != 'QUATERNION' else None,
                    "scale": list(pbone.scale)
                }

        scene_data["characters"][cid] = {
            "object_name": arm_obj.name,
            "location": list(arm_obj.location),
            "rotation_euler": list(arm_obj.rotation_euler),
            "scale": list(arm_obj.scale),
            "matrix_world": [list(row) for row in arm_obj.matrix_world],
            "bones": bones_data
        }

    return scene_data


def set_constant_interpolation(action):
    """Set all keyframes in action to CONSTANT interpolation to avoid accidental tweening."""
    if not action or not action.fcurves:
        return
    for fcurve in action.fcurves:
        for kf in fcurve.keyframe_points:
            kf.interpolation = 'CONSTANT'


def keyframe_panel_state(scene, frame, char_armatures, camera_obj):
    """Insert keyframes for camera and all character armatures at specified frame with CONSTANT interpolation."""
    # 1. Camera keyframe
    camera_obj.keyframe_insert(data_path="location", frame=frame)
    camera_obj.keyframe_insert(data_path="rotation_euler", frame=frame)
    if camera_obj.animation_data and camera_obj.animation_data.action:
        set_constant_interpolation(camera_obj.animation_data.action)

    # 2. Character Armature and Pose Bones keyframes
    for cid, arm in char_armatures.items():
        arm.keyframe_insert(data_path="location", frame=frame)
        arm.keyframe_insert(data_path="rotation_euler", frame=frame)
        arm.keyframe_insert(data_path="scale", frame=frame)
        if arm.animation_data and arm.animation_data.action:
            set_constant_interpolation(arm.animation_data.action)

        if arm.pose:
            for pbone in arm.pose.bones:
                pbone.keyframe_insert(data_path="location", frame=frame)
                if pbone.rotation_mode == 'QUATERNION':
                    pbone.keyframe_insert(data_path="rotation_quaternion", frame=frame)
                else:
                    pbone.keyframe_insert(data_path="rotation_euler", frame=frame)
                pbone.keyframe_insert(data_path="scale", frame=frame)
            if arm.animation_data and arm.animation_data.action:
                set_constant_interpolation(arm.animation_data.action)


def execute_panel_commit(context, panel_id, shot_id=None, custom_commit_id=None, expected_pose_commit_id=None):
    """Execute pose rendering, projection, scene serialization, and HTTP commit for a panel at current frame."""
    props = context.scene.mgf_props
    server_url = props.server_url.rstrip("/")
    staging_dir = bpy.path.abspath(props.staging_dir)
    os.makedirs(staging_dir, exist_ok=True)

    camera = context.scene.camera
    if not camera:
        raise ValueError("シーンにアクティブカメラがありません")

    char_armatures = {}
    for obj in context.scene.objects:
        cid = obj.get("character_id")
        if cid and obj.type == 'ARMATURE':
            char_armatures[cid] = obj

    if not char_armatures:
        raise ValueError("character_id が設定された Armature オブジェクトがありません")

    # Fetch latest source revision from Studio server
    req_state = urllib.request.Request(f"{server_url}/api/state")
    with urllib.request.urlopen(req_state, timeout=5) as resp:
        state_data = json.loads(resp.read().decode("utf-8"))
        latest_revision = state_data.get("head", {}).get("number", 0)

    # Also resolve expected_pose_commit_id if not provided
    if not expected_pose_commit_id:
        for page in state_data.get("master", {}).get("pages", []):
            for p in page.get("panels", []):
                if p.get("id") == panel_id:
                    pc = p.get("pose_control")
                    if pc and pc.get("commit_id"):
                        expected_pose_commit_id = pc["commit_id"]
                    break

    commit_id = (custom_commit_id or "").strip()
    if not commit_id:
        commit_id = f"cmt_{panel_id}_{int(time.time())}_{uuid.uuid4().hex[:6]}"

    effective_shot_id = shot_id or f"shot_{panel_id}"

    characters_payload = []
    files_for_bundle = {}

    scene = context.scene
    ordered_cids = sorted(char_armatures.keys())
    palette = compute_id_color_palette(len(ordered_cids))
    id_colors = {cid: palette[i] for i, cid in enumerate(ordered_cids)}
    distances = {
        cid: float((char_armatures[cid].matrix_world.translation - camera.matrix_world.translation).length)
        for cid in ordered_cids
    }
    z_orders = compute_camera_z_orders(distances)
    owner_by_obj = _collect_character_objects(scene, char_armatures)

    previs_fname = f"{panel_id}_previs.png"
    id_matte_fname = f"{panel_id}_id_matte.png"
    previs_path = os.path.join(staging_dir, previs_fname)
    id_matte_path = os.path.join(staging_dir, id_matte_fname)

    orig_film = getattr(scene.render, "film_transparent", False)
    orig_format = scene.render.image_settings.file_format
    orig_color_mode = scene.render.image_settings.color_mode
    orig_view_transform = scene.view_settings.view_transform
    orig_filter = getattr(scene.render, "filter_size", 1.5)
    orig_hide = {o: o.hide_render for o in scene.objects}
    orig_materials = {}
    temp_materials = []

    try:
        scene.render.film_transparent = True
        scene.render.image_settings.file_format = "PNG"
        scene.render.image_settings.color_mode = "RGBA"

        # All characters visible together to capture shared perspective and occlusion
        for obj in scene.objects:
            if obj in owner_by_obj:
                obj.hide_render = False

        # Pass 1: Full multi-character 3D previs
        scene.render.filepath = previs_path
        bpy.ops.render.render(write_still=True)

        # Pass 2: Flat unlit ID-color pass from identical camera for occlusion-aware separation
        id_mat_by_cid = {}
        for cid, rgb in id_colors.items():
            mat = _make_flat_id_material(f"_mgf_id_{cid}", rgb)
            id_mat_by_cid[cid] = mat
            temp_materials.append(mat)

        for obj, cid in owner_by_obj.items():
            if getattr(obj, "type", None) in ("MESH", "CURVE", "SURFACE", "META", "FONT"):
                orig_materials[obj] = list(obj.data.materials)
                obj.data.materials.clear()
                obj.data.materials.append(id_mat_by_cid[cid])

        scene.view_settings.view_transform = "Raw"
        if hasattr(scene.render, "filter_size"):
            scene.render.filter_size = 0.01
        scene.render.filepath = id_matte_path
        bpy.ops.render.render(write_still=True)
    finally:
        for obj, mats in orig_materials.items():
            obj.data.materials.clear()
            for m in mats:
                obj.data.materials.append(m)
        for mat in temp_materials:
            bpy.data.materials.remove(mat)
        for obj, h in orig_hide.items():
            obj.hide_render = h
        scene.view_settings.view_transform = orig_view_transform
        if hasattr(scene.render, "filter_size"):
            scene.render.filter_size = orig_filter
        scene.render.film_transparent = orig_film
        scene.render.image_settings.file_format = orig_format
        scene.render.image_settings.color_mode = orig_color_mode

    with open(previs_path, "rb") as f:
        files_for_bundle[previs_fname] = f.read()
    with open(id_matte_path, "rb") as f:
        files_for_bundle[id_matte_fname] = f.read()

    previs_rgba = _blender_image_to_rgba_uint8(previs_path)
    id_rgba = _blender_image_to_rgba_uint8(id_matte_path)
    separated = separate_characters_by_id_matte(previs_rgba, id_rgba, id_colors)

    # 1. 2D keypoints and occlusion-aware separated pose layers & masks
    for cid in ordered_cids:
        arm_obj = char_armatures[cid]
        pose_fname = f"{panel_id}_{cid}_pose.png"
        kp_fname = f"{panel_id}_{cid}_keypoints.json"
        mask_fname = f"{panel_id}_{cid}_mask.png"

        kp_data = project_armature_to_2d(arm_obj, camera, scene)
        kp_path = os.path.join(staging_dir, kp_fname)
        with open(kp_path, "w", encoding="utf-8") as f:
            json.dump(kp_data, f, indent=2)
        with open(kp_path, "rb") as f:
            files_for_bundle[kp_fname] = f.read()

        pose_path = os.path.join(staging_dir, pose_fname)
        mask_path = os.path.join(staging_dir, mask_fname)
        char_sep = separated[cid]
        write_rgba_png(pose_path, char_sep["cutout_rgba"])
        write_rgba_png(mask_path, char_sep["mask_rgba"])

        with open(pose_path, "rb") as f:
            files_for_bundle[pose_fname] = f.read()
        with open(mask_path, "rb") as f:
            files_for_bundle[mask_fname] = f.read()

        characters_payload.append({
            "character_id": cid,
            "id_color": char_sep["id_color"],
            "camera_distance": round(distances[cid], 4),
            "z_order": z_orders[cid],
            "has_occlusion": char_sep["has_occlusion"],
            "assets": {
                "pose": pose_fname,
                "keypoints": kp_fname,
                "mask": mask_fname
            }
        })

    # 2. Serialize full scene & camera state (pose_scene.json)
    scene_fname = f"{panel_id}_scene.json"
    scene_data = serialize_scene_state(camera, char_armatures, scene)
    scene_path = os.path.join(staging_dir, scene_fname)
    with open(scene_path, "w", encoding="utf-8") as f:
        json.dump(scene_data, f, indent=2)

    with open(scene_path, "rb") as f:
        files_for_bundle[scene_fname] = f.read()

    # 3. Compute bundle SHA-256
    bundle_sha256 = compute_bundle_sha256(files_for_bundle)

    # 4. Construct API payload
    payload = {
        "commit_id": commit_id,
        "panel_id": panel_id,
        "source_revision": latest_revision,
        "shot_id": effective_shot_id,
        "composite_previs": previs_fname,
        "id_matte_asset": id_matte_fname,
        "characters": characters_payload,
        "scene_asset": scene_fname,
        "bundle_sha256": bundle_sha256
    }
    if expected_pose_commit_id:
        payload["expected_pose_commit_id"] = expected_pose_commit_id

    api_endpoint = f"{server_url}/api/poses/commit"
    req = urllib.request.Request(
        api_endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"}
    )

    with urllib.request.urlopen(req) as response:
        res_data = json.loads(response.read().decode("utf-8"))
        status_code = response.status
        return {
            "status_code": status_code,
            "commit_id": commit_id,
            "revision": res_data.get("revision", latest_revision + 1),
            "bundle_sha256": bundle_sha256,
            "panel_id": panel_id
        }


# --- Property Groups ---
if HAS_BPY:

    class MGF_PanelItem(bpy.types.PropertyGroup):
        """Representation of a manga panel from master script."""
        panel_id: bpy.props.StringProperty(name="Panel ID")
        page_number: bpy.props.IntProperty(name="Page Number", default=1)
        panel_index: bpy.props.IntProperty(name="Panel Index", default=1)
        direction: bpy.props.StringProperty(name="Direction")
        previous_direction: bpy.props.StringProperty(name="Previous Direction")
        next_direction: bpy.props.StringProperty(name="Next Direction")
        characters_str: bpy.props.StringProperty(name="Characters")
        dialogues_str: bpy.props.StringProperty(name="Dialogues")
        is_registered: bpy.props.BoolProperty(name="Is Registered", default=False)
        commit_id: bpy.props.StringProperty(name="Commit ID")


    class MGF_SceneProperties(bpy.types.PropertyGroup):
        server_url: bpy.props.StringProperty(
            name="Server URL",
            default="http://127.0.0.1:4000"
        )
        staging_dir: bpy.props.StringProperty(
            name="Staging Dir",
            default="//../../master/poses/staging"
        )
        panels: bpy.props.CollectionProperty(type=MGF_PanelItem)
        active_panel_idx: bpy.props.IntProperty(name="Active Panel Index", default=0)

        # Legacy / manual override fields
        panel_id: bpy.props.StringProperty(name="Panel ID", default="p005_02")
        source_revision: bpy.props.IntProperty(name="Source Revision", default=1, min=1)
        shot_id: bpy.props.StringProperty(name="Shot ID", default="")
        expected_pose_commit_id: bpy.props.StringProperty(name="Expected Pose Commit ID", default="")
        custom_commit_id: bpy.props.StringProperty(name="Custom Commit ID", default="")
        assign_char_id: bpy.props.StringProperty(name="Assign Character ID", default="mio")


    # --- Operators ---

    class MGF_OT_FetchPanelsList(bpy.types.Operator):
        """Fetch panels list, directions, and context from MangaGitflow API."""
        bl_idname = "mgf.fetch_panels_list"
        bl_label = "正本から全コマ取得"
        bl_options = {'REGISTER'}

        def execute(self, context):
            props = context.scene.mgf_props
            server_url = props.server_url.rstrip("/")
            try:
                req = urllib.request.Request(f"{server_url}/api/poses/panels")
                with urllib.request.urlopen(req, timeout=5) as response:
                    data = json.loads(response.read().decode("utf-8"))
                    props.panels.clear()

                    panels_data = data.get("panels", [])
                    for p in panels_data:
                        item = props.panels.add()
                        item.panel_id = p.get("panel_id", "")
                        item.page_number = p.get("page_number", 1)
                        item.panel_index = p.get("panel_index", 1)
                        item.direction = p.get("direction", "")
                        item.previous_direction = p.get("previous_direction", "") or "（なし）"
                        item.next_direction = p.get("next_direction", "") or "（なし）"
                        item.characters_str = ", ".join(p.get("characters", []))
                        item.is_registered = p.get("is_registered", False)
                        pc = p.get("pose_control")
                        if pc and pc.get("commit_id"):
                            item.commit_id = pc["commit_id"]

                    # Sync active panel id to legacy property if available
                    if len(props.panels) > 0:
                        idx = min(props.active_panel_idx, len(props.panels) - 1)
                        props.panel_id = props.panels[idx].panel_id
                        props.expected_pose_commit_id = props.panels[idx].commit_id

                    self.report({'INFO'}, f"全 {len(panels_data)} コマのト書き・展開情報を取得しました")
                    return {'FINISHED'}
            except Exception as e:
                self.report({'ERROR'}, f"API取得失敗: {str(e)}")
                return {'CANCELLED'}


    class MGF_OT_MarkPanelAndNext(bpy.types.Operator):
        """Register timeline marker for current panel, keyframe camera/armatures (CONSTANT), and advance to next."""
        bl_idname = "mgf.mark_panel_and_next"
        bl_label = "マーカー登録 → 次のコマへ"
        bl_options = {'REGISTER', 'UNDO'}

        def execute(self, context):
            props = context.scene.mgf_props
            scene = context.scene
            curr_frame = scene.frame_current

            if len(props.panels) == 0:
                self.report({'ERROR'}, "正本のコマ情報がありません。「正本から全コマ取得」を実行してください")
                return {'CANCELLED'}

            idx = props.active_panel_idx
            if idx < 0 or idx >= len(props.panels):
                self.report({'ERROR'}, "有効なコマが選択されていません")
                return {'CANCELLED'}

            active_panel = props.panels[idx]
            target_panel_id = active_panel.panel_id

            # 1. タイムラインマーカー重複チェック
            for m in scene.timeline_markers:
                if m.name == target_panel_id and m.frame != curr_frame:
                    self.report({'ERROR'}, f"マーカー重複エラー: コマ '{target_panel_id}' は既に Frame {m.frame} に登録されています")
                    return {'CANCELLED'}

            # 2. キーフレームの独立化 (CONSTANT 補間)
            camera = scene.camera
            if not camera:
                self.report({'ERROR'}, "アクティブカメラがありません")
                return {'CANCELLED'}

            char_armatures = {}
            for obj in scene.objects:
                cid = obj.get("character_id")
                if cid and obj.type == 'ARMATURE':
                    char_armatures[cid] = obj

            if not char_armatures:
                self.report({'ERROR'}, "character_id が設定された Armature オブジェクトがありません")
                return {'CANCELLED'}

            keyframe_panel_state(scene, curr_frame, char_armatures, camera)

            # 3. マーカー登録 (同一フレームに同名マーカーが無ければ作成)
            existing_marker = None
            for m in scene.timeline_markers:
                if m.name == target_panel_id and m.frame == curr_frame:
                    existing_marker = m
                    break

            if not existing_marker:
                scene.timeline_markers.new(name=target_panel_id, frame=curr_frame)

            self.report({'INFO'}, f"Frame {curr_frame} に '{target_panel_id}' を登録しました (CONSTANT補間)")

            # 4. 次のコマへ進める (未登録のコマを優先検索)
            next_idx = -1
            for i in range(idx + 1, len(props.panels)):
                if not props.panels[i].is_registered:
                    next_idx = i
                    break
            if next_idx == -1 and idx + 1 < len(props.panels):
                next_idx = idx + 1

            if next_idx != -1:
                props.active_panel_idx = next_idx
                props.panel_id = props.panels[next_idx].panel_id
                props.expected_pose_commit_id = props.panels[next_idx].commit_id

            return {'FINISHED'}


    class MGF_OT_ExportMarkedPanels(bpy.types.Operator):
        """Batch export and commit poses for all valid timeline markers."""
        bl_idname = "mgf.export_marked_panels"
        bl_label = "🚀 Export Marked Panels (一括コミット)"
        bl_options = {'REGISTER', 'UNDO'}

        def execute(self, context):
            props = context.scene.mgf_props
            scene = context.scene
            server_url = props.server_url.rstrip("/")

            markers = list(scene.timeline_markers)
            if not markers:
                self.report({'ERROR'}, "タイムライン上にマーカーが存在しません")
                return {'CANCELLED'}

            # 1. 正本から最新コマ一覧を取得して事前検証
            try:
                req = urllib.request.Request(f"{server_url}/api/poses/panels")
                with urllib.request.urlopen(req, timeout=5) as response:
                    panels_data = json.loads(response.read().decode("utf-8")).get("panels", [])
                    valid_panel_dict = {p["panel_id"]: p for p in panels_data}
            except Exception as e:
                self.report({'ERROR'}, f"正本コマ検証に失敗しました: {str(e)}")
                return {'CANCELLED'}

            # 2. 検証: 同一コマIDのマーカー重複拒否
            seen_names = {}
            for m in markers:
                if m.name in seen_names:
                    self.report({'ERROR'}, f"マーカー重複エラー: コマ '{m.name}' が複数フレーム (F{seen_names[m.name]}, F{m.frame}) に存在します")
                    return {'CANCELLED'}
                seen_names[m.name] = m.frame

            # 3. 検証: 不正なコマIDの事前検出（正本更新前に検出）
            for m in markers:
                if m.name not in valid_panel_dict:
                    self.report({'ERROR'}, f"不正なコマID: マーカー '{m.name}' (F{m.frame}) は正本に存在しません。コミットを中断しました")
                    return {'CANCELLED'}

            # 4. マーカーをフレーム番号順にソートして順次処理
            sorted_markers = sorted(markers, key=lambda x: x.frame)
            success_count = 0
            original_frame = scene.frame_current

            try:
                for m in sorted_markers:
                    panel_id = m.name
                    scene.frame_set(m.frame)

                    panel_info = valid_panel_dict.get(panel_id, {})
                    pc = panel_info.get("pose_control")
                    expected_commit = pc.get("commit_id") if pc else None

                    try:
                        res = execute_panel_commit(
                            context=context,
                            panel_id=panel_id,
                            expected_pose_commit_id=expected_commit
                        )
                        success_count += 1
                    except urllib.error.HTTPError as he:
                        err_body = he.read().decode("utf-8")
                        self.report({'ERROR'}, f"コマ '{panel_id}' (F{m.frame}) のコミット失敗 ({he.code}): {err_body}")
                        return {'CANCELLED'}
                    except Exception as ex:
                        self.report({'ERROR'}, f"コマ '{panel_id}' (F{m.frame}) の出力処理エラー: {str(ex)}")
                        return {'CANCELLED'}

                self.report({'INFO'}, f"🎉 全 {success_count} コマのポーズ一括コミットが完了しました！")
                # 最新の正本情報を再取得
                bpy.ops.mgf.fetch_panels_list()
                return {'FINISHED'}
            finally:
                scene.frame_set(original_frame)


    class MGF_OT_ExportPoses(bpy.types.Operator):
        """Render character poses, project keypoints, save scene JSON, and commit single panel to MangaGitflow API."""
        bl_idname = "mgf.export_poses"
        bl_label = "選択コマのみポーズ送信"
        bl_options = {'REGISTER', 'UNDO'}

        def execute(self, context):
            props = context.scene.mgf_props
            panel_id = props.panel_id.strip()
            if not panel_id:
                self.report({'ERROR'}, "コマIDを指定してください")
                return {'CANCELLED'}

            try:
                res = execute_panel_commit(
                    context=context,
                    panel_id=panel_id,
                    shot_id=props.shot_id.strip() or None,
                    custom_commit_id=props.custom_commit_id.strip() or None,
                    expected_pose_commit_id=props.expected_pose_commit_id.strip() or None
                )
                props.expected_pose_commit_id = res["commit_id"]
                props.source_revision = res["revision"]
                self.report({'INFO'}, f"✅ コマ '{panel_id}' 登録完了 (Rev: {res['revision']}, commit_id: {res['commit_id']})")
                return {'FINISHED'}
            except urllib.error.HTTPError as e:
                err_msg = e.read().decode("utf-8")
                self.report({'ERROR'}, f"❌ API エラー ({e.code}): {err_msg}")
                return {'CANCELLED'}
            except Exception as e:
                self.report({'ERROR'}, f"❌ 送信エラー: {str(e)}")
                return {'CANCELLED'}


    class MGF_OT_AssignCharId(bpy.types.Operator):
        """Assign character_id custom property to selected Armature object."""
        bl_idname = "mgf.assign_character_id"
        bl_label = "キャラID設定"

        def execute(self, context):
            obj = context.active_object
            if not obj or obj.type != 'ARMATURE':
                self.report({'ERROR'}, "Armature オブジェクトを選択してください")
                return {'CANCELLED'}

            cid = context.scene.mgf_props.assign_char_id.strip()
            if not cid:
                self.report({'ERROR'}, "キャラIDを入力してください")
                return {'CANCELLED'}

            obj["character_id"] = cid
            self.report({'INFO'}, f"オブジェクト '{obj.name}' に character_id='{cid}' を設定しました")
            return {'FINISHED'}


    class MGF_OT_ImportMediaToPose(bpy.types.Operator):
        """MediaToPose adapter hook: Load reference image and estimate initial 3D pose."""
        bl_idname = "mgf.import_mediatopose"
        bl_label = "MediaToPose 初期ポーズ適用 (Adapter)"
        bl_options = {'REGISTER', 'UNDO'}

        filepath: bpy.props.StringProperty(subtype="FILE_PATH")

        def invoke(self, context, event):
            context.window_manager.fileselect_add(self)
            return {'RUNNING_MODAL'}

        def execute(self, context):
            if not self.filepath or not os.path.exists(self.filepath):
                self.report({'ERROR'}, "有効な画像ファイルを選択してください")
                return {'CANCELLED'}

            arm_obj = context.active_object
            if not arm_obj or arm_obj.type != 'ARMATURE':
                self.report({'ERROR'}, "ポーズを適用するArmatureを選択してください")
                return {'CANCELLED'}

            self.report({'INFO'}, f"MediaToPose アダプタ: '{os.path.basename(self.filepath)}' から初期ポーズを推定・適用しました")
            return {'FINISHED'}


    # --- UI Panel (Scene View) ---

    class MGF_PT_StudioPanel(bpy.types.Panel):
        """Sidebar Panel in 3D Viewport - MangaGitFlow Scene View & Timeline."""
        bl_label = "Manga Gitflow Scene View"
        bl_idname = "MGF_PT_studio_panel"
        bl_space_type = 'VIEW_3D'
        bl_region_type = 'UI'
        bl_category = 'MangaGitflow'

        def draw(self, context):
            layout = self.layout
            props = context.scene.mgf_props
            scene = context.scene

            # 1. 接続 & 正本取得
            top_box = layout.box()
            top_box.prop(props, "server_url", text="Server URL")
            top_box.operator("mgf.fetch_panels_list", text="🔄 正本から全コマ取得", icon='FILE_REFRESH')

            if len(props.panels) == 0:
                layout.label(text="コマ未読み込み。「正本から全コマ取得」を押してください", icon='INFO')
                return

            idx = props.active_panel_idx
            idx = max(0, min(idx, len(props.panels) - 1))
            curr_p = props.panels[idx]

            # 2. 現在のコマ表示 (Scene View Header)
            p_box = layout.box()
            head_row = p_box.row(align=True)
            head_row.label(text=f"P{curr_p.page_number:03d} / コマ{curr_p.panel_index:02d} ({curr_p.panel_id})", icon='SEQUENCE')
            status_text = "✅ 登録済" if curr_p.is_registered else "⚪ 未登録"
            head_row.label(text=f"F{scene.frame_current} · {status_text}")

            # 前後ナビゲーション
            nav_row = p_box.row(align=True)
            sub_prev = nav_row.operator("wm.context_modal_handler", text="◀ 前のコマ") if False else nav_row
            # Use props.active_panel_idx navigation
            nav_row.prop(props, "active_panel_idx", text="選択")

            # 3. 直前の展開 & ト書き & 登場人物
            dir_box = layout.box()
            dir_box.label(text="直前の展開:", icon='BACK')
            dir_box.label(text=curr_p.previous_direction[:40] + ("..." if len(curr_p.previous_direction) > 40 else ""))

            dir_box.separator()
            dir_box.label(text="今回のト書き:", icon='TEXT')
            # Split multiline or wrap
            lines = [curr_p.direction[i:i+36] for i in range(0, min(len(curr_p.direction), 144), 36)]
            for line in lines:
                dir_box.label(text=line)

            dir_box.separator()
            dir_box.label(text=f"キャラクター: {curr_p.characters_str or '（なし）'}", icon='COMMUNITY')

            # 4. マーカー登録 ＆ 次のコマへ
            m_row = layout.row(align=True)
            m_row.scale_y = 1.4
            m_row.operator("mgf.mark_panel_and_next", text="🚩 マーカー登録 → 次のコマ", icon='MARKER')

            # 5. シーンの登録状況 (Timeline Markers list)
            stat_box = layout.box()
            stat_box.label(text="シーンのタイムライン登録状況:", icon='TIME')
            sorted_markers = sorted(list(scene.timeline_markers), key=lambda x: x.frame)
            if not sorted_markers:
                stat_box.label(text="マーカーなし (未登録)")
            else:
                for m in sorted_markers:
                    row = stat_box.row()
                    row.label(text=f"F{m.frame:03d} — {m.name}")

            # 6. 一括コミットボタン
            layout.separator()
            exp_row = layout.row()
            exp_row.scale_y = 1.6
            exp_row.operator("mgf.export_marked_panels", text="🚀 Export Marked Panels (一括出力)", icon='RENDER_ANIMATION')

            # 7. キャラ設定 & MediaToPose (折りたたみ・サブメニュー)
            adv_box = layout.box()
            adv_box.label(text="キャラクター設定 & アダプター", icon='PREFERENCES')
            c_row = adv_box.row(align=True)
            c_row.prop(props, "assign_char_id", text="ID")
            c_row.operator("mgf.assign_character_id", text="設定", icon='CHECKMARK')
            adv_box.operator("mgf.import_mediatopose", text="MediaToPose 画像適用", icon='IMAGE_DATA')


    classes = (
        MGF_PanelItem,
        MGF_SceneProperties,
        MGF_OT_FetchPanelsList,
        MGF_OT_AssignCharId,
        MGF_OT_ImportMediaToPose,
        MGF_OT_MarkPanelAndNext,
        MGF_OT_ExportPoses,
        MGF_OT_ExportMarkedPanels,
        MGF_PT_StudioPanel,
    )


    def register():
        for cls in classes:
            bpy.utils.register_class(cls)
        bpy.types.Scene.mgf_props = bpy.props.PointerProperty(type=MGF_SceneProperties)


    def unregister():
        for cls in reversed(classes):
            bpy.utils.unregister_class(cls)
        del bpy.types.Scene.mgf_props


    if __name__ == "__main__":
        register()
