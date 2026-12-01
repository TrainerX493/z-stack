"""
Universal Dual-Mesh 3D Bird Auto-Rigger, Blinking Eyelids, Split Beak,
Animations & Visual QA Pipeline for `/z-stack:bird` (Blender 4.2+ / 5.x).

Run via headless Blender:
  blender --background --python rig_bird_blender.py -- \
    --open-glb <open_wings.glb> \
    --closed-glb <closed_wings.glb> \
    --out-dir <output_dir> \
    --slug <species_slug>

Outputs in <out-dir>:
  - <slug>_skeleton.blend & <slug>_skeleton.glb   (52-bone Bird_Rig + actions only, no mesh)
  - <slug>_rigged.blend                           (dual-mesh rigged scene ready for demo render / editing)
  - critique_6angles.png                          (6-angle closed-wing turnaround)
  - critique_eye_blink.png                        (macro eye open/half/closed + open beak)
  - critique_takeoff.png                          (crouch -> takeoff launch mesh swap -> wingbeat)
  - critique_landing.png                          (air-braking flare -> touchdown mesh swap)
  - critique_eating.png                           (spot crumbs -> peck contact -> chew/swallow)
"""

from __future__ import annotations

import argparse
import bmesh
import bpy
import importlib.util
import json
import math
from math import atan2, cos, degrees, hypot, radians, sin
from mathutils import Vector
import numpy as np
import os
from pathlib import Path
import sys
import time


def parse_args():
    argv = sys.argv
    if "--" in argv:
        argv = argv[argv.index("--") + 1:]
    else:
        argv = []
    p = argparse.ArgumentParser(description="Universal dual-mesh 3D bird auto-rigger for /z-stack:bird.")
    p.add_argument("--open-glb", required=True, type=Path, help="Open-wing T-pose flight GLB/FBX")
    p.add_argument("--closed-glb", required=True, type=Path, help="Closed-wing idle/walk GLB/FBX")
    p.add_argument("--out-dir", required=True, type=Path, help="Output directory")
    p.add_argument("--slug", default="bird", help="Asset filename slug (default: bird)")
    p.add_argument("--height", type=float, default=0.5517, help="Normalized standing crown height in meters (default: 0.5517)")
    p.add_argument("--rotate-open-z", type=float, default=0.0, help="Extra Z rotation (deg) applied to open-wing mesh")
    p.add_argument("--rotate-closed-z", type=float, default=0.0, help="Extra Z rotation (deg) applied to closed-wing mesh")
    p.add_argument("--audio-json", type=Path, default=None, help="Optional audio_analysis.json from analyze_audio.py")
    p.add_argument("--coo-audio", type=Path, default=None, help="Optional bird call/coo audio (.mp3/.wav)")
    p.add_argument("--flap-audio", type=Path, default=None, help="Optional wing-flap/takeoff audio (.mp3/.wav)")
    p.add_argument("--custom-anim-script", type=Path, default=None, help="Optional Python module defining build_custom_actions(arm, ctx)")
    p.add_argument("--demo-action", default="Bird_Walk_And_Fly", help="Active demo action saved on Bird_Rig")
    p.add_argument("--eye-offset", default="0,0,0", help="Optional fine eye center offset dx,dy,dz in meters")
    p.add_argument("--eye-scale", type=float, default=1.0, help="Optional eyelid radius multiplier (default: 1.0)")
    p.add_argument("--lid-color", default=None, help="Optional override linear RGB for eyelids as r,g,b (auto-sampled if omitted)")
    p.add_argument("--skip-critiques", action="store_true", help="Skip rendering the 5 QA critique sheets")
    return p.parse_args(argv)


def import_mesh(path: Path, name: str) -> bpy.types.Object:
    before = set(bpy.data.objects)
    ext = path.suffix.lower()
    if ext in (".glb", ".gltf"):
        bpy.ops.import_scene.gltf(filepath=str(path))
    elif ext == ".fbx":
        bpy.ops.import_scene.fbx(filepath=str(path))
    elif ext == ".obj":
        bpy.ops.wm.obj_import(filepath=str(path))
    else:
        raise ValueError(f"Unsupported 3D format: {path}")
    new_objs = [o for o in (set(bpy.data.objects) - before) if o.type == 'MESH']
    if not new_objs:
        raise RuntimeError(f"No mesh objects found in {path}")
    # Join multi-part meshes into one clean bindable mesh
    if len(new_objs) > 1:
        bpy.ops.object.select_all(action='DESELECT')
        for o in new_objs:
            o.select_set(True)
        bpy.context.view_layer.objects.active = new_objs[0]
        bpy.ops.object.join()
    obj = new_objs[0]
    obj.name = name
    # Remove any empty/non-mesh parent wrappers while preserving world transform
    bpy.ops.object.select_all(action='DESELECT')
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.parent_clear(type='CLEAR_KEEP_TRANSFORM')
    for extra in list(set(bpy.data.objects) - before):
        if extra != obj and extra.type != 'MESH':
            bpy.data.objects.remove(extra, do_unlink=True)
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
    return obj


def get_mesh_coords(obj: bpy.types.Object) -> np.ndarray:
    me = obj.data
    n = len(me.vertices)
    cos = np.empty(n * 3, dtype=np.float32)
    me.vertices.foreach_get("co", cos)
    return cos.reshape((n, 3))


def normalize_and_align_meshes(bird_fly: bpy.types.Object, bird_idle: bpy.types.Object, target_h: float, rot_open_z: float, rot_closed_z: float) -> dict:
    """Normalize both meshes to standing crown height `target_h`, Z_min=0, centered X=0, facing -Y,
    and align Bird_Mesh_Idle's beak/head directly onto Bird_Mesh_Fly's coordinate space!
    """
    def prep(obj, rot_z_deg):
        bpy.ops.object.select_all(action='DESELECT')
        obj.select_set(True)
        bpy.context.view_layer.objects.active = obj
        if abs(rot_z_deg) > 1e-4:
            obj.rotation_euler = (0.0, 0.0, radians(rot_z_deg))
            bpy.ops.object.transform_apply(rotation=True)
        cos = get_mesh_coords(obj)
        # Auto-orient check: if head-zone (top 22% height) extends farther toward +Y than -Y while lower tail extends -Y, flip 180 deg!
        z_min, z_max = float(cos[:, 2].min()), float(cos[:, 2].max())
        h = max(z_max - z_min, 1e-5)
        if abs(rot_z_deg) < 1e-4:
            head_y = float(cos[cos[:, 2] > z_min + 0.78 * h, 1].mean())
            low_y = float(cos[cos[:, 2] < z_min + 0.40 * h, 1].mean())
            if head_y > low_y + 0.04 * h:
                print(f"  [{obj.name}] Auto-flipped 180 deg around Z so bird faces -Y.")
                obj.rotation_euler = (0.0, 0.0, radians(180.0))
                bpy.ops.object.transform_apply(rotation=True)
                cos = get_mesh_coords(obj)
                z_min, z_max = float(cos[:, 2].min()), float(cos[:, 2].max())
                h = max(z_max - z_min, 1e-5)

        sc = target_h / h
        cx = 0.5 * (float(cos[:, 0].min()) + float(cos[:, 0].max()))
        obj.scale = (sc, sc, sc)
        bpy.ops.object.transform_apply(scale=True)
        cos = get_mesh_coords(obj)
        z0 = float(cos[:, 2].min())
        cx = 0.5 * (float(cos[:, 0].min()) + float(cos[:, 0].max()))
        # Center feet/body Y near 0 on open mesh first
        obj.location = (-cx, 0.0, -z0)
        bpy.ops.object.transform_apply(location=True)

    prep(bird_fly, rot_open_z)
    prep(bird_idle, rot_closed_z)

    # Align Bird_Mesh_Fly Y so bbox mid-Y sits at 0 (matches canonical -0.224..+0.224 space)
    c_fly = get_mesh_coords(bird_fly)
    fly_mid_y = 0.5 * (float(c_fly[:, 1].min()) + float(c_fly[:, 1].max()))
    bpy.ops.object.select_all(action='DESELECT')
    bird_fly.select_set(True)
    bpy.context.view_layer.objects.active = bird_fly
    bird_fly.location = (0.0, -fly_mid_y, 0.0)
    bpy.ops.object.transform_apply(location=True)
    c_fly = get_mesh_coords(bird_fly)

    # Align Bird_Mesh_Idle Y by locking its beak tip (min Y in upper head Z > 0.72*H) onto Bird_Mesh_Fly's beak tip!
    c_idle = get_mesh_coords(bird_idle)
    fly_beak_y = float(c_fly[c_fly[:, 2] > 0.72 * target_h, 1].min())
    idle_beak_y = float(c_idle[c_idle[:, 2] > 0.72 * target_h, 1].min())
    dy_idle = fly_beak_y - idle_beak_y
    bpy.ops.object.select_all(action='DESELECT')
    bird_idle.select_set(True)
    bpy.context.view_layer.objects.active = bird_idle
    bird_idle.location = (0.0, dy_idle, 0.0)
    bpy.ops.object.transform_apply(location=True)
    c_idle = get_mesh_coords(bird_idle)

    # Measure key anatomical landmarks directly from the aligned meshes
    wingspan_half = max(abs(float(c_fly[:, 0].min())), abs(float(c_fly[:, 0].max())))
    fly_beak_pts = c_fly[(c_fly[:, 2] > 0.72 * target_h) & (c_fly[:, 1] < fly_beak_y + 0.008 * (target_h / 0.5517))]
    beak_tip_z = float(fly_beak_pts[:, 2].mean()) if len(fly_beak_pts) else 0.847 * target_h

    # Sample head plumage linear RGB and orbital skull width right around the eye band on Bird_Mesh_Idle
    S = target_h / 0.551727
    eye_y_est = fly_beak_y + 0.084 * S  # ~ -0.140 at S=1.0
    eye_z_est = 0.929 * target_h        # ~ 0.5126 at S=1.0
    m_eye_l = (c_idle[:, 0] > 0.015 * S) & (np.abs(c_idle[:, 1] - eye_y_est) < 0.012 * S) & (np.abs(c_idle[:, 2] - eye_z_est) < 0.010 * S)
    m_eye_r = (c_idle[:, 0] < -0.015 * S) & (np.abs(c_idle[:, 1] - eye_y_est) < 0.012 * S) & (np.abs(c_idle[:, 2] - eye_z_est) < 0.010 * S)
    eye_apex_l = float(np.percentile(c_idle[m_eye_l, 0], 99.5)) if np.any(m_eye_l) else 0.0388 * S
    eye_apex_r = float(np.percentile(-c_idle[m_eye_r, 0], 99.5)) if np.any(m_eye_r) else 0.0390 * S

    # Auto-sample head feather color (converted sRGB -> linear RGB!) from basecolor texture if present
    lid_rgb = (0.070, 0.088, 0.115)
    try:
        mat = bird_idle.data.materials[0] if bird_idle.data.materials else None
        img = None
        if mat and mat.use_nodes:
            for n in mat.node_tree.nodes:
                if n.type == 'TEX_IMAGE' and n.image and n.outputs["Color"].is_linked:
                    for lk in n.outputs["Color"].links:
                        if lk.to_socket.name == "Base Color":
                            img = n.image
                            break
        if img is not None and bird_idle.data.uv_layers.active is not None:
            w, h = img.size[0], img.size[1]
            pix = np.empty(w * h * 4, dtype=np.float32)
            img.pixels.foreach_get(pix)
            pix = pix.reshape((h, w, 4))
            uv_l = bird_idle.data.uv_layers.active.data
            n_l = len(bird_idle.data.loops)
            v_idx = np.empty(n_l, dtype=np.int32)
            bird_idle.data.loops.foreach_get("vertex_index", v_idx)
            uvs = np.empty(n_l * 2, dtype=np.float32)
            uv_l.foreach_get("uv", uvs)
            uvs = uvs.reshape((n_l, 2))
            lv = c_idle[v_idx]
            # Sample temple/head feathers just above/behind the eye, convert sRGB -> linear RGB,
            # and blend 30% toward neutral luminance + darken slightly to match shaded matte eyelid skin
            mf = (lv[:, 2] > 0.945 * target_h) & (lv[:, 2] < 0.985 * target_h) & (np.abs(lv[:, 1] - eye_y_est) < 0.025 * S)
            if np.any(mf):
                f_uv = uvs[mf]
                px = np.clip((f_uv[:, 0] % 1.0) * (w - 1), 0, w - 1).astype(np.int32)
                py = np.clip((f_uv[:, 1] % 1.0) * (h - 1), 0, h - 1).astype(np.int32)
                srgb = np.median(pix[py, px, :3], axis=0)
                lin = [float(c ** 2.2) for c in srgb]
                lum = 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]
                lid_rgb = tuple(float(max(0.012, min(0.75, (0.70 * c + 0.30 * lum) * 0.48))) for c in lin)
    except Exception as exc:
        print(f"  [warn] Could not auto-sample head feather color ({exc}); using neutral slate fallback.")

    landmarks = {
        "scale": S,
        "height": target_h,
        "wingspan_half": wingspan_half,
        "wing_scale_x": wingspan_half / (0.490 * S),
        "beak_tip_y": fly_beak_y,
        "beak_tip_z": beak_tip_z,
        "eye_y": eye_y_est,
        "eye_z": eye_z_est,
        "eye_apex_l": eye_apex_l,
        "eye_apex_r": eye_apex_r,
        "lid_rgb": lid_rgb,
    }
    print(f"Auto-aligned meshes (H={target_h:.4f}m, S={S:.3f}, wingspan_half={wingspan_half:.4f}m, beak_y={fly_beak_y:.4f}, lid_rgb={[round(c,3) for c in lid_rgb]})")
    return landmarks


