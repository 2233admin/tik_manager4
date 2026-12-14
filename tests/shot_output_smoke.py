"""Opt-in local output test. Requires Blender, a graphics session, FFmpeg, FFprobe and Qt.

Run from the checkout in a fresh Python process. Only a temporary cube scene and
a synthesized tone are rendered. No production scenes or preferences are used.
"""

import json
import math
import os
from pathlib import Path
import struct
import subprocess
from tempfile import TemporaryDirectory
from unittest import TestCase
import wave


# Keep VSE audio outside the work copy, so changes also exercise input tracking.
CUBE = """
import bpy,sys
from pathlib import Path
folder = Path(sys.argv[-1])
scene = bpy.context.scene
scene.render.resolution_x, scene.render.resolution_y = 320, 180
scene.render.fps = 25
scene.frame_start, scene.frame_end = 59, 67
scene.frame_set(63)
scene.render.engine = "CYCLES"
scene.sequence_editor_create()
editor = scene.sequence_editor
strips = getattr(editor, "strips", None) or getattr(editor, "sequences", None)
if strips is None:
    strips = editor.strips
strips.new_sound("Tone", str(folder/"tone.wav"), channel=1,frame_start=59)
scene.view_layers.new("Other").use = False
bpy.ops.wm.save_as_mainfile(filepath=str(folder/"test.blend"),relative_remap=False)
"""

