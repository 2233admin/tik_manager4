"""Round-trip actual OTIO SDK data and exercise the native, offline review player."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import opentimelineio as otio


with TemporaryDirectory(prefix="tik-edit-") as temp:
    os.environ.update(HOME=temp, USERPROFILE=temp, TIK_PROFILE_ROOT=temp, QT_QPA_PLATFORM="offscreen")
    import tik_manager4
    from tik_manager4.objects import editorial as ed
    from tik_manager4.objects.playlists import Playlists
    from tik_manager4.objects.review_media import collect, make_clip, sequence_ref, source_frame
    from tik_manager4.objects.shot_states import ShotStates
    from tik_manager4.ui.main import MainUI
    from tik_manager4.ui.Qt import QtWidgets as W, QtGui

    app = W.QApplication([])
    root = Path(temp).resolve()
    (root / "Commons").mkdir()
    tik = tik_manager4.initialize("Standalone", common_folder=str(root / "Commons"))
    tik.user.set("Admin", "1234")
    assert tik.create_project(str(root / "Project"), structure_template="asset_sequence") == 1
    m = ShotStates(tik.project)
    a = m.shot("Street", "SH045", 1, 58, 25)
    b = m.shot("Street", "SH046", 59, 99, 25)
    test = TestCase()
    for task, files in [(a, ["镜头 45.png"]), (b, [f"frame.{i:04d}.png" for i in [83, 84, 85]])]:
        folder = m.folder(task, "Review")
        folder.mkdir(exist_ok=True, parents=True)
        for name in files:
            image = QtGui.QImage(12, 8, QtGui.QImage.Format_RGB32)
            image.fill(QtGui.QColor(16, 32, 48))
            assert image.save(str(folder / name))
    library = Playlists(tik.project)
    key = library.create("街区剪辑", 25, 1001)
    library.append(key, make_clip(m, a, collect(m, a)[0]))
    library.trim(key, 0, 2, 4)
    library.insert_gap(key, 1, 5)
    library.append(key, make_clip(m, b, collect(m, b)[0]))
    library.review(key, 0, 2, "需修改", "灯光", 84)
    assert source_frame(library.timeline(key)["tracks"]["children"][0]["children"][2], 1) == 84
    assert [(a, b) for a, b, *_ in ed.segments(library.timeline(key))] == [
        (1001, 1004),
        (1004, 1009),
        (1009, 1012),
    ]
    target = library.export(key, root / "check.otio")
    native = otio.adapters.read_from_file(str(target))
    assert native.duration().value == 11 and native.global_start_time.value == 1001
    assert native.tracks[0][0].source_range.start_time.value == 2
    assert isinstance(native.tracks[0][1], otio.schema.Gap)
    sequence = native.tracks[0][2].media_reference
    assert isinstance(sequence, otio.schema.ImageSequenceReference)
    assert sequence.target_url_for_image_number(1).endswith("frame.0084.png")
    paths = {n: m.root / f"rain.{n:04d}.png" for n in range(59, 100, 5)}
    reference = sequence_ref(paths, m.root, 25)
    ref = otio.adapters.read_from_string(json.dumps(reference))
    assert ref.number_of_images_in_sequence() == 9
    assert ref.target_url_for_image_number(5).endswith("rain.0084.png")
    assert ref.presentation_time_for_image_number(5).rescaled_to(25).value == 5
    reference.update(rate=25, available_range=ed.span(0, 45, 25))
    held = ed.clip("held", reference, 45, 25, meta={"frames": list(paths)})
    assert [ed.media_path(held, m.root, i) for i in range(45)] == [
        p for p in paths.values() for _ in range(5)
    ]
    assert source_frame(held, 1) == 59 and source_frame(held, 26) == 84
    held["source_range"] = ed.span(3, 9, 25)
    assert list(ed.sequence_samples(held)) == [(3, 2), (5, 5), (10, 2)]
    signed = {-1: m.root / "clip.-0001.png", 0: m.root / "clip.0000.png"}
    signed_ref = otio.adapters.read_from_string(json.dumps(sequence_ref(signed, m.root, 25)))
    assert signed_ref.target_url_for_image_number(0).endswith("clip.-0001.png")
    assert native.tracks[0][2].metadata[ed.TAG]["history"][0]["frame"] == 84
    sound_cut = ed.new("linked", 25)
    sound_cut["tracks"]["children"][0]["children"].extend(
        [
            ed.clip(
                "rush",
                dict(
                    OTIO_SCHEMA="ExternalReference.1",
                    target_url="rush.mp4",
                    available_range=ed.span(0, 58, 25),
                ),
                41,
                25,
                3,
                {"embedded_audio": True},
            ),
            ed.gap(6, 25),
        ]
    )
    exchange = ed.with_sound(sound_cut)
    assert len(sound_cut["tracks"]["children"]) == 1 and ed.with_sound(exchange) == exchange
    sound = ed.write(exchange, root / "sound.otio", m.root)
    audio = otio.adapters.read_from_file(str(sound)).tracks[1]
    assert audio.kind == "Audio" and audio[0].source_range.start_time.value == 3
    assert audio[0].duration().value == 41 and audio[1].duration().value == 6
    timecoded = ed.clip(
        "plate",
        dict(
            OTIO_SCHEMA="ExternalReference.1", target_url="plate.mov", available_range=ed.span(1001, 100, 25)
        ),
        12,
        25,
        1005,
    )
    assert source_frame(timecoded, ed.timing(timecoded).offset) == 1005
    track = otio.schema.Track(name="A1", kind=otio.schema.TrackKind.Audio)
    tr = otio.opentime.TimeRange(
        otio.opentime.RationalTime(0, 48000), otio.opentime.RationalTime(21120, 48000)
    )
    track.append(
        otio.schema.Clip(
            name="guide",
            media_reference=otio.schema.ExternalReference(
                target_url=(m.root / "sound track.wav").as_uri(), available_range=tr
            ),
            source_range=tr,
        )
    )
    native.tracks.append(track)
    native.tracks[0].markers.append(otio.schema.Marker(name="Check"))
    native.metadata["example"] = {"preserve": "tag"}
    otio.adapters.write_to_file(native, str(target))
    roundtrip = library.import_file(target)
    with test.assertRaises(ValueError):
        library.remove(roundtrip, 0)
    exported = library.export(roundtrip, m.root / "a and b.otio")
    result = otio.adapters.read_from_file(str(exported))
    assert result.metadata["example"]["preserve"] == "tag"
    assert result.tracks[1][0].media_reference.target_url == "sound track.wav"
    assert result.tracks[1][0].duration().rate == 48000 and result.tracks[0].markers[0].name == "Check"
    assert result.tracks[0][2].media_reference.target_url_for_image_number(0).endswith(".0083.png")
    isolated = library.extract_track(roundtrip, 0, "剪辑副本")
    library.split(isolated, 0, 1)
    library.duplicate(isolated, 0)
    library.move(isolated, 0, 2)
    library.remove(isolated, 0)
    assert len(library.timeline(roundtrip)["tracks"]["children"]) == 2
    assert len(list(ed.segments(library.timeline(isolated)))) == 4
    with test.assertRaises(ValueError):
        library.trim(key, 2, 0, 3)
    unsupported = ed.new("nested", 25)
    unsupported["tracks"]["children"][0]["children"].append({"OTIO_SCHEMA": "Transition.1"})
    with test.assertRaises(ValueError):
        library.create("nested", timeline=unsupported)
    with test.assertRaises(ValueError):
        ed.local_path("https://example.com/image.jpg", root)
    foreign = ed.new("outside", 25)
    foreign["tracks"]["children"][0]["children"].append(
        ed.clip(
            "outside", dict(OTIO_SCHEMA="ExternalReference.1", target_url=(root / "外部.mp4").as_uri()), 8, 25
        )
    )
    target.write_text(json.dumps(foreign))
    with test.assertRaises(PermissionError):
        library.import_file(target)
    foreign_key = library.import_file(target, external=True)
    with test.assertRaises(RuntimeError):
        stale = Playlists(tik.project)
        library.rename(foreign_key, "离线")
        stale.rename(foreign_key, "wrong")
    print(
        "PASS: official OTIO SDK, 1001 start, trims, gap, still, sequence, audio, marker, external and stale records"
    )

    with patch.object(MainUI, "support_splash"):
        ui = MainUI(tik)
    ui.resize(1600, 850)
    ui.show()
    assert ui.jump_to_task(a.parent_sub.id, a.id)
    w = ui.workspace
    w.setCurrentIndex(w.PLAYLISTS)
    assert w.currentIndex() == w.PLAYLISTS, ui.status_bar.currentMessage()
    panel = w.detail
    assert panel.key == key and panel.table.rowCount() == 3
    player = panel.player
    assert player.view.pixmap and player.task.id == a.id
    panel.note.setText("draft")
    panel.move(1)
    assert panel.note.text() == "draft" and player.row == 1
    panel.move(-1)
    panel.note.clear()
    player.play_loop.setChecked(True)
    for i in range(8):
        player.advance()
    assert player.row == 2 and panel.table.currentRow() == 2 and player.task.id == b.id
    assert player.view.current().name.endswith("0083.png")
    player.advance()
    assert player.view.frame == 84
    panel.note.setText("构图")
    panel.status.setCurrentText("通过")
    panel.review()
    assert "构图" in panel.history.toPlainText() and player.view.frame == 84
    player.play_loop.setChecked(True)
    player.advance()
    player.advance()
    assert not player.play_loop.isChecked() and player.view.frame == 85
    assert ui.jump_to_task(b.parent_sub.id, b.id)
    assert w.detail is panel and panel.task.id == b.id
    assert panel.media.currentIndex() >= 0, (panel.entries, panel.media.count(), panel.media.currentText())
    panel.add()
    assert panel.table.rowCount() == 4
    panel.player.step(1)
    panel.locate()
    assert w.currentIndex() == w.MEDIA and w.detail.span[w.detail.slider.value()] == 84
    media = w.detail
    with patch.object(W.QInputDialog, "getItem", return_value=("审片精选", True)):
        media.views[0].add_to_list(False)
    assert "审片精选" in media.info.text(), media.info.text()
    w.setCurrentIndex(w.PLAYLISTS)
    assert w.detail.lists.currentText() == "审片精选"
    w.detail.open_timeline(exported)
    assert w.detail.key != key and w.detail.table.rowCount() == 3
    assert len(w.detail.library.timeline(w.detail.key)["tracks"]["children"]) == 2
    panel = w.detail
    panel.player.scrub(1010)
    assert panel.row == 2 and panel.player.view.frame == 84
    original = panel.player.view.current()
    moved = m.root / "新位置"
    moved.mkdir()
    for n in [83, 85]:
        assert image.save(str(moved / f"frame.{n:04d}.png"))
    with patch.object(W.QFileDialog, "getExistingDirectory", return_value=str(moved)):
        with test.assertRaisesRegex(FileNotFoundError, "0084"):
            panel.relink()
        current = panel.library.timeline(panel.key)["tracks"]["children"][0]["children"][2]
        assert ed.media_path(current, m.root, 1) == original
        assert image.save(str(moved / "frame.0084.png"))
        panel.relink()
    assert panel.player.view.current() == moved / "frame.0084.png"
    assert panel.player.slider.value() == 1010 and "灯光" in panel.history.toPlainText()
    moved_file = panel.library.export(panel.key, m.root / "relocated.otio")
    moved_ref = otio.adapters.read_from_file(str(moved_file)).tracks[0][2].media_reference
    assert moved_ref.target_url_for_image_number(1) == "新位置/frame.0084.png"
    print("PASS: sparse timing, signed frame numbers, sequence relink, missing-frame rollback and review")
    w.detail.reload(foreign_key)
    assert "离线" in w.detail.player.view.image.text()
    w.detail.player.play_loop.click()
    w.detail.player.advance()
    assert not w.detail.player.play_loop.isChecked()
    w.reset()
    ui.close()
    app.processEvents()
    print("PASS: native cut playback, cross-shot selection, gap, frame note, stop, locate and review-to-list")
