"""Per-work State Manager using the native publish, output and host dialogs."""

from pathlib import Path

from tik_manager4.objects import shot_outputs as jobs
from tik_manager4.objects.scene_states import SceneStates, active_file
from tik_manager4.objects.shot_states import ShotStates
from tik_manager4.ui.dialog.scene_handoff import ScenePanel, run_process
from tik_manager4.ui.dialog.shot_options import Plan, button
from tik_manager4.ui.dialog.shot_output import Output
from tik_manager4.ui.Qt import QtCore, QtWidgets as W

Qt = QtCore.Qt
KINDS = {"Publish": "发布快照", "Input": "导入", **jobs.ACTIONS}


class SceneStatesView(W.QWidget):
    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self.model = None
        self.dcc = owner.workspace.host.tik.dcc
        layout = W.QVBoxLayout(self)
        self.scenes = W.QComboBox()
        self.scenes.setSizeAdjustPolicy(
            W.QComboBox.AdjustToMinimumContentsLengthWithIcon
        )
        self.scenes.setSizePolicy(W.QSizePolicy.Expanding, W.QSizePolicy.Fixed)
        self.scenes.setMinimumWidth(180)
        self.origin = W.QLabel()
        owner.line(
            layout,
            "工作版本",
            self.scenes,
            self.origin,
            ("定位版本", self.locate),
            ("保存状态", self.save),
            ("刷新", self.reload),
        )
        self.body = W.QWidget()
        layout.addWidget(self.body, 1)
        body = W.QVBoxLayout(self.body)
        body.setContentsMargins(0, 0, 0, 0)
        self.restore_btn = self.menu(
            "加载",
            [
                ("继承上一工作版本", lambda: self.restore("previous")),
                ("从项目交接队列读取", lambda: self.restore("queue")),
                ("从宿主场景读取", lambda: self.restore("embedded")),
            ],
        )
        self.embed_btn = button("写入场景", lambda: owner.safe(self.embed))
        owner.line(
            body,
            ("＋ 导入", self.add_input),
            ("＋ 快照", self.snapshot),
            ("USD / 引用更新", self.handoff),
            ("＋ 拍屏", lambda: self.output("Playblast")),
            ("＋ 渲染", lambda: self.output("Render")),
            self.restore_btn,
            self.embed_btn,
        )
        self.tree = W.QTreeWidget()
        self.tree.setHeaderLabels(
            ["步骤", "对象 / 媒体", "发布版本 / 帧段", "状态", "备注"]
        )
        self.tree.setAlternatingRowColors(True)
        self.tree.setSelectionMode(W.QAbstractItemView.ExtendedSelection)
        self.tree.setUniformRowHeights(True)
        for i, width in enumerate((194, 260, 146, 135)):
            self.tree.setColumnWidth(i, width)
        self.tree.itemChanged.connect(self.changed)
        self.tree.itemDoubleClicked.connect(lambda *_: owner.safe(self.configure))
        self.tree.itemSelectionChanged.connect(self.describe)
        body.addWidget(self.tree, 1)
        self.info = W.QLabel()
        self.info.setTextFormat(Qt.PlainText)
        self.info.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.info.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Preferred)
        body.addWidget(self.info)
        edit = self.menu(
            "编辑…",
            [
                ("重命名", lambda: self.text_edit("label", "步骤名称")),
                (
                    "设置分组",
                    lambda: self.text_edit("folder", "分组名称，留空移出分组"),
                ),
                ("步骤备注", lambda: self.text_edit("comment", "执行时优先使用此备注")),
                ("启用所选", lambda: self.edit("enabled", True)),
                ("停用所选", lambda: self.edit("enabled", False)),
                ("移除所选", self.remove),
            ],
        )
        self.live = self.menu(
            "导入宿主…",
            [
                ("导入当前场景", lambda: self.ingest(False)),
                ("引用到当前场景", lambda: self.ingest(True)),
            ],
        )
        owner.line(
            body,
            ("上移", lambda: self.edit("move", -1)),
            ("下移", lambda: self.edit("move", 1)),
            ("设置", self.configure),
            edit,
            self.live,
            ("查看产物", self.reveal),
            ("预检", self.plan),
            ("执行所选", lambda: self.execute(True)),
            ("执行全部", self.execute),
        )
        self.scenes.currentIndexChanged.connect(self.load)
        self.reload(active_file(self.dcc) or owner.files.currentData())

    def menu(self, name, commands):
        control = button(name, lambda: None)
        menu = W.QMenu(control)
        for text, action in commands:
            menu.addAction(text).triggered.connect(
                lambda checked=False, fn=action: self.owner.safe(fn)
            )
        control.setMenu(menu)
        return control

    def reload(self, preferred=None):
        path = preferred or self.scenes.currentData()
        self.scenes.blockSignals(True)
        try:
            self.scenes.clear()
            self.owner.list_works()
            for n in range(1, self.owner.files.count()):
                source = self.owner.files.itemData(n)
                self.scenes.addItem(Path(source).name, source)
        finally:
            self.scenes.blockSignals(False)
        self.select_scene(path)

    def select_scene(self, path):
        index = self.scenes.findData(str(Path(path).resolve())) if path else -1
        self.scenes.blockSignals(True)
        self.scenes.setCurrentIndex(max(0, index))
        self.scenes.blockSignals(False)
        self.load()

    def load(self, *_):
        path = self.scenes.currentData()
        self.body.setEnabled(False)
        self.model = None
        self.tree.clear()
        self.info.clear()
        self.origin.clear()
        self.owner.message.clear()
        if not path:
            self.owner.message.setText("先在「工作文件」登记场景")
            return
        self.owner.files.setCurrentIndex(self.owner.files.findData(path))
        try:
            self.model = SceneStates(
                ShotStates(self.owner.manager.project), path, self.dcc
            )
            self.fill()
            self.body.setEnabled(True)
        except Exception as exc:
            self.owner.message.setText(str(exc))

    def fill(self, selected=()):
        self.tree.blockSignals(True)
        try:
            self.tree.clear()
            self.origin.setText(self.model.origin)
            self.origin.setToolTip(str(self.model.file))
            self.embed_btn.setEnabled(self.model.active)
            self.live.setEnabled(self.model.active)
            sections = {
                kind: W.QTreeWidgetItem(self.tree, [name])
                for kind, name in ((True, "导入"), (False, "导出"))
            }
            folders = {}
            for i, row in enumerate(self.model.rows):
                kind = row["action"] == "Input"
                node = sections[kind]
                folder = row.get("folder")
                if folder:
                    if (kind, folder) not in folders:
                        folders[kind, folder] = W.QTreeWidgetItem(node, [folder])
                    node = folders[kind, folder]
                spec = row.get("media") or row.get("export") or {}
                policy = row.get("policy", "latest")
                name = "USD 导出" if row.get("export") else KINDS[row["action"]]
                if kind:
                    detail = {"latest": "跟随最新", "promoted": "跟随 Promote"}.get(
                        policy, f"锁定 v{policy}"
                    )
                    try:
                        _, n, _ = self.model.plan(row)
                        detail += f"  ·  v{n:03d}" if isinstance(policy, str) else ""
                    except (OSError, ValueError):
                        pass
                    target = (
                        Path(row["source"]).stem
                        + " · "
                        + row.get("element", "snapshot")
                    )
                else:
                    detail = spec.get("frames") or (
                        f"{spec['start']} – {spec['end']}"
                        if spec
                        else f"v{self.model.version:03d}"
                    )
                    target = (
                        spec.get("name") or spec.get("key") or self.model.scene.name
                    )
                item = W.QTreeWidgetItem(
                    node,
                    [
                        row.get("label") or name,
                        target,
                        detail,
                        self.model.status(row) if row["enabled"] else "停用",
                        row.get("comment", ""),
                    ],
                )
                item.setToolTip(0, name)
                item.setToolTip(1, row.get("output", row["source"]))
                item.setData(0, Qt.UserRole, i)
                item.setCheckState(0, Qt.Checked if row["enabled"] else Qt.Unchecked)
                if row["uid"] in selected:
                    item.setSelected(True)
            for node in (*sections.values(), *folders.values()):
                if node.childCount():
                    node.setFlags(
                        node.flags() | Qt.ItemIsAutoTristate | Qt.ItemIsUserCheckable
                    )
                node.setExpanded(True)
        finally:
            self.tree.blockSignals(False)
        self.describe()

    @staticmethod
    def indices(node):
        index = node.data(0, Qt.UserRole)
        if index is not None:
            return {index}
        return {
            i
            for n in range(node.childCount())
            for i in SceneStatesView.indices(node.child(n))
        }

    def selected(self):
        indices = {i for item in self.tree.selectedItems() for i in self.indices(item)}
        if not indices:
            raise ValueError("请选择步骤或分组")
        return sorted(indices)

    def one(self):
        indices = self.selected()
        if len(indices) != 1:
            raise ValueError("请选择一个步骤")
        return indices[0]

    def describe(self):
        if not self.model:
            return
        try:
            indices = self.selected()
        except ValueError:
            indices = []
        enabled = sum(bool(r["enabled"]) for r in self.model.rows)
        msg = f"已启用 {enabled} 项  ·  导入步骤先接收文件，载入场景请用「导入宿主」"
        if len(indices) == 1:
            row = self.model.rows[indices[0]]
            msg = row.get("output", row["source"])
            if row.get("ingested"):
                msg += "  ·  已载入 v%03d" % row["ingested"]["version"]
        self.info.setText(msg)
        self.info.setToolTip(msg)

    def changed(self, item, column):
        if column or not self.model:
            return
        # Defer the refresh until Qt finishes propagating a parent checkbox.
        if not getattr(self, "_pending", False):
            self._pending = True
            QtCore.QTimer.singleShot(0, self, self.sync_checks)

    def sync_checks(self):
        self._pending = False
        checks = {}
        it = W.QTreeWidgetItemIterator(self.tree)
        while it.value():
            item = it.value()
            index = item.data(0, Qt.UserRole)
            if index is not None:
                checks[index] = item.checkState(0) == Qt.Checked
            it += 1
        if self.model and any(
            self.model.rows[i]["enabled"] != v for i, v in checks.items()
        ):
            try:
                self.model.enable(checks)
                self.owner.message.clear()
            except Exception as exc:
                self.load()
                self.owner.message.setText(str(exc))
            else:
                self.fill([self.model.rows[i]["uid"] for i in self.current_indices()])

    def save(self):
        if not self.model:
            raise ValueError("请先选择工作版本")
        self.model.save()
        self.origin.setText(self.model.origin)
        self.owner.message.setText("已保存当前工作版的状态")

    def current_indices(self):
        return {i for item in self.tree.selectedItems() for i in self.indices(item)}

    def edit(self, operation, value=None):
        indices = self.selected()
        keep = [self.model.rows[i]["uid"] for i in indices]
        picked = self.tree.selectedItems()
        if (
            operation == "move"
            and len(picked) == 1
            and picked[0].parent() is not None
            and picked[0].childCount()
        ):
            operation = "move_folder"
        self.model.edit(indices, operation, value)
        self.fill(keep)
        self.owner.message.setText("已保存")

    def text_edit(self, key, prompt):
        row = self.model.rows[self.selected()[0]]
        value, ok = W.QInputDialog.getText(
            self, "编辑状态", prompt, W.QLineEdit.Normal, row.get(key, "")
        )
        if ok:
            self.edit(key, value)

    def remove(self):
        count = len(self.selected())
        if (
            W.QMessageBox.question(
                self, "移除步骤", f"从本版本移除 {count} 项？磁盘文件将保留。"
            )
            == W.QMessageBox.Yes
        ):
            self.edit("delete")

    def locate(self):
        if not self.model:
            raise ValueError("未选择工作版本")
        return self.owner.workspace.locate(self.model.work, self.model.version)

    def snapshot(self):
        self.model.queue(self.model.scene, "Publish")
        self.fill()

    def add_input(self):
        picks = list(self.model.products())
        if not picks:
            raise ValueError("当前任务尚无可接收的发布")
        names = [
            f"{Path(src).stem}  ·  {ext}  ·  v{n:03d}  ·  {path.name}"
            for src, n, ext, path in picks
        ]
        name, ok = W.QInputDialog.getItem(self, "添加导入", "发布版本", names, 0, False)
        if ok:
            self.model.add_input(picks[names.index(name)])
            self.fill()

    def configure(self):
        i = self.one()
        row = self.model.rows[i]
        if row["action"] in jobs.ACTIONS:
            self.output(row["action"], i)
        elif row["action"] == "Input":
            work, _, _ = self.model.resolve(row)
            options = {"跟随最新": "latest", "跟随 Promote": "promoted"}
            for pub in self.model.snapshots(work, row.get("element", "snapshot")):
                options[f"锁定 v{pub.version:03d}"] = pub.version
            values = list(options.values())
            current = row.get("policy", "latest")
            pos = values.index(current) if current in values else 0
            name, ok = W.QInputDialog.getItem(
                self, "接收版本", work.name, list(options), pos, False
            )
            if ok:
                self.edit("policy", options[name])
        elif row.get("export"):
            self.handoff()
        else:
            self.text_edit("comment", "发布说明")

    def output(self, action, index=None):
        source = self.model.scene
        report = jobs.inspect(
            self.model, source, runner=lambda *args: run_process(self, *args)
        )
        if Output(self.model, source, action, report, index, self).exec_():
            self.fill()

    def handoff(self):
        self.model.save()
        dialog = ScenePanel(self.model, self.model.scene, self)
        dialog.exec_()
        if dialog.new_file:
            self.reload(dialog.new_file)
            if self.model and self.model.document.original is None:
                self.model.restore()
        self.fill()

    def reveal(self):
        row = self.model.rows[self.one()]
        if not row.get("output"):
            raise ValueError("尚无产物")
        path = self.model.path(row["output"])
        if row["action"] in jobs.ACTIONS:
            self.owner.workspace.review(self.model.task, path)
        else:
            self.owner.open_folder(path.parent)

    def plan(self):
        Plan(self.model, None, self).exec_()

    def execute(self, selection=False):
        only = self.selected() if selection else None
        count = sum(
            row["enabled"]
            for i, row in enumerate(self.model.rows)
            if only is None or i in only
        )
        if not count:
            raise ValueError("没有启用的步骤")
        if (
            W.QMessageBox.question(
                self, "执行状态", f"执行 {self.model.scene.name} 的 {count} 项步骤？"
            )
            != W.QMessageBox.Yes
        ):
            return
        try:
            self.model.run(only, runner=lambda *args: run_process(self, *args))
            self.owner.message.setText("执行完成")
        finally:
            self.fill()

    def embed(self):
        self.model.embed()
        self.fill()
        self.owner.message.setText("已写入当前场景内存，请在宿主保存工程")

    def ingest(self, reference):
        path = self.model.ingest(self.one(), reference)
        self.fill()
        self.owner.message.setText("已载入 " + path.name)

    def restore(self, mode):
        if (
            self.model.rows
            and W.QMessageBox.question(
                self, "恢复状态", "替换当前版本的步骤？工作文件和产物将保留。"
            )
            != W.QMessageBox.Yes
        ):
            return
        self.model.restore(
            ShotStates(self.owner.manager.project) if mode == "queue" else None,
            embedded=mode == "embedded",
        )
        self.fill()
