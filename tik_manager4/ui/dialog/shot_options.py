"""Project templates, non-mutating previews and explicit intake."""

from pathlib import Path

from tik_manager4.objects import shot_outputs
from tik_manager4.objects.shot_profile import DEFAULTS, profile, save_profile, validate
from tik_manager4.objects.shot_states import FORMATS
from tik_manager4.ui.Qt import QtCore, QtWidgets as W
from tik_manager4.ui.widgets.common import TikButton


def button(text, slot):
    control = TikButton(text=text)
    control.setAutoDefault(False)
    control.clicked.connect(lambda checked=False: slot())
    return control


class Templates(W.QDialog):
    def __init__(self, project, parent=None):
        super().__init__(parent)
        self.project = project
        self.original = profile(project)
        self.setWindowTitle("项目路径模板")
        self.resize(750, 460)
        layout = W.QVBoxLayout(self)
        heading = W.QLabel("只影响本项目的新文件，已有文件留在原位。")
        heading.setWordWrap(True)
        layout.addWidget(heading)
        form = W.QFormLayout()
        self.fields = {}
        for key, title in (
            ("label", "工作名后缀"),
            ("input", "接收文件"),
            ("cache", "缓存目录"),
            ("render", "渲染目录"),
            ("review", "审片目录"),
            ("assembly", "组装目录"),
        ):
            edit = W.QLineEdit(self.original[key])
            self.fields[key] = edit
            edit.textChanged.connect(self.preview)
            form.addRow(title, edit)
        layout.addLayout(form)
        legend = W.QLabel(
            "通用变量  @sequence@  @shot@     工作名  @category@  @name@\n"
            "接收文件从 Inputs/ 开始，保留 @department@  @work@  @version@  @ext@"
        )
        layout.addWidget(legend)
        self.text = W.QPlainTextEdit()
        self.text.setReadOnly(True)
        layout.addWidget(self.text)
        buttons = W.QHBoxLayout()
        self.save = button("保存到项目", self.commit)
        buttons.addWidget(button("填入默认模板", self.reset))
        buttons.addWidget(self.save)
        layout.addLayout(buttons)
        self.preview()

    def reset(self):
        for key, value in DEFAULTS.items():
            self.fields[key].setText(value)

    def values(self):
        return {k: v.text() for k, v in self.fields.items()}

    def preview(self, *_):
        try:
            output = validate(self.values())
            root = "Sequences/Street/SH046/"
            self.text.setPlainText(
                "示例    SH046_Layout_"
                + output["label"]
                + "_v001.usdc\n"
                + "\n".join(root + v for k, v in output.items() if k != "label")
            )
            self.save.setEnabled(True)
        except (ValueError, KeyError) as exc:
            self.text.setPlainText(str(exc))
            self.save.setEnabled(False)

    def commit(self):
        try:
            save_profile(self.project, self.values(), self.original)
        except Exception as exc:
            self.text.setPlainText(str(exc))
            return
        self.accept()


class Intake(W.QDialog):
    """Preview a disk file or drop before using Tik's work creation API."""

    def __init__(self, manager, task, source, category, name, parent):
        super().__init__(parent)
        self.manager, self.task, self.source = manager, task, Path(source)
        self.target = None
        self.setWindowTitle(f"{task.name} · 新工作版本")
        self.resize(680, 330)
        layout = W.QVBoxLayout(self)
        self.category = W.QComboBox()
        self.category.addItems(list(task.categories))
        self.category.setCurrentText(category)
        self.name = W.QLineEdit(name)
        self.notes = W.QLineEdit()
        self.notes.setPlaceholderText("版本说明，留空则自动记录原文件名")
        form = W.QFormLayout()
        form.addRow("原文件", W.QLabel(self.source.name))
        form.addRow("软件", W.QLabel(FORMATS.get(self.source.suffix.lower(), "未知")))
        form.addRow("工种", self.category)
        form.addRow("工作名", self.name)
        form.addRow("备注", self.notes)
        layout.addLayout(form)
        self.path = W.QPlainTextEdit()
        self.path.setReadOnly(True)
        layout.addWidget(self.path)
        layout.addWidget(W.QLabel("仅复制所选文件，外部引用和贴图需单独检查。"))
        self.ok = button("复制为新版本", self.commit)
        layout.addWidget(self.ok)
        self.name.textChanged.connect(self.preview)
        self.category.currentIndexChanged.connect(self.preview)
        self.preview()

    def preview(self, *_):
        try:
            file = self.manager.predict(
                self.task, self.category.currentText(), self.name.text(), self.source
            )
            self.path.setPlainText("将写入\n" + str(file))
            self.ok.setEnabled(True)
        except (KeyError, ValueError, OSError) as exc:
            self.path.setPlainText(str(exc))
            self.ok.setEnabled(False)

    def commit(self):
        try:
            self.target = self.manager.add(
                self.task,
                self.category.currentText(),
                self.name.text(),
                self.source,
                notes=self.notes.text(),
            )
        except Exception as exc:
            self.path.setPlainText(str(exc))
            return
        self.accept()


class Plan(W.QDialog):
    """Preview the same ordered operations the manager will actually execute."""

    def __init__(self, manager, only=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("交接预检 · 只读")
        self.resize(990, 445)
        layout = W.QVBoxLayout(self)
        self.table = W.QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(
            ["序号", "操作", "来源", "目标 / 预计路径", "状态"]
        )
        self.table.setEditTriggers(W.QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(W.QAbstractItemView.SelectRows)
        self.table.setColumnWidth(0, 55)
        self.table.setColumnWidth(1, 105)
        self.table.setColumnWidth(2, 295)
        self.table.setColumnWidth(3, 340)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.paths = []
        errors = []
        for i, src, dst, status, error in manager.preview(only):
            row = manager.rows[i]
            action = shot_outputs.ACTIONS.get(row["action"])
            if not action:
                action = (
                    "发布" if row["action"] == "Publish" else "接收 → " + row["dest"]
                )
            source = src.name if src else Path(row["source"]).name
            dest = dst.name if dst else "待解析"
            detail = str(src or row["source"]) + "\n→ " + str(dst or "待解析")
            if row.get("media") and not error:
                detail += "\n" + shot_outputs.description(row["media"])
            if error:
                errors.append(error)
                detail += "\n" + error
            if row.get("export"):
                spec = row["export"]
                action = "导出 USD"
                detail += f"\n{spec['key']}   {spec['start']}–{spec['end']}"
            if row.get("comment"):
                detail += "\n" + row["comment"]
            n = len(self.paths)
            self.paths.append(detail)
            self.table.insertRow(n)
            for j, v in enumerate((str(i + 1), action, source, dest, status)):
                item = W.QTableWidgetItem(v)
                item.setToolTip(detail)
                self.table.setItem(n, j, item)
        layout.addWidget(self.table)
        self.info = W.QPlainTextEdit()
        self.info.setReadOnly(True)
        self.info.setMaximumHeight(110)
        layout.addWidget(self.info)
        self.table.itemSelectionChanged.connect(self.details)
        self.table.selectRow(0)
        label = W.QLabel(
            " / ".join(errors) if errors else f"预检通过   ·   {len(self.paths)} 步"
        )
        label.setTextFormat(QtCore.Qt.PlainText)
        label.setWordWrap(True)
        layout.addWidget(label)

    def details(self):
        idx = self.table.currentRow()
        self.info.setPlainText(self.paths[idx] if idx >= 0 else "")
