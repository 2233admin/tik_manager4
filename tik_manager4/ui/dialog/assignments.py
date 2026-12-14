"""Department assignments shared by the project browser and the user's task list."""

from tik_manager4.objects.production import Assignments, task_name, tasks
from tik_manager4.ui.dialog.shot_options import button
from tik_manager4.ui.Qt import QtCore, QtGui, QtWidgets as W


class AssignmentView(W.QWidget):
    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self.board = Assignments(owner.manager.project)
        self.tasks = {}
        self.current = None
        layout = W.QVBoxLayout(self)
        self.search = W.QLineEdit()
        self.search.setPlaceholderText("搜索任务、工种、负责人或备注")
        self.mine = W.QCheckBox("我的任务")
        self.late = W.QCheckBox("已逾期")
        self.filter = W.QComboBox()
        self.filter.addItems(["全部状态", *self.board.statuses])
        self.count = W.QLabel()
        owner.line(
            layout,
            self.search,
            self.filter,
            self.mine,
            self.late,
            self.count,
            ("定位工作文件", self.locate),
            ("刷新", self.refresh),
        )

        split = W.QSplitter(QtCore.Qt.Vertical)
        layout.addWidget(split, 1)
        self.table = W.QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(
            ["任务", "工种", "负责人", "状态", "开始", "截止", "最近备注"]
        )
        self.table.setEditTriggers(W.QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(W.QAbstractItemView.SelectRows)
        self.table.setSelectionMode(W.QAbstractItemView.SingleSelection)
        self.table.horizontalHeader().setStretchLastSection(True)
        for i, width in enumerate((225, 105, 112, 90, 108, 108)):
            self.table.setColumnWidth(i, width)
        split.addWidget(self.table)
        edit = W.QWidget()
        split.addWidget(edit)
        form = W.QVBoxLayout(edit)
        self.target = W.QComboBox()
        self.target.setMinimumContentsLength(15)
        self.target.setSizeAdjustPolicy(
            W.QComboBox.AdjustToMinimumContentsLengthWithIcon
        )
        self.department, self.artist, self.status = (W.QComboBox() for _ in range(3))
        self.status.addItems(self.board.statuses)
        owner.line(
            form,
            "任务",
            self.target,
            "工种",
            self.department,
            "负责人",
            self.artist,
            "状态",
            self.status,
        )
        self.start, self.due = W.QLineEdit(), W.QLineEdit()
        for field in (self.start, self.due):
            field.setPlaceholderText("YYYY-MM-DD")
            field.setMaximumWidth(145)
        self.note = W.QLineEdit()
        self.note.setPlaceholderText("进度、修改意见或交接备注")
        self.note.setMaxLength(4000)
        self.commit = button("保存分派", lambda: owner.safe(self.save))
        owner.line(form, "开始", self.start, "截止", self.due, self.note, self.commit)
        self.history = W.QPlainTextEdit()
        self.history.setReadOnly(True)
        self.history.setPlaceholderText("保存后这里会显示负责人、状态和备注的变更记录")
        form.addWidget(self.history, 1)
        split.setSizes([390, 211])
        for signal in (
            self.search.textChanged,
            self.mine.toggled,
            self.late.toggled,
            self.filter.currentIndexChanged,
        ):
            signal.connect(self.populate)
        self.target.currentIndexChanged.connect(self.change_task)
        self.department.currentIndexChanged.connect(self.load)
        self.table.itemSelectionChanged.connect(self.select)
        self.table.cellDoubleClicked.connect(lambda *_: owner.safe(self.locate))
        self.refresh()
        self.follow_task(owner.shots.currentData())

    def change_task(self, *_):
        task = self.tasks.get(self.target.currentData())
        self.department.blockSignals(True)
        self.department.clear()
        if task:
            self.department.addItems(list(task.categories))
        self.department.blockSignals(False)
        self.load()

    def follow_task(self, task):
        if task and task.id in self.tasks:
            self.target.setCurrentIndex(self.target.findData(task.id))
            self.populate()

    def refresh(self):
        self.board = Assignments(self.owner.manager.project)
        task, department = self.target.currentData(), self.department.currentText()
        self.tasks = {t.id: t for t in tasks(self.board.project)}
        self.target.blockSignals(True)
        self.target.clear()
        for t in sorted(self.tasks.values(), key=task_name):
            self.target.addItem(task_name(t), t.id)
        self.target.setCurrentIndex(max(0, self.target.findData(task)))
        self.target.blockSignals(False)
        self.artist.clear()
        self.artist.addItem("未分派", "")
        for name in self.board.users:
            self.artist.addItem(name, name)
        self.change_task()
        self.department.setCurrentText(department)
        self.populate()
        self.owner.message.clear()

    def load(self, *_):
        task = self.tasks.get(self.target.currentData())
        self.current = (
            self.board.key(task, self.department.currentText()) if task else None
        )
        item = self.board.data["items"].get(self.current, {})
        self.artist.setCurrentIndex(self.artist.findData(item.get("artist", "")))
        self.start.setText(item.get("start", ""))
        self.due.setText(item.get("due", ""))
        self.status.setCurrentText(item.get("status", self.board.statuses[0]))
        self.note.clear()
        self.history.setPlainText(
            "\n".join(
                f"{e['time'][:16].replace('T', ' ')} UTC   {e['actor']}   "
                f"→   {e['artist'] or '未分派'}"
                f"   {e['status']}   {e['start']} – {e['due']}   {e.get('note', '')}"
                for e in reversed(item.get("history", []))
            )
        )
        project = self.board.project
        local = not project.settings.get("management_driven")
        lead = local and project.is_authenticated and project.permission_level >= 2
        edit = bool(self.department.currentText()) and (
            lead
            or local
            and project.is_authenticated
            and project.permission_level >= 1
            and item.get("artist") == self.board.user
        )
        for field in (self.artist, self.start, self.due):
            field.setEnabled(lead)
        for field in (self.note, self.status, self.commit):
            field.setEnabled(edit)
        self.commit.setText("保存分派" if lead else "更新进度" if edit else "只读")
        if not local:
            self.owner.message.setText("任务由关联的管理平台维护")

    def populate(self, *_):
        query = self.search.text().casefold().strip()
        status = self.filter.currentText() if self.filter.currentIndex() else None
        self.table.blockSignals(True)
        self.table.setRowCount(0)
        visible = []
        for key, item, late in self.board.records(
            self.mine.isChecked(), status, self.late.isChecked()
        ):
            task = self.tasks.get(item["task"])
            name = task_name(task) if task else f"已移除 · {item['task']}"
            fields = [
                name,
                item["category"],
                item["artist"] or "未分派",
                item["status"],
                item["start"],
                item["due"],
                item.get("note", ""),
            ]
            if query in " ".join(fields).casefold():
                visible.append((item["due"] or "9999-12-31", name, key, fields, late))
        for row, (_, _, key, fields, late) in enumerate(sorted(visible)):
            self.table.insertRow(row)
            for column, text in enumerate(fields):
                cell = W.QTableWidgetItem(text)
                cell.setToolTip(text)
                cell.setData(QtCore.Qt.UserRole, key)
                if late and column == 5:
                    cell.setForeground(QtGui.QColor("#ef986b"))
                    cell.setToolTip("已超过截止日期")
                self.table.setItem(row, column, cell)
            if key == self.current:
                self.table.selectRow(row)
        self.table.blockSignals(False)
        self.count.setText(f"{len(visible)} / {len(self.board.data['items'])}")

    def select(self):
        cell = self.table.item(self.table.currentRow(), 0)
        if not cell:
            return
        item = self.board.data["items"][cell.data(QtCore.Qt.UserRole)]
        self.target.setCurrentIndex(self.target.findData(item["task"]))
        self.department.setCurrentIndex(self.department.findText(item["category"]))
        self.load()

    def save(self):
        task = self.tasks.get(self.target.currentData())
        if (
            not task
            or not self.department.currentText()
            or self.artist.currentIndex() < 0
        ):
            raise ValueError("请先选择任务、工种和有效负责人")
        self.board.save(
            task,
            self.department.currentText(),
            self.artist.currentData(),
            self.start.text(),
            self.due.text(),
            self.status.currentText(),
            self.note.text(),
        )
        self.load()
        self.populate()
        self.owner.message.setText(
            f"已保存   {task_name(task)}   {self.department.currentText()}"
        )

    def locate(self):
        task = self.tasks.get(self.target.currentData())
        department = self.department.currentText()
        if not task or not department:
            raise ValueError("请选择有效任务")
        workspace = self.owner.workspace
        workspace.setCurrentIndex(workspace.WORK)
        if not workspace.host.jump_to_task(task.parent_sub.id, task.id, department):
            raise ValueError("找不到原任务")
        workspace.panel.department.setCurrentText(department)
