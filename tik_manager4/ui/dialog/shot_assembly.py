"""Pick numbered USD publishes, check the composed shot and switch its entry layer."""

from tik_manager4.objects.shot_assembly import Assembly
from tik_manager4.ui.Qt import QtCore, QtWidgets as W
from tik_manager4.ui.dialog.shot_options import button
from tik_manager4.ui.dialog.usd_inspector import UsdInspector

MODES = {"": "不参与", "all": "完整场景", "camera": "只用相机", "scene": "排除相机"}


class AssemblyView(W.QWidget):
    def __init__(self, manager, task, parent):
        super().__init__(parent)
        self.assembly = Assembly(manager, task)
        self.plan = None
        self.inputs = {}
        self.versions = W.QComboBox()
        self.versions.setMinimumWidth(145)
        self.current = W.QLabel()
        self.history = button("设为当前版", lambda: self.run(self.activate))
        self.inspect = button("检查 USD 结构", lambda: self.run(self.inspect_version))
        self.copy = button("复制编号路径", lambda: self.run(self.copy_path))
        self.pack = button("打包依赖…", lambda: self.run(self.package))
        self.table = W.QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(
            ["工种", "工作", "类型", "发布版", "用法", "与所选组装相比"]
        )
        self.table.setEditTriggers(W.QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(W.QAbstractItemView.SelectRows)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(34)
        for col, width in enumerate((105, 225, 90, 135, 130)):
            self.table.setColumnWidth(col, width)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.summary = W.QLabel()
        self.summary.setTextFormat(QtCore.Qt.PlainText)
        self.summary.setWordWrap(True)
        self.summary.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        self.dependencies = W.QTreeWidget()
        self.dependencies.setHeaderLabels(["文件", "SHA-256", "项目相对路径"])
        self.dependencies.setColumnWidth(0, 315)
        self.dependencies.setColumnWidth(1, 165)
        self.dependencies.setRootIsDecorated(False)
        self.dependencies.setUniformRowHeights(True)
        self.note = W.QLineEdit()
        self.note.setPlaceholderText("本版说明")
        self.publish = button("保存组装版本", lambda: self.run(self.save))
        self.publish.setEnabled(False)
        layout = W.QVBoxLayout(self)
        parent.line(
            layout,
            "组装版本",
            self.versions,
            self.current,
            self.inspect,
            self.copy,
            self.pack,
            self.history,
        )
        layout.addWidget(self.table, 3)
        layout.addWidget(self.summary)
        layout.addWidget(self.dependencies, 2)
        parent.line(
            layout, self.note, ("检查依赖", lambda: self.run(self.check)), self.publish
        )
        self.versions.currentIndexChanged.connect(lambda *_: self.run(self.load))
        self.run(self.refresh)

    def run(self, fn):
        try:
            fn()
        except Exception as exc:
            self.plan = None
            self.publish.setEnabled(False)
            self.summary.setText(str(exc))

    def refresh(self, selected=None):
        self.active = self.assembly.current()
        self.current.setText(
            f"当前 v{self.active:03d}" if self.active else "未指定当前版"
        )
        self.catalog = self.assembly.catalog()
        self.versions.blockSignals(True)
        self.versions.clear()
        for v in reversed(self.assembly.versions()):
            self.versions.addItem(f"v{v:03d}", v)
        if not self.versions.count():
            self.versions.addItem("新组装", None)
        self.versions.setCurrentIndex(
            max(0, self.versions.findData(selected or self.active))
        )
        self.versions.blockSignals(False)
        self.load()

    def load(self):
        version = self.versions.currentData()
        self.saved = self.assembly.read(version) if version else {}
        chosen = {source["key"]: source for source in self.saved.get("sources", [])}
        self.history.setEnabled(bool(version and version != self.active))
        self.inspect.setEnabled(bool(version))
        self.copy.setEnabled(bool(version))
        self.pack.setEnabled(bool(version))
        self.inputs.clear()
        self.table.setRowCount(0)
        self.note.clear()
        for i, (key, entries) in enumerate(self.catalog.items()):
            entry, old = entries[0], chosen.get(key)
            self.table.insertRow(i)
            for j, label in enumerate(("department", "work", "element")):
                cell = W.QTableWidgetItem(entry[label])
                self.table.setItem(i, j, cell)
            versions, mode = W.QComboBox(), W.QComboBox()
            for item in entries:
                label = f"v{item['version']:03d}" + (" ★" if item["promoted"] else "")
                versions.addItem(label, item["version"])
                versions.setItemData(
                    versions.count() - 1, item["path"], QtCore.Qt.ToolTipRole
                )
            for value, title in MODES.items():
                mode.addItem(title, value)
            if old:
                index = versions.findData(old["version"])
                if index < 0:
                    versions.addItem(f"v{old['version']:03d} 缺失", old["version"])
                    index = versions.count() - 1
                versions.setCurrentIndex(index)
                mode.setCurrentIndex(mode.findData(old["mode"]))
            self.inputs[key] = (versions, mode)
            self.table.setCellWidget(i, 3, versions)
            self.table.setCellWidget(i, 4, mode)
            versions.currentIndexChanged.connect(self.changed)
            mode.currentIndexChanged.connect(self.changed)
        self.missing = set(chosen) - self.catalog.keys()
        self.saved_picks = [
            (s["key"], s["version"], s["mode"]) for s in chosen.values()
        ]
        self.changed()
        if version and not self.missing:
            data = self.saved
            result = data["result"]
            self.summary.setText(
                f"{len(data['sources'])} 份发布    {len(result['cameras'])} 台相机    "
                f"{result['meshes']} 个网格    {data['author']}    {data['note']}"
            )
            self.files(data)
        if not self.catalog:
            self.summary.setText("此任务还没有可用的 USD 发布文件")

    def changed(self, *_):
        self.plan = None
        self.publish.setEnabled(False)
        version = self.versions.currentData()
        unchanged = bool(version and sorted(self.picks()) == sorted(self.saved_picks))
        self.history.setEnabled(unchanged and version != self.active)
        for control in (self.inspect, self.copy, self.pack):
            control.setEnabled(unchanged)
        self.dependencies.clear()
        previous = {s["key"]: s for s in self.saved.get("sources", ())}
        for i, (key, (versions, mode)) in enumerate(self.inputs.items()):
            value, number = mode.currentData(), versions.currentData()
            old = previous.get(key)
            if not value:
                detail = "移除" if old else "—"
            elif not old:
                detail = "新增"
            else:
                changes = []
                if number != old["version"]:
                    changes.append(f"v{old['version']:03d} → v{number:03d}")
                if value != old["mode"]:
                    changes.append(f"{MODES[old['mode']]} → {MODES[value]}")
                detail = " · ".join(changes) or "一致"
            if value and number < self.catalog[key][0]["version"]:
                detail += f" · 有新版 v{self.catalog[key][0]['version']:03d}"
            self.table.setItem(i, 5, W.QTableWidgetItem(detail))
        self.summary.setText(
            "选择发布版和用法，再检查依赖"
            if not self.missing
            else "原发布缺失 · " + ", ".join(sorted(self.missing))
        )

    def picks(self):
        return [
            (key, version.currentData(), mode.currentData())
            for key, (version, mode) in self.inputs.items()
            if mode.currentData()
        ]

    def files(self, plan):
        self.dependencies.clear()
        for path, sha in plan["dependencies"].items():
            item = W.QTreeWidgetItem(
                self.dependencies, [path.split("/")[-1], sha[:16], path]
            )
            item.setToolTip(1, sha)
            item.setToolTip(2, path)

    def check(self):
        if self.missing:
            raise ValueError("原发布缺失，请恢复发布或选择其他组装版本")
        self.plan = self.assembly.plan(self.picks())
        self.files(self.plan)
        self.summary.setText(
            f"检查通过    {len(self.plan['dependencies'])} 个依赖    "
            f"{self.plan['camera_count']} 台相机    "
            f"{self.plan['axis']} 向上    {self.plan['meters']:g} 米 / 单位"
        )
        self.publish.setEnabled(True)

    def save(self):
        if not self.plan:
            raise ValueError("请先检查依赖")
        if set(self.assembly.versions()) != {
            self.versions.itemData(i)
            for i in range(self.versions.count())
            if self.versions.itemData(i)
        }:
            raise RuntimeError("已有新组装，请刷新后再保存")
        result = self.assembly.publish(
            self.picks(), self.note.text(), expected=self.plan
        )
        self.refresh(result["version"])

    def activate(self):
        version = self.versions.currentData()
        self.assembly.activate(version, self.active)
        self.refresh(version)

    def file(self):
        return (
            self.assembly.directory(self.versions.currentData())
            / self.assembly.filename
        )

    def inspect_version(self):
        self.assembly.verify(self.versions.currentData())
        UsdInspector(self.file(), self.assembly.task, self).exec_()

    def copy_path(self):
        W.QApplication.clipboard().setText(str(self.file()))
        self.summary.setText(f"已复制 · {self.file()}")

    def package(self):
        version = self.versions.currentData()
        name = f"{self.assembly.task.name}_Assembly_v{version:03d}.zip"
        path = W.QFileDialog.getSaveFileName(
            self, "打包编号组装和依赖", name, "ZIP (*.zip)"
        )[0]
        if path:
            result = self.assembly.package(version, path)
            self.summary.setText(f"已打包 · {result}")
