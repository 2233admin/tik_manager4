"""Native OTIO handoff for the Blender Sequencer. Never clear an existing edit."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

import bpy

from tik_manager4.objects import editorial as ed

KEY = "tik_cut_metadata"


def _call(operator, scene, **kwargs):
    with bpy.context.temp_override(sequencer_scene=scene, scene=scene):
        if not operator.poll() or "FINISHED" not in operator(**kwargs):
            raise RuntimeError("请检查 Blender 版本和剪辑场景，当前 OTIO 操作不可用")


def to_sequencer(timeline, root):
    video = ed.validate(timeline)
    timeline = ed.with_sound(timeline)
    media = {}
    size = None
    end = None
    for i in video:
        for start, stop, item, src in ed.segments(timeline, i):
            end = max(stop, end or stop)
            if ed.is_gap(item):
                continue
            path = ed.media_path(item, root, src.offset)
            if not path or not path.is_file():
                raise FileNotFoundError(f"请先关联离线媒体 {item.get('name', '')}")
            info = item.get("metadata", {}).get(ed.TAG)
            if info:
                size = size or info.get("size")
                media.setdefault(str(path), []).append(info)
    if end is None:
        raise ValueError("时间线为空")
    fps = ed.frame_rate(timeline)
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
            _call(bpy.ops.wm.otio_import, scene, filepath=str(path), relative_path=False)
        if not list(scene.sequence_editor.strips):
            raise ValueError("Blender 没有读到可用片段")
        scene.frame_start = round((timeline.get("global_start_time") or {}).get("value", 1))
        scene.frame_end = max(scene.frame_start, end - 1)
        scene.frame_set(scene.frame_start)
        scene[KEY] = json.dumps(media, ensure_ascii=False)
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
    for i in ed.validate(timeline):
        for _, _, item, src in ed.segments(timeline, i):
            path = ed.media_path(item, root, src.offset)
            matches = media.get(str(path), [])
            if len(matches) == 1:
                item.setdefault("metadata", {})[ed.TAG] = matches[0]
    return timeline
