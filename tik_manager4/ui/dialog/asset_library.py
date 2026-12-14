"""Search and reuse project assets without modifying shared originals."""

from pathlib import Path
import re

from tik_manager4.objects.asset_library import Library, TYPES
from tik_manager4.objects.scene_states import ingest_file, ingestors
from tik_manager4.objects.shot_states import FORMATS
from tik_manager4.ui.dialog.shot_options import button
from tik_manager4.ui.Qt import QtCore, QtGui, QtWidgets as W


class AssetTable(W.QTableWidget):
    def startDrag(self, actions):
        browser = self.browser
        path = browser.path()
        if path and path.is_file():
            mime = QtCore.QMimeData()
            mime.setUrls([QtCore.QUrl.fromLocalFile(str(path))])
            drag = QtGui.QDrag(self)
            drag.setMimeData(mime)
            drag.exec_(QtCore.Qt.CopyAction)


class AssetBrowser(W.QWidget):
    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self.dcc = owner.workspace.host.tik.dcc
        self.setAcceptDrops(True)
        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(lambda: self.safe_scan())
        self.roots = W.QComboBox()
        self.roots.setMinimumContentsLength(14)
        self.roots.setSizeAdjustPolicy(
            W.QComboBox.AdjustToMinimumContentsLengthWithIcon
        )
        self.category = W.QComboBox()
        self.category.addItems(["全部类型", *TYPES, "其他"])
        self.starred = W.QCheckBox("收藏")
        self.latest = W.QCheckBox("最新版本")
        self.latest.setChecked(True)
        self.query = W.QLineEdit()
        self.query.setPlaceholderText("文件名、目录、类型、标签")
        layout = W.QVBoxLayout(self)
        self.unmount_button = button("移除挂载", lambda: owner.safe(self.unmount))
        owner.line(
            layout,
            self.roots,
            ("挂载目录", self.mount),
            self.unmount_button,
            ("收录文件…", self.browse),
            ("刷新", self.refresh),
        )
        owner.line(layout, self.query, self.category, self.latest, self.starred)
        split = W.QSplitter(QtCore.Qt.Horizontal)
        layout.addWidget(split, 1)
        self.table = AssetTable(0, 4)
        self.table.browser = self
        self.table.setDragEnabled(True)
        self.table.setDragDropMode(W.QAbstractItemView.DragOnly)
        self.table.setSelectionBehavior(W.QAbstractItemView.SelectRows)
        self.table.setSelectionMode(W.QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(W.QAbstractItemView.NoEditTriggers)
        self.table.setHorizontalHeaderLabels(["名称", "类型", "版本", "标签"])
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setColumnWidth(0, 260)
        self.table.setColumnWidth(1, 105)
        self.table.setColumnWidth(2, 75)
        self.table.verticalHeader().hide()
        split.addWidget(self.table)
        side = W.QWidget()
        details = W.QVBoxLayout(side)
        self.preview = W.QLabel()
        self.preview.setTextFormat(QtCore.Qt.PlainText)
        self.preview.setWordWrap(True)
        self.preview.setAlignment(QtCore.Qt.AlignCenter)
        self.preview.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Expanding)
        details.addWidget(self.preview, 1)
        self.info = W.QPlainTextEdit()
        self.info.setReadOnly(True)
        self.info.setMaximumHeight(95)
        details.addWidget(self.info)
        self.tags = W.QLineEdit()
        self.tags.setPlaceholderText("用逗号分隔标签")
        self.star = button("收藏", lambda: owner.safe(self.favorite))
        owner.line(details, self.tags, ("保存标签", self.tag), self.star)
        owner.line(
            details,
            ("复制路径", self.copy),
            ("所在目录", self.folder),
            ("复制到项目库", self.copy_asset),
        )
        self.dest = W.QComboBox()
        self.label = W.QLineEdit()
        self.label.setPlaceholderText("工作名称")
        self.use = button("创建工作版", lambda: owner.safe(self.create_work))
        self.task_label = W.QLabel()
        self.task_label.setTextFormat(QtCore.Qt.PlainText)
        details.addWidget(self.task_label)
        owner.line(details, self.dest, self.label, self.use)
        self.host_actions = []
        if self.dcc.name.lower() in ("blender", "houdini"):
            for mode, name in enumerate(("导入当前场景", "引用到当前场景")):
                self.host_actions.append(
                    button(
                        name, lambda ref=bool(mode): owner.safe(lambda: self.bring(ref))
                    )
                )
            owner.line(details, *self.host_actions)
        split.addWidget(side)
        split.setSizes([650, 440])
        self.count = W.QLabel()
        layout.addWidget(self.count)
        self.roots.currentIndexChanged.connect(self.scan)
        self.table.itemSelectionChanged.connect(self.describe)
        for signal in (
            self.query.textChanged,
            self.starred.toggled,
            self.latest.toggled,
            self.category.currentIndexChanged,
        ):
            signal.connect(self.filter)
        self.refresh()
        self.follow_task(owner.shots.currentData())

    def follow_task(self, task):
        self.dest.clear()
        if task:
            self.dest.addItems(list(task.categories))
        self.task_label.setText(
            f"登记到 {task.parent_sub.name} / {task.name}" if task else "在左侧选择任务"
        )
        self.describe()

    def refresh(self, key=None):
        self.catalog = Library(self.owner.manager.project)
        key = self.roots.currentData() if key is None else key
        self.roots.blockSignals(True)
        self.roots.clear()
        self.roots.addItem("项目库", "")
        for uid, path in self.catalog.data["roots"].items():
            self.roots.addItem(Path(path).name or path, uid)
            self.roots.setItemData(self.roots.count() - 1, path, QtCore.Qt.ToolTipRole)
        self.roots.setCurrentIndex(max(0, self.roots.findData(key)))
        self.roots.blockSignals(False)
        admin = (
            self.catalog.project.permission_level >= 2
            and self.catalog.project.is_authenticated
        )
        self.unmount_button.setEnabled(bool(self.roots.currentData()) and admin)
        self.scan()

    def shutdown(self):
        self.timer.stop()
        self.iterator = None

    def scan(self, *_):
        self.shutdown()
        key = self.roots.currentData()
        self.items = []
        self.found = 0
        self.table.setRowCount(0)
        self.latest.setEnabled(not key)
        self.unmount_button.setEnabled(
            bool(key) and self.catalog.project.permission_level >= 2
        )
        if key:
            self.iterator = self.catalog.shared(key)
            self.timer.start(12)
        else:
            for item in reversed(self.catalog.data["files"]):
                self.append(item)
        self.filter()

    def safe_scan(self):
        try:
            for _ in range(100):
                item = next(self.iterator)
                if item:
                    self.append(item)
        except StopIteration:
            self.shutdown()
        except OSError as error:
            self.shutdown()
            self.owner.message.setText(str(error))
        self.counter()

    def append(self, item):
        row = len(self.items)
        self.items.append(item)
        self.table.insertRow(row)
        self.paint_row(row)
        match = self.visible(item)
        self.table.setRowHidden(row, not match)
        self.found += int(match)

    def paint_row(self, row):
        item = self.items[row]
        starred = item["id"] in self.catalog.data["favorites"].get(
            self.catalog.user, []
        )
        fields = [
            ("★  " if starred else "") + item["name"],
            item["type"],
            f"v{item['version']:03d}" if "version" in item else "只读",
            "、".join(self.catalog.data["tags"].get(item["id"], [])),
        ]
        for column, text in enumerate(fields):
            cell = W.QTableWidgetItem(text)
            cell.setToolTip(item["path"] if column == 0 else text)
            self.table.setItem(row, column, cell)

    def visible(self, item):
        return self.catalog.matches(
            item,
            self.query.text(),
            self.category.currentText() if self.category.currentIndex() else "",
            self.starred.isChecked(),
            self.latest.isChecked(),
        )

    def counter(self):
        hint = (
            "扫描中…" if self.timer.isActive() else "拖入文件收录副本，拖出文件到宿主"
        )
        self.count.setText(f"{self.found} / {len(self.items)}   ·   {hint}")

    def filter(self, *_):
        self.found = 0
        for i, item in enumerate(self.items):
            match = self.visible(item)
            self.table.setRowHidden(i, not match)
            self.found += int(match)
        self.counter()
        self.describe()

    def selected(self):
        row = self.table.currentRow()
        if 0 <= row < len(self.items) and not self.table.isRowHidden(row):
            return self.items[row]
        return None

    def path(self):
        item = self.selected()
        return self.catalog.path(item) if item else None

    def require(self):
        if not self.selected():
            raise ValueError("请先选择素材")
        return self.selected()

    def describe(self):
        item = self.selected()
        self.use.setEnabled(False)
        for action in self.host_actions:
            action.setEnabled(False)
        self.tags.clear()
        self.label.clear()
        self.info.clear()
        self.preview.setText(
            "选择素材查看详情" if self.items else "拖入模型、贴图、声音或视频"
        )
        if not item:
            return
        try:
            path = self.path()
            self.tags.setText(", ".join(self.catalog.data["tags"].get(item["id"], [])))
            star = item["id"] in self.catalog.data["favorites"].get(
                self.catalog.user, []
            )
            self.star.setText("取消收藏" if star else "收藏")
            self.info.setPlainText(str(path))
            size = path.stat().st_size
            self.info.appendPlainText(
                f"{size / 1048576:.2f} MB   {item.get('author', '')}"
            )
            self.preview.setText(path.name)
            if path.suffix.lower() in {
                ".png",
                ".jpg",
                ".jpeg",
                ".webp",
                ".bmp",
                ".tif",
                ".tiff",
            }:
                reader = QtGui.QImageReader(str(path))
                reader.setAutoTransform(True)
                if reader.size().isValid():
                    reader.setScaledSize(
                        reader.size().scaled(350, 220, QtCore.Qt.KeepAspectRatio)
                    )
                    pix = QtGui.QPixmap.fromImage(reader.read())
                    if not pix.isNull():
                        self.preview.setPixmap(pix)
            label = re.sub(r"[^A-Za-z0-9_-]+", "_", path.stem).strip("_-")
            label = re.sub(r"_v\d+$", "", label, flags=re.I)
            self.label.setText(("Asset_" + (label or "Main"))[:48])
            self.use.setEnabled(
                self.dest.count() > 0 and path.suffix.lower() in FORMATS
            )
            for mode, action in enumerate(self.host_actions):
                action.setEnabled(
                    self.dest.count() > 0
                    and bool(ingestors(self.dcc, path, bool(mode)))
                )
        except (OSError, ValueError) as error:
            self.preview.setText(str(error))

    def browse(self):
        paths, _ = W.QFileDialog.getOpenFileNames(
            self, "收录文件", str(self.catalog.root)
        )
        if paths:
            self.ingest(paths)

    def ingest(self, paths):
        items = self.catalog.ingest(paths)
        self.query.clear()
        self.category.setCurrentIndex(0)
        self.starred.setChecked(False)
        self.refresh("")
        if items:
            row = next(
                i for i, x in enumerate(self.items) if x["id"] == items[-1]["id"]
            )
            if self.table.isRowHidden(row):
                self.latest.setChecked(False)
            self.table.selectRow(row)
            self.owner.message.setText(
                f"已收录 {len(items)} 个文件，内容相同的版本已复用"
            )

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls() and all(
            x.isLocalFile() for x in event.mimeData().urls()
        ):
            event.setDropAction(QtCore.Qt.CopyAction)
            event.accept()

    def dropEvent(self, event):
        paths = [
            url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()
        ]
        self.owner.safe(lambda: self.ingest(paths))
        event.setDropAction(QtCore.Qt.CopyAction)
        event.accept()

    def mount(self):
        path = W.QFileDialog.getExistingDirectory(
            self, "共享目录 · 只读", str(self.catalog.root)
        )
        if path:
            self.refresh(self.catalog.mount(path))

    def unmount(self):
        self.catalog.unmount(self.roots.currentData())
        self.refresh("")

    def tag(self):
        self.catalog.annotate(self.require(), labels=self.tags.text())
        self.paint_row(self.table.currentRow())
        self.filter()

    def favorite(self):
        item = self.require()
        stars = self.catalog.data["favorites"].get(self.catalog.user, [])
        self.catalog.annotate(item, favorite=item["id"] not in stars)
        self.paint_row(self.table.currentRow())
        self.filter()

    def copy_asset(self):
        if not self.require().get("root"):
            raise ValueError("已在项目库中")
        self.ingest([self.path()])

    def copy(self):
        self.require()
        W.QApplication.clipboard().setText(str(self.path()))

    def folder(self):
        self.require()
        self.owner.open_folder(self.path().parent)

    def bring(self, reference):
        self.owner.manager.check_project()
        selected = self.catalog.verified(self.require())
        options = list(ingestors(self.dcc, selected, reference))
        name = None
        if len(options) > 1:
            name, ok = W.QInputDialog.getItem(
                self, "宿主导入器", "选择插件", options, 0, False
            )
            if not ok:
                return
        task = self.owner.task()
        ingest_file(
            self.dcc,
            selected,
            self.dest.currentText(),
            task.metadata,
            self.label.text() or "Asset",
            name,
            reference,
        )
        self.owner.message.setText("已载入 " + selected.name)

    def create_work(self):
        source = self.catalog.verified(self.require())
        task = self.owner.task()
        file = self.owner.manager.add(
            task,
            self.dest.currentText(),
            self.label.text(),
            source,
            notes=f"素材库 · {source.name}",
        )
        self.owner.list_works()
        self.owner.files.setCurrentIndex(self.owner.files.findData(str(file)))
        self.owner.workspace.setCurrentIndex(self.owner.workspace.WORK)
        self.owner.message.setText(f"已登记 {file.name}")
