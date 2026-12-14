"""Review playlists and editorial exchange in the shared task browser."""

import re

from tik_manager4.objects import editorial as ed
from tik_manager4.objects.playlists import Playlists
from tik_manager4.objects.production import task_name
from tik_manager4.objects.review_media import collect, make_clip, source_frame
from tik_manager4.objects.shot_profile import shot_spec
from tik_manager4.ui.dialog.playlist_player import PlaylistPlayer
from tik_manager4.ui.dialog.shot_options import button
from tik_manager4.ui.Qt import QtCore, QtWidgets as W

Qt = QtCore.Qt


def combo():
    field = W.QComboBox()
    field.setMinimumContentsLength(8)
    field.setSizeAdjustPolicy(W.QComboBox.AdjustToMinimumContentsLengthWithIcon)
    field.setSizePolicy(W.QSizePolicy.Expanding, W.QSizePolicy.Fixed)
    return field


def add_current(review, view, trimmed=False):
    """Send the selected side of A/B to a named playlist."""
    review.play_loop.setChecked(False)
    try:
        if view.choice.currentIndex() < 0 or view.original():
            raise ValueError("请选择项目内的审片版本")
        entry = view.items[view.choice.currentIndex()]
        item = make_clip(
            review.manager, review.task, entry, review.span if trimmed else None
        )
        lists = Playlists(review.manager.project)
        names = [record["timeline"]["name"] for record in lists.lists.values()]
        title, ok = W.QInputDialog.getItem(
            review, "加入播放列表", "选择列表或输入新名称", names, 0, True
        )
        if not ok or not title.strip():
            return
        if title in names:
            key = list(lists.lists)[names.index(title)]
            lists.append(key, item)
        else:
            timeline = ed.new(title, ed.timing(item).fps)
            timeline["tracks"]["children"][0]["children"].append(item)
            key = lists.create(title, timeline=timeline)
        review.info.setText("已加入播放列表  ·  " + lists.timeline(key)["name"])
        host = review.window()
        if hasattr(host, "workspace"):
            host.workspace.last_playlist = key
    except Exception as exc:
        review.info.setText(str(exc))


