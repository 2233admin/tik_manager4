"""Use Tik's actual window, task selection, versions and project changes."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

with TemporaryDirectory() as temp:
    os.environ.update(USERPROFILE=temp, HOME=temp, QT_QPA_PLATFORM="offscreen")
    import tik_manager4
    from tik_manager4.objects.shot_states import ShotStates
    from tik_manager4.ui.Qt import QtWidgets
    from tik_manager4.ui.dialog.shot_capabilities import Capabilities
    from tik_manager4.ui.main import MainUI

    app = QtWidgets.QApplication([])
    root = Path(temp)
    commons = root / "Commons"
    commons.mkdir()
    tik = tik_manager4.initialize("Standalone", common_folder=str(commons))
    tik.user.set("Admin", "1234")
    assert tik.create_project(str(root / "Pilot"), structure_template="asset_sequence") == 1
    manager = ShotStates(tik.project)
    first = manager.shot("First", "SH046", 59, 99, 25)
    other = manager.shot("Other", "SH046", 10, 20, 24)
    source = root / "Plate.usda"
    source.write_text("#usda 1.0\n")
    path = manager.add(first, "Layout", "Plate", source)
    manager.queue(path, "Publish")
    manager.run()
    with patch.object(MainUI, "support_splash"):
        main = MainUI(tik)
    main.show()
    app.processEvents()
    tabs = main.workspace
    sizes = main.splitter.sizes()
    assert tabs.panel is None and main.native_browser.isVisible()
    menus = {a.text(): a for a in main.menu_bar.actions()}
    assert {"File", "Shotgrid", "Kitsu", "UI Elements", "Purgatory", "Help"} <= menus.keys()
    assert any("Publish Scene" in a.text() for a in menus["File"].menu().actions())
    assert main.jump_to_task(first.parent_sub.id, first.id, "Layout")
    menus["State Manager"].trigger()
    assert not app.activeModalWidget() and main.tasks_mcv.task_view.isVisible()
    assert tabs.panel.visible() == {0}
    tabs.setCurrentIndex(tabs.WORK)
    assert tabs.panel.work_path().samefile(path)
    tabs.panel.department.setCurrentText("Fx")
    assert tabs.panel.works.isRowHidden(0) and not tabs.panel.files.currentData()
    tabs.panel.department.setCurrentIndex(0)
    assert tabs.panel.locate()
    assert not tabs.currentIndex() and main.versions_mcv.get_selected_version_number() == 1
    assert main.categories_mcv.mode == 0
    tabs.setCurrentIndex(tabs.PRODUCTS)
    assert tabs.detail.current().is_file()
    tabs.detail.department.setCurrentText("Fx")
    assert not tabs.detail.current()
    tabs.detail.department.setCurrentIndex(0)
    tabs.detail.latest.setChecked(True)
    with patch.object(main.versions_mcv, "on_import") as action:
        next(a for a in menus["File"].menu().actions() if "Import Item" in a.text()).trigger()
        action.assert_called_once()
    assert main.versions_mcv.get_selected_element_type() == "snapshot"
    assert main.categories_mcv.mode == 1 and main.versions_mcv.get_selected_version_number() == 1
    main.set_last_state()
    assert tik.user.last_work == tik.project.find_work_by_absolute_path(str(path))[0].id

    tabs.setCurrentIndex(tabs.PRODUCTS)
    assert main.jump_to_task(other.parent_sub.id, other.id)
    assert tabs.panel.task().id == other.id
    assert not tabs.detail.paths and not tabs.panel.visible()
    tabs.setCurrentIndex(tabs.MEDIA)
    assert tabs.detail.span == list(range(10, 21))
    media = tabs.detail
    assert main.jump_to_task(first.parent_sub.id, first.id)
    assert tabs.detail.span == list(range(59, 100))
    assert not media.loop.isActive() and not media.debounce.isActive()
    tabs.setCurrentIndex(tabs.PRODUCTS)
    tabs.detail.dest.setCurrentText("Fx")
    tabs.detail.receive()
    assert tabs.currentIndex() == tabs.QUEUE
    assert tabs.panel.visible() == {0, 1}
    assert tabs.panel.manager.rows[1]["policy"] == 1
    main.buttons_visibility.setChecked(False)
    tabs.reset()
    app.processEvents()
    assert main.native_browser.isVisible() and not main.work_buttons_frame.isVisible()
    assert main.splitter.widget(3).isVisible()
    assert main.splitter.sizes()[3] > 0 and sizes[3] > 0
    main.buttons_visibility.setChecked(True)
    assert main.work_buttons_frame.isVisible()
    main.open_state_manager()
    main.toggle_purgatory_mode(True)
    main.open_state_manager()
    assert not tabs.currentIndex() and not tabs.isEnabled()
    main.toggle_purgatory_mode(False)
    assert tabs.isEnabled()

    panel = Capabilities(tik, main)
    assert panel.table.item(4, 2).text() == "kitsu、shotgrid"
    with patch.dict(os.environ, TIK_BLENDER_EXE="not-a-blender", TIK_HYTHON_EXE="not-a-hython"):
        panel.refresh()
        assert {panel.table.item(i, 1).text() for i in (6, 7, 8)} == {"未找到"}
    main.open_state_manager()
    assert tik.create_project(str(root / "Empty"), structure_template="empty") == 1
    main.on_set_project()
    assert tabs.panel is None and tabs.currentIndex() == tabs.BROWSER
    tabs.setCurrentIndex(tabs.MEDIA)
    assert tabs.panel.manager.root.samefile(root / "Empty")
    assert not tabs.panel.shots.currentData()
    assert isinstance(tabs.detail, QtWidgets.QLabel)
    tabs.setCurrentIndex(tabs.CREATE)
    assert tabs.panel.tabs.currentIndex() == 2
    main.close()
    app.processEvents()
    print("PASS: native UI, version jumps, task isolation, tools, media teardown and project switch")
