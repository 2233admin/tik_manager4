"""Compose real USD files from Tik publishes without touching a user's project."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

from pxr import Usd, UsdGeom, Gf

test = TestCase()
with TemporaryDirectory() as temp:
    os.environ.update(USERPROFILE=temp, HOME=temp, TIK_PROFILE_ROOT=temp, QT_QPA_PLATFORM="offscreen")
    import tik_manager4
    from tik_manager4.objects.scene_handoff import build_plan, received_inputs
    from tik_manager4.objects.shot_assembly import Assembly
    from tik_manager4.objects.shot_states import ShotStates, digest
    from tik_manager4.ui.main import MainUI
    from tik_manager4.ui.Qt import QtWidgets

    app = QtWidgets.QApplication([])
    root = Path(temp)
    (root / "Commons").mkdir()
    tik = tik_manager4.initialize("Standalone", common_folder=str(root / "Commons"))
    tik.user.set("Admin", "1234")
    assert tik.create_project(str(root / "Pilot"), structure_template="asset_sequence") == 1
    manager = ShotStates(tik.project)
    task = manager.shot(
        "First",
        "SH046",
        59,
        99,
        25,
        settings={"resolution": [1920, 450], "pre_handle": 2, "post_handle": 1},
    )
    other = manager.shot("Other", "SH046", 59, 99, 25)

    def publish(category, label, focal=45, axis="Y", fps=25, start=57, missing=False):
        file = root / f"{category}_{len(manager.rows)}.usda"
        stage = Usd.Stage.CreateNew(str(file))
        stage.SetStartTimeCode(start)
        stage.SetEndTimeCode(100)
        stage.SetFramesPerSecond(fps)
        stage.SetTimeCodesPerSecond(fps)
        UsdGeom.SetStageUpAxis(stage, axis)
        UsdGeom.SetStageMetersPerUnit(stage, 1.0)
        world = UsdGeom.Xform.Define(stage, "/World")
        world.AddTranslateOp().Set(Gf.Vec3d(3, 4, 5), 84)
        camera = UsdGeom.Camera.Define(stage, "/World/Rig/Camera")
        camera.GetFocalLengthAttr().Set(focal)
        UsdGeom.Mesh.Define(stage, "/World/Ground")
        if missing:
            stage.DefinePrim("/World/Absent").GetReferences().AddReference("missing.usda")
        stage.GetRootLayer().Save()
        target = manager.add(task, category, label, file)
        manager.queue(target, "Publish")
        manager.run(only=len(manager.rows) - 1)
        return manager.path(manager.rows[-1]["output"])

    layout = publish("Layout", "Camera")
    fx = publish("Fx", "Proxy")
    a = Assembly(manager, task)
    keys = {entries[0]["department"]: key for key, entries in a.catalog().items()}
    layout_key, fx_key = keys["Layout"], keys["Fx"]
    picks = [(layout_key, 1, "camera"), (fx_key, 1, "scene")]
    with test.assertRaises(ValueError):
        Assembly(manager, other).plan(picks)
    with test.assertRaisesRegex(ValueError, "2 台相机"):
        a.plan([(layout_key, 1, "all"), (fx_key, 1, "all")])
    plan = a.plan(picks)
    assert not a.versions() and not a.entry.exists()
    assert len(plan["dependencies"]) == 2
    with test.assertRaises(RuntimeError):
        a.publish(picks[:1], expected=plan)
    one = a.publish(picks, "Camera and proxy", expected=plan)
    assert one["result"]["meshes"] == 1 and len(one["result"]["cameras"]) == 1
    assert not a.entry.exists()
    assert a.publish(picks)["version"] == 1
    a.activate(1, None)
    first = a.directory(1) / a.filename
    assert a.current() == 1
    assert next(received_inputs(manager, task, "Lighting"))[1] == first
    assert first in build_plan(manager, task, "Lighting", "Assemble", ".blend", [first])[2]
    assert str(root).replace("\\", "/") not in (first.parent / "layers/Layout.usda").read_text()
    assert not list(a.folder.glob(".tik-*"))
    stage = Usd.Stage.Open(str(first))
    camera = stage.GetPrimAtPath(one["result"]["cameras"][0])
    assert UsdGeom.Xformable(camera).ComputeLocalToWorldTransform(84).ExtractTranslation() == Gf.Vec3d(
        3, 4, 5
    )
    assert stage.GetStartTimeCode() == 57 and stage.GetEndTimeCode() == 100
    assert len(stage.GetLayerStack(False)) == 3
    assert digest(layout) == one["dependencies"][layout.relative_to(manager.root).as_posix()]
    original = digest(first)
    publish("Layout", "Camera", focal=70)
    with patch.object(MainUI, "support_splash"):
        main = MainUI(tik)
    main.show()
    assert main.jump_to_task(task.parent_sub.id, task.id)
    main.workspace.setCurrentIndex(main.workspace.ASSEMBLY)
    panel = main.workspace.detail
    assert panel.active == 1 and panel.versions.currentData() == 1
    assert panel.dependencies.topLevelItemCount() == 2
    combo, use = panel.inputs[layout_key]
    assert combo.currentData() == 1 and combo.itemData(0) == 2
    combo.setCurrentIndex(0)
    assert not panel.publish.isEnabled()
    assert not panel.history.isEnabled() and not panel.pack.isEnabled()
    panel.check()
    assert panel.publish.isEnabled()
    panel.save()
    assert panel.versions.currentData() == 2 and a.current() == 1
    panel.activate()
    assert a.current() == 2 and a.versions() == [1, 2]
    assert next(received_inputs(manager, task, "Lighting"))[1] == a.directory(2) / a.filename
    with test.assertRaises(ValueError):
        build_plan(manager, task, "Lighting", "Assemble", ".blend", [first])
    with test.assertRaises(RuntimeError):
        a.activate(1, expected=1)
    assert a.current() == 2 and digest(first) == original
    shot = Usd.Stage.Open(str(a.entry))
    assert shot.GetPrimAtPath(str(camera.GetPath())).GetAttribute("focalLength").Get() == 70
    del shot
    panel.versions.setCurrentIndex(panel.versions.findData(1))
    panel.activate()
    assert a.current() == 1 and digest(first) == original
    pack = a.package(1, root / "portable.zip")
    with test.assertRaises(FileExistsError):
        a.package(1, pack)
    moved = root / "moved"
    with ZipFile(pack) as archive:
        assert archive.testzip() is None
        archive.extractall(moved)
    portable = Usd.Stage.Open(str(moved / a.filename))
    assert not portable.GetCompositionErrors()
    assert all(
        Path(layer.realPath).resolve().is_relative_to(moved.resolve())
        for layer in portable.GetUsedLayers()
        if layer.realPath
    )
    main.close()
    for label, args, error in (
        ("Rate", dict(fps=24), "帧率"),
        ("Axis", dict(axis="Z"), "轴向"),
        ("Short", dict(start=59), "未覆盖"),
        ("Missing", dict(missing=True), "missing.usda"),
    ):
        publish("Fx", label, **args)
        key = next(k for k, rows in a.catalog().items() if rows[0]["work"].endswith("_" + label))
        with test.assertRaisesRegex(ValueError, error):
            a.plan([picks[0], (key, 1, "scene")])
    layer = first.parent / "layers/Fx.usda"
    layer.write_text("#usda 1.0\n")
    with test.assertRaisesRegex(ValueError, "组装层已修改"):
        a.verify(1)
    assert a.current() == 1 and a.verify(2)["version"] == 2
    print("PASS: USD departments, handles, provenance, camera transforms, pinned scene inputs and rollback")
