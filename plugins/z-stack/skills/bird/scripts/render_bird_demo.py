"""
Render the verified HD demo video (1280x720 @ 24 fps, EEVEE + motion blur) from a
`/z-stack:bird` rigged `.blend`, mux optional stereo audio strips via Blender VSE,
and export an uncropped 6-frame verification contact sheet.

Run via headless Blender:
  blender --background --python render_bird_demo.py -- \
    --blend <slug>_rigged.blend \
    --out-mp4 <slug>_demo.mp4 \
    --contact <out_dir>/final_demo_contact.png
"""

from __future__ import annotations

import argparse
import bpy
import numpy as np
from pathlib import Path
import sys
import time


def parse_args():
    argv = sys.argv
    if "--" in argv:
        argv = argv[argv.index("--") + 1:]
    else:
        argv = []
    p = argparse.ArgumentParser(description="Render HD demo video & contact sheet for /z-stack:bird.")
    p.add_argument("--blend", required=True, type=Path, help="Input <slug>_rigged.blend")
    p.add_argument("--out-mp4", required=True, type=Path, help="Final output .mp4 path")
    p.add_argument("--contact", type=Path, default=None, help="Output 6-frame verification contact sheet PNG")
    p.add_argument("--width", type=int, default=1280)
    p.add_argument("--height", type=int, default=720)
    p.add_argument("--samples", type=int, default=8)
    p.add_argument("--coo-audio", type=Path, default=None, help="Optional bird call audio override")
    p.add_argument("--flap-audio", type=Path, default=None, help="Optional wing-flap audio override")
    return p.parse_args(argv)


