"""Scene states stay local to one work version and use actual Tik publishes."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

with TemporaryDirectory(prefix="tik-scenes-") as temp:
    os.environ.update(HOME=temp, USERPROFILE=temp, TIK_PROFILE_ROOT=temp, QT_QPA_PLATFORM="offscreen")
    import tik_manager4
    from tik_manager4.objects.shot_states import ShotStates
    from tik_manager4.objects.scene_states import SceneStates
    from tik_manager4.ui.main import MainUI
    from tik_manager4.ui.Qt import QtCore, QtWidgets as W

    app = W.QApplication([])
    root = Path(temp).resolve()
    (root / "Commons").mkdir()
    tik = tik_manager4.initialize("Standalone", common_folder=str(root / "Commons"))
    tik.user.set("Admin", "1234")
    assert tik.create_project(str(root / "Project"), structure_template="asset_sequence") == 1
    m = ShotStates(tik.project)
    a = m.shot("Street", "SH046", 59, 99, 25)
    b = m.shot("Other", "SH046", 1, 10, 25)
    test = TestCase()
    mesh = root / "box.usda"
    mesh.write_text('#usda 1.0\ndef Cube "Box" {}\n')
    source = m.add(a, "Layout", "Box", mesh)
    upstream = m.add(b, "Layout", "Box", mesh)
    scene = root / "lamp.blend"
    scene.write_bytes(b"work v1")
    one = m.add(a, "Lighting", "Lamp", scene)
    m.queue(source, "Publish")
    m.queue(source, "Input", "Lighting")
    m.queue(upstream, "Input", "Lighting")
    m.run(only=0)
    before = m.file.read_bytes()
    first = SceneStates(m, one)
    assert len(first.rows) == 1 and first.resolve(first.rows[0])[2] == source
    first.queue(one, "Publish")
    first.edit([0], "folder", "背景")
    first.edit([0], "policy", 1)
    first.edit([1], "comment", "v1")
    with test.assertRaises(ValueError):
        first.edit([0], "move", 1)
    with test.assertRaises(ValueError):
        first.edit([0], "policy", 999)
    with test.assertRaises(ValueError):
        first.ingest(0)
    assert len(list(first.preview())) == 2
    first.run()
    assert all(first.status(r) == "已完成" for r in first.rows)
    assert m.file.read_bytes() == before
    scene.write_bytes(b"work v2")
    two = m.add(a, "Lighting", "Lamp", scene)
    second = SceneStates(m, two)
    second.restore()
    assert second.version == 2 and second.rows[1]["source"] == second.source
    assert not any("output" in row for row in second.rows)
    assert second.rows[0]["folder"] == "背景" and second.rows[0]["policy"] == 1
    stale = SceneStates(m, two)
    second.edit([0, 1], "enabled", False)
    with test.assertRaises(RuntimeError):
        stale.edit([0], "delete")
    assert not list(second.preview())
    second.edit([0], "delete")
    pick = next(p for p in second.products() if Path(p[0]) == source)
    second.add_input(pick)
    assert second.rows[0]["action"] == "Input"
    second.run()
    assert second.rows[0]["version"] == 1 and not second.rows[1].get("output")
    assert SceneStates(m, one).rows[1]["enabled"] and m.file.read_bytes() == before
    first.edit([1], "folder", "快照")
    first.queue(one, "Publish", export=dict(kind="camera", key="Camera", start=59, end=99))
    first.edit([2], "folder", "相机")
    first.edit([2], "move_folder", -1)
    assert [r["folder"] for r in SceneStates(m, one).rows] == ["背景", "相机", "快照"]
    assert not first.active and first.rows[2]["output"]
    print("PASS: per-work states, pinned inputs, publish, inheritance, stale and disabled steps")
    with patch.object(MainUI, "support_splash"):
        ui = MainUI(tik)
    ui.show()
    assert ui.jump_to_task(a.parent_sub.id, a.id)
    w = ui.workspace
    w.open_scene()
    assert w.currentIndex() == w.STATES, ui.status_bar.currentMessage()
    view = w.detail
    view.select_scene(two)
    assert view.model.scene == two, w.panel.message.text()
    node = view.tree.topLevelItem(1)
    assert node.childCount() == 1 and view.model.version == 2
    node.setCheckState(0, QtCore.Qt.Checked)
    app.processEvents()
    assert SceneStates(m, two).rows[1]["enabled"], w.panel.message.text()
    view.tree.topLevelItem(1).child(0).setSelected(True)
    view.edit("folder", "提交")
    assert view.tree.topLevelItem(1).child(0).text(0) == "提交"
    assert view.locate()
    assert w.currentIndex() == w.BROWSER
    ui.close()
    app.processEvents()
    print("PASS: native scene tree, group enable, move to folder and version lookup")
