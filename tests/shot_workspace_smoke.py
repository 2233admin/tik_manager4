"""Use Tik's actual window, task selection, versions and project changes."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

with TemporaryDirectory() as temp:
    os.environ.update(USERPROFILE=temp, HOME=temp, TIK_PROFILE_ROOT=temp, QT_QPA_PLATFORM="offscreen")
    import tik_manager4
    from tik_manager4.core import utils
    from tik_manager4.objects.shot_outputs import MANIFEST
    from tik_manager4.objects.shot_states import ShotStates, digest
    from tik_manager4.ui.Qt import QtCore, QtGui, QtWidgets
    from tik_manager4.ui.dialog.settings_dialog import SettingsDialog
    from tik_manager4.ui.dialog.shot_provenance import Provenance
    from tik_manager4.ui.dialog.shot_capabilities import Capabilities
    from tik_manager4.ui.main import MainUI

    app = QtWidgets.QApplication([])
    root = Path(temp)
    with patch.dict(os.environ, TIK_PROFILE_ROOT=str(root.resolve())):
        assert Path(utils.get_home_dir()).samefile(root)
    with patch.dict(os.environ, TIK_PROFILE_ROOT="."):
        try:
            utils.get_home_dir()
        except ValueError:
            pass
        else:
            raise AssertionError("A relative profile root must not use the DCC working directory")
    commons = root / "Commons"
    commons.mkdir()
    tik = tik_manager4.initialize("Standalone", common_folder=str(commons))
    plugin = commons / "plugins" / "standalone" / "extension" / "studio_check.py"
    plugin.write_text(
        "from tik_manager4.dcc.extension_core import ExtensionCore\n"
        "class StudioCheck(ExtensionCore):\n"
        "    def execute(self):\n"
        "        self.add_function_to_main_menu(self.check, 'Studio Check')\n"
        "    def check(self):\n"
        "        self.parent.status_bar.showMessage(self.tik.project.name)\n",
        encoding="utf-8",
    )
    tik.dcc.collect_common_plugins()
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
    studio = next(a for a in menus["Standalone"].menu().actions() if a.text() == "Studio Check")
    studio.trigger()
    assert main.status_bar.currentMessage() == "Pilot"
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
    panel_type = type(tabs.panel)
    with patch.object(main.versions_mcv, "on_import") as action:
        next(a for a in menus["File"].menu().actions() if "Import Item" in a.text()).trigger()
        action.assert_called_once()
    app.processEvents()
    assert main.browser_layout.count() == 1 and main.native_browser.isVisible()
    assert not any(p.isVisible() for p in main.findChildren(panel_type))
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
    tabs.detail.reject()
    assert tabs.currentIndex() == tabs.BROWSER and main.native_browser.isVisible()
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

    # The project controls framing without changing shared preview defaults.
    manager = ShotStates(tik.project)
    image = manager.folder(first, "Render") / "Beauty" / "v001" / "Shot.000084.png"
    image.parent.mkdir(parents=True)
    wide = QtGui.QPixmap(512, 120)
    red = QtGui.QColor("red")
    wide.fill(red)
    assert wide.save(str(image))
    thumbnail = main.versions_mcv.info.thumbnail
    assert not thumbnail.fit_frame
    shared = commons / "preview_settings.json"
    original = shared.read_bytes()
    settings = SettingsDialog(tik, parent=main)
    combo = next(c for c in settings.findChildren(QtWidgets.QComboBox) if c.findText("Fit") >= 0)
    assert combo.currentText() == "Fill"
    combo.setCurrentText("Fit")
    settings.apply_settings(close_dialog=True)
    app.processEvents()
    assert shared.read_bytes() == original
    assert thumbnail.fit_frame
    thumbnail.set_media(str(image))
    view = thumbnail.grab().toImage()
    assert view.pixelColor(view.width() // 2, view.height() // 2) == red
    assert view.pixelColor(view.width() // 2, view.height() // 10) != red

    # Trace a frame back to v001 after v002 has been added under the same name.
    assert manager.add(first, "Layout", "Plate", source) != path
    manifest = image.parent / MANIFEST
    record = dict(
        settings={"format": "png", "frames": "84", "fps": 25},
        source=path.relative_to(manager.root).as_posix(), work_version=1, source_hash=digest(path),
        dependencies={}, engine="Cycles", frames=[84], files={image.name: digest(image)},
    )
    manifest.write_text(json.dumps(record))
    assert main.jump_to_task(first.parent_sub.id, first.id, "Layout")
    tabs.setCurrentIndex(tabs.MEDIA)
    media = tabs.detail
    media.select_output(image)
    media.debounce.stop()
    media.decode()
    stale = Provenance(media, image, 84)
    manifest.write_text(json.dumps(dict(record, work_version=2)))
    stale.locate.click()
    assert stale.jump is None and not stale.locate.isEnabled()
    wrong = Provenance(media, image, 84)
    wrong.locate.click()
    assert wrong.jump is None and not wrong.locate.isEnabled()
    # An identically named shot from a different sequence must never be selected.
    unrelated = manager.add(other, "Layout", "Plate", source)
    manifest.write_text(json.dumps(dict(record, source=unrelated.relative_to(manager.root).as_posix())))
    unrelated_dialog = Provenance(media, image, 84)
    unrelated_dialog.locate.click()
    assert not unrelated_dialog.jump and not unrelated_dialog.locate.isEnabled()
    manifest.write_text(json.dumps(record))

    def locate():
        dialog = app.activeModalWidget()
        if isinstance(dialog, Provenance) and dialog.locate.isVisible():
            dialog.locate.click()
        if app.activeModalWidget():
            app.activeModalWidget().reject()

    QtCore.QTimer.singleShot(0, locate)
    media.views[0].provenance()
    assert tabs.currentIndex() == tabs.BROWSER and main.categories_mcv.mode == 0
    assert main.versions_mcv.get_selected_version_number() == 1
    assert main.versions_mcv.base.get_last_version() == 2

    panel = Capabilities(tik, main)
    assert "studio_check" in panel.table.item(3, 2).text()
    assert panel.table.item(4, 2).text() == "kitsu、shotgrid"
    with patch.dict(os.environ, TIK_BLENDER_EXE="not-a-blender", TIK_HYTHON_EXE="not-a-hython"):
        panel.refresh()
        assert {panel.table.item(i, 1).text() for i in (6, 7, 8)} == {"未找到"}
    main.open_state_manager()
    assert tik.create_project(str(root / "Empty"), structure_template="empty") == 1
    main.on_set_project()
    assert not thumbnail.fit_frame and thumbnail.settings is tik.project.preview_settings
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
