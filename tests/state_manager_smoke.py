"""Run standalone in a fresh process with PySide6 and repo on PYTHONPATH."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory

with TemporaryDirectory() as temp:
    os.environ.update(USERPROFILE=temp, HOME=temp, TIK_PROFILE_ROOT=temp, QT_QPA_PLATFORM="offscreen")
    import tik_manager4
    from tik_manager4.ui.Qt import QtWidgets
    app = QtWidgets.QApplication([])
    root = Path(temp)
    commons = root / "Commons"
    commons.mkdir()
    tik = tik_manager4.initialize("Standalone", common_folder=str(commons))
    tik.user.set("Admin", "1234")
    assert tik.create_project(str(root / "Pilot"), structure_template="asset_sequence") == 1
    from tik_manager4.objects.shot_states import ShotStates
    from tik_manager4.ui.dialog.shot_states import StateManager
    manager = ShotStates(tik.project)
    task = manager.shot("SQ01", "SH010", 1, 30, 25)
    source = root / "camera.usda"
    source.write_text("#usda 1.0\n")
    try:
        manager.add(task, "Layout", "../bad", source)
        raise AssertionError("invalid name accepted")
    except ValueError:
        pass
    first = manager.add(task, "Layout", "Camera", source)
    assert first.name == "SH010_Layout_Camera_v001.usda"
    manager.queue(first, "Publish")
    manager.queue(first, "Input")
    manager.run()
    manager.run()
    assert len(list(manager.root.rglob("*.tpub"))) == 1
    pinned = manager.path(manager.rows[1]["output"])
    source.write_text('#usda 1.0\ndef Xform "Camera" {}\n')
    second = manager.add(task, "Layout", "Camera", source)
    assert second.name.endswith("_v002.usda")
    manager.queue(second, "Publish")
    manager.rows[1]["enabled"] = False
    manager.save()
    manager.run()
    assert manager.status(manager.rows[1]) == "有更新"
    manager.rows[1]["enabled"] = True
    manager.save()
    manager.run()
    assert manager.rows[1]["version"] == 2
    assert manager.path(manager.rows[1]["output"]).read_bytes() == source.read_bytes()
    assert pinned.read_text() == "#usda 1.0\n"
    view = StateManager(tik.project)
    assert view.table.rowCount() == 3
    from tik_manager4.ui.dialog.shot_states import TaskFinder, Products
    finder = TaskFinder(tik.project)
    finder.search.setText("SQ01 010")
    assert finder.result_ids()[1] == task.id
    products = Products(task, view)
    assert len(products.paths) == 2
    products.filter_items("v001 Camera")
    assert "v001" in products.current().name
    products.filter_items("not-present")
    assert not products.current()
    row = manager.rows[1]
    row["policy"] = 1
    manager.run(only=1)
    assert manager.path(row["output"]) == pinned
    row["policy"] = "promoted"
    assert manager.preflight(1)
    work, _, _ = manager.resolve(row)
    manager.snapshots(work)[0].promote()
    assert not manager.preflight(1)
    manager.run(only=1)
    assert row["version"] == 2
    assert len(list(manager.root.rglob("*.tpub"))) == 2
    second.rename(second.with_suffix(".missing"))
    assert manager.preflight()
    try:
        manager.run()
        raise AssertionError("missing source accepted")
    except FileNotFoundError:
        pass
    print("PASS: template, versions, idempotency, update, pinned files, UI, missing input")
