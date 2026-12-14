"""Headless review checks. Run in a fresh process with PySide6 on PYTHONPATH."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

test = TestCase()
with TemporaryDirectory(prefix="tik-review-test-") as temp:
    os.environ.update(HOME=temp, USERPROFILE=temp, TIK_PROFILE_ROOT=temp, QT_QPA_PLATFORM="offscreen")
    import tik_manager4
    from tik_manager4.ui.Qt import QtWidgets, QtGui, QtCore
    from tik_manager4.objects.shot_states import ShotStates, digest
    from tik_manager4.objects.shot_outputs import MANIFEST
    from tik_manager4.objects.shot_exr import read_header
    from tik_manager4.ui.dialog.shot_media import ShotMedia, collect, product
    from tik_manager4.ui.dialog.review_shelf import ReviewShelf
    from tik_manager4.ui.dialog.shot_progress import OutputProgress

    root = Path(temp)
    (root / "Commons").mkdir()
    app = QtWidgets.QApplication([])
    tik = tik_manager4.initialize("Standalone", common_folder=str(root / "Commons"))
    tik.user.set("Admin", "1234")
    assert tik.create_project(str(root / "Pilot"), structure_template="asset_sequence") == 1
    m = ShotStates(tik.project)
    task = m.shot("SQ05", "SH010", 40, 44, 25)
    folder = m.folder(task, "Review")
    render = m.folder(task, "Render")
    p = QtGui.QPixmap(160, 90)

    def still(path, color):
        p.fill(QtGui.QColor(color))
        path.parent.mkdir(parents=True, exist_ok=True)
        assert p.save(str(path))
        return path

    a = still(folder / "a.png", "red")
    b = still(folder / "b.png", "blue")
    still(render / ".tik-output-unsaved" / "hidden.png", "black")
    assert len(collect(m, task)) == 2
    panel = ShotMedia(m, task)
    panel.resize(1200, 700)
    panel.show()
    app.processEvents()
    panel.direction.setCurrentIndex(2)
    panel.debounce.stop()
    panel.decode()
    app.processEvents()
    canvas = panel.canvas
    assert canvas.isVisible()
    assert panel.views[0].current() == a and panel.views[1].current() == b
    for mode, x, y in ((2, 60, 0), (3, 0, 45)):
        panel.direction.setCurrentIndex(mode)
        image = canvas.grab().toImage()
        cx, cy = image.width() // 2, image.height() // 2
        assert image.pixelColor(cx - x, cy - y).red() > 245
        assert image.pixelColor(cx + x, cy + y).blue() > 245
    panel.direction.setCurrentIndex(4)
    mixed = canvas.grab().toImage().pixelColor(cx, cy)
    assert 120 <= mixed.red() <= 135 and 120 <= mixed.blue() <= 135
    panel.direction.setCurrentIndex(5)
    difference = canvas.grab().toImage().pixelColor(cx, cy)
    assert difference.red() > 240 and difference.blue() > 240 and difference.green() < 10
    panel.direction.setCurrentIndex(1)
    panel.two.setChecked(False)
    assert not canvas.isVisible() and panel.views[0].image.isVisible()
    panel.play_loop.click()
    panel.debounce.stop()
    panel.advance()
    assert panel.slider.value() == 1
    panel.play_loop.click()
    panel.debounce.stop()
    panel.decode()
    panel.notes.save(44, "Check position")
    panel.expression.setText("40-42")
    panel.change_span()
    panel.notes.jump(1)
    assert panel.span[panel.slider.value()] == 44

    shelf = ReviewShelf(panel)
    shelf.timer.stop()
    for _ in range(3):
        shelf.decode_next()
    assert all(shelf.grid.item(i).data(QtCore.Qt.UserRole) for i in range(2))
    ref = still(root / "external.png", "green")
    before = digest(ref)
    shelf.add_paths([ref, ref, root / "missing.png", root / "ignored.txt"])
    assert len(shelf.entries) == 3 and len(panel.views[0].items) == len(panel.views[1].items) == 3
    shelf.change(tags=["evening", "夜景"])
    shelf.toggle_star()
    shelf.search.setText("#夜景")
    assert shelf.count.text() == "1 / 3 组"
    shelf.assign(1)
    assert panel.two.isChecked() and panel.views[1].current() == ref
    shelf.shutdown()
    panel.close()

    panel = ShotMedia(m, task)
    shelf = ReviewShelf(panel)
    assert panel.notes.notes == {"44": "Check position"}
    panel.notes.save(44, "")
    assert not panel.notes.notes
    shelf.starred.setChecked(True)
    assert shelf.count.text() == "1 / 3 组"
    assert digest(ref) == before and not list(m.root.rglob("external.png"))
    shelf.change(tags=[])
    shelf.toggle_star()
    assert shelf.count.text() == "0 / 3 组"
    shelf.shutdown()
    panel.shutdown()

    folder = render / "Test" / "v001"
    frames = [42, 44, 40]
    images = [still(folder / f"Shot.{number:06}.png", "red") for number in frames]
    from tik_manager4.ui.dialog.shot_provenance import Provenance

    source = render / "Scene.blend"
    source.write_bytes(b"source")
    data = dict(
        settings={"format": "png", "frames": "42,44,40", "fps": 25},
        source=source.relative_to(m.root).as_posix(),
        source_hash=digest(source),
        dependencies={},
        engine="Cycles",
        frames=frames,
        files={p.name: digest(p) for p in images},
    )
    (folder / MANIFEST).write_text(json.dumps(data))
    assert product(images[0])["indices"] == {42: 0, 44: 1, 40: 2}
    panel = ShotMedia(m, task)
    panel.select_output(images[0])
    assert panel.span == frames
    panel.debounce.stop()
    panel.decode()
    assert panel.views[0].current() == images[0]
    provenance = Provenance(panel, images[0], 42)
    assert len(provenance.targets) == 2
    provenance.verify()
    assert all(i.text(2) == "一致" for i, *_ in provenance.targets)
    source.write_bytes(b"changed")
    provenance.verify()
    assert provenance.targets[0][0].text(2) == "已变化"
    (folder / MANIFEST).write_text("corrupted")
    assert product(images[0]) == {"invalid": True}
    with test.assertRaises(ValueError):
        read_header(images[0])
    panel.shutdown()
    still(root / "frame_000000.png", "blue")
    local = OutputProgress(
        dict(
            scene="Shot.blend",
            numbers=[40, 41],
            media_folder=temp,
            action="Playblast",
            media=dict(
                camera="Camera",
                name="Test",
                layer="Layer",
                size=[160, 90],
                fps=25,
                format="png",
                frames="40-41",
            ),
        ),
        None,
    )
    local.update_frame(1, 2, 41, False)
    assert local.last == 0 and local.bar.value() == 1 and local.preview.pixmap
    local.reject()
    assert local.cancelled
    local.shutdown()
    print(
        "PASS native wipe, dissolve, playback, contact sheet, tags, favorites, frame mapping and cancellation"
    )
