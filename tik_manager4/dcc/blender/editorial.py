"""Native OTIO handoff for the Blender Sequencer. Never clear an existing edit."""

import json
import math
import os
from pathlib import Path
from tempfile import TemporaryDirectory

import bpy

from tik_manager4.objects import editorial as ed

KEY = "tik_cut_metadata"
TIMECODES = "tik_cut_timecodes"


def _media_key(path, root):
    return (
        path.relative_to(root).as_posix()
        if path.is_relative_to(root)
        else path.as_posix()
    )


def _relative_sources(scene, root):
    """Relink only newly imported strips in the saved project."""
    if not bpy.data.filepath or not Path(bpy.data.filepath).resolve().is_relative_to(
        root
    ):
        return
    for strip in scene.sequence_editor.strips:
        owner, field = strip, "filepath"
        if strip.type == "IMAGE":
            field = "directory"
        elif strip.type == "SOUND":
            owner = strip.sound
            if not owner or owner.users > 1:
                continue
        elif strip.type != "MOVIE":
            continue
        source = Path(bpy.path.abspath(getattr(owner, field))).resolve()
        if source.is_relative_to(root):
            relative = bpy.path.relpath(str(source))
            setattr(
                owner, field, relative + os.sep if field == "directory" else relative
            )


def _call(operator, scene, **kwargs):
    with bpy.context.temp_override(sequencer_scene=scene, scene=scene):
        if not operator.poll() or "FINISHED" not in operator(**kwargs):
            raise RuntimeError("请检查 Blender 版本和剪辑场景，当前 OTIO 操作不可用")


def _image_cuts(item, root):
    """VSE consumes one file per sample. Preserve slower sequences as timed stills."""
    ref = ed.reference(item)
    if "target_url_base" not in ref:
        yield item
        return
    src = ed.timing(item)
    ratio = ed.image_rate(ref) / src.fps
    if math.isclose(ratio, 1):
        yield item
        return
    for cursor, duration in ed.sequence_samples(item):
        frame = ed.sequence_frame(item, cursor)
        path = ed.media_path(item, root, cursor)
        if not path.is_file():
            raise FileNotFoundError(f"序列缺帧 {path.name}")
        still = dict(
            OTIO_SCHEMA="ExternalReference.1",
            target_url=path.as_posix(),
            available_range=ed.span(0, duration, src.fps),
            metadata={},
        )
        meta = dict(item.get("metadata", {}).get(ed.TAG, {}), first=frame, still=True)
        meta.pop("frames", None)
        meta.pop("occurrence", None)
        if "history" in meta:
            meta["history"] = [
                note for note in meta["history"] if note["frame"] == frame
            ]
        image = ed.clip(path.name, still, duration, src.fps, meta=meta)
        image["enabled"] = item.get("enabled", True)
        yield image


def _image_tracks(timeline, root):
    stack = timeline["tracks"]
    tracks = []
    for track in stack["children"]:
        if track["kind"] == "Video":
            clips = [
                entry for item in track["children"] for entry in _image_cuts(item, root)
            ]
            track = dict(track, children=clips)
        tracks.append(track)
    return dict(timeline, tracks=dict(stack, children=tracks))


def to_sequencer(timeline, root):
    video = ed.validate(timeline)
    timeline = _image_tracks(ed.with_sound(timeline), root)
    fps = ed.frame_rate(timeline)
    # Blender otherwise places an untimed track at frame 1, while OTIO starts at zero.
    if timeline.get("global_start_time") is None:
        timeline = dict(timeline, global_start_time=ed.rational(0, fps))
    media = {}
    origins = {}
    size = None
    end = None
    for i, track in enumerate(timeline["tracks"]["children"]):
        for start, stop, item, src in ed.segments(timeline, i):
            end = max(stop, end) if end is not None else stop
            if ed.is_gap(item):
                continue
            path = ed.media_path(item, root, src.offset)
            if not path or not path.is_file():
                raise FileNotFoundError(f"请先关联离线媒体 {item.get('name', '')}")
            key = _media_key(path, root)
            code = track["kind"] + "/" + key
            origin = ed.rational(src.origin, src.fps)
            if origins.setdefault(code, origin) != origin:
                origins[code] = None
            if i not in video:
                continue
            info = item.get("metadata", {}).get(ed.TAG)
            if info:
                size = size or info.get("size")
                media.setdefault(key, []).append(info)
    if end is None:
        raise ValueError("时间线为空")
    scene = bpy.data.scenes.new(timeline["name"] or "Edit")
    window = bpy.context.window
    old = window.scene
    workspace = window.workspace
    previous = workspace.sequencer_scene
    try:
        scene.render.fps = max(1, round(fps))
        scene.render.fps_base = scene.render.fps / fps
        if size:
            scene.render.resolution_x, scene.render.resolution_y = size
            scene.render.resolution_percentage = 100
        scene.sequence_editor_create()
        window.scene = scene
        with TemporaryDirectory(prefix="tik-cut-") as folder:
            path = ed.write(timeline, Path(folder) / "cut.otio", root, absolute=True)
            _call(
                bpy.ops.wm.otio_import, scene, filepath=str(path), relative_path=False
            )
        if not list(scene.sequence_editor.strips):
            raise ValueError("Blender 没有读到可用片段")
        _relative_sources(scene, root)
        scene.frame_start = round(timeline["global_start_time"]["value"])
        scene.frame_end = max(scene.frame_start, end - 1)
        scene.frame_set(scene.frame_start)
        scene[KEY] = json.dumps(media, ensure_ascii=False)
        scene[TIMECODES] = json.dumps(origins, ensure_ascii=False)
        workspace.sequencer_scene = scene
        return scene
    except Exception:
        window.scene = old
        workspace.sequencer_scene = previous
        bpy.data.scenes.remove(scene)
        raise


def from_sequencer(root):
    scene = bpy.context.sequencer_scene or bpy.context.scene
    if not scene or not scene.sequence_editor or not len(scene.sequence_editor.strips):
        raise ValueError("当前剪辑场景没有片段")
    with TemporaryDirectory(prefix="tik-cut-") as folder:
        path = Path(folder) / "edit.otio"
        _call(bpy.ops.wm.otio_export, scene, filepath=str(path), check_existing=False)
        timeline = ed.read(path, root, external=True)
    # A path can occur more than once. Never attach one review to a different use of it.
    media = json.loads(scene.get(KEY, "{}"))
    origins = json.loads(scene.get(TIMECODES, "{}"))
    for i, track in enumerate(timeline["tracks"]["children"]):
        for _, _, item, src in ed.segments(timeline, i):
            path = ed.media_path(item, root, src.offset)
            if path is None:
                continue
            key = _media_key(path, root)
            matches = media.get(key, media.get(str(path), []))
            if track["kind"] == "Video" and len(matches) == 1:
                item.setdefault("metadata", {}).setdefault(ed.TAG, matches[0])
            # VSE can reset source timecodes to zero. Keep the edit's new in/out points.
            origin = origins.get(track["kind"] + "/" + key)
            if origin and origin["value"] and src.origin == 0:
                start = ed.whole(ed.units(origin, src.fps))
                ed.reference(item)["available_range"] = ed.span(
                    start, src.capacity, src.fps
                )
                item["source_range"] = ed.span(
                    start + src.offset, src.duration, src.fps
                )
    ed.validate(timeline)
    return timeline
