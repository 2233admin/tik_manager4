"""Standalone shot intake and ordered snapshot handoffs."""
from pathlib import Path

from tik_manager4.objects.shot_states import CATEGORIES, ShotStates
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
                self.entries.append((title, (title + " " + " ".join(task.categories)).casefold(),
                                     sub.id, task.id))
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
        for category in task.categories.values():
            for work in category.works.values():
                for pub in sorted(work.publish.get_versions(), key=lambda v: v.version, reverse=True):
                    if pub.version <= 0:
                        continue
                    for element in pub.elements:
                        path = Path(pub.get_element_path(element["type"], relative=False))
                        i = len(self.paths)
                        self.paths.append(path)
                        self.table.insertRow(i)
                        values = (work.name, f"v{pub.version:03d}" + (" ★" if pub.is_promoted() else ""),
                                  element["type"], pub.creator, path.name, pub.notes)
                        for j, value in enumerate(values):
                            cell = W.QTableWidgetItem(str(value or ""))
                            cell.setToolTip(str(path) if j == 4 else cell.text())
                            self.table.setItem(i, j, cell)
        self.info = W.QLabel()
        self.info.setWordWrap(True)
        layout.addWidget(self.info)
        parent.line(layout, ("复制文件路径", self.copy), ("打开所在目录", self.open_path))
        self.table.cellDoubleClicked.connect(lambda *_: self.open_path())
        self.table.itemSelectionChanged.connect(self.describe)
        self.search.textChanged.connect(self.filter_items)
        self.filter_items("")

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
        if path:
            self.info.setText(("" if path.exists() else "文件缺失  ·  ") + str(path))
        else:
            self.info.setText("无匹配的发布文件")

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
        self.resize(1200, 610)
        layout = W.QVBoxLayout(self)
        layout.addWidget(W.QLabel("01   镜头目录    /    Sequences → 序列 → 镜头 → 工种 → 软件"))
        self.sequence, self.shot = W.QLineEdit("SQ01"), W.QLineEdit("SH001")
        self.start, self.end, self.fps = W.QLineEdit("1"), W.QLineEdit("100"), W.QLineEdit("25")
        self.shots, self.files = W.QComboBox(), W.QComboBox()
        self.shots.setMinimumWidth(180)
        self.files.setMinimumWidth(390)
        self.line(layout, "已有镜头", self.shots, "工作版本", self.files,
                  ("复制路径", self.copy_path), ("打开目录", self.open_work),
                  ("定位主界面", self.locate))
        self.line(layout, ("发布文件", self.products),
                  ("镜头目录", lambda: self.folder("")),
                  ("接收", lambda: self.folder("Inputs")), ("缓存", lambda: self.folder("Cache")),
                  ("渲染", lambda: self.folder("Render")), ("审片", lambda: self.folder("Review")))
        self.line(layout, "序列", self.sequence, "镜头", self.shot, "起始", self.start,
                  "结束", self.end, "FPS", self.fps, ("新建镜头", self.create))
        self.cat, self.label = W.QComboBox(), W.QLineEdit("Main")
        self.cat.addItems(CATEGORIES)
        self.preview = W.QLabel()
        self.line(layout, "工种", self.cat, "工作名", self.label, self.preview,
                  ("复制入库…", self.add))
        for field in (self.shot, self.label):
            field.textChanged.connect(self.update_name)
        self.cat.currentIndexChanged.connect(self.update_name)
        self.update_name()
        layout.addWidget(W.QLabel("02   项目交接队列    /    由上至下执行启用项，失败即停。接收步骤复制最新已发布快照，不改场景。"))
        self.dest = W.QComboBox()
        self.dest.addItems(CATEGORIES)
        self.dest.setCurrentText("Fx")
        self.line(layout, ("＋ 快照发布", lambda: self.queue("Publish")), "接收工种", self.dest,
                  ("＋ 接收快照", lambda: self.queue("Input")), ("上移", lambda: self.edit(-1)),
                  ("下移", lambda: self.edit(1)), ("启用 / 停用", lambda: self.edit(0)),
                  ("移除步骤", lambda: self.edit(None)))
        self.table = W.QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["步骤", "工作版本", "目标", "版本策略", "状态", "最近产物"])
        self.table.setSelectionBehavior(W.QAbstractItemView.SelectRows)
        self.table.setSelectionMode(W.QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(W.QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setColumnWidth(1, 335)
        self.table.verticalHeader().setDefaultSectionSize(40)
        layout.addWidget(self.table)
        self.message = W.QLabel("选择已入库文件添加步骤。双击行可打开产物目录。")
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        self.line(layout, ("项目目录", lambda: self.open_folder(self.manager.root)),
                  ("刷新", self.refresh), ("执行交接队列", self.execute))
        self.table.cellDoubleClicked.connect(lambda row, col: self.safe(lambda: self.reveal(row)))
        self.shots.currentIndexChanged.connect(self.select_shot)
        self.line(layout, ("选择接收版本", self.pin), ("检查队列", self.inspect),
                  ("执行选中步骤", lambda: self.execute(self.selected())))
        self.reload_shots()
        self.refresh()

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
            self.sequence.setText(task.parent_sub.name)
            self.shot.setText(task.name)
            meta = task.get_property("metadata_overrides") or {}
            for key, field in zip(("start_frame", "end_frame", "fps"), (self.start, self.end, self.fps)):
                field.setText(str(meta.get(key, "")))
        self.list_works()

    def list_works(self, *args):
        previous = self.files.currentData()
        self.files.clear()
        self.files.addItem("选择工作版本或从磁盘浏览…", None)
        task = self.shots.currentData()
        if not task:
            return
        for category in task.categories.values():
            for work in sorted(category.works.values(), key=lambda w: w.name):
                for v in sorted(work.versions, key=lambda v: v.version, reverse=True):
                    path = work.get_abs_project_path(v.scene_path)
                    self.files.addItem(Path(path).name, str(path))
        if previous and self.files.findData(previous) >= 0:
            self.files.setCurrentIndex(self.files.findData(previous))

    def work_path(self):
        if not self.files.currentData():
            raise ValueError("请先选择工作版本")
        return self.manager.path(self.files.currentData())

    def copy_path(self):
        W.QApplication.clipboard().setText(str(self.work_path()))
        self.message.setText("已复制文件路径")

    def open_work(self):
        self.open_folder(self.work_path().parent)

    def folder(self, name):
        task = self.shots.currentData()
        if not task:
            raise ValueError("请先选择镜头")
        path = self.manager.path(Path(task.parent_sub.path) / task.name / name)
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
        if i < 0:
            raise ValueError("请先选择队列行")
        return i

    def pin(self):
        index = self.selected()
        row = self.manager.rows[index]
        if row["action"] != "Input":
            raise ValueError("请选择接收步骤")
        work, _, _ = self.manager.resolve(row)
        options = {"跟随最新快照": "latest", "跟随 Tik Promote": "promoted"}
        options.update({f"锁定 v{p.version:03d}": p.version for p in self.manager.snapshots(work)})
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
        errors = self.manager.preflight()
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
        self.preview.setText(f"{self.shot.text()}_{self.cat.currentText()}_{self.label.text()}_v###")

    def create(self):
        self.manager.shot(self.sequence.text(), self.shot.text(), int(self.start.text()),
                          int(self.end.text()), float(self.fps.text()))
        self.reload_shots(self.sequence.text() + " / " + self.shot.text())
        self.message.setText("已创建 " + self.shot.text())

    def add(self):
        sub = self.manager.project.find_sub_by_path("Sequences/" + self.sequence.text())
        if sub in (None, -1):
            raise ValueError("请先创建序列和镜头")
        sub.scan_tasks()
        task = sub.tasks.get(self.shot.text())
        if not task:
            raise ValueError("请先创建镜头")
        name = W.QFileDialog.getOpenFileName(self, "选择源文件")[0]
        if name:
            target = self.manager.add(task, self.cat.currentText(), self.label.text(), name)
            self.reload_shots(self.sequence.text() + " / " + self.shot.text())
            self.files.setCurrentIndex(max(0, self.files.findData(str(target))))
            self.message.setText("已入库，请检查外部引用  ·  " + str(target))

    def queue(self, action):
        name = self.files.currentData() or W.QFileDialog.getOpenFileName(self, "选择已入库的工作版本", str(self.manager.root))[0]
        if name:
            self.manager.queue(name, action, self.dest.currentText())
            self.refresh()

    def edit(self, offset):
        i = self.table.currentRow()
        rows = self.manager.rows
        if i < 0:
            raise ValueError("请先选择一行")
        if offset is None:
            rows.pop(i)
        elif offset == 0:
            rows[i]["enabled"] = not rows[i]["enabled"]
        elif 0 <= i + offset < len(rows):
            rows.insert(i + offset, rows.pop(i))
            i += offset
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
        errors = self.manager.preflight(only)
        if errors:
            raise ValueError(" / ".join(errors))
        try:
            self.manager.run(only)
            self.message.setText("交接完成，已跳过内容一致的版本。")
        finally:
            self.refresh()

    def refresh(self):
        self.manager = ShotStates(self.manager.project)
        self.list_works()
        self.table.setRowCount(len(self.manager.rows))
        for i, row in enumerate(self.manager.rows):
            publish = row["action"] == "Publish"
            policy = row.get("policy", "latest")
            mode = f"锁定 v{policy:03d}" if isinstance(policy, int) else (
                "Promote" if policy == "promoted" else "最新快照")
            values = ("发布" if publish else "接收", Path(row["source"]).name,
                      "Tik 快照" if publish else row["dest"], "指定工作版" if publish else mode,
                      self.manager.status(row) if row["enabled"] else "停用",
                      Path(row.get("output", "")).name)
            for col, value in enumerate(values):
                item = W.QTableWidgetItem(value)
                item.setToolTip(row["source"] if col == 1 else row.get("output", "") if col == 5 else value)
                self.table.setItem(i, col, item)