class PlaylistView(W.QWidget):
    def __init__(self, owner):
        super().__init__(owner)
        self.owner, self.manager = owner, owner.manager
        self.library = Playlists(self.manager.project)
        self.task = None
        self.entries, self.parts = [], []
        self.fps = 25
        self.drafts = {}
        self.previous = None
        self.setAcceptDrops(True)
        layout = W.QVBoxLayout(self)
        self.lists, self.tracks = combo(), combo()
        self.caption = W.QLabel()
        self.caption.setTextFormat(Qt.PlainText)
        listing = self.menu(
            "列表",
            [
                ("新建…", self.create),
                ("重命名…", self.rename),
                ("起始帧…", self.start_frame),
                ("将当前视频轨另存为列表…", self.extract),
                ("删除列表…", self.delete),
            ],
        )
        exchange = [
            ("导入 OTIO…", self.import_file),
            ("导出本机 OTIO（绝对路径）…", lambda: self.export(True)),
            ("导出便携 OTIO（相对路径）…", lambda: self.export(False)),
        ]
        if owner.workspace.host.tik.dcc.name.lower() == "blender":
            exchange += [
                ("送到新剪辑场景", self.send),
                ("读取当前剪辑场景", self.receive),
            ]
        owner.line(
            layout,
            "播放列表",
            self.lists,
            listing,
            "轨道",
            self.tracks,
            self.caption,
            self.menu("OTIO", exchange),
            ("刷新", self.refresh),
        )
        self.media = combo()
        self.shot = W.QLabel()
        self.shot.setTextFormat(Qt.PlainText)
        self.shot.setMaximumWidth(185)
        owner.line(
            layout,
            self.shot,
            self.media,
            ("加入片段", self.add),
            ("上移", lambda: self.move(-1)),
            ("下移", lambda: self.move(1)),
            self.menu(
                "剪辑",
                [
                    ("裁切入点和出点…", self.trim),
                    ("在播放头切开", self.split),
                    ("插入空段…", self.gap),
                    ("复制片段", self.duplicate),
                    ("重新关联媒体…", self.relink),
                    ("移除片段", self.remove),
                ],
            ),
        )
        split = W.QSplitter(Qt.Horizontal)
        layout.addWidget(split, 1)
        left = W.QWidget()
        column = W.QVBoxLayout(left)
        column.setContentsMargins(0, 0, 0, 0)
        self.table = W.QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["片段", "帧数", "状态", "时间线"])
        self.table.setEditTriggers(W.QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(W.QAbstractItemView.SelectRows)
        self.table.setSelectionMode(W.QAbstractItemView.SingleSelection)
        self.table.horizontalHeader().setSectionResizeMode(0, W.QHeaderView.Stretch)
        self.table.setAlternatingRowColors(True)
        for n, width in enumerate([50, 65, 91], start=1):
            self.table.setColumnWidth(n, width)
        column.addWidget(self.table, 3)
        self.history = W.QPlainTextEdit()
        self.history.setReadOnly(True)
        self.history.setPlaceholderText("当前片段的审片记录")
        self.history.setMaximumHeight(132)
        column.addWidget(self.history, 1)
        self.note = W.QLineEdit()
        self.note.setPlaceholderText("在当前帧写审片意见")
        self.note.setMaxLength(4000)
        column.addWidget(self.note)
        self.status = W.QComboBox()
        self.status.addItems(self.library.statuses)
        owner.line(
            column, self.status, ("保存意见", self.review), ("定位审片", self.locate)
        )
        split.addWidget(left)
        self.player = PlaylistPlayer(self)
        split.addWidget(self.player)
        split.setSizes([410, 720])
        split.setStretchFactor(1, 1)
        self.lists.currentIndexChanged.connect(lambda *_: owner.safe(self.list_changed))
        self.tracks.currentIndexChanged.connect(lambda *_: owner.safe(self.populate))
        self.table.currentCellChanged.connect(lambda i, *_: self.player.choose(i))
        self.table.cellDoubleClicked.connect(lambda *_: owner.safe(self.trim))
        self.player.changed.connect(self.highlight)
        self.follow_task(owner.shots.currentData())
        self.reload(getattr(owner.workspace, "last_playlist", None))

    def menu(self, text, actions):
        control = button(text, lambda: None)
        menu = W.QMenu(control)
        for label, fn in actions:
            menu.addAction(label).triggered.connect(
                lambda checked=False, action=fn: self.owner.safe(action)
            )
        control.setMenu(menu)
        return control

    @property
    def key(self):
        return self.lists.currentData()

    @property
    def track(self):
        return self.tracks.currentData()

    @property
    def row(self):
        if self.player.row < 0:
            raise ValueError("请先选择片段")
        return self.player.row

    def follow_task(self, task):
        self.task = task
        self.shot.setText(task.name if task else "左侧选择任务")
        self.shot.setToolTip(task_name(task) if task else "")
        self.entries = collect(self.manager, task) if task else []
        self.media.clear()
        for role, name, _ in self.entries:
            self.media.addItem(f"{role}  ·  {name}")
        self.media.setPlaceholderText("暂无审片文件")
        if self.entries:
            self.media.setCurrentIndex(0)

    def linked_task(self, item, path):
        if not path:
            return None
        meta = item.get("metadata", {}).get(ed.TAG, {})
        if meta.get("task_id") is not None:
            try:
                task = self.library.task(meta["task_id"])
                if self.manager.folder(task) in path.parents:
                    return task
            except (ValueError, TypeError):
                pass
        if not path.is_relative_to(self.manager.root):
            return None
        for folder in path.parents:
            if folder == self.manager.root:
                break
            if folder.name in ("Review", "Render"):
                sub = self.manager.project.find_sub_by_path(
                    folder.parent.parent.relative_to(self.manager.root).as_posix()
                )
                if sub and sub != -1:
                    sub.scan_tasks()
                    return sub.tasks.get(folder.parent.name)
        return None

    def refresh(self):
        self.library = Playlists(self.manager.project)
        self.follow_task(self.owner.shots.currentData())
        self.reload(self.key)

    def reload(self, selected=None):
        self.lists.blockSignals(True)
        self.lists.clear()
        for key, entry in self.library.lists.items():
            self.lists.addItem(entry["timeline"]["name"], key)
        self.lists.setCurrentIndex(max(0, self.lists.findData(selected)))
        self.lists.blockSignals(False)
        self.list_changed()

    def list_changed(self):
        self.owner.workspace.last_playlist = self.key
        self.tracks.blockSignals(True)
        self.tracks.clear()
        if self.key:
            timeline = self.library.timeline(self.key)
            tracks = timeline["tracks"]["children"]
            for i in ed.validate(timeline):
                self.tracks.addItem(tracks[i].get("name") or f"V{i + 1}", i)
            count = sum(t["kind"] == "Audio" for t in tracks)
            self.tracks.setToolTip(f"保留 {count} 条音轨，审片预览仅播放所选视频轨")
        self.tracks.blockSignals(False)
        self.populate()

    def populate(self, row=0, frame=None):
        self.player.pause()
        self.parts = []
        self.owner.message.clear()
        if self.key and self.track is not None:
            timeline = self.library.timeline(self.key)
            self.fps = ed.frame_rate(timeline)
            self.parts = list(ed.segments(timeline, self.track))
        self.table.blockSignals(True)
        self.table.setRowCount(0)
        self.table.setRowCount(len(self.parts))
        for i, (a, b, item, src) in enumerate(self.parts):
            gap = ed.is_gap(item)
            path = ed.media_path(item, self.manager.root, src.offset)
            label = (
                "空段" if gap else item.get("name") or (path.name if path else "离线")
            )
            meta = item.get("metadata", {}).get(ed.TAG, {})
            status = (
                ""
                if gap
                else meta.get("status", "待审")
                if path and path.is_file()
                else "离线"
            )
            if not item.get("enabled", True):
                status = "停用"
            for j, text in enumerate([label, str(b - a), status, f"{a} – {b - 1}"]):
                field = W.QTableWidgetItem(text)
                if path:
                    field.setToolTip(
                        f"{path}\n媒体入点 {src.offset}  ·  "
                        f"出点 {src.offset + src.duration - 1}"
                    )
                self.table.setItem(i, j, field)
        self.table.blockSignals(False)
        duration = self.parts[-1][1] - self.parts[0][0] if self.parts else 0
        self.caption.setText(
            f"{duration} 帧  ·  {self.fps:g} fps" if self.key else "新建列表或导入 OTIO"
        )
        if self.parts and frame is None:
            frame = self.parts[min(max(0, row), len(self.parts) - 1)][0]
        self.player.reset(self.parts, self.fps, frame)
        if not self.parts:
            self.highlight(-1)

    def highlight(self, row):
        self.table.blockSignals(True)
        if row >= 0:
            self.table.selectRow(row)
        self.table.blockSignals(False)
        if self.previous and self.note.text():
            self.drafts[self.previous] = self.note.text()
        info = (
            self.parts[row][2].get("metadata", {}).get(ed.TAG, {}) if row >= 0 else {}
        )
        self.previous = (
            (self.key, self.track, info.get("occurrence", row)) if row >= 0 else None
        )
        self.note.setText(self.drafts.pop(self.previous, ""))
        self.history.clear()
        if row < 0:
            return
        self.status.setCurrentText(info.get("status", "待审"))
        self.history.setPlainText(
            "\n".join(
                f"{x['time'][:10]}  {x['author']}  ·  F{x['frame']}  ·  "
                f"{x['status']}  {x['note']}"
                for x in reversed(info.get("history", []))
            )
        )

    def create(self):
        name, ok = W.QInputDialog.getText(self, "新建播放列表", "名称")
        if ok:
            fps = (shot_spec(self.task).get("fps") if self.task else None) or 25
            self.reload(self.library.create(name, fps))

    def rename(self):
        current = self.library.timeline(self.key)["name"]
        name, ok = W.QInputDialog.getText(
            self, "重命名列表", "名称", W.QLineEdit.Normal, current
        )
        if ok:
            self.library.rename(self.key, name)
            self.lists.setItemText(self.lists.currentIndex(), name.strip())

    def start_frame(self):
        timeline = self.library.timeline(self.key)
        old = (timeline.get("global_start_time") or {}).get("value", 0)
        value, ok = W.QInputDialog.getInt(
            self, "时间码", "时间线起始帧", round(old), -10000000, 10000000
        )
        if ok:
            self.library.set_start(self.key, value)
            self.populate()

    def extract(self):
        timeline = self.library.timeline(self.key)
        name, ok = W.QInputDialog.getText(
            self,
            "另存视频轨",
            "列表名称",
            W.QLineEdit.Normal,
            timeline["name"] + " · " + self.tracks.currentText(),
        )
        if ok:
            self.reload(self.library.extract_track(self.key, self.track, name))

    def delete(self):
        name = self.library.timeline(self.key)["name"]
        if (
            W.QMessageBox.question(
                self, "删除列表", f"删除「{name}」及其审片记录？媒体文件将保留。"
            )
            == W.QMessageBox.Yes
        ):
            self.library.delete(self.key)
            self.reload()

    def add(self):
        if self.media.currentIndex() < 0:
            raise ValueError("在左侧选择任务，再选择媒体版本")
        if not self.key:
            self.create()
        if self.key:
            item = make_clip(
                self.manager, self.task, self.entries[self.media.currentIndex()]
            )
            self.library.append(self.key, item)
            self.populate(len(self.parts))

    def move(self, offset):
        target = self.row + offset
        self.library.move(self.key, self.row, target)
        self.populate(target)

    def trim(self):
        _, _, item, src = self.parts[self.row]
        dialog = W.QDialog(self)
        dialog.setWindowTitle("片段裁切")
        form = W.QFormLayout(dialog)
        first, last = W.QSpinBox(), W.QSpinBox()
        for field, value in (
            (first, src.offset),
            (last, src.offset + src.duration - 1),
        ):
            field.setRange(
                0, ed.MAX_FRAMES - 1 if ed.is_gap(item) else src.capacity - 1
            )
            field.setValue(value)
        first.setEnabled(not ed.is_gap(item))
        form.addRow("媒体入点（从 0 起）", first)
        form.addRow("媒体出点（含此帧）", last)
        output = W.QLabel()
        form.addRow(output)
        controls = W.QDialogButtonBox(W.QDialogButtonBox.Ok | W.QDialogButtonBox.Cancel)
        controls.accepted.connect(dialog.accept)
        controls.rejected.connect(dialog.reject)
        form.addRow(controls)

        def changed(*_):
            a, b = first.value(), last.value()
            text = f"{b - a + 1} 帧"
            if not ed.is_gap(item):
                text += f"  ·  F{source_frame(item, a)} – F{source_frame(item, b)}"
            output.setText(text if a <= b else "出点需晚于或等于入点")
            controls.button(W.QDialogButtonBox.Ok).setEnabled(a <= b)

        self.player.pause()
        first.valueChanged.connect(changed)
        last.valueChanged.connect(changed)
        changed()
        if dialog.exec_():
            self.library.trim(self.key, self.row, first.value(), last.value())
            self.populate(self.row)

    def split(self):
        _, _, _, src = self.parts[self.row]
        self.library.split(self.key, self.row, self.player.index - src.offset)
        self.populate(self.row + 1)

    def gap(self):
        value, ok = W.QInputDialog.getInt(
            self, "插入空段", "在所选片段后插入的帧数", round(self.fps), 1, 100000
        )
        if ok:
            index = self.player.row + 1
            self.library.insert_gap(self.key, index, value)
            self.populate(index)

    def duplicate(self):
        self.library.duplicate(self.key, self.row)
        self.populate(self.row + 1)

    def remove(self):
        index = self.row
        if (
            W.QMessageBox.question(self, "移除片段", "移除所选片段？媒体文件将保留。")
            == W.QMessageBox.Yes
        ):
            self.library.remove(self.key, index)
            self.populate(index)

    def relink(self):
        self.player.pause()
        row = self.row
        item = self.parts[row][2]
        if ed.is_gap(item):
            raise ValueError("请选择可关联的媒体片段")
        if "target_url_base" in ed.reference(item):
            path = W.QFileDialog.getExistingDirectory(
                self, "关联序列帧目录", str(self.manager.root)
            )
        else:
            path = W.QFileDialog.getOpenFileName(
                self, "关联本地文件", str(self.manager.root)
            )[0]
        if path:
            self.library.relink(self.key, self.track, row, path)
            self.populate(row, frame=self.player.slider.value())

    def review(self):
        self.player.pause()
        self.library.review(
            self.key,
            self.track,
            self.row,
            self.status.currentText(),
            self.note.text(),
            self.player.view.frame,
        )
        self.note.clear()
        self.populate(frame=self.player.slider.value())
        self.owner.message.setText("已记录当前帧的意见")

    def locate(self):
        task, path, frame = (
            self.player.task,
            self.player.view.current(),
            self.player.view.frame,
        )
        if not task or not path:
            raise ValueError("片段未关联本项目的镜头")
        workspace = self.owner.workspace
        workspace.review(task, path)
        if frame in workspace.detail.span:
            workspace.detail.slider.setValue(workspace.detail.span.index(frame))

    def import_file(self):
        path = W.QFileDialog.getOpenFileName(
            self, "导入剪辑", str(self.manager.root), "OpenTimelineIO (*.otio)"
        )[0]
        if path:
            self.open_timeline(path)

    def dragEnterEvent(self, event):
        urls = event.mimeData().urls()
        if (
            len(urls) == 1
            and urls[0].isLocalFile()
            and urls[0].toLocalFile().lower().endswith(".otio")
        ):
            event.setDropAction(Qt.CopyAction)
            event.accept()

    def dropEvent(self, event):
        path = event.mimeData().urls()[0].toLocalFile()
        self.owner.safe(lambda: self.open_timeline(path))
        event.setDropAction(Qt.CopyAction)
        event.accept()

    def open_timeline(self, path):
        self.player.pause()
        try:
            key = self.library.import_file(path)
        except PermissionError:
            if (
                W.QMessageBox.question(
                    self,
                    "外部素材",
                    "时间线引用项目外的本地文件。确认来源可信并关联这些文件？",
                )
                != W.QMessageBox.Yes
            ):
                return
            key = self.library.import_file(path, external=True)
        self.reload(key)

    def export(self, absolute=True):
        name = re.sub(r'[\\/:*?"<>|]', "_", self.library.timeline(self.key)["name"])
        if not absolute:
            name += "_relative"
        path = W.QFileDialog.getSaveFileName(
            self,
            "导出剪辑",
            str(self.manager.root / (name + ".otio")),
            "OpenTimelineIO (*.otio)",
        )[0]
        if path:
            self.library.export(self.key, path, absolute=absolute)
            self.owner.message.setText("已导出 " + path)

    def send(self):
        from tik_manager4.dcc.blender.editorial import to_sequencer

        self.player.pause()
        scene = to_sequencer(self.library.timeline(self.key), self.manager.root)
        self.owner.message.setText("已新建剪辑场景 " + scene.name + "，请在宿主保存")

    def receive(self):
        from tik_manager4.dcc.blender.editorial import from_sequencer

        timeline = from_sequencer(self.manager.root)
        name, ok = W.QInputDialog.getText(
            self, "读取当前剪辑", "新列表名称", W.QLineEdit.Normal, timeline["name"]
        )
        if ok:
            self.reload(self.library.create(name, timeline=timeline))

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Space and not self.note.hasFocus():
            self.player.play_loop.click()
        elif event.key() in (Qt.Key_Left, Qt.Key_Right) and not self.note.hasFocus():
            self.player.step(1 if event.key() == Qt.Key_Right else -1)
        else:
            super().keyPressEvent(event)

    def shutdown(self):
        self.player.shutdown()
