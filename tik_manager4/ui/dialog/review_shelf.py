"""A shot's media contact sheet with thumbnails, favorites and tags."""

import json
from pathlib import Path
from uuid import uuid4

from tik_manager4.ui.Qt import QtCore, QtGui, QtWidgets as W
from tik_manager4.ui.dialog.shot_media import (
    MOVIES,
    STILLS,
    SEQUENCE,
    MediaView,
    product,
)
from tik_manager4.ui.dialog.shot_options import button


def representative(record):
    """Use the middle frame of a sequence for thumbnails."""
    return (
        record[sorted(record)[len(record) // 2]] if isinstance(record, dict) else record
    )


def references(paths):
    """Group selected files without scanning external directories."""
    groups = {}
    result = []
    for path in dict.fromkeys(paths):
        if path.suffix.lower() not in STILLS | MOVIES or not path.is_file():
            continue
        match = SEQUENCE.fullmatch(path.stem)
        if match and path.suffix.lower() in STILLS:
            key = path.with_name(match[1] + "#" * len(match[2]) + path.suffix)
            groups.setdefault(key, {})[int(match[2])] = path
        else:
            result.append(("参考", path.name, path))
    for key, record in groups.items():
        if len(record) == 1:
            path = representative(record)
            result.append(("参考", path.name, path))
        else:
            result.append(
                ("参考", f"{key.name}  [{min(record)}–{max(record)}]", record)
            )
    return result


class ReviewShelf(W.QDialog):
    """One decoder at a time. Closing the dialog stops any outstanding thumbnail."""

    def __init__(self, panel):
        super().__init__(panel)
        self.panel, self.manager, self.reference = panel, panel.manager, panel.reference
        self.file = (
            Path(self.manager.project.database_path)
            / "review_shelf"
            / f"{panel.task.id}.json"
        )
        self.original = self.file.read_bytes() if self.file.is_file() else None
        self.notes = json.loads(self.original) if self.original else {}
        if not isinstance(self.notes, dict):
            raise ValueError("收藏记录格式无效")
        self.setWindowTitle(f"{panel.task.name}  ·  素材库")
        self.resize(1170, 750)
        self.setAcceptDrops(True)
        layout = W.QVBoxLayout(self)
        top = W.QHBoxLayout()
        self.search = W.QLineEdit()
        self.search.setPlaceholderText("搜文件、版本、路径或 #标签")
        self.kind = W.QComboBox()
        self.kind.addItems(["全部类型", "视频", "图像序列", "静帧", "EXR"])
        self.starred = W.QCheckBox("只看收藏")
        for widget in (
            self.search,
            self.kind,
            self.starred,
            button("添加参考…", self.browse),
            button("浏览目录…", self.browse_folder),
        ):
            top.addWidget(widget, 1 if widget is self.search else 0)
        layout.addLayout(top)
        self.grid = W.QListWidget()
        self.grid.setViewMode(W.QListView.IconMode)
        self.grid.setMovement(W.QListView.Static)
        self.grid.setResizeMode(W.QListView.Adjust)
        self.grid.setUniformItemSizes(True)
        self.grid.setSelectionMode(W.QAbstractItemView.SingleSelection)
        self.grid.setEditTriggers(W.QAbstractItemView.NoEditTriggers)
        self.grid.setIconSize(QtCore.QSize(248, 106))
        self.grid.setGridSize(QtCore.QSize(279, 158))
        self.grid.setWordWrap(False)
        self.grid.setTextElideMode(QtCore.Qt.ElideMiddle)
        self.grid.setAcceptDrops(False)
        layout.addWidget(self.grid, 1)
        self.info = W.QLabel()
        self.info.setTextFormat(QtCore.Qt.PlainText)
        self.info.setWordWrap(True)
        self.info.setMinimumHeight(42)
        self.info.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        layout.addWidget(self.info)
        bottom = W.QHBoxLayout()
        self.star = button("收藏", self.toggle_star)
        self.count = W.QLabel()
        for widget in (
            self.count,
            self.star,
            button("编辑标签…", self.tags),
            button("设为 A", lambda: self.assign(0)),
            button("设为 B", lambda: self.assign(1)),
            button("返回对照", self.accept),
        ):
            bottom.addWidget(widget, 1 if widget is self.count else 0)
        layout.addLayout(bottom)
        self.thumb = MediaView([], panel.views[0].first, panel.views[0].fps, self)
        self.thumb.hide()
        self.thumb.choice.blockSignals(True)
        self.waiting = None
        self.pending = []
        self.entries = []
        self.keys = []
        self.types = []
        self.extra_paths = set()
        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self.decode_next)
        self.finished.connect(self.shutdown)
        for entry in panel.views[0].items:
            self.append(entry)
        saved = []
        for note in self.notes.values():
            for name in note.get("references", []):
                path = Path(name)
                if not path.is_absolute():
                    path = self.manager.path(path)
                if path not in self.extra_paths:
                    saved.append(path)
        for entry in references(saved):
            self.panel.add_extra(entry)
            self.append(entry)
        self.search.textChanged.connect(self.filter_items)
        self.kind.currentIndexChanged.connect(self.filter_items)
        self.starred.toggled.connect(self.filter_items)
        self.grid.currentRowChanged.connect(self.describe)
        self.grid.itemDoubleClicked.connect(lambda *_: self.assign(1, True))
        self.filter_items()
        self.grid.setCurrentRow(max(0, panel.views[1].choice.currentIndex()))
        self.timer.start(35)

    def append(self, entry):
        role, label, record = entry
        i = len(self.entries)
        self.entries.append(entry)
        path = representative(record)
        local = (
            path.relative_to(self.manager.root)
            if path.is_relative_to(self.manager.root)
            else path
        )
        self.keys.append(local.as_posix())
        ext = path.suffix.lower()
        self.types.append(1 if ext in MOVIES else 2 if isinstance(record, dict) else 3)
        if isinstance(record, dict):
            self.extra_paths.update(record.values())
        else:
            self.extra_paths.add(path)
        self.thumb.items.append(entry)
        self.thumb.choice.addItem(label)
        item = W.QListWidgetItem()
        item.setTextAlignment(QtCore.Qt.AlignHCenter)
        item.setSizeHint(QtCore.QSize(273, 152))
        item.setToolTip(str(path))
        pix = QtGui.QPixmap(self.grid.iconSize())
        pix.fill(self.palette().base().color())
        item.setIcon(QtGui.QIcon(pix))
        self.grid.addItem(item)
        self.title(i)
        self.pending.append(i)

    def title(self, i):
        role, name, record = self.entries[i]
        notes = self.notes.get(self.keys[i], {})
        front = "★  " if notes.get("favorite") else ""
        label = name.rsplit("/", 1)[-1].split("  [")[0]
        extra = f"  ·  {len(record)} 帧" if isinstance(record, dict) else ""
        self.grid.item(i).setText(f"{front}{label}\n{role}{extra}")

    def filter_items(self, *_):
        words = self.search.text().casefold().split()
        kind = self.kind.currentIndex()
        visible = []
        for i, (role, name, _) in enumerate(self.entries):
            note = self.notes.get(self.keys[i], {})
            text = " ".join(
                [role, name, self.keys[i], *("#" + tag for tag in note.get("tags", []))]
            ).casefold()
            ok = all(word in text for word in words)
            if kind:
                ok = ok and (
                    self.keys[i].lower().endswith(".exr")
                    if kind == 4
                    else self.types[i] == kind
                )
            if self.starred.isChecked():
                ok = ok and note.get("favorite", False)
            self.grid.item(i).setHidden(not ok)
            if ok:
                visible.append(i)
        if self.grid.currentRow() not in visible:
            self.grid.setCurrentRow(visible[0] if visible else -1)
        self.count.setText(f"{len(visible)} / {len(self.entries)} 组")
        self.describe()
        self.pending.sort(key=lambda i: self.grid.item(i).isHidden())
        if self.pending:
            self.timer.start(35)

    def describe(self, *_):
        i = self.grid.currentRow()
        if i < 0:
            self.info.setText("无匹配项")
            return
        note = self.notes.get(self.keys[i], {})
        self.star.setText("取消收藏" if note.get("favorite") else "收藏")
        tags = "  ".join("#" + tag for tag in note.get("tags", []))
        self.info.setText(
            str(representative(self.entries[i][2]))
            + "\n"
            + (tags or "双击设为 B，收藏后保留参考路径。")
        )

    def change(self, **values):
        i = self.grid.currentRow()
        if i < 0:
            return
        try:
            self.manager.check_project()
            if (
                self.file.read_bytes() if self.file.exists() else None
            ) != self.original:
                raise ValueError("收藏已在其他窗口修改，请重新打开素材库")
            key = self.keys[i]
            updated = dict(self.notes)
            updated[key] = {**updated.get(key, {}), **values}
            if not (updated[key].get("tags") or updated[key].get("favorite")):
                updated.pop(key)
            elif self.entries[i][0] == "参考":
                record = self.entries[i][2]
                paths = record.values() if isinstance(record, dict) else [record]
                updated[key]["references"] = [
                    (
                        p.relative_to(self.manager.root)
                        if p.is_relative_to(self.manager.root)
                        else p
                    ).as_posix()
                    for p in paths
                ]
            data = json.dumps(updated, ensure_ascii=False, indent=2).encode()
            self.file.parent.mkdir(exist_ok=True)
            temp = self.file.with_suffix("." + uuid4().hex + ".tmp")
            try:
                temp.write_bytes(data)
                temp.replace(self.file)
            finally:
                temp.unlink(missing_ok=True)
            self.notes, self.original = updated, data
            self.title(i)
            self.filter_items()
        except Exception as error:
            self.info.setText(str(error))

    def toggle_star(self):
        i = self.grid.currentRow()
        if i >= 0:
            self.change(favorite=not self.notes.get(self.keys[i], {}).get("favorite"))

    def tags(self):
        i = self.grid.currentRow()
        if i < 0:
            return
        old = self.notes.get(self.keys[i], {}).get("tags", [])
        value, ok = W.QInputDialog.getText(
            self,
            "镜头素材标签",
            "空格分隔，标签仅写入 Tik 项目记录",
            W.QLineEdit.Normal,
            " ".join(old),
        )
        if ok:
            self.change(tags=list(dict.fromkeys(value.replace("#", " ").split())))

    def assign(self, side, close=False):
        i = self.grid.currentRow()
        if i < 0 or self.grid.item(i).isHidden():
            return
        panel = self.panel
        view = panel.views[side]
        view.choice.setCurrentIndex(i)
        if side:
            panel.two.setChecked(True)
        record = self.entries[i][2]
        settings = product(representative(record)).get("settings")
        if settings:
            previous = panel.span[panel.slider.value()]
            panel.expression.setText(settings["frames"])
            panel.change_span()
            if previous in panel.span:
                panel.slider.setValue(panel.span.index(previous))
        elif (
            isinstance(record, dict) and panel.span[panel.slider.value()] not in record
        ):
            panel.expression.setText(",".join(map(str, sorted(record))))
            panel.change_span()
        panel.seek()
        self.info.setText(f"已送到 {'B' if side else 'A'} 栏  ·  {self.entries[i][1]}")
        if close:
            self.accept()

    def browse(self):
        names, _ = W.QFileDialog.getOpenFileNames(
            self,
            "选择参考图、视频或序列",
            str(self.manager.root),
            "媒体 (" + " ".join("*" + s for s in sorted(STILLS | MOVIES)) + ")",
        )
        if names:
            self.add_paths([Path(s) for s in names])

    def browse_folder(self):
        folder = W.QFileDialog.getExistingDirectory(
            self, "读取本层目录的图片和视频", str(self.manager.root)
        )
        if folder:
            try:
                self.add_paths(sorted(Path(folder).iterdir()))
            except OSError as error:
                self.info.setText(str(error))

    def add_paths(self, paths):
        entries = references(p for p in paths if p not in self.extra_paths)
        if not entries:
            self.info.setText("没有可添加的图片或视频")
            return
        first = len(self.entries)
        for entry in entries:
            self.panel.add_extra(entry)
            self.append(entry)
        self.starred.setChecked(False)
        self.kind.setCurrentIndex(0)
        self.search.clear()
        self.filter_items()
        self.grid.setCurrentRow(first)
        self.grid.scrollToItem(self.grid.item(first))

    def dragEnterEvent(self, event):
        if any(url.isLocalFile() for url in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self, event):
        self.add_paths(
            [
                Path(url.toLocalFile())
                for url in event.mimeData().urls()
                if url.isLocalFile()
            ]
        )
        event.acceptProposedAction()

    def decode_next(self):
        if self.waiting is not None:
            if self.thumb.proc is not None:
                return
            item = self.grid.item(self.waiting)
            if self.thumb.pixmap:
                image = QtGui.QPixmap(self.grid.iconSize())
                image.fill(self.palette().base().color())
                small = self.thumb.pixmap.scaled(
                    image.size(),
                    QtCore.Qt.KeepAspectRatio,
                    QtCore.Qt.SmoothTransformation,
                )
                painter = QtGui.QPainter(image)
                painter.drawPixmap(
                    (image.width() - small.width()) // 2,
                    (image.height() - small.height()) // 2,
                    small,
                )
                painter.end()
                item.setIcon(QtGui.QIcon(image))
                item.setData(QtCore.Qt.UserRole, True)
            else:
                item.setToolTip(item.toolTip() + "\n" + self.thumb.image.text())
            self.waiting = None
        if not self.pending or self.grid.item(self.pending[0]).isHidden():
            self.timer.stop()
            return
        self.waiting = i = self.pending.pop(0)
        self.thumb.choice.setCurrentIndex(i)
        record = self.entries[i][2]
        path = representative(record)
        info = product(path)
        if isinstance(record, dict):
            self.thumb.frame = sorted(record)[len(record) // 2]
        elif info.get("indices"):
            keys = list(info["indices"])
            self.thumb.frame = keys[len(keys) // 2]
        else:
            self.thumb.frame = self.thumb.first
        self.thumb.render()

    def shutdown(self, *_):
        self.timer.stop()
        self.thumb.stop()
        self.thumb.cache.clear()
        self.thumb.cache_bytes = 0
