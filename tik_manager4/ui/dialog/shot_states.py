"""Shot intake, published products and ordered handoffs."""

from pathlib import Path

from tik_manager4.objects import shot_outputs as jobs
from tik_manager4.objects.shot_states import FORMATS, ShotStates
from tik_manager4.objects.shot_profile import shot_spec
from tik_manager4.ui.dialog.shot_options import Templates, Plan, Intake
from tik_manager4.ui.dialog.scene_handoff import (
    SceneBuilder,
    ScenePanel,
    ShotSettings,
    task_summary,
    run_process,
)
from tik_manager4.ui.dialog.shot_media import ShotMedia
from tik_manager4.ui.dialog.shot_output import Output
from tik_manager4.ui.dialog.usd_inspector import UsdInspector
from tik_manager4.objects.scene_handoff import USD, HOSTS
from tik_manager4.ui.widgets.common import TikButton
from tik_manager4.ui.Qt import QtCore, QtGui, QtWidgets as W


class TaskFinder(W.QDialog):
    """Jump to an existing task using Tik's native tree selection."""

    def __init__(self, project, parent=None):
        super().__init__(parent)
        self.setWindowTitle("快速定位")
        self.resize(610, 420)
        layout = W.QVBoxLayout(self)
        self.search = W.QLineEdit()
        self.search.setPlaceholderText("搜索资产、序列、镜头或工种，如 Street 046")
        self.results = W.QListWidget()
        layout.addWidget(self.search)
        layout.addWidget(self.results)
        self.entries = []
        stack = [project]
        while stack:
            sub = stack.pop()
            stack.extend(sub.subs.values())
            sub.scan_tasks()
            for task in sub.tasks.values():
                title = f"{sub.path or project.name} / {task.name}"
                self.entries.append(
                    (title, (title + " " + " ".join(task.categories)).casefold(), sub.id, task.id)
                )
        self.entries.sort(key=lambda e: e[0])
        self.search.textChanged.connect(self.filter_tasks)
        self.search.returnPressed.connect(self.choose)
        self.results.itemActivated.connect(self.choose)
        self.filter_tasks("")

    def filter_tasks(self, text):
        self.results.clear()
        words = text.casefold().split()
        self.matches = [e for e in self.entries if all(w in e[1] for w in words)]
        self.results.addItems([e[0] for e in self.matches])
        self.results.setCurrentRow(0)

    def choose(self, *args):
        if self.results.currentRow() >= 0:
            self.accept()

    def result_ids(self):
        return self.matches[self.results.currentRow()][2:]


