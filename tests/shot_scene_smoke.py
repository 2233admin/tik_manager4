"""Opt-in Blender + hython round trip, no production assets and no rendering.

Run in a fresh Python process with the repository and PySide6 on PYTHONPATH.
Requires Blender and licensed Houdini, optionally TIK_BLENDER_EXE and TIK_HYTHON_EXE.
"""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

test = TestCase()
with TemporaryDirectory(prefix="tik-scene-test-") as temp:
    for key in ("USERPROFILE", "HOME"):
        if key in os.environ:
            os.environ["TIK_ORIGINAL_" + key] = os.environ[key]
    os.environ.update(USERPROFILE=temp, HOME=temp, TIK_PROFILE_ROOT=temp, QT_QPA_PLATFORM="offscreen")
    import tik_manager4
    from tik_manager4.ui.Qt import QtWidgets, QtCore
    from tik_manager4.objects.shot_states import ShotStates, digest
    from tik_manager4.objects.scene_handoff import SceneHandoff, binding_options, build_plan
    from tik_manager4.ui.dialog.shot_states import StateManager, Products
    from tik_manager4.ui.dialog.scene_handoff import SceneBuilder, ShotSettings, ScenePanel

    app = QtWidgets.QApplication([])
    root = Path(temp)
    (root / "Commons").mkdir()
    tik = tik_manager4.initialize("Standalone", common_folder=str(root / "Commons"))
    tik.user.set("Admin", "1234")
    assert tik.create_project(str(root / "Pilot"), structure_template="asset_sequence") == 1
    m = ShotStates(tik.project)
    task = m.shot("Street", "SH046", 60, 62, 25)
    settings = ShotSettings(task)
    for key, value in dict(width=1920, height=450, pre_handle=1, post_handle=2).items():
        settings.fields[key].setText(str(value))
    settings.commit()
    src = root / "proxy.usda"
    data = (
        '#usda 1.0\n(\n    defaultPrim = "Shot"\n    startTimeCode = 59\n'
        "    endTimeCode = 64\n    framesPerSecond = 25\n    timeCodesPerSecond = 25\n"
        '    upAxis = "Y"\n    metersPerUnit = 1\n)\n'
        'def Xform "Shot"\n{\n    def Camera "ShotCamera" {}\n'
        '    def Mesh "Plane"\n    {\n        int[] faceVertexCounts = [3]\n'
        "        int[] faceVertexIndices = [0, 1, 2]\n"
        "        point3f[] points = [(0,0,0), (1,0,0), (0,0,1)]\n    }\n}\n"
    )
    src.write_text(data)
    first = m.add(task, "Layout", "Proxy", src)
    m.queue(first, "Publish")
    m.queue(first, "Input", "Fx")
    m.queue(first, "Input", "Lighting")
    m.run()
    old = [m.path(r["output"]) for r in m.rows[1:]]
    assert old[0] != old[1]
    with test.assertRaises(ValueError):
        build_plan(m, task, "Fx", "Wrong", ".hip", [old[1]])
    with test.assertRaises(ValueError):
        build_plan(m, task, "Fx", "Wrong", ".hip", [old[0], old[0]])
    view = StateManager(tik.project)
    created = []
    for index, cat in enumerate(("Fx", "Lighting")):
        builder = SceneBuilder(m, task, cat, view)
        assert builder.items.count() == 1
        builder.items.item(0).setCheckState(QtCore.Qt.Checked)
        assert builder.create.isEnabled(), builder.summary.toPlainText()
        assert builder.arguments()[-1] == [old[index]]
        builder.submit()
        assert builder.target and builder.target.is_file(), builder.summary.toPlainText()
        assert builder.target.name.endswith("_v001" + (".hip" if cat == "Fx" else ".blend"))
        with test.assertRaises(ValueError):
            build_plan(*builder.arguments())
        scene = SceneHandoff(m, builder.target)
        report = scene.inspect()
        assert report["range"] == [59, 64] and report["fps"] == 25
        assert not report["missing"] and report["resolution"] == [1920, 450]
        if cat == "Lighting":
            assert report["camera"] == "ShotCamera"
        else:
            assert ["lop", "/stage/OUT_SH046"] in report["exports"]
        created.append((scene, digest(builder.target)))
        print("PASS build and independent re-open", builder.target.name, flush=True)
    src.write_text(data.replace("(1,0,0)", "(2,0,0)"))
    second = m.add(task, "Layout", "Proxy", src)
    m.queue(second, "Publish")
    m.run(only=3)
    m.run(only={1, 2})
    assert all(m.path(row["output"]) != path for row, path in zip(m.rows[1:3], old))
    assert all(digest(path) == digest(first) for path in old)
    for index, (scene, checksum) in enumerate(created):
        row, path = next(scene.inputs())
        options = binding_options(scene.path, path, scene.report)
        assert options[0][1]["kind"] == ("parm" if index == 0 else "collection")
        assert not any(d["kind"] == "cache" for _, d in options)
        result, after = scene.apply(row, options[0][1])
        assert result.stem.endswith("_v002") and digest(scene.path) == checksum
        assert not after["missing"]
        assert path in {Path(r["path"]) for r in after["refs"]}
        assert str(old[index]) not in after["dependencies"]
        if index:
            assert after["objects"] == scene.report["objects"]
            assert after["camera"] == "ShotCamera"
        else:
            assert after["prims"]["Mesh"] == 1
        with test.assertRaises(RuntimeError):
            scene.apply(row, options[0][1])
        panel = ScenePanel(m, result, view)
        panel.inspect()
        assert panel.queue_button.isEnabled(), panel.details.toPlainText()
        assert panel.exports.currentData()[0] == ("lop" if index == 0 else "camera")
        panel.queue_export()
        assert panel.queued, panel.status.text()
        assert not m.preflight(panel.export_index)
        print("PASS update, old input preserved", result.name, flush=True)
    m.run(only={4, 5}, comment="approved export")
    assert tik.project.snapshot_publisher.source_path is None
    assert m.rows[4]["usd_info"]["prims"]["Mesh"] == 1
    assert m.rows[5]["usd_info"]["prims"]["Camera"] == 1
    assert "Mesh" not in m.rows[5]["usd_info"]["prims"]
    assert all(m.status(row) == "已完成" for row in m.rows)
    assert len(list(m.root.rglob("*.tpub"))) == 4
    m.run()
    assert len(list(m.root.rglob("*.tpub"))) == 4
    # A saved .hip can remain byte-identical even if a received layer changes.
    dependency = m.path(m.rows[1]["output"])
    file_info = dependency.stat()
    os.utime(dependency, ns=(file_info.st_atime_ns, file_info.st_mtime_ns + 2_000_000_000))
    assert m.status(m.rows[4]) == "外部依赖已变更"
    assert list(m.preview(4))[0][2].name.endswith("_v002.usdc")
    os.utime(dependency, ns=(file_info.st_atime_ns, file_info.st_mtime_ns))
    assert m.status(m.rows[4]) == "已完成"
    view.reload_all()
    products = Products(view.task(), view)
    index = next(
        i
        for i, (work, pub, element) in enumerate(products.records)
        if element["type"] == "usd" and work.category == "Fx"
    )
    products.dest.setCurrentText("Lighting")
    products.table.selectRow(index)
    products.receive()
    assert len(view.manager.rows) == 7, products.info.text()
    assert view.manager.rows[6]["policy"] == 1
    view.execute(6)
    assert view.manager.path(view.manager.rows[6]["output"]).is_file()
    # Editing an existing export must not replace a previous published product.
    m = view.manager
    old_product = m.path(m.rows[5]["output"])
    old_hash = digest(old_product)
    panel = ScenePanel(m, m.path(m.rows[5]["source"]), view)
    panel.inspect()
    assert panel.export_index == 5
    panel.first.setText("60")
    panel.queue_export()
    assert panel.queued and len(m.rows) == 7
    assert m.status(m.rows[5]) == "导出设置已变更"
    m.run(only=5)
    assert digest(old_product) == old_hash and m.rows[5]["published"] == 2
    assert not list(m.root.rglob("TIKstage_*"))
    print("PASS real Blender / Solaris work, publication, receipt and edited export")