# ---------------------------------------------------------------------------
# 1. Universal 52-Bone Avian Skeleton (`Bird_Rig`) scaled to species landmarks
# ---------------------------------------------------------------------------
def build_universal_bird_armature(lm: dict, eye_offset: Vector, eye_scale: float):
    S = lm["scale"]
    wx = lm["wing_scale_x"]
    r_xz = 0.0134 * S * eye_scale
    r_y = 0.0148 * S * eye_scale
    # Snug orbital center sitting ~1.4mm outside eye apex when closed and >4mm inside skull when open
    eye_center_l = Vector((lm["eye_apex_l"] + 0.0014 * S - r_xz, lm["eye_y"] + 0.0015 * S, lm["eye_z"])) + eye_offset
    eye_center_r = Vector((-(lm["eye_apex_r"] + 0.0014 * S - r_xz), lm["eye_y"] + 0.0015 * S, lm["eye_z"] - 0.0004 * S)) + Vector((-eye_offset.x, eye_offset.y, eye_offset.z))
    lm["eye_center_l"] = eye_center_l
    lm["eye_center_r"] = eye_center_r
    lm["eye_r_xz"] = r_xz
    lm["eye_r_y"] = r_y

    def pt(x, y, z, use_wx=False):
        return (x * S * (wx if use_wx else 1.0), y * S, z * S)

    arm_data = bpy.data.armatures.new("Bird_Rig")
    arm_obj = bpy.data.objects.new("Bird_Rig", arm_data)
    bpy.context.scene.collection.objects.link(arm_obj)
    arm_obj.show_in_front = True
    arm_data.display_type = 'STICK'

    bpy.context.view_layer.objects.active = arm_obj
    bpy.ops.object.mode_set(mode='EDIT')
    eb = arm_data.edit_bones

    def add_bone(name, head, tail, parent=None, connected=False, deform=True):
        b = eb.new(name)
        b.head = Vector(head)
        b.tail = Vector(tail)
        b.use_deform = deform
        if parent is not None:
            b.parent = eb[parent]
            b.use_connect = connected
        return b

    # Identity-aligned Root
    add_bone("Root", pt(0.0, 0.0, 0.0), pt(0.0, 0.15, 0.0), deform=False)

    # Core spine, neck, head, beak
    add_bone("Pelvis", pt(0, 0.01, 0.16), pt(0, -0.02, 0.23), parent="Root")
    add_bone("Spine", pt(0, -0.02, 0.23), pt(0, -0.04, 0.30), parent="Pelvis", connected=True)
    add_bone("Chest", pt(0, -0.04, 0.30), pt(0, -0.07, 0.37), parent="Spine", connected=True)
    add_bone("Neck_01", pt(0, -0.07, 0.37), pt(0, -0.095, 0.43), parent="Chest", connected=True)
    add_bone("Neck_02", pt(0, -0.095, 0.43), pt(0, -0.115, 0.48), parent="Neck_01", connected=True)
    add_bone("Head", pt(0, -0.115, 0.48), pt(0, -0.155, 0.50), parent="Neck_02", connected=True)
    beak_y = lm["beak_tip_y"]
    beak_z = lm["beak_tip_z"]
    add_bone("Beak_Upper", (0.0, beak_y + 0.048 * S, beak_z + 0.020 * S), (0.0, beak_y, beak_z), parent="Head")
    add_bone("Beak_Lower", (0.0, beak_y + 0.051 * S, beak_z + 0.009 * S), (0.0, beak_y + 0.005 * S, beak_z - 0.007 * S), parent="Head")

    # 4 Eyelid bones (non-deforming on body mesh; eyelid shells parent directly to them)
    for side, ec, sx in ((".L", eye_center_l, 1.0), (".R", eye_center_r, -1.0)):
        add_bone(f"Eyelid_Upper{side}", ec, ec + Vector((0.015 * S * sx, 0.0, 0.0)), parent="Head", deform=False)
        add_bone(f"Eyelid_Lower{side}", ec, ec + Vector((0.015 * S * sx, 0.0, 0.0)), parent="Head", deform=False)

    # Tail
    add_bone("Tail_Base", pt(0, 0.04, 0.16), pt(0, 0.12, 0.12), parent="Pelvis")
    add_bone("Tail_Mid", pt(0, 0.12, 0.12), pt(0, 0.18, 0.065), parent="Tail_Base", connected=True)
    add_bone("Tail_Tip", pt(0, 0.18, 0.065), pt(0, 0.225, 0.03), parent="Tail_Mid", connected=True)

    def add_lr(base, head, tail, parent_base, connected=False, deform=True, use_wx=False):
        for side, sx in ((".L", 1.0), (".R", -1.0)):
            h = pt(head[0] * sx, head[1], head[2], use_wx=use_wx)
            t = pt(tail[0] * sx, tail[1], tail[2], use_wx=use_wx)
            p = f"{parent_base}{side}" if f"{parent_base}{side}" in eb else parent_base
            add_bone(f"{base}{side}", h, t, parent=p, connected=connected, deform=deform)

    add_lr("Tail_Feather", (0.02, 0.10, 0.13), (0.055, 0.21, 0.035), "Tail_Base")

    # Wings scaled horizontally to actual species wingspan!
    add_lr("Clavicle", (0.025, -0.055, 0.335), (0.095, -0.025, 0.320), "Chest", use_wx=True)
    add_lr("Wing_Upper", (0.095, -0.025, 0.320), (0.195, -0.015, 0.315), "Clavicle", connected=True, use_wx=True)
    add_lr("Wing_Forearm", (0.195, -0.015, 0.315), (0.315, -0.025, 0.325), "Wing_Upper", connected=True, use_wx=True)
    add_lr("Wing_Hand", (0.315, -0.025, 0.325), (0.425, -0.040, 0.340), "Wing_Forearm", connected=True, use_wx=True)
    add_lr("Wing_Tip", (0.425, -0.040, 0.340), (0.490, -0.055, 0.352), "Wing_Hand", connected=True, use_wx=True)

    add_lr("Feather_Sec_01", (0.18, 0.02, 0.30), (0.18, 0.065, 0.215), "Wing_Forearm", use_wx=True)
    add_lr("Feather_Sec_02", (0.26, 0.01, 0.31), (0.26, 0.045, 0.235), "Wing_Forearm", use_wx=True)
    add_lr("Feather_Pri_01", (0.34, -0.01, 0.32), (0.36, 0.02, 0.265), "Wing_Hand", use_wx=True)
    add_lr("Feather_Pri_02", (0.41, -0.03, 0.335), (0.44, -0.01, 0.295), "Wing_Hand", use_wx=True)

    # Legs & 4-toe avian feet
    add_lr("Thigh", (0.055, -0.010, 0.170), (0.052, -0.020, 0.110), "Pelvis")
    add_lr("Shin", (0.052, -0.020, 0.110), (0.050, 0.005, 0.065), "Thigh", connected=True)
    add_lr("Tarsus", (0.050, 0.005, 0.065), (0.055, -0.025, 0.018), "Shin", connected=True)
    add_bone("Foot.L", pt(0.055, -0.025, 0.018), pt(0.058, -0.080, 0.008), parent="Tarsus.L", connected=True)
    add_bone("Foot.R", pt(-0.055, -0.025, 0.018), pt(-0.058, -0.080, 0.008), parent="Tarsus.R", connected=True)
    add_lr("Toe_Inner", (0.052, -0.035, 0.014), (0.025, -0.105, 0.006), "Foot")
    add_lr("Toe_Mid", (0.057, -0.040, 0.014), (0.058, -0.120, 0.006), "Foot")
    add_lr("Toe_Outer", (0.063, -0.035, 0.014), (0.115, -0.095, 0.006), "Foot")
    add_lr("Toe_Back", (0.055, -0.015, 0.016), (0.055, 0.032, 0.008), "Tarsus")

    bpy.ops.armature.select_all(action='SELECT')
    bpy.ops.armature.calculate_roll(type='GLOBAL_POS_Z')
    eb["Root"].roll = 0.0

    for b in eb:
        if not b.use_deform:
            continue
        name = b.name
        if any(k in name for k in ("Pelvis", "Spine", "Chest")):
            b.head_radius, b.tail_radius, b.envelope_distance = 0.065 * S, 0.065 * S, 0.16 * S
        elif any(k in name for k in ("Neck", "Head")):
            b.head_radius, b.tail_radius, b.envelope_distance = 0.04 * S, 0.04 * S, 0.095 * S
        elif "Beak" in name:
            b.head_radius, b.tail_radius, b.envelope_distance = 0.015 * S, 0.010 * S, 0.04 * S
        elif any(k in name for k in ("Wing", "Clavicle", "Feather")):
            b.head_radius, b.tail_radius, b.envelope_distance = 0.03 * S, 0.025 * S, 0.09 * S * max(1.0, wx)
        elif "Tail" in name:
            b.head_radius, b.tail_radius, b.envelope_distance = 0.035 * S, 0.030 * S, 0.095 * S
        elif any(k in name for k in ("Toe", "Foot")):
            b.head_radius, b.tail_radius, b.envelope_distance = 0.014 * S, 0.012 * S, 0.04 * S
        else:
            b.head_radius, b.tail_radius, b.envelope_distance = 0.028 * S, 0.022 * S, 0.065 * S

    bpy.ops.object.mode_set(mode='OBJECT')
    for pb in arm_obj.pose.bones:
        pb.rotation_mode = 'XYZ'
    return arm_obj


def local_off(arm, bone_name, dx, dy, dz):
    inv = arm.data.bones[bone_name].matrix_local.to_3x3().inverted()
    v = inv @ Vector((dx, dy, dz))
    return (v.x, v.y, v.z)


