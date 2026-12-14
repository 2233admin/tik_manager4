"""Run with a disposable profile. No credentials or shared projects are modified."""

from datetime import date
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch


with TemporaryDirectory(prefix="tik-studio-") as temp:
    os.environ.update(HOME=temp, USERPROFILE=temp, TIK_PROFILE_ROOT=temp, QT_QPA_PLATFORM="offscreen")
    import tik_manager4
    from tik_manager4.objects.asset_library import Library
    from tik_manager4.objects.production import Assignments
    from tik_manager4.objects.shot_states import ShotStates
    from tik_manager4.ui.main import MainUI
    from tik_manager4.ui.Qt import QtWidgets

    app = QtWidgets.QApplication([])
    root = Path(temp).resolve()
    shared = root / "shared"
    shared.mkdir()
    commons = root / "Commons"
    commons.mkdir()
    tik = tik_manager4.initialize("Standalone", common_folder=str(commons))
    tik.user.set("Admin", "1234")
    tik.user.create_new_user("Artist", "AT", "test", 1)
    assert tik.create_project(str(root / "Project"), structure_template="asset_sequence") == 1
    m = ShotStates(tik.project)
    a = m.shot("Street", "SH046", 59, 99, 25)
    b = m.shot("Other", "SH046", 1, 10, 25)
    test = TestCase()
    board = Assignments(tik.project)
    stale = Assignments(tik.project)
    assert "Artist" in board.users
    key = board.save(a, "Layout", "Artist", "2025-01-01", "2025-01-03", note="Camera")
    board.save(b, "Layout", "Admin")
    with test.assertRaises(RuntimeError):
        stale.save(a, "Fx", "Admin")
    with test.assertRaises(ValueError):
        board.save(a, "Fx", "Admin", "2025-01-03", "2025-01-01")
    with test.assertRaises(ValueError):
        board.save(a, "Fx", "Missing")
    tik.user.set("Artist", "test")
    board = Assignments(tik.project)
    assert [k for k, *_ in board.records(True, overdue=True, today=date(2025, 1, 4))] == [key]
    board.save(a, "Layout", "Artist", "2025-01-01", "2025-01-03", "待审", "Camera v002")
    with test.assertRaises(PermissionError):
        board.save(a, "Layout", "Admin")
    with test.assertRaises(PermissionError):
        board.save(a, "Layout", "Artist", "2025-01-01", "2025-01-03", "已完成")
    with test.assertRaises(PermissionError):
        Library(tik.project).mount(shared)
    tik.user.set("Admin", "1234")
    assert len(Assignments(tik.project).data["items"][key]["history"]) == 2

    catalog = Library(tik.project)
    original = shared / "模型 v1.usda"
    original.write_text("#usda 1.0\n")
    mounted = catalog.mount(shared)
    record = next(x for x in catalog.shared(mounted) if x)
    assert catalog.path(record) == original
    first, same = catalog.ingest([original, original])
    assert first == same and first["version"] == 1
    original.write_text("#usda 1.0\n# revised\n")
    second = catalog.ingest([original])[0]
    assert second["version"] == 2 and catalog.path(first).read_text() == "#usda 1.0\n"
    assert catalog.matches(second, latest=True) and not catalog.matches(first, latest=True)
    catalog.annotate(second, "街区, 道具", True)
    assert catalog.matches(second, "街区 模型", starred=True)
    catalog.unmount(mounted)
    assert original.is_file() and catalog.path(second).is_file()
    assert catalog.verified(second).read_bytes() == original.read_bytes()
    catalog.path(first).write_bytes(b"invalid data")
    with test.assertRaises(ValueError):
        catalog.verified(first)
    with test.assertRaises(ValueError):
        catalog.path({"path": "../other.txt"})
    print("PASS: assignments, roles, history, stale edits, shared assets and immutable copies", flush=True)

    with patch.object(MainUI, "support_splash"):
        ui = MainUI(tik)
    ui.resize(1630, 900)
    ui.show()
    app.processEvents()
    w = ui.workspace
    assert ui.jump_to_task(a.parent_sub.id, a.id)
    w.setCurrentIndex(w.ASSIGNMENTS)
    panel = w.detail
    assert panel.target.currentData() == a.id and panel.table.rowCount() == 2
    panel.mine.setChecked(True)
    assert panel.table.rowCount() == 1
    panel.mine.setChecked(False)
    panel.department.setCurrentText("Fx")
    panel.artist.setCurrentIndex(panel.artist.findData("Artist"))
    panel.save()
    panel.refresh()
    assert panel.table.rowCount() == 3
    panel.locate()
    assert w.currentIndex() == w.WORK and w.panel.department.currentText() == "Fx"
    w.setCurrentIndex(w.LIBRARY)
    library = w.detail
    library.table.selectRow(0)
    library.query.setText("道具")
    assert library.path() == catalog.path(second)
    library.label.setText("Curb")
    library.dest.setCurrentText("Layout")
    library.create_work()
    assert w.currentIndex() == w.WORK and w.panel.work_path().read_bytes() == original.read_bytes()
    assert ui.jump_to_task(b.parent_sub.id, b.id)
    w.setCurrentIndex(w.ASSIGNMENTS)
    assert w.detail.target.currentData() == b.id
    ui.close()
    app.processEvents()
    print("PASS: native navigation, task selection, search and library to work version")