def main():
    t0 = time.time()
    args = parse_args()
    args.out_mp4.parent.mkdir(parents=True, exist_ok=True)

    bpy.ops.wm.open_mainfile(filepath=str(args.blend))
    scene = bpy.context.scene
    arm = bpy.data.objects.get("Bird_Rig")
    if arm:
        arm.hide_render = True

    start_f = scene.frame_start
    end_f = scene.frame_end
    fps = scene.render.fps

    # Collect any existing VSE sound strips (or CLI audio overrides) before rendering video-only pass
    saved_audio = []
    if scene.sequence_editor:
        for s in scene.sequence_editor.strips:
            if s.type == 'SOUND':
                saved_audio.append({
                    "name": s.name,
                    "filepath": bpy.path.abspath(s.sound.filepath),
                    "channel": s.channel,
                    "frame_start": s.frame_start,
                    "frame_offset_start": s.frame_offset_start,
                    "frame_final_end": s.frame_final_end,
                })

    silent_mp4 = args.out_mp4.parent / f"_{args.out_mp4.stem}_video_only.mp4"
    scene.render.resolution_x = args.width
    scene.render.resolution_y = args.height
    scene.render.resolution_percentage = 100
    scene.render.use_sequencer = False
    scene.render.use_motion_blur = True
    scene.render.motion_blur_shutter = 0.45
    if hasattr(scene.eevee, "taa_render_samples"):
        scene.eevee.taa_render_samples = args.samples
    if hasattr(scene.render.image_settings, "media_type"):
        scene.render.image_settings.media_type = 'VIDEO'
    else:
        scene.render.image_settings.file_format = 'FFMPEG'
    scene.render.ffmpeg.format = 'MPEG4'
    scene.render.ffmpeg.codec = 'H264'
    scene.render.ffmpeg.constant_rate_factor = 'HIGH'
    scene.render.ffmpeg.audio_codec = 'NONE'
    scene.render.filepath = str(silent_mp4)

    print(f"Rendering frames {start_f}..{end_f} ({args.width}x{args.height} @ {fps}fps) -> {silent_mp4}")
    bpy.ops.render.render(animation=True)
    print(f"Video pass finished in {time.time() - t0:.1f}s")

    # Mux video + stereo audio in a clean VSE scene
    mux = bpy.data.scenes.new("Temp_Mux")
    bpy.context.window.scene = mux
    mux.frame_start = start_f; mux.frame_end = end_f; mux.render.fps = fps
    mux.render.resolution_x = args.width; mux.render.resolution_y = args.height
    mux.render.resolution_percentage = 100
    mux.render.use_sequencer = True
    mux.view_settings.view_transform = 'Standard'
    if hasattr(mux.render.image_settings, "media_type"):
        mux.render.image_settings.media_type = 'VIDEO'
    else:
        mux.render.image_settings.file_format = 'FFMPEG'
    mux.render.ffmpeg.format = 'MPEG4'
    mux.render.ffmpeg.codec = 'H264'
    mux.render.ffmpeg.constant_rate_factor = 'HIGH'

    mux.sequence_editor_create()
    strips = mux.sequence_editor.strips
    strips.new_movie(name="Video", filepath=str(silent_mp4), channel=1, frame_start=start_f)

    has_audio = False
    coo_path = args.coo_audio if (args.coo_audio and args.coo_audio.is_file()) else None
    flap_path = args.flap_audio if (args.flap_audio and args.flap_audio.is_file()) else None

    if coo_path or flap_path:
        if coo_path:
            has_audio = True
            s1 = strips.new_sound(name="Call_Open", filepath=str(coo_path), channel=2, frame_start=1)
            s1.frame_final_end = min(end_f, 108)
            s1.volume = 0.88; s1.keyframe_insert(data_path="volume", frame=1)
            s1.volume = 0.88; s1.keyframe_insert(data_path="volume", frame=96)
            s1.volume = 0.0;  s1.keyframe_insert(data_path="volume", frame=106)
            if end_f >= 380:
                s4 = strips.new_sound(name="Call_Close", filepath=str(coo_path), channel=5, frame_start=360)
                s4.frame_final_end = end_f
                s4.volume = 0.0;  s4.keyframe_insert(data_path="volume", frame=360)
                s4.volume = 0.80; s4.keyframe_insert(data_path="volume", frame=364)
                s4.volume = 0.80; s4.keyframe_insert(data_path="volume", frame=end_f - 6)
                s4.volume = 0.0;  s4.keyframe_insert(data_path="volume", frame=end_f)
        if flap_path:
            has_audio = True
            s2 = strips.new_sound(name="Takeoff_Flaps", filepath=str(flap_path), channel=3, frame_start=102 - 24)
            s2.frame_offset_start = 24; s2.frame_final_end = min(end_f, 216)
            s2.volume = 1.0;  s2.keyframe_insert(data_path="volume", frame=102)
            s2.volume = 0.85; s2.keyframe_insert(data_path="volume", frame=198)
            s2.volume = 0.0;  s2.keyframe_insert(data_path="volume", frame=216)
            if end_f >= 242:
                s3 = strips.new_sound(name="Landing_Flaps", filepath=str(flap_path), channel=4, frame_start=212 - 36)
                s3.frame_offset_start = 36; s3.frame_final_end = 242
                s3.volume = 0.0;  s3.keyframe_insert(data_path="volume", frame=212)
                s3.volume = 0.92; s3.keyframe_insert(data_path="volume", frame=218)
                s3.volume = 0.88; s3.keyframe_insert(data_path="volume", frame=236)
                s3.volume = 0.0;  s3.keyframe_insert(data_path="volume", frame=241)
    elif saved_audio:
        for idx_a, sa in enumerate(saved_audio):
            if Path(sa["filepath"]).is_file():
                has_audio = True
                ns = strips.new_sound(name=sa["name"], filepath=sa["filepath"], channel=2 + idx_a, frame_start=int(sa["frame_start"]))
                ns.frame_offset_start = int(sa["frame_offset_start"])
                ns.frame_final_end = int(sa["frame_final_end"])

    if has_audio:
        mux.render.ffmpeg.audio_codec = 'AAC'
        mux.render.ffmpeg.audio_bitrate = 192
    else:
        mux.render.ffmpeg.audio_codec = 'NONE'
    mux.render.filepath = str(args.out_mp4)
    bpy.ops.render.render(animation=True)
    print(f"Wrote final demo video: {args.out_mp4} (audio={'AAC' if has_audio else 'none'})")

    # Export uncropped 6-frame contact sheet from final muxed timeline
    contact_path = args.contact or (args.out_mp4.parent / "final_demo_contact.png")
    if hasattr(mux.render.image_settings, "media_type"):
        mux.render.image_settings.media_type = 'IMAGE'
    mux.render.image_settings.file_format = 'PNG'
    mux.render.resolution_x = args.width
    mux.render.resolution_y = args.height
    mux.render.resolution_percentage = 50

    if end_f >= 360:
        spot_frames = [16, 56, 104, 232, 296, 344]
    else:
        spot_frames = [int(round(start_f + (end_f - start_f) * k / 5.0)) for k in range(6)]
    tiles = []
    for fr in spot_frames:
        mux.frame_set(fr)
        tp = args.out_mp4.parent / f"_spot_f{fr}.png"
        mux.render.filepath = str(tp)
        bpy.ops.render.render(write_still=True)
        tiles.append(tp)

    imgs = [bpy.data.images.load(str(p)) for p in tiles]
    tw, th = imgs[0].size[0], imgs[0].size[1]
    grid = np.zeros((2 * th, 3 * tw, 4), dtype=np.float32)
    for i, im in enumerate(imgs):
        a = np.empty(tw * th * 4, dtype=np.float32); im.pixels.foreach_get(a)
        r, c = i // 3, i % 3
        grid[(1 - r) * th:(2 - r) * th, c * tw:(c + 1) * tw, :] = a.reshape((th, tw, 4))
        bpy.data.images.remove(im)
    o = bpy.data.images.new("FinalContact", width=3 * tw, height=2 * th, alpha=True)
    o.pixels.foreach_set(grid.ravel()); o.filepath_raw = str(contact_path); o.file_format = 'PNG'; o.save()
    bpy.data.images.remove(o)

    for tp in tiles:
        tp.unlink(missing_ok=True)
    silent_mp4.unlink(missing_ok=True)
    print(f"Saved contact sheet: {contact_path} (total {time.time() - t0:.1f}s)")


if __name__ == "__main__":
    main()