# ---------------------------------------------------------------------------
# 2. Pinch-Free Contoured Avian Eyelids (auto-colored to species head plumage)
# ---------------------------------------------------------------------------
def build_eyelid_meshes(arm, lm: dict, lid_color_override=None):
    S = lm["scale"]
    rgb = lid_color_override or lm["lid_rgb"]
    lid_mat = bpy.data.materials.new("Bird_Eyelid_Mat")
    lid_mat.use_nodes = True
    ln, ll = lid_mat.node_tree.nodes, lid_mat.node_tree.links
    bsdf = ln["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = (rgb[0], rgb[1], rgb[2], 1.0)
    bsdf.inputs["Roughness"].default_value = 0.86
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = 0.12
    n_tc = ln.new("ShaderNodeTexCoord")
    n_noise = ln.new("ShaderNodeTexNoise")
    n_noise.inputs["Scale"].default_value = 320.0
    n_noise.inputs["Detail"].default_value = 6.0
    n_bump = ln.new("ShaderNodeBump")
    n_bump.inputs["Strength"].default_value = 0.14
    n_bump.inputs["Distance"].default_value = 0.0005 * S
    ll.new(n_tc.outputs["Object"], n_noise.inputs["Vector"])
    ll.new(n_noise.outputs["Fac"], n_bump.inputs["Height"])
    ll.new(n_bump.outputs["Normal"], bsdf.inputs["Normal"])

    rim_mat = bpy.data.materials.new("Bird_EyelidRim_Mat")
    rim_mat.use_nodes = True
    r_bsdf = rim_mat.node_tree.nodes["Principled BSDF"]
    r_bsdf.inputs["Base Color"].default_value = (rgb[0] * 0.30, rgb[1] * 0.30, rgb[2] * 0.30, 1.0)
    r_bsdf.inputs["Roughness"].default_value = 0.85
    if "Specular IOR Level" in r_bsdf.inputs:
        r_bsdf.inputs["Specular IOR Level"].default_value = 0.10

    prev_pos = arm.data.pose_position
    arm.data.pose_position = 'REST'
    bpy.context.view_layer.update()

    def make_shell(name, center, is_left, is_upper, bone_name):
        sx = 1.0 if is_left else -1.0
        bm = bmesh.new()
        r_xz = lm["eye_r_xz"] if is_upper else (lm["eye_r_xz"] - 0.00030 * S)
        r_y = lm["eye_r_y"] if is_upper else (lm["eye_r_y"] - 0.00030 * S)
        n_u, n_phi = 24, 16
        phi_min, phi_max = (radians(72), radians(148)) if is_upper else (radians(-148), radians(-72))
        u_min, u_max = radians(-76), radians(76)

        grid = []
        for ip in range(n_phi + 1):
            phi = phi_min + (phi_max - phi_min) * (ip / n_phi)
            row = []
            for iu in range(n_u + 1):
                u = u_min + (u_max - u_min) * (iu / n_u)
                taper = 1.0 - 0.04 * (abs(u) / u_max) ** 2
                x = sx * (r_xz * taper) * cos(u) * cos(phi)
                y = (r_y * taper) * sin(u)
                z = (r_xz * taper) * cos(u) * sin(phi)
                row.append(bm.verts.new(Vector((x, y, z))))
            grid.append(row)

        for ip in range(n_phi):
            for iu in range(n_u):
                v00, v10, v11, v01 = grid[ip][iu], grid[ip + 1][iu], grid[ip + 1][iu + 1], grid[ip][iu + 1]
                f = bm.faces.new((v00, v01, v11, v10) if is_left else (v00, v10, v11, v01))
                f.material_index = 1 if (is_upper and ip == 0) else 0

        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        me = bpy.data.meshes.new(name)
        bm.to_mesh(me)
        bm.free()
        for p in me.polygons:
            p.use_smooth = True
        me.materials.append(lid_mat)
        me.materials.append(rim_mat)
        obj = bpy.data.objects.new(name, me)
        bpy.context.scene.collection.objects.link(obj)
        obj.location = center

        sol = obj.modifiers.new("Solidify", 'SOLIDIFY')
        sol.thickness = 0.0006 * S
        sol.offset = -1.0

        b = arm.data.bones[bone_name]
        b_tail_mat = arm.matrix_world @ b.matrix_local.copy()
        b_tail_mat.translation = arm.matrix_world @ b.tail_local
        obj.parent = arm
        obj.parent_type = 'BONE'
        obj.parent_bone = bone_name
        obj.matrix_parent_inverse = b_tail_mat.inverted()
        return obj

    lids = []
    for side, ec, is_l in ((".L", lm["eye_center_l"], True), (".R", lm["eye_center_r"], False)):
        lids.append(make_shell(f"Bird_Eyelid_Upper{side}", ec, is_l, True, f"Eyelid_Upper{side}"))
        lids.append(make_shell(f"Bird_Eyelid_Lower{side}", ec, is_l, False, f"Eyelid_Lower{side}"))

    arm.data.pose_position = prev_pos
    bpy.context.view_layer.update()
    return lids


# ---------------------------------------------------------------------------
# 3. Dynamic Zero-Foot-Slip Pecking Solver + Reusable 6-Action Avian Suite
# ---------------------------------------------------------------------------
def solve_zero_slip_peck(arm, S: float) -> dict:
    """Dynamically solve the exact Foot angle and Pelvis (dy, dz) counterbalance for THIS species'
    armature so full ground peck puts Beak_Upper tip at Z ~ 0.011*S with 0.0mm foot slip!
    """
    for pb in arm.pose.bones:
        pb.location = (0, 0, 0); pb.rotation_euler = (0, 0, 0); pb.scale = (1, 1, 1)
    bpy.context.view_layer.update()
    rest_fh = (arm.matrix_world @ arm.pose.bones["Foot.L"].head).copy()
    rest_ft = (arm.matrix_world @ arm.pose.bones["Foot.L"].tail).copy()
    rest_dz_foot = rest_ft.z - rest_fh.z

    pelv_rx, sp_rx, ch_rx, n1_rx, n2_rx, hd_rx = -52.0, -10.0, -8.0, -16.0, -14.0, -8.0
    th_rx, sh_rx, ta_rx = 68.0, -20.0, 26.0
    arm.pose.bones["Pelvis"].rotation_euler = (radians(pelv_rx), 0, 0)
    arm.pose.bones["Spine"].rotation_euler = (radians(sp_rx), 0, 0)
    arm.pose.bones["Chest"].rotation_euler = (radians(ch_rx), 0, 0)
    arm.pose.bones["Neck_01"].rotation_euler = (radians(n1_rx), 0, 0)
    arm.pose.bones["Neck_02"].rotation_euler = (radians(n2_rx), 0, 0)
    arm.pose.bones["Head"].rotation_euler = (radians(hd_rx), 0, 0)
    for s in (".L", ".R"):
        arm.pose.bones[f"Thigh{s}"].rotation_euler = (radians(th_rx), 0, 0)
        arm.pose.bones[f"Shin{s}"].rotation_euler = (radians(sh_rx), 0, 0)
        arm.pose.bones[f"Tarsus{s}"].rotation_euler = (radians(ta_rx), 0, 0)

    best_ft, best_err = -57.0, 999.0
    for fdeg in range(-85, 20):
        arm.pose.bones["Foot.L"].rotation_euler = (radians(fdeg), 0, 0)
        bpy.context.view_layer.update()
        dz_f = (arm.matrix_world @ arm.pose.bones["Foot.L"].tail).z - (arm.matrix_world @ arm.pose.bones["Foot.L"].head).z
        err = abs(dz_f - rest_dz_foot)
        if err < best_err:
            best_err, best_ft = err, float(fdeg)
    for s in (".L", ".R"):
        arm.pose.bones[f"Foot{s}"].rotation_euler = (radians(best_ft), 0, 0)
    bpy.context.view_layer.update()
    fh = arm.matrix_world @ arm.pose.bones["Foot.L"].head
    corr_dy = rest_fh.y - fh.y
    corr_dz = rest_fh.z - fh.z
    # Reset back to rest
    for pb in arm.pose.bones:
        pb.location = (0, 0, 0); pb.rotation_euler = (0, 0, 0); pb.scale = (1, 1, 1)
    bpy.context.view_layer.update()
    return {
        "pelv_rx": pelv_rx, "sp_rx": sp_rx, "ch_rx": ch_rx,
        "n1_rx": n1_rx, "n2_rx": n2_rx, "hd_rx": hd_rx,
        "th_rx": th_rx, "sh_rx": sh_rx, "ta_rx": ta_rx, "ft_rx": best_ft,
        "pelv_dy": corr_dy, "pelv_dz": corr_dz,
    }


DEMO_END_FRAME = 396  # 16.5s @ 24 fps


def build_all_bird_actions(arm, lm: dict, audio_json_path: Path | None, custom_anim_script: Path | None):
    S = lm["scale"]
    peck_cfg = solve_zero_slip_peck(arm, S)

    ana = {"coo_max_rms": 0.05, "coo_frames": [], "takeoff_peaks": []}
    if audio_json_path and audio_json_path.is_file():
        with open(audio_json_path) as fp:
            ana = json.load(fp)

    fps = 24.0
    has_coo_audio = len(ana.get("coo_frames") or []) > 0
    max_rms = max(float(ana.get("coo_max_rms", 0.05)), 1e-6)
    coo_by_f = {d["frame"]: d for d in (ana.get("coo_frames") or [])}

    def coo_beak_params(f):
        if 1 <= f <= 103:
            src_f = f
            fade = 1.0 if f <= 96 else max(0.0, (103.0 - f) / 7.0)
        elif 360 <= f <= DEMO_END_FRAME:
            src_f = (f - 360) + 1
            fade = min(1.0, (f - 360.0) / 4.0) * min(1.0, (DEMO_END_FRAME - f) / 5.0) * 0.85
        else:
            return (0.0, 0.0, 0.0, 0.0)

        if has_coo_audio:
            rms_sum, cent_sum, w_sum = 0.0, 0.0, 0.0
            for df, w in zip((-1, 0, 1), (0.25, 0.50, 0.25)):
                d = coo_by_f.get(max(1, min(144, int(round(src_f)) + df)))
                if d:
                    rms_sum += d["rms"] * w
                    cent_sum += d["centroid"] * w
                    w_sum += w
            rms = rms_sum / max(w_sum, 1e-6)
            cent = cent_sum / max(w_sum, 1e-6)
            vol = max(0.0, min(1.0, (rms / max_rms - 0.07) / 0.93)) * fade
            if vol <= 0.01:
                return (0.0, 0.0, 0.0, 0.0)
            pitch = max(0.0, min(1.0, (cent - 345.0) / 155.0))
        else:
            # Clean procedural 3-phrase call cadence when no audio file is supplied
            phrase = max(0.0, sin(2.0 * math.pi * (src_f - 10.0) / 30.0)) * (0.5 + 0.5 * sin(2.0 * math.pi * src_f / 9.0))
            vol = phrase * fade * 0.85
            if vol <= 0.05:
                return (0.0, 0.0, 0.0, 0.0)
            pitch = 0.5 + 0.4 * sin(2.0 * math.pi * src_f / 22.0)

        v_shaped = vol ** 0.72
        width_factor = 0.52 + 0.65 * pitch
        return (
            min(35.0, 29.0 * v_shaped * width_factor),
            min(12.0, (2.5 + 8.5 * pitch) * v_shaped),
            (0.04 + 0.09 * (1.0 - 0.5 * pitch)) * v_shaped,
            (2.0 + 6.0 * pitch) * v_shaped,
        )

    def eval_blink(f, blink_centers):
        best = 0.0
        for fc in blink_centers:
            d = abs(f - fc)
            if d <= 0.6:
                val = 1.0
            elif d < 2.6:
                t = 1.0 - (d - 0.6) / 2.0
                val = t * t * (3.0 - 2.0 * t)
            else:
                val = 0.0
            if val > best:
                best = val
        return best

    DEMO_BLINKS = [16.0, 46.0, 78.0, 101.0, 150.0, 204.0, 254.0, 276.0, 352.0, 382.0]

    peak_frames, peak_amps = [], []
    raw_peaks = ana.get("takeoff_peaks") or []
    if raw_peaks:
        # Align first acoustic peak cleanly onto launch frame 104.25
        first_t = raw_peaks[0]["t_sfx"]
        trim_sec = max(0.0, first_t - 0.095)
        for p in raw_peaks:
            pf = 102.0 + (p["t_sfx"] - trim_sec) * fps
            if 103.5 <= pf <= 195.0:
                peak_frames.append(pf)
                peak_amps.append(p["amp"])

    if peak_frames:
        knots_f = [102.0] + peak_frames
        knots_ph = [0.5 * math.pi] + [1.5 * math.pi + 2.0 * math.pi * k for k in range(len(peak_frames))]
        knots_amp = [0.5] + peak_amps
    else:
        # Procedural crisp 9.5 Hz takeoff wingbeat cadence
        knots_f = [102.0]
        knots_ph = [0.5 * math.pi]
        knots_amp = [0.5]
        for k in range(22):
            knots_f.append(104.3 + k * 2.65)
            knots_ph.append(1.5 * math.pi + 2.0 * math.pi * k)
            knots_amp.append(0.95 if k < 10 else 0.78)

    cur_f, cur_ph = knots_f[-1], knots_ph[-1]
    while cur_f < 245.0:
        if 176.0 <= cur_f <= 186.0:
            cur_f += 9.0
            knots_f.append(cur_f); knots_ph.append(cur_ph + 0.35 * math.pi); knots_amp.append(0.35)
        elif 196.0 <= cur_f <= 212.0:
            cur_f += 8.0
            knots_f.append(cur_f); knots_ph.append(cur_ph + 0.30 * math.pi); knots_amp.append(0.30)
        elif 213.0 <= cur_f <= 237.0:
            cur_f += 2.7; cur_ph += 2.0 * math.pi
            knots_f.append(cur_f); knots_ph.append(cur_ph); knots_amp.append(1.05)
        else:
            cur_f += 3.2; cur_ph += 2.0 * math.pi
            knots_f.append(cur_f); knots_ph.append(cur_ph); knots_amp.append(0.85)

    def eval_wing_phase_and_power(f):
        if f <= knots_f[0]:
            return (knots_ph[0], 0.4)
        for i in range(len(knots_f) - 1):
            if knots_f[i] <= f <= knots_f[i + 1]:
                u = (f - knots_f[i]) / max(knots_f[i + 1] - knots_f[i], 1e-6)
                ph = knots_ph[i] + u * (knots_ph[i + 1] - knots_ph[i])
                amp = knots_amp[i] + u * (knots_amp[i + 1] - knots_amp[i])
                return (ph, 0.72 + 0.38 * min(1.0, amp * 1.4))
        return (knots_ph[-1], 0.85)

    def walk_arc_pos(s):
        R_w = 2.6 * S
        theta = math.pi + 0.45 * s
        return Vector((R_w + R_w * cos(theta), 0.9 * S + R_w * sin(theta), 0.0))

    _n_lut = 400
    _u_lut = np.linspace(0.0, 1.0, _n_lut + 1)
    _spd = np.ones_like(_u_lut)
    for idx_u, uu in enumerate(_u_lut):
        if uu < 0.14:
            k = uu / 0.14
            _spd[idx_u] = 0.30 + 0.70 * (k * k * (3.0 - 2.0 * k))
        elif uu > 0.72:
            k = (uu - 0.72) / 0.28
            _spd[idx_u] = 1.0 - 0.82 * (k * k * (3.0 - 2.0 * k))
    _s_cum = np.zeros_like(_u_lut)
    _s_cum[1:] = np.cumsum(0.5 * (_spd[:-1] + _spd[1:]) * (1.0 / _n_lut))
    _s_lut = _s_cum / _s_cum[-1]

    p96_ref = walk_arc_pos(1.0)
    theta96_ref = math.pi + 0.45
    norm96_ref = Vector((-cos(theta96_ref), -sin(theta96_ref), 0.0)).normalized()
    R_FLIGHT = 1.35 * S
    ORBIT_CENTER = p96_ref + norm96_ref * R_FLIGHT
    ANG0 = atan2((p96_ref - ORBIT_CENTER).y, (p96_ref - ORBIT_CENTER).x)
    TOTAL_ORBIT_RAD = 1.12 * 2.0 * math.pi
    ANG_LAND = ANG0 + TOTAL_ORBIT_RAD
    P_LAND = Vector((ORBIT_CENTER.x + R_FLIGHT * cos(ANG_LAND), ORBIT_CENTER.y + R_FLIGHT * sin(ANG_LAND), 0.0))
    FWD_LAND = Vector((-sin(ANG_LAND), cos(ANG_LAND), 0.0)).normalized()
    RUNOUT_DIST = 0.28 * S

    def trajectory_pos(f):
        if f <= 26:
            return walk_arc_pos(0.0)
        if f <= 96:
            t = (f - 26.0) / 70.0
            return walk_arc_pos(t * t * (3.0 - 2.0 * t))
        if f <= 104:
            return p96_ref.copy()
        if f <= 238:
            u = (f - 104.0) / (238.0 - 104.0)
            s = float(np.interp(u, _u_lut, _s_lut))
            ang = ANG0 + s * TOTAL_ORBIT_RAD
            x = ORBIT_CENTER.x + R_FLIGHT * cos(ang)
            y = ORBIT_CENTER.y + R_FLIGHT * sin(ang)
            if u < 0.28:
                k = u / 0.28
                z = 1.15 * S * (k * k * (3.0 - 2.0 * k))
            elif u < 0.64:
                k2 = (u - 0.28) / 0.36
                z = 1.15 * S + 0.16 * S * sin(k2 * math.pi)
            else:
                kd = (u - 0.64) / 0.36
                z = 1.15 * S * (1.0 - kd * kd * (3.0 - 2.0 * kd))
            return Vector((x, y, max(0.0, z)))
        if f <= 270:
            tr = (f - 238.0) / 32.0
            d = RUNOUT_DIST * (1.0 - (1.0 - tr) ** 2)
            return P_LAND + FWD_LAND * d
        return P_LAND + FWD_LAND * RUNOUT_DIST

    sample_fs = [1.0 + 0.5 * i for i in range(int((DEMO_END_FRAME - 1) * 2) + 1)]
    kin = {}
    prev_yaw = None
    for f in sample_fs:
        p = trajectory_pos(f)
        if f <= 26:
            vel = Vector((0.0, -1.0, 0.0))
        elif f <= 96:
            vel = trajectory_pos(min(96.0, f + 0.5)) - trajectory_pos(max(26.0, f - 0.5))
            if vel.length < 1e-6:
                vel = Vector((0.0, -1.0, 0.0)) if f < 60 else (walk_arc_pos(1.0) - walk_arc_pos(0.98))
        elif f <= 104:
            vel = walk_arc_pos(1.0) - walk_arc_pos(0.98)
        elif f <= 238:
            vel = trajectory_pos(min(238.0, f + 0.5)) - trajectory_pos(max(104.0, f - 0.5))
            if vel.length < 1e-6:
                vel = FWD_LAND.copy()
        else:
            vel = FWD_LAND.copy()

        horiz = hypot(vel.x, vel.y)
        yaw = atan2(vel.x, -vel.y)
        if prev_yaw is not None:
            while yaw - prev_yaw > math.pi: yaw -= 2 * math.pi
            while yaw - prev_yaw < -math.pi: yaw += 2 * math.pi
        prev_yaw = yaw

        if 104.0 < f < 238.0:
            raw_pitch = max(radians(-24), min(radians(14), -atan2(vel.z, max(horiz, 1e-4))))
            if f > 214.0:
                k_lvl = min(1.0, (f - 214.0) / 22.0)
                raw_pitch *= (1.0 - k_lvl * k_lvl * (3.0 - 2.0 * k_lvl))
            pitch = raw_pitch
        else:
            pitch = 0.0

        if f <= 108.0 or f >= 224.0:
            bank = 0.0
        elif f <= 128.0:
            b_t = (f - 108.0) / 20.0
            bank = radians(18.0) * (b_t * b_t * (3.0 - 2.0 * b_t))
        elif f <= 198.0:
            bank = radians(18.0)
        else:
            b_t = (f - 198.0) / 26.0
            bank = radians(18.0) * (1.0 - b_t * b_t * (3.0 - 2.0 * b_t))
        kin[f] = (p, (degrees(pitch), degrees(bank), degrees(yaw)))

    def reset_pose():
        for pb in arm.pose.bones:
            pb.location = (0, 0, 0); pb.rotation_euler = (0, 0, 0); pb.scale = (1, 1, 1)

    def key_bone(name, frame, rot_deg=None, loc=None, scale=None):
        pb = arm.pose.bones.get(name)
        if not pb:
            return
        if rot_deg is not None:
            pb.rotation_euler = tuple(radians(a) for a in rot_deg)
            pb.keyframe_insert(data_path="rotation_euler", frame=frame)
        if loc is not None:
            pb.location = loc
            pb.keyframe_insert(data_path="location", frame=frame)
        if scale is not None:
            pb.scale = scale
            pb.keyframe_insert(data_path="scale", frame=frame)

    def key_blink(frame, blink_val):
        for side in (".L", ".R"):
            key_bone(f"Eyelid_Upper{side}", frame, (-75.0 * blink_val, 0.0, 0.0))
            key_bone(f"Eyelid_Lower{side}", frame, (73.0 * blink_val, 0.0, 0.0))

    def key_neutral_wings(frame):
        for side in (".L", ".R"):
            for bn in ("Clavicle", "Wing_Upper", "Wing_Forearm", "Wing_Hand", "Wing_Tip",
                       "Feather_Sec_01", "Feather_Sec_02", "Feather_Pri_01", "Feather_Pri_02"):
                key_bone(f"{bn}{side}", frame, (0, 0, 0), loc=(0, 0, 0), scale=(1, 1, 1))

    def set_idle_pose(frame, t_sec, blink_val=0.0, use_coo=False):
        breath = sin(2 * math.pi * t_sec / 1.8)
        look_yaw = 16.0 * sin(2 * math.pi * t_sec / 3.0)
        look_tilt = 5.0 * sin(2 * math.pi * t_sec / 2.2)
        b_low, b_up, puff, h_lift = coo_beak_params(frame) if use_coo else (0.0, 0.0, 0.0, 0.0)
        key_neutral_wings(frame); key_blink(frame, blink_val)
        key_bone("Pelvis", frame, (1.2 * breath, 0, 0), loc=local_off(arm, "Pelvis", 0, 0, 0.004 * S * breath))
        key_bone("Spine", frame, (1.0 * breath, 0, 0))
        key_bone("Chest", frame, (1.2 * breath, 0, 0), scale=(1.0 + 0.015 * breath, 1.0, 1.0 + 0.015 * breath))
        key_bone("Neck_01", frame, (-2.0 * breath, 0.35 * look_yaw, 0))
        key_bone("Neck_02", frame, (1.0 * breath, 0.30 * look_yaw, 0), scale=(1.0 + puff, 1.0, 1.0 + puff))
        key_bone("Head", frame, (h_lift, 0.35 * look_yaw, look_tilt))
        key_bone("Beak_Upper", frame, (b_up, 0, 0))
        key_bone("Beak_Lower", frame, (-b_low, 0, 0))
        key_bone("Tail_Base", frame, (-1.5 * breath, 0, 0))
        key_bone("Tail_Feather.L", frame, (0, 0, 0)); key_bone("Tail_Feather.R", frame, (0, 0, 0))
        for side in (".L", ".R"):
            for bn in ("Thigh", "Shin", "Tarsus", "Foot"):
                key_bone(f"{bn}{side}", frame, (0, 0, 0))

    def set_walk_pose(frame, phase, walk_amp=1.0, blink_val=0.0, use_coo=True):
        l_sw = sin(phase) * walk_amp; r_sw = sin(phase + math.pi) * walk_amp
        l_lift = max(0.0, cos(phase)) * walk_amp; r_lift = max(0.0, cos(phase + math.pi)) * walk_amp
        bob = abs(sin(phase)) * walk_amp
        b_low, b_up, puff, h_lift = coo_beak_params(frame) if use_coo else (0.0, 0.0, 0.0, 0.0)
        key_neutral_wings(frame); key_blink(frame, blink_val)
        key_bone("Pelvis", frame, (-3 * bob, 3.5 * l_sw, 0), loc=local_off(arm, "Pelvis", 0, 0, 0.010 * S * bob))
        key_bone("Spine", frame, (0, -2 * l_sw, 0))
        key_bone("Chest", frame, (0, -2 * l_sw, 0), scale=(1.0, 1.0, 1.0))
        hb = sin(2 * phase) * walk_amp
        key_bone("Neck_01", frame, (-14 * hb, 0, 0))
        key_bone("Neck_02", frame, (8 * hb, 0, 0), scale=(1.0 + puff, 1.0, 1.0 + puff))
        key_bone("Head", frame, (6 * hb + h_lift, 0, 0))
        key_bone("Beak_Upper", frame, (b_up, 0, 0)); key_bone("Beak_Lower", frame, (-b_low, 0, 0))
        key_bone("Tail_Base", frame, (3 * bob, 0, 4 * l_sw))
        key_bone("Tail_Feather.L", frame, (0, 0, 0)); key_bone("Tail_Feather.R", frame, (0, 0, 0))
        for side, sw, lf in ((".L", l_sw, l_lift), (".R", r_sw, r_lift)):
            key_bone(f"Thigh{side}", frame, (22 * sw + 10 * lf, 0, 0))
            key_bone(f"Shin{side}", frame, (28 * lf, 0, 0))
            key_bone(f"Tarsus{side}", frame, (-12 * sw - 18 * lf, 0, 0))
            key_bone(f"Foot{side}", frame, (-18 * lf, 0, 0))

    def set_fast_flap_pose(frame, phase, power=1.0, pitch_blend=1.0, blink_val=0.0, from_crouch=False, flare=0.0, td_blend=0.0):
        up = sin(phase); vel = cos(phase)
        lag1 = sin(phase - 0.55); lag2 = sin(phase - 1.05); lag3 = sin(phase - 1.45)
        upstroke_tuck = max(0.0, vel)
        key_blink(frame, blink_val)
        p_eff = power * (1.0 + 0.16 * flare) * (1.0 - 0.35 * td_blend)
        fwd_brake = -18.0 * flare * (1.0 - 0.5 * td_blend)
        for side, s in ((".L", 1.0), (".R", -1.0)):
            key_bone(f"Clavicle{side}", frame, (12 * up * p_eff, 0, (4 - 6 * flare) * s), loc=(0, 0, 0), scale=(1, 1, 1))
            key_bone(f"Wing_Upper{side}", frame, (54 * up * p_eff + 14 * td_blend, -16 * vel * s * p_eff, (4 + 14 * upstroke_tuck + fwd_brake) * s), loc=(0, 0, 0), scale=(1, 1, 1))
            key_bone(f"Wing_Forearm{side}", frame, (32 * lag1 * p_eff, -10 * vel * s * p_eff, (-14 * upstroke_tuck + 4) * s), loc=(0, 0, 0), scale=(1, 1, 1))
            key_bone(f"Wing_Hand{side}", frame, (26 * lag2 * p_eff, 0, (16 * upstroke_tuck) * s), loc=(0, 0, 0), scale=(1, 1, 1))
            key_bone(f"Wing_Tip{side}", frame, (14 * lag3 * p_eff, 0, 0), loc=(0, 0, 0), scale=(1, 1, 1))
            for fname in ("Feather_Sec_01", "Feather_Sec_02", "Feather_Pri_01", "Feather_Pri_02"):
                key_bone(f"{fname}{side}", frame, (0, 0, 0), loc=(0, 0, 0), scale=(1, 1, 1))
        b = pitch_blend
        if from_crouch:
            pelv_rx = -21.0 * (1.0 - b) + (-30.0) * b
            pelv_dz = (-0.020 * (1.0 - b) + (-0.022 * up * p_eff) * b) * S
            th_rx = 18.0 * (1.0 - b) + (-28.0) * b
            sh_rx = 22.0 * (1.0 - b) + (-10.0) * b
            ta_rx = 14.0 * (1.0 - b) + (-18.0) * b
            ft_rx = -14.0 * (1.0 - b) + (-35.0) * b
        else:
            pelv_rx = -30.0 * b; pelv_dz = -0.022 * S * up * p_eff * b
            th_rx, sh_rx, ta_rx, ft_rx = -28.0 * b, -10.0 * b, -18.0 * b, -35.0 * b
        spine_rx, chest_rx = -6.0 * b, -4.0 * b
        n1_rx, n2_rx, hd_rx = 14.0 * b, 12.0 * b, 10.0 * b
        tail_rx, tail_fan = 10.0 * b + 5.0 * up * p_eff, (10.0 + 5.0 * up) * b

        if flare > 0.0:
            pelv_rx = pelv_rx * (1.0 - flare) + 6.0 * flare
            pelv_dz = pelv_dz * (1.0 - flare) + (-0.012 * S * up) * flare
            spine_rx = spine_rx * (1.0 - flare) + 2.0 * flare
            chest_rx = chest_rx * (1.0 - flare) + 2.0 * flare
            n1_rx = n1_rx * (1.0 - flare) + (-6.0) * flare
            n2_rx = n2_rx * (1.0 - flare) + 2.0 * flare
            hd_rx = hd_rx * (1.0 - flare) + 4.0 * flare
            th_rx = th_rx * (1.0 - flare) + 26.0 * flare
            sh_rx = sh_rx * (1.0 - flare) + 12.0 * flare
            ta_rx = ta_rx * (1.0 - flare) + (-10.0) * flare
            ft_rx = ft_rx * (1.0 - flare) + 8.0 * flare
            tail_rx = tail_rx * (1.0 - flare) + (-16.0) * flare
            tail_fan = tail_fan * (1.0 - flare) + 26.0 * flare

        if td_blend > 0.0:
            pelv_rx = pelv_rx * (1.0 - td_blend) + (-8.0) * td_blend
            pelv_dz = pelv_dz * (1.0 - td_blend) + (-0.012 * S) * td_blend
            spine_rx *= (1.0 - td_blend); chest_rx *= (1.0 - td_blend)
            n1_rx = n1_rx * (1.0 - td_blend) + (-4.0) * td_blend
            n2_rx = n2_rx * (1.0 - td_blend) + 2.0 * td_blend
            hd_rx = hd_rx * (1.0 - td_blend) + 2.0 * td_blend
            th_rx = th_rx * (1.0 - td_blend) + 15.0 * td_blend
            sh_rx = sh_rx * (1.0 - td_blend) + 20.0 * td_blend
            ta_rx = ta_rx * (1.0 - td_blend) + 12.0 * td_blend
            ft_rx = ft_rx * (1.0 - td_blend) + (-12.0) * td_blend
            tail_rx = tail_rx * (1.0 - td_blend) + 2.0 * td_blend
            tail_fan *= (1.0 - td_blend)

        key_bone("Pelvis", frame, (pelv_rx, 0, 0), loc=local_off(arm, "Pelvis", 0, 0, pelv_dz))
        key_bone("Spine", frame, (spine_rx, 0, 0))
        key_bone("Chest", frame, (chest_rx, 0, 0), scale=(1, 1, 1))
        key_bone("Neck_01", frame, (n1_rx, 0, 0))
        key_bone("Neck_02", frame, (n2_rx, 0, 0), scale=(1, 1, 1))
        key_bone("Head", frame, (hd_rx, 0, 0))
        key_bone("Beak_Upper", frame, (0, 0, 0)); key_bone("Beak_Lower", frame, (0, 0, 0))
        for side in (".L", ".R"):
            key_bone(f"Thigh{side}", frame, (th_rx, 0, 0))
            key_bone(f"Shin{side}", frame, (sh_rx, 0, 0))
            key_bone(f"Tarsus{side}", frame, (ta_rx, 0, 0))
            key_bone(f"Foot{side}", frame, (ft_rx, 0, 0))
        key_bone("Tail_Base", frame, (tail_rx, 0, 0))
        key_bone("Tail_Feather.L", frame, (0, 0, tail_fan)); key_bone("Tail_Feather.R", frame, (0, 0, -tail_fan))

    def set_eat_pose(frame, dip=0.0, yaw=0.0, head_roll=0.0, head_nod=0.0, beak_open=0.0, blink_val=0.0):
        key_neutral_wings(frame); key_blink(frame, blink_val)
        d = max(0.0, min(1.0, dip))
        key_bone("Pelvis", frame, (peck_cfg["pelv_rx"] * d, 0.0, 0.0),
                 loc=local_off(arm, "Pelvis", 0.0, peck_cfg["pelv_dy"] * d, peck_cfg["pelv_dz"] * d))
        key_bone("Spine", frame, (peck_cfg["sp_rx"] * d, 0.0, 0.0))
        key_bone("Chest", frame, (peck_cfg["ch_rx"] * d, 0.0, 0.0), scale=(1.0, 1.0, 1.0))
        key_bone("Neck_01", frame, (peck_cfg["n1_rx"] * d + 0.35 * head_nod, 0.40 * yaw, 0.0))
        key_bone("Neck_02", frame, (peck_cfg["n2_rx"] * d + 0.35 * head_nod, 0.30 * yaw, 0.0), scale=(1.0, 1.0, 1.0))
        key_bone("Head", frame, (peck_cfg["hd_rx"] * d + 0.55 * head_nod, 0.30 * yaw, head_roll))
        key_bone("Beak_Upper", frame, (7.0 * beak_open, 0.0, 0.0))
        key_bone("Beak_Lower", frame, (-15.0 * beak_open, 0.0, 0.0))
        key_bone("Tail_Base", frame, (10.0 * d, 0.0, 0.0))
        key_bone("Tail_Feather.L", frame, (0.0, 0.0, 0.0)); key_bone("Tail_Feather.R", frame, (0.0, 0.0, 0.0))
        for side in (".L", ".R"):
            key_bone(f"Thigh{side}", frame, (peck_cfg["th_rx"] * d, 0.0, 0.0))
            key_bone(f"Shin{side}", frame, (peck_cfg["sh_rx"] * d, 0.0, 0.0))
            key_bone(f"Tarsus{side}", frame, (peck_cfg["ta_rx"] * d, 0.0, 0.0))
            key_bone(f"Foot{side}", frame, (peck_cfg["ft_rx"] * d, 0.0, 0.0))

    def eval_eat_sequence(local_f):
        def sm(x):
            x = max(0.0, min(1.0, x))
            return x * x * (3.0 - 2.0 * x)
        def ik(t, knots):
            if t <= knots[0][0]:
                return knots[0][1]
            for i in range(len(knots) - 1):
                t0, v0 = knots[i]; t1, v1 = knots[i + 1]
                if t0 <= t <= t1:
                    return v0 + (v1 - v0) * sm((t - t0) / max(t1 - t0, 1e-6))
            return knots[-1][1]
        dip = ik(local_f, [(0,0.0),(10,0.22),(17,0.35),(21,0.55),(25,1.00),(26,1.00),(31,0.50),(37,0.56),(41,1.00),(42,1.00),(47,0.48),(53,0.56),(57,1.00),(58,1.00),(65,0.35),(73,0.0),(93,0.0)])
        yaw = ik(local_f, [(0,0.0),(9,10.0),(17,0.0),(29,0.0),(36,-16.0),(45,-16.0),(52,18.0),(61,18.0),(72,4.0),(86,0.0),(93,0.0)])
        hr = ik(local_f, [(0,0.0),(8,14.0),(15,0.0),(32,-7.0),(37,0.0),(48,8.0),(53,0.0),(74,-5.0),(88,0.0),(93,0.0)])
        hn = ik(local_f, [(0,0.0),(66,0.0),(72,11.0),(76,2.0),(80,7.0),(86,0.0),(93,0.0)])
        bo = ik(local_f, [(0,0.0),(21,0.0),(23.5,0.72),(25,0.05),(28,0.30),(31,0.0),(37,0.0),(39.5,0.72),(41,0.05),(44,0.28),(47,0.0),(53,0.0),(55.5,0.78),(57,0.05),(64,0.0),(67,0.55),(70,0.08),(73,0.62),(76,0.05),(79,0.40),(82,0.0),(93,0.0)])
        return (dip, yaw, hr, hn, bo)

    arm.animation_data_create()

    # Action 1: Bird_Idle (72f)
    idle_act = bpy.data.actions.new("Bird_Idle"); idle_act.use_fake_user = True
    arm.animation_data.action = idle_act; reset_pose()
    for f in range(1, 73):
        set_idle_pose(f, (f - 1) / 24.0, blink_val=eval_blink(float(f), [18.0, 54.0]), use_coo=False)
        key_bone("Root", f, (0, 0, 0), loc=(0, 0, 0))

    # Action 2: Bird_Walk (24f)
    walk_act = bpy.data.actions.new("Bird_Walk"); walk_act.use_fake_user = True
    arm.animation_data.action = walk_act; reset_pose()
    for f in range(1, 25):
        set_walk_pose(float(f), 2 * math.pi * (f - 1) / 24.0, walk_amp=1.0, blink_val=eval_blink(float(f), [12.0]), use_coo=False)
        key_bone("Root", f, (0, 0, 0), loc=(0, 0, 0))

    # Action 3: Bird_Fly (6f fast loop)
    fly_act = bpy.data.actions.new("Bird_Fly"); fly_act.use_fake_user = True
    arm.animation_data.action = fly_act; reset_pose()
    for i in range(13):
        ff = 1.0 + 0.5 * i
        set_fast_flap_pose(ff, 2.0 * math.pi * (ff - 1.0) / 3.0, power=1.0, pitch_blend=1.0, blink_val=0.0)
        key_bone("Root", ff, (0, 0, 0), loc=(0, 0, 0))

    # Action 4: Bird_Land (48f)
    land_act = bpy.data.actions.new("Bird_Land"); land_act.use_fake_user = True
    arm.animation_data.action = land_act; reset_pose()
    for i in range(65):
        ff = 1.0 + 0.5 * i
        fl_t = max(0.0, min(1.0, (ff - 7.0) / 20.0)); fl_sm = fl_t * fl_t * (3.0 - 2.0 * fl_t)
        td_t = max(0.0, min(1.0, (ff - 28.0) / 5.0)); td_sm = td_t * td_t * (3.0 - 2.0 * td_t)
        set_fast_flap_pose(ff, 2.0 * math.pi * (ff - 1.0) / 2.8, power=1.0, pitch_blend=1.0, flare=fl_sm, td_blend=td_sm)
        key_bone("Root", ff, (0, 0, 0), loc=(0, 0, 0))
    for f in range(34, 49):
        u_rec = min(1.0, (f - 33.0) / 10.0); rec = u_rec * u_rec * (3.0 - 2.0 * u_rec)
        set_idle_pose(f, (f - 34) / 24.0, blink_val=eval_blink(float(f), [43.0]), use_coo=False)
        if rec < 1.0:
            key_bone("Pelvis", f, (-8.0 * (1.0 - rec), 0, 0), loc=local_off(arm, "Pelvis", 0, 0, -0.012 * S * (1.0 - rec)))
            for side in (".L", ".R"):
                key_bone(f"Thigh{side}", f, (15.0 * (1.0 - rec), 0, 0))
                key_bone(f"Shin{side}", f, (20.0 * (1.0 - rec), 0, 0))
                key_bone(f"Tarsus{side}", f, (12.0 * (1.0 - rec), 0, 0))
                key_bone(f"Foot{side}", f, (-12.0 * (1.0 - rec), 0, 0))
        key_bone("Root", f, (0, 0, 0), loc=(0, 0, 0))

    # Action 5: Bird_Eat (96f)
    eat_act = bpy.data.actions.new("Bird_Eat"); eat_act.use_fake_user = True
    arm.animation_data.action = eat_act; reset_pose()
    for f in range(1, 97):
        dip, yw, hr, hn, bo = eval_eat_sequence(float(f - 1))
        set_eat_pose(f, dip=dip, yaw=yw, head_roll=hr, head_nod=hn, beak_open=bo, blink_val=eval_blink(float(f), [12.0, 82.0]))
        key_bone("Root", f, (0, 0, 0), loc=(0, 0, 0))

    # Action 6: Bird_Walk_And_Fly (396f full showcase)
    combo_act = bpy.data.actions.new("Bird_Walk_And_Fly"); combo_act.use_fake_user = True
    arm.animation_data.action = combo_act; reset_pose()
    for f in range(1, 27):
        set_idle_pose(f, (f - 1) / 24.0, blink_val=eval_blink(float(f), DEMO_BLINKS), use_coo=True)
        p, rdeg = kin[float(f)]; key_bone("Root", f, rdeg, loc=(p.x, p.y, p.z))
    for f in range(27, 97):
        wamp = min(1.0, (f - 26.0) / 8.0) * min(1.0, (97.0 - f) / 6.0)
        set_walk_pose(float(f), 2 * math.pi * (f - 27.0) / 20.0, walk_amp=wamp, blink_val=eval_blink(float(f), DEMO_BLINKS), use_coo=True)
        p, rdeg = kin[float(f)]; key_bone("Root", f, rdeg, loc=(p.x, p.y, p.z))
    for f in range(97, 104):
        t = min(1.0, (f - 96.0) / 6.0)
        set_walk_pose(float(f), 0.0, walk_amp=0.0, blink_val=eval_blink(float(f), DEMO_BLINKS), use_coo=True)
        key_bone("Pelvis", f, (-3 - 18 * t, 0, 0), loc=local_off(arm, "Pelvis", 0, 0, -0.020 * S * t))
        for side in (".L", ".R"):
            key_bone(f"Thigh{side}", f, (18 * t, 0, 0)); key_bone(f"Shin{side}", f, (22 * t, 0, 0))
            key_bone(f"Tarsus{side}", f, (14 * t, 0, 0)); key_bone(f"Foot{side}", f, (-14 * t, 0, 0))
        p, rdeg = kin[float(f)]; key_bone("Root", f, rdeg, loc=(p.x, p.y, p.z))

    f = 104.0
    while f <= 238.01:
        blend = min(1.0, max(0.0, (f - 103.0) / 10.0))
        fl_t = max(0.0, min(1.0, (f - 212.0) / 20.0)); fl_sm = fl_t * fl_t * (3.0 - 2.0 * fl_t)
        td_t = max(0.0, min(1.0, (f - 233.0) / 5.0)); td_sm = td_t * td_t * (3.0 - 2.0 * td_t)
        ph, power = eval_wing_phase_and_power(f)
        set_fast_flap_pose(f, ph, power=power, pitch_blend=blend, blink_val=eval_blink(f, DEMO_BLINKS), from_crouch=True, flare=fl_sm, td_blend=td_sm)
        p, rdeg = kin[round(f * 2.0) / 2.0]; key_bone("Root", f, rdeg, loc=(p.x, p.y, p.z))
        f += 0.5

    for f in range(239, 271):
        c_t = max(0.0, min(1.0, (f - 239.0) / 7.0)); cush = 1.0 - (c_t * c_t * (3.0 - 2.0 * c_t))
        wamp = min(1.0, max(0.0, (f - 241.0) / 5.0)) * min(1.0, max(0.0, (271.0 - f) / 8.0)) * 0.80
        set_walk_pose(float(f), 2.0 * math.pi * (f - 241.0) / 15.0, walk_amp=wamp, blink_val=eval_blink(float(f), DEMO_BLINKS), use_coo=False)
        if cush > 1e-4:
            cur_rx = degrees(arm.pose.bones["Pelvis"].rotation_euler.x)
            key_bone("Pelvis", f, (cur_rx * (1.0 - cush) + (-8.0) * cush, 0, 0), loc=local_off(arm, "Pelvis", 0, 0, -0.012 * S * cush))
            for side in (".L", ".R"):
                key_bone(f"Thigh{side}", f, (degrees(arm.pose.bones[f"Thigh{side}"].rotation_euler.x) * (1.0 - cush) + 15.0 * cush, 0, 0))
                key_bone(f"Shin{side}", f, (degrees(arm.pose.bones[f"Shin{side}"].rotation_euler.x) * (1.0 - cush) + 20.0 * cush, 0, 0))
                key_bone(f"Tarsus{side}", f, (degrees(arm.pose.bones[f"Tarsus{side}"].rotation_euler.x) * (1.0 - cush) + 12.0 * cush, 0, 0))
                key_bone(f"Foot{side}", f, (degrees(arm.pose.bones[f"Foot{side}"].rotation_euler.x) * (1.0 - cush) + (-12.0) * cush, 0, 0))
        p, rdeg = kin[float(f)]; key_bone("Root", f, rdeg, loc=(p.x, p.y, p.z))

    for f in range(271, 365):
        dip, yw, hr, hn, bo = eval_eat_sequence(float(f - 271))
        set_eat_pose(f, dip=dip, yaw=yw, head_roll=hr, head_nod=hn, beak_open=bo, blink_val=eval_blink(float(f), DEMO_BLINKS))
        p, rdeg = kin[float(f)]; key_bone("Root", f, rdeg, loc=(p.x, p.y, p.z))

    for f in range(365, DEMO_END_FRAME + 1):
        set_idle_pose(f, (f - 365) / 24.0, blink_val=eval_blink(float(f), DEMO_BLINKS), use_coo=True)
        p, rdeg = kin[float(f)]; key_bone("Root", f, rdeg, loc=(p.x, p.y, p.z))

    # Optional user-supplied custom animations plugin hook
    if custom_anim_script and custom_anim_script.is_file():
        spec = importlib.util.spec_from_file_location("bird_custom_anims", str(custom_anim_script))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        if hasattr(mod, "build_custom_actions"):
            print(f"Running custom animation hook: {custom_anim_script}")
            mod.build_custom_actions(arm, {
                "key_bone": key_bone, "key_blink": key_blink, "key_neutral_wings": key_neutral_wings,
                "reset_pose": reset_pose, "local_off": lambda b, x, y, z: local_off(arm, b, x, y, z),
                "landmarks": lm, "peck_cfg": peck_cfg, "eval_blink": eval_blink,
            })

    return trajectory_pos, P_LAND, FWD_LAND


# ---------------------------------------------------------------------------
# 4. Zero-Unweighted Binding + Rigid Cranium + Surgical Beak Split + Mouth
# ---------------------------------------------------------------------------
def fix_unweighted_vertices(obj, arm):
    me = obj.data
    unw_indices = [v.index for v in me.vertices if sum(g.weight for g in v.groups) < 0.01]
    if not unw_indices:
        print(f"  [{obj.name}] 0 unweighted vertices (100% bound!)")
        return

    deform_bones = [b for b in arm.data.bones if b.use_deform]
    heads = np.array([b.head_local[:] for b in deform_bones], dtype=np.float32)
    tails = np.array([b.tail_local[:] for b in deform_bones], dtype=np.float32)
    segs = tails - heads
    seg_len2 = np.maximum(np.sum(segs * segs, axis=1), 1e-10)

    pts = get_mesh_coords(obj)[unw_indices]
    best_bone_idx = np.empty(len(unw_indices), dtype=np.int32)
    batch = 50000
    for s0 in range(0, len(unw_indices), batch):
        p = pts[s0:s0 + batch]
        diff = p[:, None, :] - heads[None, :, :]
        t = np.clip(np.sum(diff * segs[None, :, :], axis=2) / seg_len2[None, :], 0.0, 1.0)
        proj = heads[None, :, :] + t[:, :, None] * segs[None, :, :]
        d2 = np.sum((p[:, None, :] - proj) ** 2, axis=2)
        best_bone_idx[s0:s0 + batch] = np.argmin(d2, axis=1)

    unw_arr = np.array(unw_indices, dtype=np.int32)
    summary = {}
    for bi, b in enumerate(deform_bones):
        mask = best_bone_idx == bi
        if np.any(mask):
            idxs = unw_arr[mask].tolist()
            vg = obj.vertex_groups.get(b.name) or obj.vertex_groups.new(name=b.name)
            vg.add(idxs, 1.0, 'REPLACE')
            summary[b.name] = len(idxs)
    rem = sum(1 for v in me.vertices if sum(g.weight for g in v.groups) < 0.01)
    assert rem == 0, f"{obj.name} still has {rem} unweighted vertices!"
    print(f"  [{obj.name}] Fixed {len(unw_indices)} unweighted vertices -> {summary} (0 remaining!)")


def split_beak_and_lock_cranium(bird, lm: dict):
    S = lm["scale"]
    by = lm["beak_tip_y"]
    bz = lm["beak_tip_z"]
    base_y = by + 0.049 * S

    def z_seam(y):
        dy = (y - base_y) / S
        return bz + (0.0158 + 0.36 * dy - 1.2 * dy * dy) * S

    mesh = bird.data
    bm = bmesh.new()
    bm.from_mesh(mesh)
    bm.faces.ensure_lookup_table(); bm.edges.ensure_lookup_table(); bm.verts.ensure_lookup_table()

    lower_faces, upper_faces = set(), set()
    for f in bm.faces:
        c = f.calc_center_median()
        if c.y < base_y + 0.001 * S and abs(c.x) < 0.022 * S and (bz - 0.018 * S) < c.z < (bz + 0.041 * S):
            if c.z < z_seam(c.y):
                lower_faces.add(f)
            else:
                upper_faces.add(f)

    seam_edges = [
        e for e in bm.edges
        if len(e.link_faces) == 2 and (
            (e.link_faces[0] in lower_faces and e.link_faces[1] in upper_faces) or
            (e.link_faces[1] in lower_faces and e.link_faces[0] in upper_faces)
        )
    ]
    if seam_edges:
        bmesh.ops.split_edges(bm, edges=seam_edges)

    part_layer = bm.verts.layers.int.get("beak_part") or bm.verts.layers.int.new("beak_part")
    for v in bm.verts:
        v[part_layer] = 0
    for f in upper_faces:
        if f.is_valid:
            for v in f.verts:
                v[part_layer] = 1
    for f in lower_faces:
        if f.is_valid:
            for v in f.verts:
                v[part_layer] = 2

    bm.to_mesh(mesh); bm.free(); mesh.update()

    part_vals = np.zeros(len(mesh.vertices), dtype=np.int32)
    mesh.attributes["beak_part"].data.foreach_get("value", part_vals)
    all_cos = get_mesh_coords(bird)

    vg_h = bird.vertex_groups["Head"]
    vg_u = bird.vertex_groups["Beak_Upper"]
    vg_l = bird.vertex_groups["Beak_Lower"]

    # Rigid cranium lock above Z=0.892*H with C1 blend across upper neck [0.837*H, 0.892*H]
    z_pure = 0.892 * lm["height"]
    z_blend = 0.837 * lm["height"]
    pure_head = np.nonzero((all_cos[:, 2] >= z_pure) & (part_vals == 0))[0].tolist()
    if pure_head:
        for vg in bird.vertex_groups:
            vg.remove(pure_head)
        vg_h.add(pure_head, 1.0, 'REPLACE')

    vgs_by_idx = {vg.index: vg for vg in bird.vertex_groups}
    neck_blend = np.nonzero((all_cos[:, 2] > z_blend) & (all_cos[:, 2] < z_pure) & (part_vals == 0))[0]
    for idx in neck_blend.tolist():
        v = mesh.vertices[idx]
        tz = max(0.0, min(1.0, (v.co.z - z_blend) / max(z_pure - z_blend, 1e-6)))
        sm = tz * tz * (3.0 - 2.0 * tz)
        existing = [(g.group, g.weight) for g in v.groups]
        tot = sum(w for _, w in existing)
        if tot > 1e-6:
            h_w = sm
            for gi, w in existing:
                nw = (w / tot) * (1.0 - sm)
                if gi == vg_h.index:
                    h_w += nw
                else:
                    vgs_by_idx[gi].add([idx], nw, 'REPLACE')
            vg_h.add([idx], h_w, 'REPLACE')
        else:
            vg_h.add([idx], 1.0, 'REPLACE')

    beak_v = np.nonzero(
        (part_vals > 0) | ((all_cos[:, 1] < base_y + 0.013 * S) & (all_cos[:, 2] > bz - 0.018 * S) & (all_cos[:, 2] < bz + 0.045 * S) & (np.abs(all_cos[:, 0]) < 0.028 * S))
    )[0].tolist()
    for vg in bird.vertex_groups:
        vg.remove(beak_v)

    for idx in beak_v:
        co = mesh.vertices[idx].co
        p = int(part_vals[idx])
        if p == 2:
            t = max(0.0, min(1.0, (base_y + 0.004 * S - co.y) / (0.010 * S)))
            vg_l.add([idx], t, 'REPLACE')
            if 1.0 - t > 1e-4:
                vg_h.add([idx], 1.0 - t, 'REPLACE')
        elif p == 1:
            t = max(0.0, min(1.0, (base_y - 0.001 * S - co.y) / (0.014 * S)))
            t *= max(0.0, min(1.0, (bz + 0.035 * S - co.z) / (0.014 * S)))
            if t > 1e-4:
                vg_u.add([idx], t, 'REPLACE')
            if 1.0 - t > 1e-4:
                vg_h.add([idx], 1.0 - t, 'REPLACE')
        else:
            if co.y < base_y + 0.013 * S and co.z < z_seam(co.y):
                t = max(0.0, min(1.0, (base_y + 0.013 * S - co.y) / (0.014 * S))) * 0.5
                vg_l.add([idx], t, 'REPLACE'); vg_h.add([idx], 1.0 - t, 'REPLACE')
            else:
                vg_h.add([idx], 1.0, 'REPLACE')


def add_shared_inner_mouth(arm, lm: dict):
    S = lm["scale"]
    by = lm["beak_tip_y"]
    bz = lm["beak_tip_z"]

    def make_mat(name, col, rough):
        m = bpy.data.materials.new(name); m.use_nodes = True
        b = m.node_tree.nodes["Principled BSDF"]
        b.inputs["Base Color"].default_value = col
        b.inputs["Roughness"].default_value = rough
        return m

    mouth_mat = make_mat("InnerMouth_Mat", (0.12, 0.035, 0.045, 1.0), 0.50)
    beak_dark_mat = make_mat("BeakInnerShell_Mat", (0.14, 0.13, 0.15, 1.0), 0.55)
    tongue_mat = make_mat("Tongue_Mat", (0.45, 0.16, 0.19, 1.0), 0.35)

    prev_pos = arm.data.pose_position
    arm.data.pose_position = 'REST'
    bpy.context.view_layer.update()

    def attach(obj, bone_name):
        b = arm.data.bones[bone_name]
        bm = arm.matrix_world @ b.matrix_local.copy()
        bm.translation = arm.matrix_world @ b.tail_local
        obj.parent = arm; obj.parent_type = 'BONE'; obj.parent_bone = bone_name
        obj.matrix_parent_inverse = bm.inverted()

    bpy.ops.mesh.primitive_uv_sphere_add(segments=16, ring_count=12, radius=1.0, location=(0.0, by + 0.056 * S, bz + 0.0163 * S))
    inner = bpy.context.active_object; inner.name = "Beak_InnerMouth"
    inner.scale = (0.0110 * S, 0.0125 * S, 0.0090 * S)
    bpy.ops.object.transform_apply(scale=True)
    inner.data.materials.append(mouth_mat)
    attach(inner, "Head")

    def add_taper(name, p_base, p_tip, rx, rz, tip_sc, bone_name, mat):
        vec = Vector(p_tip) - Vector(p_base)
        mid = (Vector(p_base) + Vector(p_tip)) * 0.5
        bpy.ops.mesh.primitive_cone_add(vertices=18, radius1=1.0, radius2=tip_sc, depth=1.0, location=(0, 0, 0))
        obj = bpy.context.active_object; obj.name = name
        obj.scale = (rx * S, rz * S, vec.length)
        bpy.ops.object.transform_apply(scale=True)
        obj.rotation_mode = 'QUATERNION'
        obj.rotation_quaternion = Vector((0, 0, 1)).rotation_difference(vec.normalized())
        obj.location = mid
        bpy.ops.object.transform_apply(rotation=True)
        obj.data.materials.append(mat)
        attach(obj, bone_name)

    add_taper("Beak_Palate", (0.0, by + 0.050 * S, bz + 0.0173 * S), (0.0, by + 0.012 * S, bz + 0.0033 * S), 0.0068, 0.0032, 0.14, "Beak_Upper", beak_dark_mat)
    add_taper("Beak_LowerInner", (0.0, by + 0.050 * S, bz + 0.0113 * S), (0.0, by + 0.012 * S, bz - 0.0017 * S), 0.0056, 0.0022, 0.14, "Beak_Lower", beak_dark_mat)
    add_taper("Beak_Tongue", (0.0, by + 0.050 * S, bz + 0.0123 * S), (0.0, by + 0.022 * S, bz + 0.0023 * S), 0.0038, 0.0020, 0.25, "Beak_Lower", tongue_mat)

    arm.data.pose_position = prev_pos
    bpy.context.view_layer.update()


# ---------------------------------------------------------------------------
# 5. Stage Scene (Sky, Plaza, Crumbs, Sun, Camera, Swap Keys, Optional Audio)
# ---------------------------------------------------------------------------
def stage_scene(arm, bird_idle, bird_fly, lm, trajectory_pos, p_land, fwd_land, coo_audio: Path | None, flap_audio: Path | None):
    scene = bpy.context.scene
    S = lm["scale"]

    for obj in (bird_idle, bird_fly):
        for mat in obj.data.materials:
            if mat and mat.use_nodes:
                for n in mat.node_tree.nodes:
                    if n.type == 'TEX_IMAGE' and n.image and n.outputs["Color"].is_linked:
                        mat.node_tree.nodes.active = n
                        break

    # Seamless visibility swaps: 1..103 Idle -> 104..238 Fly -> 239..396 Idle
    for prop in ("hide_viewport", "hide_render"):
        setattr(bird_idle, prop, False); bird_idle.keyframe_insert(data_path=prop, frame=1)
        setattr(bird_idle, prop, False); bird_idle.keyframe_insert(data_path=prop, frame=103)
        setattr(bird_idle, prop, True);  bird_idle.keyframe_insert(data_path=prop, frame=104)
        setattr(bird_idle, prop, True);  bird_idle.keyframe_insert(data_path=prop, frame=238)
        setattr(bird_idle, prop, False); bird_idle.keyframe_insert(data_path=prop, frame=239)

        setattr(bird_fly, prop, True);   bird_fly.keyframe_insert(data_path=prop, frame=1)
        setattr(bird_fly, prop, True);   bird_fly.keyframe_insert(data_path=prop, frame=103)
        setattr(bird_fly, prop, False);  bird_fly.keyframe_insert(data_path=prop, frame=104)
        setattr(bird_fly, prop, False);  bird_fly.keyframe_insert(data_path=prop, frame=238)
        setattr(bird_fly, prop, True);   bird_fly.keyframe_insert(data_path=prop, frame=239)

    # Daylight sky
    world = scene.world or bpy.data.worlds.new("World")
    scene.world = world; world.use_nodes = True
    wn, wl = world.node_tree.nodes, world.node_tree.links; wn.clear()
    w_out = wn.new("ShaderNodeOutputWorld")
    w_bg = wn.new("ShaderNodeBackground"); w_bg.inputs["Strength"].default_value = 0.90
    w_grad = wn.new("ShaderNodeValToRGB")
    w_grad.color_ramp.elements[0].position = 0.0; w_grad.color_ramp.elements[0].color = (0.76, 0.86, 0.96, 1.0)
    w_grad.color_ramp.elements[1].position = 0.55; w_grad.color_ramp.elements[1].color = (0.32, 0.56, 0.88, 1.0)
    w_sep = wn.new("ShaderNodeSeparateXYZ"); w_tex = wn.new("ShaderNodeTexCoord")
    wl.new(w_tex.outputs["Generated"], w_sep.inputs["Vector"])
    wl.new(w_sep.outputs["Z"], w_grad.inputs["Fac"])
    wl.new(w_grad.outputs["Color"], w_bg.inputs["Color"])
    wl.new(w_bg.outputs["Background"], w_out.inputs["Surface"])

    # Plaza ground
    bpy.ops.mesh.primitive_plane_add(size=40.0 * S, location=(1.5 * S, 0.5 * S, 0.0))
    ground = bpy.context.active_object; ground.name = "Demo_Ground"
    gmat = bpy.data.materials.new("Plaza_Mat"); gmat.use_nodes = True
    gn, gl = gmat.node_tree.nodes, gmat.node_tree.links; gn.clear()
    g_out = gn.new("ShaderNodeOutputMaterial"); g_bsdf = gn.new("ShaderNodeBsdfPrincipled")
    g_bsdf.inputs["Roughness"].default_value = 0.85
    g_chk = gn.new("ShaderNodeTexChecker"); g_chk.inputs["Scale"].default_value = 32.0
    g_chk.inputs["Color1"].default_value = (0.64, 0.63, 0.60, 1.0)
    g_chk.inputs["Color2"].default_value = (0.48, 0.47, 0.44, 1.0)
    g_tc = gn.new("ShaderNodeTexCoord")
    gl.new(g_tc.outputs["Object"], g_chk.inputs["Vector"])
    gl.new(g_chk.outputs["Color"], g_bsdf.inputs["Base Color"])
    gl.new(g_bsdf.outputs["BSDF"], g_out.inputs["Surface"])
    ground.data.materials.append(gmat)

    # Golden bread crumbs & seeds directly under Peck #1, #2, #3!
    crumb_mat = bpy.data.materials.new("BreadCrumb_Mat"); crumb_mat.use_nodes = True
    cn, cl = crumb_mat.node_tree.nodes, crumb_mat.node_tree.links
    cn["Principled BSDF"].inputs["Base Color"].default_value = (0.58, 0.36, 0.14, 1.0)
    cn["Principled BSDF"].inputs["Roughness"].default_value = 0.88
    c_noise = cn.new("ShaderNodeTexNoise"); c_noise.inputs["Scale"].default_value = 90.0
    c_bump = cn.new("ShaderNodeBump"); c_bump.inputs["Strength"].default_value = 0.35; c_bump.inputs["Distance"].default_value = 0.002 * S
    cl.new(c_noise.outputs["Fac"], c_bump.inputs["Height"]); cl.new(c_bump.outputs["Normal"], cn["Principled BSDF"].inputs["Normal"])

    seed_mat = bpy.data.materials.new("BirdSeed_Mat"); seed_mat.use_nodes = True
    seed_mat.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (0.34, 0.24, 0.11, 1.0)
    seed_mat.node_tree.nodes["Principled BSDF"].inputs["Roughness"].default_value = 0.72

    def make_crumb(name, pos_xy, radius, mat, vanish_frame=None, seed=0):
        bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=2, radius=1.0, location=(pos_xy[0], pos_xy[1], radius * 0.58))
        c_obj = bpy.context.active_object; c_obj.name = name
        rng = np.random.default_rng(seed)
        for v in c_obj.data.vertices:
            v.co.x *= radius * (0.95 + 0.35 * rng.random())
            v.co.y *= radius * (0.85 + 0.35 * rng.random())
            v.co.z *= radius * (0.52 + 0.24 * rng.random())
        c_obj.data.materials.append(mat)
        if vanish_frame is not None:
            for prop in ("hide_viewport", "hide_render"):
                setattr(c_obj, prop, False); c_obj.keyframe_insert(data_path=prop, frame=1)
                setattr(c_obj, prop, False); c_obj.keyframe_insert(data_path=prop, frame=vanish_frame - 1)
                setattr(c_obj, prop, True);  c_obj.keyframe_insert(data_path=prop, frame=vanish_frame)
        return c_obj

    prev_f = scene.frame_current
    peck_targets = []
    for pf in (296, 312, 328):
        scene.frame_set(pf)
        bt_w = arm.matrix_world @ arm.pose.bones["Beak_Upper"].tail
        peck_targets.append((bt_w.x, bt_w.y, pf))
    scene.frame_set(prev_f)

    for idx_c, (cx, cy, pf) in enumerate(peck_targets):
        make_crumb(f"Bird_Crumb_Eat_{idx_c + 1}", (cx, cy), (0.0115 + 0.0015 * (idx_c % 2)) * S, crumb_mat, vanish_frame=pf + 1, seed=101 + idx_c)
    c_mid = Vector((peck_targets[0][0], peck_targets[0][1], 0.0))
    right_l = fwd_land.cross(Vector((0.0, 0.0, 1.0))).normalized()
    for idx_e, (dfwd, drt, rad, mat_e) in enumerate([
        (0.055, 0.045, 0.0085, crumb_mat), (-0.040, 0.065, 0.0065, seed_mat),
        (0.080, -0.025, 0.0075, crumb_mat), (-0.055, -0.040, 0.0060, seed_mat),
        (0.025, 0.085, 0.0090, crumb_mat), (-0.015, -0.075, 0.0070, seed_mat),
    ]):
        ep = c_mid + fwd_land * (dfwd * S) + right_l * (drt * S)
        make_crumb(f"Bird_Crumb_Scatter_{idx_e + 1}", (ep.x, ep.y), rad * S, mat_e, vanish_frame=None, seed=201 + idx_e)

    # Sun key light
    sun_data = bpy.data.lights.new("Sun_Key", type='SUN')
    sun_data.energy = 3.2; sun_data.angle = radians(2.5)
    sun_obj = bpy.data.objects.new("Sun_Key", sun_data)
    scene.collection.objects.link(sun_obj)
    sun_obj.rotation_euler = (radians(42), radians(-18), radians(35))

    # Tracking camera
    cam_data = bpy.data.cameras.new("Camera")
    cam = bpy.data.objects.new("Camera", cam_data)
    scene.collection.objects.link(cam); scene.camera = cam

    target_empty = bpy.data.objects.new("Cam_Target", None)
    scene.collection.objects.link(target_empty)
    cl_c = target_empty.constraints.new('COPY_LOCATION'); cl_c.target = arm; cl_c.subtarget = "Chest"
    tr_c = cam.constraints.new('TRACK_TO'); tr_c.target = target_empty; tr_c.track_axis = 'TRACK_NEGATIVE_Z'; tr_c.up_axis = 'UP_Y'

    land_wide_off = fwd_land * (1.18 * S) + right_l * (1.24 * S) + Vector((0.0, 0.0, 0.56 * S))
    land_eat_off = fwd_land * (0.94 * S) + right_l * (0.96 * S) + Vector((0.0, 0.0, 0.36 * S))
    cam_frames = sorted(set(list(range(1, DEMO_END_FRAME + 1, 6)) + [DEMO_END_FRAME]))
    for f in cam_frames:
        p = trajectory_pos(f)
        aerial_pos = Vector((0.55 * p.x - 0.75 * S, 0.55 * p.y - 1.55 * S, 0.55 * p.z + 0.85 * S))
        if f <= 96:
            cam_pos = Vector((p.x - 0.92 * S, p.y - 0.88 * S, 0.48 * S)); lens = 46.0
        elif f <= 122:
            k = (f - 96) / 26.0; sm = k * k * (3 - 2 * k)
            cam_pos = Vector((p.x - 0.92 * S, p.y - 0.88 * S, 0.48 * S)).lerp(aerial_pos, sm); lens = 46.0 - 5.0 * sm
        elif f <= 198:
            cam_pos = aerial_pos; lens = 41.0
        elif f <= 232:
            k = (f - 198) / 34.0; sm = k * k * (3 - 2 * k)
            cam_pos = aerial_pos.lerp(p + land_wide_off + Vector((0.0, 0.0, 0.20 * S * (1.0 - sm))), sm); lens = 41.0 - 1.0 * sm
        elif f <= 244:
            cam_pos = p + land_wide_off; lens = 40.0
        elif f <= 276:
            k = (f - 244) / 32.0; sm = k * k * (3 - 2 * k)
            cam_pos = p + land_wide_off.lerp(land_eat_off, sm); lens = 40.0 + 7.0 * sm
        else:
            cam_pos = p + land_eat_off; lens = 47.0
        cam.location = cam_pos; cam.keyframe_insert(data_path="location", frame=f)
        cam.data.lens = lens; cam.data.keyframe_insert(data_path="lens", frame=f)

    # Optional VSE synced stereo audio strips
    if (coo_audio and coo_audio.is_file()) or (flap_audio and flap_audio.is_file()):
        scene.sequence_editor_create()
        strips = scene.sequence_editor.strips
        if coo_audio and coo_audio.is_file():
            coo_s = strips.new_sound(name="Bird_Call_SFX", filepath=str(coo_audio), channel=1, frame_start=1)
            coo_s.frame_final_end = 108
            coo_s.volume = 0.88; coo_s.keyframe_insert(data_path="volume", frame=1)
            coo_s.volume = 0.88; coo_s.keyframe_insert(data_path="volume", frame=96)
            coo_s.volume = 0.0;  coo_s.keyframe_insert(data_path="volume", frame=106)

            lc_s = strips.new_sound(name="Bird_ClosingCall_SFX", filepath=str(coo_audio), channel=4, frame_start=360)
            lc_s.frame_final_end = DEMO_END_FRAME
            lc_s.volume = 0.0;  lc_s.keyframe_insert(data_path="volume", frame=360)
            lc_s.volume = 0.80; lc_s.keyframe_insert(data_path="volume", frame=364)
            lc_s.volume = 0.80; lc_s.keyframe_insert(data_path="volume", frame=390)
            lc_s.volume = 0.0;  lc_s.keyframe_insert(data_path="volume", frame=DEMO_END_FRAME)
        if flap_audio and flap_audio.is_file():
            to_s = strips.new_sound(name="Bird_Takeoff_SFX", filepath=str(flap_audio), channel=2, frame_start=102 - 24)
            to_s.frame_offset_start = 24; to_s.frame_final_end = 216
            to_s.volume = 1.0;  to_s.keyframe_insert(data_path="volume", frame=102)
            to_s.volume = 0.85; to_s.keyframe_insert(data_path="volume", frame=198)
            to_s.volume = 0.0;  to_s.keyframe_insert(data_path="volume", frame=216)

            lf_s = strips.new_sound(name="Bird_LandingFlaps_SFX", filepath=str(flap_audio), channel=3, frame_start=212 - 36)
            lf_s.frame_offset_start = 36; lf_s.frame_final_end = 242
            lf_s.volume = 0.0;  lf_s.keyframe_insert(data_path="volume", frame=212)
            lf_s.volume = 0.92; lf_s.keyframe_insert(data_path="volume", frame=218)
            lf_s.volume = 0.88; lf_s.keyframe_insert(data_path="volume", frame=236)
            lf_s.volume = 0.0;  lf_s.keyframe_insert(data_path="volume", frame=241)

    scene.render.engine = 'BLENDER_EEVEE'
    if hasattr(scene.eevee, "taa_render_samples"):
        scene.eevee.taa_render_samples = 8
    scene.view_settings.view_transform = 'AgX'
    scene.view_settings.look = 'None'
    scene.render.use_motion_blur = True
    scene.render.motion_blur_shutter = 0.45
    scene.frame_start = 1
    scene.frame_end = DEMO_END_FRAME
    scene.render.fps = 24
    scene.use_audio = True; scene.use_audio_scrub = True; scene.sync_mode = 'AUDIO_SYNC'
    scene.render.ffmpeg.audio_codec = 'AAC'; scene.render.ffmpeg.audio_bitrate = 192