test = TestCase()
with TemporaryDirectory(prefix="tik-output-test-") as temp:
    for key in ("USERPROFILE", "HOME"):
        if key in os.environ:
            os.environ["TIK_ORIGINAL_" + key] = os.environ[key]
    os.environ.update(USERPROFILE=temp, HOME=temp, TIK_PROFILE_ROOT=temp)
    import tik_manager4
    from tik_manager4.ui.Qt import QtWidgets
    from tik_manager4.objects import shot_outputs as jobs
    from tik_manager4.objects.scene_handoff import executable
    from tik_manager4.objects.shot_states import ShotStates, digest
    from tik_manager4.ui.dialog.shot_media import ShotMedia, collect, product
    from tik_manager4.ui.dialog.shot_output import Output
    from tik_manager4.ui.dialog.shot_states import StateManager
    from tik_manager4.ui.dialog.shot_options import Plan

    app = QtWidgets.QApplication([])
    root = Path(temp)
    (root / "Commons").mkdir()
    tik = tik_manager4.initialize("Standalone", common_folder=str(root / "Commons"))
    tik.user.set("Admin", "1234")
    assert tik.create_project(str(root / "Pilot"), structure_template="asset_sequence") == 1
    m = ShotStates(tik.project)
    task = m.shot("SQ01", "SH010", 59, 67, 25, settings=dict(resolution=[320, 180]))
    tone = root / "tone.wav"
    with wave.open(str(tone), "wb") as stream:
        stream.setparams((1, 2, 48000, 0, "NONE", "not compressed"))
        stream.writeframes(
            b"".join(
                struct.pack("<h", round(8000 * math.sin(i * math.tau * 440 / 48000))) for i in range(48000)
            )
        )
    setup = root / "cube.py"
    setup.write_text(CUBE, encoding="utf-8")
    subprocess.run(
        [
            str(executable("blender")),
            "-b",
            "--factory-startup",
            "--offline-mode",
            "--disable-autoexec",
            "--python-exit-code",
            "1",
            "-P",
            str(setup),
            "--",
            temp,
        ],
        check=True,
        timeout=90,
    )
    src = m.add(task, "Lighting", "Main", root / "test.blend")
    original = digest(src)
    report = jobs.inspect(m, src)
    assert report["output"]["audio"] and report["output"]["current"] == 63
    display = Output(m, src, "Playblast", report)
    assert display.camera.currentText() == "Camera" and display.range.text() == "59-67"
    display.audio.setChecked(True)
    display.range.setText("59-67x2")
    assert not display.save.isEnabled()
    display.range.setText("60-64")
    display.width_input.setValue(315)
    assert not display.save.isEnabled()
    display.scale(1)
    assert display.save.isEnabled()
    display.comment.setText("Review")
    display.commit()
    assert display.index == 0
    render = Output(m, src, "Render", report)
    render.engine.setCurrentIndex(render.engine.findData("cycles"))
    render.layer.setCurrentIndex(render.layer.findData("Other"))
    render.samples.setValue(1)
    render.range.setText("59-64x3,63")
    render.commit()
    assert render.index == 1
    mp4, still = m.rows
    assert jobs.validate(src, "Render", still["media"]) == [59, 62, 63]
    assert list(jobs.spans([59, 61, 63, 64, 65, 60])) == [(0, [59, 61, 63]), (3, [64, 65]), (5, [60])]
    for change in (
        dict(name="../bad"),
        dict(frames="57-49"),
        dict(camera=""),
        dict(size=[4.0, 7]),
        dict(format="mp4"),
        dict(shift=True, engine="shell"),
    ):
        with test.assertRaises(ValueError):
            jobs.validate(src, "Render", dict(still["media"], **change))
    with test.assertRaises(ValueError):
        jobs.queue(m, src, "Playblast", mp4["media"])
    assert not m.preflight()
    plan = Plan(m)
    assert plan.table.rowCount() == 2

    def cancel(*_):
        raise RuntimeError("cancelled")

    with test.assertRaisesRegex(RuntimeError, "cancelled"):
        m.run(1, runner=cancel)
    assert not collect(m, task) and "output" not in still
    print("PASS UI, validation, preview and cancellation", flush=True)
    m.run(comment="daily")
    movie = m.path(mp4["output"])
    assert movie.name == "SH010_Viewport_v001.mp4"
    info = product(movie)
    assert info["indices"] == {60: 0, 61: 1, 62: 2, 63: 3, 64: 4}
    pcm = subprocess.check_output(
        [
            jobs.ffmpeg_tool("ffmpeg"),
            "-v",
            "error",
            "-nostdin",
            "-i",
            str(movie),
            "-vn",
            "-ac",
            "1",
            "-ar",
            "48000",
            "-f",
            "s16le",
            "-",
        ]
    )
    assert len(pcm) >= 18000 and max(v[0] for v in struct.iter_unpack("<h", pcm)) > 500
    assert all(m.status(row) == "已完成" for row in m.rows)
    assert all(s == "内容一致，跳过" for _, _, _, s, _ in m.preview())
    before = m.file.read_bytes()
    m.run(runner=cancel)
    assert before == m.file.read_bytes()
    view = ShotMedia(m, task)
    view.select_output(movie)
    assert view.span == [60, 61, 62, 63, 64]
    view.views[0].frame = 63
    assert view.views[0].position() == 3
    view.shutdown()
    print("PASS real Blender viewport MP4, audio samples, Cycles, repeat skip", flush=True)
    first = m.path(still["output"])
    manifest = json.loads((first.parent / jobs.MANIFEST).read_text(encoding="utf-8"))
    assert manifest["frames"] == [59, 62, 63] and manifest["notes"] == "daily"
    missing = next(first.parent.glob("*.000062.png"))
    old = digest(first)
    missing.unlink()
    assert m.status(still) == "序列缺帧或已变动"
    assert next(m.preview(1))[2].parent.name == "v002"
    m.run(1)
    assert m.path(still["output"]).parent.name == "v002" and digest(first) == old
    edit = Output(m, src, "Render", report, 1)
    edit.another.setChecked(True)
    edit.commit()
    still = m.rows[1]
    assert m.status(still) == "已请求新版" and next(m.preview(1))[2].parent.name == "v003"
    edit = Output(m, src, "Render", report, 1)
    edit.range.setText("63")
    edit.format.setCurrentIndex(edit.format.findData("multi"))
    for check in edit.passes.values():
        check.setChecked(True)
    assert len(edit.settings()["passes"]) == 5
    edit.commit()
    still = m.rows[1]
    m.run(1)
    exr = m.path(still["output"])
    jobs.verify_image(exr, [320, 180])
    assert exr.parent.name == "v003" and exr.suffix == ".exr"
    with test.assertRaises(IOError):
        jobs.verify_image(exr, [300, 180])
    assert digest(src) == original
    panel = StateManager(tik.project)
    panel.kind.setCurrentIndex(3)
    assert panel.visible() == {1}
    panel.kind.setCurrentIndex(4)
    assert panel.visible() == {0}
    panel.table.selectRow(0)
    panel.edit(0)
    assert not list(panel.manager.preview(0))
    batch = Output(panel.manager, src, "Render", report)
    batch.label.setText("Split")
    batch.layer.setCurrentIndex(batch.layer.count() - 1)
    batch.commit()
    assert batch.count == 2 and batch.index == 2
    assert [r["media"]["layer"] for r in panel.manager.rows[2:]] == ["ViewLayer", "Other"]
    before = panel.manager.file.read_bytes()
    with test.assertRaises(ValueError):
        jobs.queue(panel.manager, src, "Render", batch.settings())
    assert before == panel.manager.file.read_bytes() and len(panel.manager.rows) == 4
    print("PASS missing frame, immutable versions, force version, multilayer EXR, filters", flush=True)