class Products(W.QDialog):
    """Read actual Tik publish elements, including non-snapshot products."""

    def __init__(self, task, parent):
        super().__init__(parent)
        self.task = task
        self.setWindowTitle(f"{task.name} · 发布文件")
        self.resize(1010, 410)
        layout = W.QVBoxLayout(self)
        self.search = W.QLineEdit()
        self.search.setPlaceholderText("按工作名、格式、版本、发布人或备注筛选")
        layout.addWidget(self.search)
        self.table = W.QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["工作", "发布版", "类型", "发布人", "文件", "备注"])
        self.table.setSelectionBehavior(W.QAbstractItemView.SelectRows)
        self.table.setSelectionMode(W.QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(W.QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setColumnWidth(0, 210)
        self.table.setColumnWidth(4, 340)
        layout.addWidget(self.table)
        self.paths = []
        self.records = []
        for category in task.categories.values():
            for work in category.works.values():
                for pub in sorted(work.publish.get_versions(), key=lambda v: v.version, reverse=True):
                    if pub.version <= 0:
                        continue
                    for element in pub.elements:
                        path = Path(pub.get_element_path(element["type"], relative=False))
                        i = len(self.paths)
                        self.paths.append(path)
                        self.records.append((work, pub, element))
                        self.table.insertRow(i)
                        values = (
                            work.name,
                            f"v{pub.version:03d}" + (" ★" if pub.is_promoted() else ""),
                            element["type"],
                            pub.creator,
                            path.name,
                            pub.notes,
                        )
                        for j, value in enumerate(values):
                            cell = W.QTableWidgetItem(str(value or ""))
                            cell.setToolTip(str(path) if j == 4 else cell.text())
                            self.table.setItem(i, j, cell)
        self.info = W.QLabel()
        self.info.setTextFormat(QtCore.Qt.PlainText)
        self.info.setWordWrap(True)
        layout.addWidget(self.info)
        self.dest = W.QComboBox()
        self.dest.addItems(list(task.categories))
        self.dest.setCurrentText(parent.dest.currentText())
        self.inspect_button = TikButton(text="检查 USD 结构")
        self.inspect_button.setAutoDefault(False)
        self.inspect_button.clicked.connect(self.inspect)
        parent.line(
            layout,
            self.inspect_button,
            ("复制文件路径", self.copy),
            ("打开所在目录", self.open_path),
            "接收工种",
            self.dest,
            ("添加指定版接收", self.receive),
        )
        self.table.cellDoubleClicked.connect(lambda *_: self.open_path())
        self.table.itemSelectionChanged.connect(self.describe)
        self.search.textChanged.connect(self.filter_items)
        self.filter_items("")

    def receive(self):
        path = self.current()
        if not path or not path.is_file():
            self.info.setText("请选择存在的单文件产物")
            return
        work, pub, element = self.records[self.table.currentRow()]
        try:
            if element.get("bundled"):
                raise ValueError("请用 Tik 原生导入处理文件包")
            version = work.get_version(pub.get_property("work_version"))
            if not version:
                raise ValueError("未找到对应的工作版本")
            source = work.get_abs_project_path(version.scene_path)
            owner = self.parent()
            owner.manager.queue(
                source, "Input", self.dest.currentText(), element=element["type"], policy=pub.version
            )
            owner.kind.setCurrentIndex(0)
            owner.refresh()
            owner.tabs.setCurrentIndex(0)
            owner.table.selectRow(len(owner.manager.rows) - 1)
            self.accept()
        except Exception as exc:
            self.info.setText(str(exc))

    def filter_items(self, text):
        hits = []
        for i in range(len(self.paths)):
            data = " ".join(self.table.item(i, j).text() for j in range(6)).casefold()
            match = all(word in data for word in text.casefold().split())
            self.table.setRowHidden(i, not match)
            if match:
                hits.append(i)
        self.table.setCurrentCell(hits[0] if hits else -1, 0)
        self.describe()

    def current(self):
        i = self.table.currentRow()
        return self.paths[i] if i >= 0 and not self.table.isRowHidden(i) else None

    def describe(self):
        path = self.current()
        self.inspect_button.setEnabled(bool(path and path.is_file() and path.suffix.lower() in USD))
        if path:
            note = self.table.item(self.table.currentRow(), 5).text()
            self.info.setText(
                ("" if path.exists() else "文件缺失  ·  ") + str(path) + ("\n" + note if note else "")
            )
        else:
            self.info.setText("无匹配的发布文件")

    def inspect(self):
        try:
            UsdInspector(self.current(), self.task, self).exec_()
        except Exception as exc:
            self.info.setText(str(exc))

    def copy(self):
        if self.current():
            W.QApplication.clipboard().setText(str(self.current()))

    def open_path(self):
        if self.current() and self.current().parent.is_dir():
            self.parent().open_folder(self.current().parent)


class StateManager(W.QDialog):
    def __init__(self, project, parent=None):
        super().__init__(parent)
        self.manager = ShotStates(project)
        self.setWindowTitle("State Manager  ·  " + self.manager.root.name)
        self.jump = None
        self.resize(1240, 800)
        self.setAcceptDrops(True)
        layout = W.QVBoxLayout(self)
        self.sequence, self.shot = W.QLineEdit("SQ01"), W.QLineEdit("SH001")
        self.start, self.end, self.fps = W.QLineEdit("1"), W.QLineEdit("100"), W.QLineEdit("25")
        self.shots, self.files = W.QComboBox(), W.QComboBox()
        self.shots.setMinimumWidth(165)
        self.files.setMinimumWidth(335)
        self.files.setSizeAdjustPolicy(W.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.summary = W.QLabel()
        self.line(
            layout,
            "当前镜头",
            self.shots,
            self.summary,
            ("镜头参数", self.settings),
            ("主界面定位", self.locate),
            ("项目路径模板", self.templates),
        )
        self.inspect_button = TikButton(text="检查场景与引用")
        self.inspect_button.setAutoDefault(False)
        self.inspect_button.clicked.connect(lambda: self.safe(self.scene_panel))
        self.line(
            layout,
            "工作版本",
            self.files,
            self.inspect_button,
            ("发布文件", self.products),
            ("素材库", lambda: self.media(library=True)),
            ("媒体对照", self.media),
            ("复制路径", self.copy_path),
            ("打开目录", self.open_work),
        )
        self.tabs = W.QTabWidget()
        layout.addWidget(self.tabs, 1)
        panels = []
        for title in ("交接队列", "工作文件与入库", "新建镜头"):
            page = W.QWidget()
            self.tabs.addTab(page, title)
            panels.append(W.QVBoxLayout(page))
        queue, works, create = panels
        self.cat, self.label = W.QComboBox(), W.QLineEdit("Main")
        self.cat.addItems(self.manager.departments())
        self.preview = W.QLabel()
        self.line(
            create,
            "序列",
            self.sequence,
            "镜头",
            self.shot,
            "起始",
            self.start,
            "结束",
            self.end,
            "FPS",
            self.fps,
            ("新建镜头", self.create),
        )
        self.width_input, self.height_input = W.QLineEdit(), W.QLineEdit()
        self.pre, self.post = W.QLineEdit("0"), W.QLineEdit("0")
        self.width_input.setPlaceholderText("继承项目")
        self.height_input.setPlaceholderText("继承项目")
        self.line(
            create, "宽", self.width_input, "高", self.height_input, "前预留", self.pre, "后预留", self.post
        )
        create.addWidget(W.QLabel("勾选要建立的工种。选项来自 Tik 项目中启用的镜头工种。"))
        self.departments = W.QListWidget()
        self.departments.setMaximumHeight(190)
        for name in self.manager.departments():
            item = W.QListWidgetItem(name)
            item.setCheckState(QtCore.Qt.Checked)
            self.departments.addItem(item)
        create.addWidget(self.departments)
        create.addWidget(
            W.QLabel("切换镜头会带入该镜头的参数。新建前请填写新镜头号，编辑已有镜头请用上方「镜头参数」。")
        )
        create.addStretch(1)
        self.line(
            works,
            "入库工种",
            self.cat,
            "工作名",
            self.label,
            self.preview,
            ("复制入库…", self.add),
            ("按镜头新建场景…", self.build),
        )
        self.work_search = W.QLineEdit()
        self.work_search.setPlaceholderText("按工作名、工种、软件、创建者或版本说明查找")
        self.latest_only = W.QCheckBox("每项只看最新版")
        self.line(works, self.work_search, self.latest_only, ("在系统中打开所选文件", self.launch_work))
        self.works = W.QTableWidget(0, 5)
        self.works.setHorizontalHeaderLabels(["工作文件", "工种", "软件", "创建者", "版本说明"])
        self.works.horizontalHeader().setStretchLastSection(True)
        self.works.setColumnWidth(0, 345)
        self.works.setSelectionBehavior(W.QAbstractItemView.SelectRows)
        self.works.setSelectionMode(W.QAbstractItemView.SingleSelection)
        self.works.setEditTriggers(W.QAbstractItemView.NoEditTriggers)
        self.works.currentCellChanged.connect(self.select_work_row)
        self.works.cellDoubleClicked.connect(lambda row, col: self.safe(self.launch_work))
        self.work_search.textChanged.connect(self.filter_works)
        self.latest_only.toggled.connect(self.filter_works)
        self.files.currentIndexChanged.connect(self.select_file)
        works.addWidget(self.works)
        works.addWidget(
            W.QLabel("双击用系统默认程序打开工作文件。拖入单个文件可预览入库名称和版本，原件保留。")
        )
        self.dest = W.QComboBox()
        self.dest.addItems(self.manager.departments())
        self.dest.setCurrentText("Fx")
        self.scope = W.QComboBox()
        self.scope.addItems(["当前镜头", "全部镜头"])
        self.kind = W.QComboBox()
        self.kind.addItems(["全部步骤", "接收", "发布", "本地渲染", "视口拍屏"])
        self.line(
            queue,
            "范围",
            self.scope,
            self.kind,
            ("＋ 发布工作快照", lambda: self.queue("Publish")),
            "接收工种",
            self.dest,
            ("＋ 接收快照", lambda: self.queue("Input")),
            ("接收版本", self.pin),
            ("步骤备注", self.comment),
        )
        self.line(
            queue,
            ("＋ 本地渲染…", lambda: self.setup_output("Render")),
            ("＋ 视口拍屏…", lambda: self.setup_output("Playblast")),
            ("编辑出图步骤…", self.setup_output),
            ("对照选中产物", self.compare_output),
        )
        self.table = W.QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(
            ["步骤", "工作版本", "目标", "版本 / 帧段", "状态", "最近产物", "备注"]
        )
        self.table.setSelectionBehavior(W.QAbstractItemView.SelectRows)
        self.table.setSelectionMode(W.QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(W.QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setColumnWidth(0, 70)
        self.table.setColumnWidth(1, 265)
        self.table.setColumnWidth(2, 147)
        self.table.setColumnWidth(3, 116)
        self.table.setColumnWidth(5, 300)
        self.table.verticalHeader().setDefaultSectionSize(36)
        queue.addWidget(self.table, 1)
        self.batch = W.QLineEdit()
        self.batch.setPlaceholderText("本次发布说明。单步备注优先。")
        self.line(
            queue,
            self.batch,
            ("上移", lambda: self.edit(-1)),
            ("下移", lambda: self.edit(1)),
            ("启用 / 停用", lambda: self.edit(0)),
            ("移除步骤", lambda: self.edit(None)),
        )
        self.line(
            queue,
            ("预览队列", self.plan),
            ("检查队列", self.inspect),
            ("执行选中步骤", lambda: self.execute(self.selected())),
            ("执行可见队列", self.execute),
        )
        self.message = W.QLabel(
            "从上到下执行可见的启用项。接收只写文件，更新场景请用上方「检查场景与引用」。"
        )
        self.message.setTextFormat(QtCore.Qt.PlainText)
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        self.line(
            layout,
            ("项目目录", lambda: self.open_folder(self.manager.root)),
            ("镜头目录", lambda: self.folder("")),
            ("接收目录", lambda: self.folder("Inputs")),
            ("缓存目录", lambda: self.folder("Cache")),
            ("渲染目录", lambda: self.folder("Render")),
            ("审片目录", lambda: self.folder("Review")),
            ("刷新", self.reload_all),
        )
        self.table.cellDoubleClicked.connect(lambda row, col: self.safe(lambda: self.reveal(row)))
        self.table.cellClicked.connect(self.follow_source)
        self.shots.currentIndexChanged.connect(self.select_shot)
        self.scope.currentIndexChanged.connect(self.filter_rows)
        self.kind.currentIndexChanged.connect(self.filter_rows)
        self.label.textChanged.connect(self.update_name)
        self.cat.currentIndexChanged.connect(self.update_name)
        self.reload_shots()
        self.refresh()

    def task(self):
        task = self.shots.currentData()
        if not task:
            raise ValueError("请先选择镜头")
        return task

    def reload_all(self):
        self.manager = ShotStates(self.manager.project)
        self.reload_shots()
        self.refresh()

    def select_file(self, index):
        suffix = Path(self.files.currentData() or "").suffix.lower()
        self.inspect_button.setText("检查 USD 结构" if suffix in USD else "检查场景与引用")
        self.inspect_button.setEnabled(suffix in USD or suffix in HOSTS)
        self.files.setToolTip(self.files.currentData() or "")
        if index > 0:
            self.works.selectRow(index - 1)
            cat = self.works.item(index - 1, 1)
            if cat:
                self.cat.setCurrentText(cat.text())
        else:
            self.works.clearSelection()

    def select_work_row(self, row, *_):
        if row >= 0 and not self.works.isRowHidden(row):
            self.files.setCurrentIndex(row + 1)

    def follow_source(self, row, *_):
        record = self.manager.rows[row]
        path = self.manager.path(record["source"])
        index = self.files.findData(str(path))
        if index > 0:
            self.files.setCurrentIndex(index)
        if record["action"] == "Input":
            self.dest.setCurrentText(record["dest"])

    def filter_works(self, *_):
        seen, visible = set(), []
        words = self.work_search.text().casefold().split()
        for i in range(self.works.rowCount()):
            key = Path(self.files.itemData(i + 1)).parent
            data = " ".join(self.works.item(i, j).text() for j in range(5)).casefold()
            match = (not self.latest_only.isChecked() or key not in seen) and all(w in data for w in words)
            seen.add(key)
            self.works.setRowHidden(i, not match)
            if match:
                visible.append(i + 1)
        if self.files.currentIndex() not in visible:
            self.files.setCurrentIndex(visible[0] if visible else 0)

    def filter_rows(self, *_):
        task = self.shots.currentData()
        prefix = self.manager.folder(task) if task else None
        action = ("", "Input", "Publish", "Render", "Playblast")[self.kind.currentIndex()]
        for i, row in enumerate(self.manager.rows):
            matches = self.scope.currentIndex() or (
                prefix and prefix in self.manager.path(row["source"]).parents
            )
            self.table.setRowHidden(i, not matches or bool(action and row["action"] != action))
        if self.table.currentRow() >= 0 and self.table.isRowHidden(self.table.currentRow()):
            self.table.setCurrentCell(-1, -1)

    def visible(self):
        return {i for i in range(self.table.rowCount()) if not self.table.isRowHidden(i)}

    def settings(self):
        if ShotSettings(self.task(), self).exec_():
            self.reload_all()
            self.message.setText("已更新 Tik 镜头记录，未修改场景。")

    def templates(self):
        if Templates(self.manager.project, self).exec_():
            self.update_name()
            self.refresh()
            self.message.setText("项目模板已保存，旧文件保留原位置。")

    def scene_panel(self):
        path = self.work_path()
        if path.suffix.lower() in USD:
            UsdInspector(path, self.task(), self).exec_()
            return
        dialog = ScenePanel(self.manager, path, self)
        dialog.exec_()
        if dialog.queued:
            self.kind.setCurrentIndex(0)
            self.refresh()
            self.tabs.setCurrentIndex(0)
            self.table.selectRow(dialog.export_index)
            self.message.setText("USD 导出步骤已保存，可预览后执行。")
        if dialog.new_file:
            self.reload_all()
            self.files.setCurrentIndex(max(0, self.files.findData(str(dialog.new_file))))
            self.message.setText("已另存 " + str(dialog.new_file))

    def media(self, library=False):
        panel = ShotMedia(self.manager, self.task(), self)
        if library:
            QtCore.QTimer.singleShot(0, panel.library)
        panel.exec_()
        panel.deleteLater()

    def setup_output(self, action=None):
        index = None
        if action is None:
            index = self.selected()
            row = self.manager.rows[index]
            action = row["action"]
            if action not in jobs.ACTIONS:
                raise ValueError("请选择渲染或拍屏步骤")
            source = self.manager.path(row["source"])
        else:
            source = self.work_path()
        report = jobs.inspect(self.manager, source, runner=lambda *args: run_process(self, *args))
        dialog = Output(self.manager, source, action, report, index, self)
        if dialog.exec_():
            self.kind.setCurrentIndex(0)
            self.refresh()
            self.tabs.setCurrentIndex(0)
            self.table.selectRow(dialog.index)
            self.follow_source(dialog.index)
            self.message.setText(
                f"已保存 {dialog.count} 个出图步骤。点击「执行选中步骤」开始，双击产物可打开目录。"
            )

    def compare_output(self):
        row = self.manager.rows[self.selected()]
        if row["action"] not in jobs.ACTIONS or not row.get("output"):
            raise ValueError("请选择已有产物的渲染或拍屏步骤")
        path = self.manager.path(row["output"])
        work, _, _ = self.manager.resolve(row)
        dialog = ShotMedia(self.manager, work.parent_task, self)
        try:
            dialog.select_output(path)
            dialog.exec_()
        finally:
            dialog.shutdown()
            dialog.deleteLater()

    def comment(self):
        index = self.selected()
        row = self.manager.rows[index]
        text, ok = W.QInputDialog.getText(
            self, "步骤备注", "发布时优先使用此备注", W.QLineEdit.Normal, row.get("comment", "")
        )
        if ok:
            self.manager.check()
            row["comment"] = text.strip()
            self.manager.save()
            self.refresh()
            self.table.selectRow(index)

    def plan(self):
        Plan(self.manager, self.visible(), self).exec_()

    def dragEnterEvent(self, event):
        urls = event.mimeData().urls()
        if (
            len(urls) == 1
            and urls[0].isLocalFile()
            and Path(urls[0].toLocalFile()).suffix.lower() in FORMATS
        ):
            event.acceptProposedAction()

    def dropEvent(self, event):
        urls = event.mimeData().urls()
        if len(urls) == 1 and urls[0].isLocalFile():
            self.safe(lambda: self.add(urls[0].toLocalFile()))
            event.acceptProposedAction()

    def reload_shots(self, preferred=None):
        key = preferred or self.shots.currentText()
        parent = self.parent()
        if not key and hasattr(parent, "tasks_mcv"):
            item = parent.tasks_mcv.task_view.get_selected_item()
            if item:
                key = f"{item.task.parent_sub.name} / {item.task.name}"
        self.shots.blockSignals(True)
        self.shots.clear()
        seq = self.manager.project.find_sub_by_path("Sequences")
        if seq not in (None, -1):
            for sub in sorted(seq.subs.values(), key=lambda s: s.name):
                sub.scan_tasks()
                for name, task in sorted(sub.tasks.items()):
                    self.shots.addItem(f"{sub.name} / {name}", task)
        self.shots.blockSignals(False)
        idx = self.shots.findText(key)
        self.shots.setCurrentIndex(idx if idx >= 0 else self.shots.count() - 1)
        self.select_shot()

    def select_shot(self, *args):
        task = self.shots.currentData()
        if task:
            if self.shots.currentText() != getattr(self, "_active_shot", None):
                self._active_shot = self.shots.currentText()
                self.work_search.clear()
            for selector in (self.cat, self.dest):
                current = selector.currentText()
                selector.clear()
                selector.addItems(list(task.categories))
                selector.setCurrentText(current)
            self.sequence.setText(task.parent_sub.name)
            self.shot.setText(task.name)
            values = shot_spec(task)
            width, height = values["resolution"] or ("", "")
            self.width_input.setText(str(width))
            self.height_input.setText(str(height))
            self.pre.setText(str(values["pre_handle"]))
            self.post.setText(str(values["post_handle"]))
            meta = dict(task.metadata.get_all_items())
            for key, field in zip(("start_frame", "end_frame", "fps"), (self.start, self.end, self.fps)):
                field.setText(str(meta.get(key, "")))
        self.summary.setText(task_summary(task) if task else "请先新建镜头")
        self.list_works()
        self.filter_rows()
        self.update_name()

    def list_works(self, *args):
        previous = self.files.currentData()
        self.files.clear()
        self.works.setRowCount(0)
        self.files.addItem("选择工作版本或从磁盘浏览…", None)
        task = self.shots.currentData()
        if not task:
            return
        for category in task.categories.values():
            for work in sorted(category.works.values(), key=lambda w: w.name):
                for v in sorted(work.versions, key=lambda v: v.version, reverse=True):
                    path = work.get_abs_project_path(v.scene_path)
                    self.files.addItem(Path(path).name, str(Path(path).resolve()))
                    row = self.works.rowCount()
                    self.works.insertRow(row)
                    for j, value in enumerate((Path(path).name, category.name, work.dcc, v.user, v.notes)):
                        cell = W.QTableWidgetItem(str(value or ""))
                        cell.setToolTip(str(path) if j == 0 else cell.text())
                        self.works.setItem(row, j, cell)
        if self.files.count() > 1:
            index = self.files.findData(previous) if previous else -1
            if index < 1:
                index = next(
                    (
                        i
                        for i in range(1, self.files.count())
                        if Path(self.files.itemData(i)).suffix.lower() in HOSTS
                    ),
                    1,
                )
            self.files.setCurrentIndex(index)
        self.filter_works()

    def work_path(self):
        if not self.files.currentData():
            raise ValueError("请先选择工作版本")
        return self.manager.path(self.files.currentData())

    def copy_path(self):
        W.QApplication.clipboard().setText(str(self.work_path()))
        self.message.setText("已复制文件路径")

    def open_work(self):
        self.open_folder(self.work_path().parent)

    def launch_work(self):
        path = self.work_path()
        if path.suffix.lower() not in FORMATS or not path.is_file():
            raise ValueError("请选择存在的工作文件")
        if self.works.isRowHidden(self.files.currentIndex() - 1):
            raise ValueError("请先选择列表中可见的工作文件")
        if not QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(path))):
            raise RuntimeError("系统未找到关联程序，请打开所在目录")

    def folder(self, name):
        task = self.shots.currentData()
        if not task:
            raise ValueError("请先选择镜头")
        path = self.manager.folder(task, name)
        if not path.is_dir():
            raise FileNotFoundError(path)
        self.open_folder(path)

    def products(self):
        task = self.shots.currentData()
        if not task:
            raise ValueError("请先选择镜头")
        Products(task, self).exec_()

    def locate(self):
        task = self.shots.currentData()
        if task:
            self.jump = (task.parent_sub.id, task.id, self.cat.currentText())
            self.accept()

    def selected(self):
        i = self.table.currentRow()
        if i < 0 or self.table.isRowHidden(i):
            raise ValueError("请先选择队列行")
        return i

    def pin(self):
        index = self.selected()
        row = self.manager.rows[index]
        if row["action"] != "Input":
            raise ValueError("请选择接收步骤")
        work, _, _ = self.manager.resolve(row)
        element = row.get("element", "snapshot")
        label = "快照" if element == "snapshot" else element.upper()
        options = {f"跟随最新{label}": "latest", "跟随 Tik Promote": "promoted"}
        options.update(
            {
                f"锁定 v{p.version:03d}": p.version
                for p in self.manager.snapshots(work, row.get("element", "snapshot"))
            }
        )
        current = row.get("policy", "latest")
        pos = list(options.values()).index(current) if current in options.values() else 0
        name, ok = W.QInputDialog.getItem(self, "接收版本", work.name, list(options), pos, False)
        if ok:
            self.manager.check()
            row["policy"] = options[name]
            self.manager.save()
            self.refresh()
            self.table.selectRow(index)

    def inspect(self):
        if not self.visible():
            self.message.setText("当前范围没有交接步骤")
            return
        errors = self.manager.preflight(self.visible())
        self.refresh()
        self.message.setText(" / ".join(errors) if errors else "检查通过，未写入文件。")

    def line(self, layout, *items):
        box = W.QHBoxLayout()
        layout.addLayout(box)
        for item in items:
            if isinstance(item, tuple):
                button = TikButton(text=item[0])
                button.setAutoDefault(False)
                button.clicked.connect(lambda checked=False, fn=item[1]: self.safe(fn))
                item = button
            box.addWidget(W.QLabel(item) if isinstance(item, str) else item)

    def safe(self, fn):
        try:
            fn()
        except Exception as exc:
            self.message.setText("未完成  ·  " + str(exc))

    def update_name(self, *args):
        try:
            task = self.task()
            label = self.manager.work_label(task, self.cat.currentText(), self.label.text())
            text = f"{task.name}_{self.cat.currentText()}_{label}_v###"
        except (KeyError, ValueError, OSError) as exc:
            text = str(exc)
        self.preview.setText(text)

    def create(self):
        categories = [
            self.departments.item(i).text()
            for i in range(self.departments.count())
            if self.departments.item(i).checkState() == QtCore.Qt.Checked
        ]
        settings = dict(pre_handle=int(self.pre.text()), post_handle=int(self.post.text()))
        if self.width_input.text() or self.height_input.text():
            if not self.width_input.text() or not self.height_input.text():
                raise ValueError("请同时填写宽高，或同时留空以继承分辨率")
            settings["resolution"] = [int(self.width_input.text()), int(self.height_input.text())]
        self.manager.shot(
            self.sequence.text(),
            self.shot.text(),
            int(self.start.text()),
            int(self.end.text()),
            float(self.fps.text()),
            categories=categories,
            settings=settings,
        )
        self.reload_shots(self.sequence.text() + " / " + self.shot.text())
        self.message.setText("已创建 " + self.shot.text())

    def build(self):
        dialog = SceneBuilder(self.manager, self.task(), self.cat.currentText(), self)
        dialog.label.setText(self.label.text())
        if dialog.exec_():
            self.reload_all()
            self.files.setCurrentIndex(max(0, self.files.findData(str(dialog.target))))
            self.message.setText("已建立并重开验证  ·  " + str(dialog.target))

    def add(self, source=None):
        task = self.task()
        source = source or W.QFileDialog.getOpenFileName(self, "选择源文件")[0]
        if not source:
            return
        dialog = Intake(self.manager, task, source, self.cat.currentText(), self.label.text(), self)
        if dialog.exec_():
            self.label.setText(dialog.name.text())
            self.reload_all()
            self.files.setCurrentIndex(max(0, self.files.findData(str(dialog.target))))
            self.tabs.setCurrentIndex(1)
            self.message.setText("已入库，请检查外部引用  ·  " + str(dialog.target))

    def queue(self, action):
        name = (
            self.files.currentData()
            or W.QFileDialog.getOpenFileName(self, "选择已入库的工作版本", str(self.manager.root))[0]
        )
        if name:
            if (
                self.scope.currentIndex() == 0
                and self.manager.folder(self.task()) not in self.manager.path(name).parents
            ):
                raise ValueError("选择的文件不属于当前镜头")
            self.manager.queue(name, action, self.dest.currentText())
            self.kind.setCurrentIndex(0)
            self.refresh()
            self.table.selectRow(len(self.manager.rows) - 1)

    def edit(self, offset):
        i = self.selected()
        rows = self.manager.rows
        if i < 0 or self.table.isRowHidden(i):
            raise ValueError("请先选择一行")
        if offset is None:
            rows.pop(i)
        elif offset == 0:
            rows[i]["enabled"] = not rows[i]["enabled"]
        else:
            order = sorted(self.visible())
            pos = order.index(i) + offset
            if not 0 <= pos < len(order):
                return
            j = order[pos]
            rows[i], rows[j] = rows[j], rows[i]
            i = j
        self.manager.save()
        self.refresh()
        self.table.selectRow(min(i, len(rows) - 1))

    def open_folder(self, path):
        QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(path)))

    def reveal(self, index):
        row = self.manager.rows[index]
        self.open_folder(self.manager.path(row.get("output", row["source"])).parent)

    def execute(self, only=None):
        if only is not None and not self.manager.rows[only]["enabled"]:
            raise ValueError("该步骤已停用")
        if only is None:
            only = self.visible()
            if not any(self.manager.rows[i]["enabled"] for i in only):
                raise ValueError("当前范围没有启用的交接步骤")
        errors = self.manager.preflight(only)
        if errors:
            raise ValueError(" / ".join(errors))
        try:
            self.manager.run(only, comment=self.batch.text(), runner=lambda *args: run_process(self, *args))
            self.batch.clear()
            self.message.setText("队列执行完成，已跳过内容一致的版本。")
        finally:
            self.refresh()

    def refresh(self):
        self.manager = ShotStates(self.manager.project)
        self.list_works()
        self.table.setRowCount(len(self.manager.rows))
        for i, row in enumerate(self.manager.rows):
            publish = row["action"] == "Publish"
            policy = row.get("policy", "latest")
            mode = (
                f"锁定 v{policy:03d}"
                if isinstance(policy, int)
                else (
                    "Promote"
                    if policy == "promoted"
                    else "最新快照"
                    if row.get("element", "snapshot") == "snapshot"
                    else "最新发布"
                )
            )
            spec = row.get("export")
            media = row.get("media")
            changed = list(self.manager.changed_dependencies(row)) if spec or media else []
            values = (
                jobs.ACTIONS.get(row["action"]) or ("导出" if spec else "发布" if publish else "接收"),
                Path(row["source"]).name,
                f"{jobs.FORMATS.get(media['format'], '?')}  ·  {media['name']}"
                if media
                else "USD"
                if spec
                else "Tik 快照"
                if publish
                else row["dest"] + " / " + row.get("element", "snapshot"),
                f"F{media['frames']}" if media else "指定工作版" if publish else mode,
                self.manager.status(row) if row["enabled"] else "停用",
                Path(row.get("output", "")).name,
                row.get("comment", "") or (spec["key"] if spec else media["camera"] if media else ""),
            )
            for col, value in enumerate(values):
                item = W.QTableWidgetItem(value)
                item.setToolTip(row["source"] if col == 1 else row.get("output", "") if col == 5 else value)
                if spec:
                    item.setToolTip(f"{spec['key']}  ·  {spec['start']}–{spec['end']}\n" + item.toolTip())
                if media:
                    item.setToolTip(jobs.description(media) + "\n" + item.toolTip())
                if col == 4 and changed:
                    item.setToolTip(item.toolTip() + "\n" + "\n".join(changed))
                self.table.setItem(i, col, item)
        self.filter_rows()