# ---------------------------------------------------------------------------
# 6. Five Visual QA Critique Sheets
# ---------------------------------------------------------------------------
def render_critique_sheets(arm, lm: dict, out_dir: Path):
    scene = bpy.context.scene
    S = lm["scale"]
    prev_cam = scene.camera
    prev_action = arm.animation_data.action
    prev_mb = scene.render.use_motion_blur
    prev_seq = scene.render.use_sequencer

    arm.hide_render = True
    scene.render.use_sequencer = False
    if hasattr(scene.render.image_settings, "media_type"):
        scene.render.image_settings.media_type = 'IMAGE'
    scene.render.image_settings.file_format = 'PNG'

    tmp_cam_data = bpy.data.cameras.new("Crit_Cam")
    tmp_cam = bpy.data.objects.new("Crit_Cam", tmp_cam_data)
    scene.collection.objects.link(tmp_cam)
    tmp_dir = out_dir / "_crit_tiles"
    tmp_dir.mkdir(parents=True, exist_ok=True)

    def render_tile(cam_obj, eye, target, lens, w, h, path):
        scene.camera = cam_obj
        if eye is not None:
            cam_obj.location = Vector(eye)
            cam_obj.rotation_euler = (Vector(target) - Vector(eye)).to_track_quat('-Z', 'Y').to_euler()
            cam_obj.data.lens = lens
        scene.render.resolution_x = w; scene.render.resolution_y = h
        scene.render.filepath = str(path)
        bpy.ops.render.render(write_still=True)

    def stitch(paths, cols, rows, out_path):
        imgs = [bpy.data.images.load(str(p)) for p in paths]
        tw, th = imgs[0].size[0], imgs[0].size[1]
        grid = np.zeros((rows * th, cols * tw, 4), dtype=np.float32)
        for idx, im in enumerate(imgs):
            arr = np.empty(tw * th * 4, dtype=np.float32)
            im.pixels.foreach_get(arr)
            r, c = idx // cols, idx % cols
            grid[(rows - 1 - r) * th:(rows - r) * th, c * tw:(c + 1) * tw, :] = arr.reshape((th, tw, 4))
            bpy.data.images.remove(im)
        o = bpy.data.images.new("CritGrid", width=cols * tw, height=rows * th, alpha=True)
        o.pixels.foreach_set(grid.ravel()); o.filepath_raw = str(out_path); o.file_format = 'PNG'; o.save()
        bpy.data.images.remove(o)

    # 1. 6-angle turnaround
    arm.animation_data.action = bpy.data.actions["Bird_Idle"]
    scene.render.use_motion_blur = False; scene.frame_set(1)
    ctr = (0.0, 0.0, 0.28 * S)
    p6 = []
    for tag, eye, tgt in [
        ("front", (0.0, -1.05 * S, 0.28 * S), ctr),
        ("back", (0.0, 1.05 * S, 0.28 * S), ctr),
        ("right", (-1.05 * S, 0.0, 0.28 * S), ctr),
        ("left", (1.05 * S, 0.0, 0.28 * S), ctr),
        ("top", (0.0, -0.02 * S, 1.25 * S), (0.0, 0.02 * S, 0.25 * S)),
        ("3q", (-0.78 * S, -0.78 * S, 0.45 * S), ctr),
    ]:
        fp = tmp_dir / f"6a_{tag}.png"
        render_tile(tmp_cam, eye, tgt, 55, 400, 400, fp); p6.append(fp)
    stitch(p6, 3, 2, out_dir / "critique_6angles.png")

    # 2. Macro Eye Blink & Open Beak
    er = lm["eye_center_r"]
    eye_tgt = (er.x - 0.010 * S, er.y - 0.015 * S, er.z - 0.012 * S)
    eye_cam = (er.x - 0.25 * S, er.y - 0.08 * S, er.z + 0.003 * S)
    pb = []
    for tag, act_n, fr, cp, tp in [
        ("open", "Bird_Idle", 1, eye_cam, eye_tgt),
        ("half", "Bird_Idle", 17, eye_cam, eye_tgt),
        ("closed", "Bird_Idle", 18, eye_cam, eye_tgt),
        ("beak", "Bird_Walk_And_Fly", 56, None, None),
    ]:
        arm.animation_data.action = bpy.data.actions[act_n]; scene.frame_set(fr)
        if cp is None:
            hw = arm.matrix_world @ arm.pose.bones["Head"].head
            cp = hw + Vector((-0.26 * S, -0.09 * S, 0.015 * S))
            tp = hw + Vector((0.0, -0.04 * S, -0.005 * S))
        fp = tmp_dir / f"blink_{tag}.png"
        render_tile(tmp_cam, cp, tp, 75, 440, 440, fp); pb.append(fp)
    stitch(pb, 2, 2, out_dir / "critique_eye_blink.png")

    # 3, 4, 5. Takeoff, Landing, and Eating through Demo Camera
    arm.animation_data.action = bpy.data.actions["Bird_Walk_And_Fly"]
    scene.render.use_motion_blur = True
    for name, frames in [
        ("critique_takeoff.png", (101, 103, 104, 107)),
        ("critique_landing.png", (226, 236, 239, 276)),
        ("critique_eating.png", (279, 296, 328, 344)),
    ]:
        ps = []
        for fr in frames:
            scene.frame_set(fr)
            fp = tmp_dir / f"{name}_{fr}.png"
            render_tile(prev_cam, None, None, None, 640, 360, fp); ps.append(fp)
        stitch(ps, 2, 2, out_dir / name)

    bpy.data.objects.remove(tmp_cam, do_unlink=True)
    bpy.data.cameras.remove(tmp_cam_data, do_unlink=True)
    scene.camera = prev_cam; arm.animation_data.action = prev_action
    arm.hide_render = False; scene.render.use_motion_blur = prev_mb; scene.render.use_sequencer = prev_seq
    scene.frame_set(1)


