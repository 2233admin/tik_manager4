"""Standalone shot intake and ordered snapshot handoffs."""
from pathlib import Path

from tik_manager4.objects.shot_states import CATEGORIES, ShotStates
from tik_manager4.ui.Qt import QtCore, QtGui, QtWidgets as W


class StateManager(W.QDialog):
    def __init__(self, project, parent=None):
        super().__init__(parent)
        self.manager = ShotStates(project)
        self.setWindowTitle("State Manager  ·  " + self.manager.root.name)
        self.resize(1180, 500)
        self.setStyleSheet("""
            QDialog {background:#191e25;}
            QLabel {background:transparent; color:#cbd6e3; font: 10pt 'Microsoft YaHei UI';}
            QLineEdit, QComboBox, QTableWidget {background:#11161d; color:#ebf2f8;
                border:1px solid #364454; border-radius:4px; padding:5px;}
            QPushButton {background:#304354; color:#eef6ff; padding:7px 11px;
                border-radius:4px; font: 10pt 'Microsoft YaHei UI';}
            QPushButton:hover {background:#436785;}
            QPushButton#execute {background:#127365; font-weight:bold;}
            QTableWidget {gridline-color:#283544; selection-background-color:#284662;}
            QHeaderView::section {background:#24303c; color:#d0deee; padding:6px; border:none;}
        """)
        layout = W.QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 18)
        layout.setSpacing(14)
        layout.addWidget(W.QLabel("01   镜头目录    /    Sequences → 序列 → 镜头 → 工种 → 软件"))
        self.sequence, self.shot = W.QLineEdit("SQ01"), W.QLineEdit("SH001")
        self.start, self.end, self.fps = W.QLineEdit("1"), W.QLineEdit("100"), W.QLineEdit("25")
        seq = project.find_sub_by_path("Sequences")
        if seq not in (None, -1) and seq.subs:
            sub = list(seq.subs.values())[-1]
            sub.scan_tasks()
            self.sequence.setText(sub.name)
            if sub.tasks:
                task = sub.tasks[sorted(sub.tasks)[-1]]
                self.shot.setText(task.name)
                meta = task.get_property("metadata_overrides") or {}
                for key, field in zip(("start_frame","end_frame","fps"), (self.start,self.end,self.fps)):
                    if key in meta:
                        field.setText(str(meta[key]))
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
        self.table = W.QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["步骤", "工作版本", "目标", "状态", "最近产物"])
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
        self.refresh()

    def line(self, layout, *items):
        box = W.QHBoxLayout()
        layout.addLayout(box)
        for item in items:
            if isinstance(item, tuple):
                button = W.QPushButton(item[0])
                if item[0] == "执行交接队列":
                    button.setObjectName("execute")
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
            self.message.setText("已入库，请检查外部引用  ·  " + str(target))

    def queue(self, action):
        name = W.QFileDialog.getOpenFileName(self, "选择已入库的工作版本", str(self.manager.root))[0]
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

    def execute(self):
        try:
            self.manager.run()
            self.message.setText("交接完成，已跳过内容一致的版本。")
        finally:
            self.refresh()

    def refresh(self):
        self.manager = ShotStates(self.manager.project)
        self.table.setRowCount(len(self.manager.rows))
        for i, row in enumerate(self.manager.rows):
            publish = row["action"] == "Publish"
            values = ("发布" if publish else "接收", Path(row["source"]).name,
                      "Tik 快照" if publish else row["dest"],
                      self.manager.status(row) if row["enabled"] else "停用",
                      Path(row.get("output", "")).name)
            for col, value in enumerate(values):
                item = W.QTableWidgetItem(value)
                item.setToolTip(row["source"] if col == 1 else row.get("output", "") if col == 4 else value)
                self.table.setItem(i, col, item)
