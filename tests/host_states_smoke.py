"""Optional integration check. Run in fresh background Blender and hython processes."""

import os
from pathlib import Path
import sys
import tempfile


def main():
    repo = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(repo))
    blender = "bpy" in sys.modules
    if blender:
        import bpy

        assert bpy.app.background and not bpy.data.filepath
        sys.path.insert(0, os.environ.get("TIK_TEST_QT", str(repo / "tik_manager4/external/site-packages")))
    else:
        import hou

        assert not hou.isUIAvailable() and hou.hipFile.isNewFile()

    host = "Blender" if blender else "Houdini"
    root = Path(tempfile.mkdtemp(prefix=f"tik-scene-{host}-")).resolve()
    print("Scratch project", root, flush=True)
    os.environ.update(TIK_PROFILE_ROOT=str(root), TIK_DCC=host, QT_QPA_PLATFORM="offscreen")

    import tik_manager4
    from tik_manager4.ui.Qt import QtWidgets as W, QtGui
    from tik_manager4.ui.main import MainUI
    from tik_manager4.objects.shot_states import ShotStates
    from tik_manager4.objects.scene_states import SceneStates, scene_property
    from tik_manager4.objects.review_media import collect, make_clip
    from tik_manager4.objects import editorial as ed

    app = W.QApplication.instance() or W.QApplication([])
    (root / "Commons").mkdir()
    tik = tik_manager4.initialize(host, common_folder=str(root / "Commons"))
    tik.user.set("Admin", "1234")
    assert tik.create_project(str(root / "Project"), structure_template="asset_sequence") == 1
    m = ShotStates(tik.project)
    shot = m.shot("Street", "SH046", 59, 99, 25)
    usd = root / "tree.usda"
    usd.write_text("""#usda 1.0
(
    defaultPrim = "Tree"
)
def Xform "Tree" {
    def Mesh "Leaf" {
        int[] faceVertexCounts = [3]
        int[] faceVertexIndices = [0,1,2]
        point3f[] points = [(0,0,0),(0,1,0),(1,0,0)]
    }
}
""")
    source = m.add(shot, "Layout", "Tree", usd)
    m.queue(source, "Publish")
    m.run()

    def save(path):
        if blender:
            bpy.ops.wm.save_as_mainfile(filepath=str(path))
        else:
            hou.hipFile.save(str(path))

    def load(path):
        if blender:
            bpy.ops.wm.open_mainfile(filepath=str(path))
        else:
            hou.hipFile.load(str(path), suppress_save_prompt=True, ignore_load_warnings=True)

    file = root / ("test.blend" if blender else "test.hip")
    department = "Lighting" if blender else "Fx"
    save(file)
    one = m.add(shot, department, "Leaf", file)
    load(one)
    state = SceneStates(m, one, tik.dcc)
    assert state.active
    state.add_input(next(state.products()))
    state.edit([0], "label", "树叶")
    state.queue(one, "Publish")
    state.ingest(0, reference=not blender)
    if blender:
        assert bpy.data.objects.get("Leaf")
    else:
        node = hou.node("/stage").children()[-1]
        assert node.type().name().startswith("reference")
        assert any(p.GetName() == "Leaf" for p in node.stage().Traverse())
    state.embed()
    assert scene_property(tik.dcc)
    save(one)
    load(one)
    assert scene_property(tik.dcc)
    two = m.add(shot, department, "Leaf", one)
    load(two)
    next_state = SceneStates(m, two, tik.dcc)
    assert (
        next_state.origin == "场景内快照"
        and next_state.rows[0]["label"] == "树叶"
        and next_state.version == 2
    )
    assert next_state.rows[1]["source"] == next_state.source and not next_state.rows[0].get("ingested")
    MainUI.support_splash = lambda self: None
    ui = MainUI(tik)
    ui.open_state_manager()
    assert ui.workspace.currentIndex() == ui.workspace.STATES, ui.status_bar.currentMessage()
    assert ui.workspace.detail.model.scene == two, ui.workspace.panel.message.text()
    ui.close()
    app.processEvents()
    print(
        "PASS",
        host,
        "active state, import or reference, embedded snapshot, reopen v002 and native selection",
        flush=True,
    )

    if blender and hasattr(bpy.context, "sequencer_scene"):
        from tik_manager4.dcc.blender.editorial import to_sequencer, from_sequencer

        directory = m.folder(shot, "Review")
        directory.mkdir(exist_ok=True, parents=True)
        image = QtGui.QImage(16, 16, QtGui.QImage.Format_RGB32)
        image.fill(QtGui.QColor(5, 15, 30))
        assert image.save(str(directory / "clip.png"))
        cut = ed.new("Edit", 25, 1001)
        clip = make_clip(m, shot, collect(m, shot)[0])
        clip["source_range"] = ed.span(0, 12, 25)
        cut["tracks"]["children"][0]["children"].extend([ed.gap(4, 25), clip])
        old = bpy.context.scene
        edit = to_sequencer(cut, m.root)
        assert old != edit and edit.frame_start == 1001 and edit.frame_end == 1016
        result = from_sequencer(m.root)
        result_parts = list(ed.segments(result))
        assert [(a, b) for a, b, *_ in result_parts] == [(1001, 1005), (1005, 1017)]
        assert ed.media_path(result_parts[1][2], m.root) == directory / "clip.png"
        assert all(s.directory.startswith("//") for s in edit.sequence_editor.strips if s.type == "IMAGE")
        cut["global_start_time"] = None
        clip["source_range"]["start_time"]["value"] = 1001
        ed.reference(clip)["available_range"]["start_time"]["value"] = 1001
        untimed = to_sequencer(cut, m.root)
        assert untimed.frame_start == 0 and untimed.frame_end == 15
        restored = list(ed.segments(from_sequencer(m.root)))
        assert [(a, b) for a, b, *_ in restored] == [(0, 4), (4, 16)]
        assert restored[1][3].origin == 1001 and cut["global_start_time"] is None
        for n in (59, 64, 69):
            assert image.save(str(directory / f"rain.{n:04d}.png"))
        plate = make_clip(m, shot, next(entry for entry in collect(m, shot) if isinstance(entry[2], dict)))
        cut["tracks"]["children"][0]["children"] = [plate]
        seq = to_sequencer(cut, m.root)
        assert [el.filename for el in seq.sequence_editor.strips[0].elements] == [
            "rain.0059.png",
            "rain.0064.png",
            "rain.0069.png",
        ]
        assert list(ed.segments(from_sequencer(m.root)))[0][3].duration == 3
        ed.reference(plate).update(rate=25, available_range=ed.span(0, 15, 25))
        plate["source_range"] = ed.span(3, 9, 25)
        plate["metadata"][ed.TAG]["history"] = [
            dict(time="2026-10-01", author="Reviewer", status="需修改", frame=64, note="颜色")
        ]
        to_sequencer(cut, m.root)
        frames = list(ed.segments(from_sequencer(m.root)))
        assert [(s, e) for s, e, *_ in frames] == [(0, 2), (2, 7), (7, 9)]
        assert [len(item["metadata"][ed.TAG]["history"]) for _, _, item, _ in frames] == [0, 1, 0]
        assert [item["metadata"][ed.TAG]["first"] for _, _, item, _ in frames] == [59, 64, 69]
        print("PASS held images, sampled image sequence and trimmed holds")
        print("PASS", host, "OTIO native sequencer edit, start frame, gap and project media", flush=True)


if __name__ == "__main__":
    main()