def main():
    t0 = time.time()
    args = parse_args()
    args.out_dir.mkdir(parents=True, exist_ok=True)
    eye_offset = Vector(tuple(float(v) for v in args.eye_offset.split(",")))
    lid_color = tuple(float(v) for v in args.lid_color.split(",")) if args.lid_color else None

    bpy.ops.wm.read_factory_settings(use_empty=False)
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj, do_unlink=True)

    # 1. Import, normalize & auto-align both GLBs to measure species landmarks
    bird_fly = import_mesh(args.open_glb, "Bird_Mesh_Fly")
    bird_idle = import_mesh(args.closed_glb, "Bird_Mesh_Idle")
    lm = normalize_and_align_meshes(bird_fly, bird_idle, args.height, args.rotate_open_z, args.rotate_closed_z)

    # 2. Build 52-bone universal skeleton fitted to this bird & generate all 6 actions (+ optional custom actions)
    arm = build_universal_bird_armature(lm, eye_offset, args.eye_scale)
    trajectory_pos, p_land, fwd_land = build_all_bird_actions(arm, lm, args.audio_json, args.custom_anim_script)

    # 3. Export Skeleton-Only Reusable Asset (.blend & .glb, zero meshes!)
    skel_blend = args.out_dir / f"{args.slug}_skeleton.blend"
    skel_glb = args.out_dir / f"{args.slug}_skeleton.glb"
    arm.animation_data.action = bpy.data.actions["Bird_Idle"]
    bpy.context.scene.frame_start = 1; bpy.context.scene.frame_end = 72; bpy.context.scene.render.fps = 24
    # Write pure armature + actions .blend without pulling in any multi-million-vert meshes
    bpy.data.libraries.write(str(skel_blend), {arm, arm.data, *list(bpy.data.actions)}, compress=True)
    bpy.ops.object.select_all(action='DESELECT')
    arm.select_set(True)
    bpy.context.view_layer.objects.active = arm
    bpy.ops.export_scene.gltf(
        filepath=str(skel_glb),
        export_format='GLB',
        use_selection=True,
        export_animations=True,
        export_anim_single_armature=True,
    )
    print(f"Exported universal skeleton: {skel_blend} & {skel_glb}")

    # 4. Reset to rest pose & bind both meshes cleanly (0 unweighted vertices!)
    arm.animation_data.action = None
    for pb in arm.pose.bones:
        pb.location = (0, 0, 0); pb.rotation_euler = (0, 0, 0); pb.scale = (1, 1, 1)
    bpy.context.view_layer.update()

    wing_bones = [b.name for b in arm.data.bones if any(k in b.name for k in ("Clavicle", "Wing_", "Feather_"))]
    for bn in wing_bones:
        arm.data.bones[bn].use_deform = False
    bpy.ops.object.select_all(action='DESELECT')
    bird_idle.select_set(True); arm.select_set(True); bpy.context.view_layer.objects.active = arm
    bpy.ops.object.parent_set(type='ARMATURE_ENVELOPE')
    fix_unweighted_vertices(bird_idle, arm)
    split_beak_and_lock_cranium(bird_idle, lm)

    for bn in wing_bones:
        arm.data.bones[bn].use_deform = True
    bpy.ops.object.select_all(action='DESELECT')
    bird_fly.select_set(True); arm.select_set(True); bpy.context.view_layer.objects.active = arm
    bpy.ops.object.parent_set(type='ARMATURE_ENVELOPE')
    fix_unweighted_vertices(bird_fly, arm)
    split_beak_and_lock_cranium(bird_fly, lm)

    # 5. Add shared inner mouth/tongue & auto-colored contoured eyelids
    add_shared_inner_mouth(arm, lm)
    build_eyelid_meshes(arm, lm, lid_color)

    # 6. Stage scene, crumbs, lighting, camera, audio strips & save rigged .blend
    demo_act = bpy.data.actions.get(args.demo_action) or bpy.data.actions["Bird_Walk_And_Fly"]
    arm.animation_data.action = demo_act
    stage_scene(arm, bird_idle, bird_fly, lm, trajectory_pos, p_land, fwd_land, args.coo_audio, args.flap_audio)

    for ws in bpy.data.workspaces:
        for sc in ws.screens:
            for a in sc.areas:
                if a.type == 'VIEW_3D':
                    for sp in a.spaces:
                        if sp.type == 'VIEW_3D':
                            sp.shading.type = 'MATERIAL'
                elif a.type == 'DOPESHEET_EDITOR' and ws.name == 'Animation':
                    for sp in a.spaces:
                        if sp.type == 'DOPESHEET_EDITOR':
                            sp.mode = 'ACTION'

    rigged_blend = args.out_dir / f"{args.slug}_rigged.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(rigged_blend))
    print(f"Saved rigged dual-mesh scene: {rigged_blend} ({time.time() - t0:.1f}s)")

    if not args.skip_critiques:
        render_critique_sheets(arm, lm, args.out_dir)
        print(f"Finished rigging + 5 critique sheets in {time.time() - t0:.1f}s")


if __name__ == "__main__":
    main()
