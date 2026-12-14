"""Exercise the actual standalone UI, queue and project with a disposable profile.

Run with the repository on PYTHONPATH and PySide6. Installing usd-core also
checks the published USD layer aliases and the read-only scene graph.
"""

import os
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

test = TestCase()
with TemporaryDirectory() as temp:
    os.environ.update(USERPROFILE=temp, HOME=temp, TIK_PROFILE_ROOT=temp, QT_QPA_PLATFORM="offscreen")
    import tik_manager4
    from tik_manager4.ui.Qt import QtWidgets, QtCore
    from tik_manager4.objects.shot_states import ShotStates
    from tik_manager4.objects.shot_profile import (
        DEFAULTS,
        compare_spec,
        frames,
        profile,
        save_profile,
        shot_spec,
        validate,
    )
    from tik_manager4.ui.dialog.shot_states import StateManager, Products
    from tik_manager4.ui.dialog.shot_options import Templates, Plan, Intake
    from tik_manager4.ui.dialog.shot_media import Alignment, Reference, collect, ShotMedia
    from tik_manager4.ui.dialog.scene_handoff import ShotSettings
    from tik_manager4.ui.dialog.usd_inspector import UsdInspector

    app = QtWidgets.QApplication([])
    root = Path(temp)
    commons = root / "Commons"
    commons.mkdir()
    tik = tik_manager4.initialize("Standalone", common_folder=str(commons))
    tik.user.set("Admin", "1234")
    assert tik.create_project(str(root / "Pilot"), structure_template="asset_sequence") == 1
    m = ShotStates(tik.project)
    view = StateManager(tik.project)
    assert not view.visible() and not view.inspect_button.isEnabled()
    assert frames("-5--1x2,0,2-8x2,2") == [-5, -3, -1, 0, 2, 4, 6, 8]
    for bad in ("", "12-8", "1-20x0", "1-9999999", "1-2,calc()", "1,"):
        with test.assertRaises(ValueError):
            frames(bad)
    defaults = profile(tik.project)
    assert defaults == DEFAULTS
    for invalid in (
        dict(input="Inputs/../@department@/@work@_v@version@.@ext@"),
        dict(input="Inputs/@work@_v@version@.@ext@"),
        dict(cache="Render/bad"),
        dict(render="Layout"),
        dict(render="CON"),
        dict(cache="C:/temp"),
        dict(review="@unknown@"),
        dict(label="bad/name"),
        dict(review=".hidden"),
    ):
        with test.assertRaises(ValueError):
            validate(dict(defaults, **invalid))
    editor = Templates(tik.project)
    editor.fields["label"].setText("Unit_@name@")
    editor.fields["review"].setText("Review/@shot@")
    editor.fields["input"].setText("Inputs/@department@/v@version@/@work@.@ext@")
    assert editor.save.isEnabled()
    editor.commit()
    assert profile(tik.project) == editor.values()
    with test.assertRaises(RuntimeError):
        save_profile(tik.project, defaults, defaults)
    one = m.shot("First", "SH046", 59, 99, 25)
    two = m.shot("Other", "SH046", 10, 20, 24)
    assert m.folder(one, "Review").is_dir()
    assert m.folder(one, "Review").name == "SH046"
    settings = ShotSettings(one)
    settings.fields["pre_handle"].setText("3")
    settings.fields["post_handle"].setText("2")
    settings.fields["width"].setText("1920")
    settings.fields["height"].setText("450")
    settings.commit()
    spec = shot_spec(one)
    assert spec["resolution"] == [1920, 450]
    rows = list(compare_spec(spec, dict(range=[56, 101], fps=24, resolution=None)))
    assert [r[3] for r in rows] == ["一致", "有差异", "未读取"]

    source = root / "test.usda"
    source.write_text(
        '#usda 1.0\n(\n    defaultPrim = "Shot"\n    startTimeCode = 56\n'
        "    endTimeCode = 101\n    framesPerSecond = 25\n    timeCodesPerSecond = 25\n"
        '    upAxis = "Y"\n    metersPerUnit = 1\n)\n'
        'def Xform "Shot"\n{\n    def Camera "Cam" {}\n}\n'
    )
    add = Intake(m, one, source, "Layout", "Plate", view)
    assert add.ok.isEnabled()
    add.notes.setText("Layout notes")
    add.commit()
    assert add.target.name == "SH046_Layout_Unit_Plate_v001.usda"
    other = m.add(two, "Layout", "Plate", source)
    m.queue(add.target, "Publish", comment="per-step")
    m.queue(other, "Publish")
    m.queue(add.target, "Input", "Fx")
    m.queue(other, "Input", "Fx")
    assert not m.preflight()
    assert m.preflight(2)
    assert m.preflight([2, 3])
    assert not list(m.root.rglob("*.tpub"))
    previews = list(m.preview([0, 2]))
    assert previews[0][2] == previews[1][1]
    assert previews[1][2].parent.name == "v001"
    collision = previews[1][2]
    collision.parent.mkdir(parents=True)
    collision.write_bytes(b"occupied")
    assert m.preflight([0, 2])
    view.reload_all()
    view.shots.setCurrentIndex(0)
    assert view.visible() == {0, 2}
    view.work_search.setText("plate standalone")
    assert view.work_path() == add.target
    view.work_search.setText("nothing matches")
    assert not view.files.currentData() and view.works.isRowHidden(0)
    view.work_search.clear()
    assert view.work_path() == add.target
    view.follow_source(2)
    assert view.dest.currentText() == "Fx"
    with test.assertRaises(ValueError):
        view.execute()
    assert collision.read_bytes() == b"occupied"
    assert not list(m.root.rglob("*.tpub"))
    collision.unlink()
    dialog = Plan(view.manager, view.visible(), view)
    assert dialog.table.rowCount() == 2
    assert str(collision) in dialog.table.item(1, 3).toolTip()
    view.kind.setCurrentIndex(2)
    assert view.visible() == {0}
    view.batch.setText("batch")
    view.execute()
    assert tik.project.snapshot_publisher.source_path is None
    assert not collision.exists()
    assert len(list(m.root.rglob("*.tpub"))) == 1
    assert not view.manager.rows[1].get("output")
    view.kind.setCurrentIndex(0)
    view.execute()
    assert collision.read_bytes() == source.read_bytes()
    # A completed publisher must not hide conflicts on an existing receive.
    collision.write_bytes(b"artist edit")
    assert view.manager.preflight(view.visible())
    with test.assertRaises(ValueError):
        view.execute()
    assert collision.read_bytes() == b"artist edit"
    collision.write_bytes(source.read_bytes())
    view.execute()
    stamp = view.manager.file.stat().st_mtime_ns
    view.execute()
    assert stamp == view.manager.file.stat().st_mtime_ns
    assert view.manager.status(view.manager.rows[2]) == "已完成"
    products = Products(view.task(), view)
    assert len(products.paths) == 1
    assert products.records[0][1].notes == "per-step"
    assert products.inspect_button.isEnabled()
    view.shots.setCurrentIndex(1)
    assert view.visible() == {1, 3}
    view.table.selectRow(3)
    view.edit(0)
    view.batch.setText("second unit")
    view.execute()
    assert not view.manager.rows[3].get("output")
    other_products = Products(view.task(), view)
    assert other_products.records[0][1].notes == "second unit"
    assert len(list(m.root.rglob("*.tpub"))) == 2
    with test.assertRaises(RuntimeError):
        m.check()  # an older window cannot overwrite newer queue edits
    view.scope.setCurrentIndex(1)
    assert view.visible() == {0, 1, 2, 3}
    view.kind.setCurrentIndex(1)
    assert view.visible() == {2, 3}
    view.table.selectRow(3)
    view.edit(0)
    view.execute()
    assert view.manager.path(view.manager.rows[3]["output"]) != collision
    assert len(list(m.root.rglob("*.tpub"))) == 2
    if find_spec("pxr") is None:
        print("OpenUSD checks skipped (optional pxr missing)")
    else:
        from tik_manager4.core.usd_layers import inspect_layer

        live = next(p for p in m.folder(one).rglob("*.usda") if p.parent.name == "LIVE")
        assert "\\" not in live.read_text()
        data = inspect_layer(live)
        assert data["range"] == [56, 101] and data["fps"] == 25
        assert data["axis"] == "Y" and data["meters"] == 1 and data["default_prim"] == "/Shot"
        assert data["types"]["Camera"] == 1 and not data["errors"] and len(data["layers"]) == 2
        inspect = UsdInspector(live, one)
        inspect.search.setText("camera")
        assert inspect.tree.currentItem().text(2) == "/Shot/Cam"
        assert not inspect.nodes["/Shot"].isHidden()
        assert inspect_layer(live, limit=1)["truncated"]
    for frame in ("0059", "0061", "v001", "v002"):
        (m.folder(one, "Review") / ("shot." + frame + ".png")).touch()
    items = collect(m, one)
    assert len(items) == 3
    seq = next(item[2] for item in items if isinstance(item[2], dict))
    assert set(seq) == {59, 61}
    media = ShotMedia(m, one)
    media.expression.setText("59-61x2,60")
    media.change_span()
    assert media.span == [59, 61, 60]
    media.slider.setValue(2)
    assert media.counter.text().startswith("F60")
    media.shutdown()
    original = root / "movie.mp4"
    original.touch()
    stale_reference = Reference(m, one, 59)
    alignment = Alignment(media.reference, items, media)
    alignment.path.setText(str(original))
    alignment.start.setValue(2097)
    alignment.partner.setCurrentIndex(1)
    alignment.commit()
    assert alignment.result(), alignment.note.text()
    assert media.reference.frame(84) == 2122
    with test.assertRaises(RuntimeError):
        stale_reference.save()
    assert not Reference(m, two, 10).path
    compare = ShotMedia(m, one)
    assert compare.views[0].original()
    assert compare.views[0].current().samefile(original)
    assert compare.direction.currentIndex() == 1
    compare.views[0].frame = 84
    assert compare.views[0].position() == 2121
    assert compare.views[1].choice.currentText() == alignment.partner.currentText()
    compare.direction.setCurrentIndex(0)
    compare.reference.save()
    compare.populate()
    assert not compare.views[0].original()
    assert original.exists() and not Reference(m, one, 59).path
    compare.shutdown()
    view.sequence.setText("Third")
    view.shot.setText("SH046")
    view.width_input.clear()
    view.height_input.clear()
    view.pre.setText("5")
    for i in range(view.departments.count()):
        item = view.departments.item(i)
        if item.text() not in ("Layout", "Comp"):
            item.setCheckState(QtCore.Qt.Unchecked)
    view.create()
    assert set(view.task().categories) == {"Layout", "Comp"}
    assert view.dest.count() == view.cat.count() == 2
    assert shot_spec(view.task())["pre_handle"] == 5
    assert not (view.manager.folder(view.task()) / "Lighting").exists()
    with test.assertRaises(ValueError):
        view.manager.shot("Third", "SH047", 1, 30, 25, categories=["Model"])
    print("PASS: shot isolation, templates, collisions, notes, idempotency, review, metadata and USD")
