"""Native Qt controls for saved-scene inspection, metadata checks and handoff."""

import json
import re
import time
from pathlib import Path

from tik_manager4.objects.scene_handoff import (
    USD,
    SceneHandoff,
    binding_options,
    build_plan,
    build_scene,
    input_status,
    received_inputs,
)
from tik_manager4.objects.shot_profile import check_spec, compare_spec, shot_spec
from tik_manager4.ui.Qt import QtCore, QtWidgets as W
from tik_manager4.ui.widgets.common import TikButton


def task_summary(task):
    spec = shot_spec(task)
    width = " × ".join(map(str, spec["resolution"] or [])) or "未指定分辨率"
    return (
        f"{spec['start_frame']} – {spec['end_frame']}    ·    "
        f"{spec['fps']} fps    ·    "
        f"{width}    ·    前后预留 {spec['pre_handle']} / {spec['post_handle']}"
    )


class ShotSettings(W.QDialog):
    """Edit only Tik metadata overrides, never external scenes."""

    def __init__(self, task, parent=None):
        super().__init__(parent)
        self.task = task
        self.setWindowTitle(f"{task.name} · 镜头参数")
        self.setMinimumWidth(450)
        self.form = W.QFormLayout(self)
        self.form.addRow(W.QLabel("保存到镜头记录，工程文件不变。"))
        self.fields = {}
        values = shot_spec(task)
        values["width"], values["height"] = values["resolution"] or [None, None]
        for key, label in (
            ("start_frame", "起始帧"),
            ("end_frame", "结束帧"),
            ("fps", "帧率"),
            ("width", "宽度"),
            ("height", "高度"),
            ("pre_handle", "前预留"),
            ("post_handle", "后预留"),
        ):
            edit = W.QLineEdit(str(values[key]) if values[key] is not None else "")
            self.form.addRow(label, edit)
            self.fields[key] = edit
        self.initial = values
        self.info = W.QLabel()
        self.info.setWordWrap(True)
        self.form.addRow(self.info)
        button = TikButton(text="保存镜头参数")
        button.clicked.connect(self.commit)
        self.form.addRow(button)

    def commit(self):
        try:
            if self.task.is_modified():
                raise ValueError("镜头记录已变更，请刷新后重试")
            values = {
                k: (float(w.text()) if k == "fps" else int(w.text()))
                for k, w in self.fields.items()
            }
            values["resolution"] = [values.pop("width"), values.pop("height")]
            check_spec(values)
            overrides = dict(self.task.get_property("metadata_overrides") or {})
            overrides.update(
                {k: v for k, v in values.items() if self.initial.get(k) != v}
            )
            code, message = self.task.edit(metadata_overrides=overrides)
            if code != 1:
                raise RuntimeError(message)
        except Exception as exc:
            self.info.setText(str(exc))
            return
        self.accept()


class SceneBuilder(W.QDialog):
    """Preview and create one new Tik work in an isolated Blender or Houdini process."""

    def __init__(self, manager, task, category, parent=None):
        super().__init__(parent)
        self.manager, self.task, self.target = manager, task, None
        self.setWindowTitle(f"{task.name} · 按镜头新建场景")
        self.resize(750, 520)
        layout = W.QVBoxLayout(self)
        layout.addWidget(W.QLabel(task_summary(task)))
        form = W.QFormLayout()
        self.category, self.host = W.QComboBox(), W.QComboBox()
        self.category.addItems(list(task.categories))
        self.category.setCurrentText(category)
        self.host.addItem("Blender · .blend", ".blend")
        self.host.addItem("Houdini · .hip", ".hip")
        self.host.addItem("Houdini Indie · .hiplc", ".hiplc")
        self.host.setCurrentIndex(1 if category == "Fx" else 0)
        self.label = W.QLineEdit("Main")
        form.addRow("工种", self.category)
        form.addRow("软件", self.host)
        form.addRow("工作名", self.label)
        layout.addLayout(form)
        layout.addWidget(W.QLabel("接收文件或镜头组装（可选）"))
        self.items = W.QListWidget()
        self.items.setMinimumHeight(95)
        layout.addWidget(self.items, 1)
        self.summary = W.QPlainTextEdit()
        self.summary.setReadOnly(True)
        self.summary.setMinimumHeight(145)
        layout.addWidget(self.summary)
        self.create = TikButton(text="建立并验证第一版")
        self.create.setAutoDefault(False)
        layout.addWidget(self.create)
        self.category.currentIndexChanged.connect(self.populate)
        self.host.currentIndexChanged.connect(self.populate)
        self.items.itemChanged.connect(self.preview)
        self.label.textChanged.connect(self.preview)
        self.create.clicked.connect(self.submit)
        self.populate()

    def populate(self, *_):
        self.items.blockSignals(True)
        self.items.clear()
        accepted = USD | ({".abc"} if self.host.currentData() == ".blend" else set())
        for row, path in received_inputs(
            self.manager, self.task, self.category.currentText()
        ):
            if path.suffix.lower() not in accepted:
                continue
            status = input_status(self.manager, self.task, row)
            title = (
                f"组装 v{row['version']:03d} · {path.name}"
                if row["action"] == "Assembly"
                else path.name
            )
            entry = W.QListWidgetItem(title + "    ·    " + status)
            entry.setData(QtCore.Qt.UserRole, str(path))
            entry.setToolTip(str(path))
            entry.setCheckState(QtCore.Qt.Unchecked)
            if status != "已完成":
                entry.setFlags(entry.flags() & ~QtCore.Qt.ItemIsEnabled)
            self.items.addItem(entry)
        self.items.blockSignals(False)
        self.preview()

    def arguments(self):
        inputs = [
            Path(self.items.item(i).data(QtCore.Qt.UserRole))
            for i in range(self.items.count())
            if self.items.item(i).checkState() == QtCore.Qt.Checked
        ]
        return (
            self.manager,
            self.task,
            self.category.currentText(),
            self.label.text(),
            self.host.currentData(),
            inputs,
        )

    def preview(self, *_):
        try:
            path, spec, sources = build_plan(*self.arguments(), verify=False)
            a, b = (
                spec["start_frame"] - spec["pre_handle"],
                spec["end_frame"] + spec["post_handle"],
            )
            detail = (
                "每份输入一个集合，单相机自动启用。"
                if path.suffix == ".blend"
                else f"USD 子层 → 渲染设置 → /stage/OUT_{self.task.name}"
            )
            self.summary.setPlainText(
                f"{path}\nF{a}–{b}（含预留）    ·    {len(sources)} 份输入\n{detail}"
            )
            self.create.setEnabled(True)
        except Exception as exc:
            self.summary.setPlainText(str(exc))
            self.create.setEnabled(False)

    def submit(self):
        try:
            self.target, _ = build_scene(
                *self.arguments(), runner=lambda *args: run_process(self, *args)
            )
        except Exception as exc:
            self.summary.setPlainText(str(exc))
            return
        self.accept()


class ScenePanel(W.QDialog):
    def __init__(self, manager, path, parent=None):
        super().__init__(parent)
        self.scene = SceneHandoff(manager, path, self.run_host)
        self.new_file = None
        self.queued = False
        self.export_index = next(
            (
                i
                for i, row in enumerate(manager.rows)
                if row.get("export") and manager.path(row["source"]) == self.scene.path
            ),
            None,
        )
        self.setWindowTitle("场景检查与更新 · " + self.scene.path.name)
        self.resize(900, 620)
        layout = W.QVBoxLayout(self)
        layout.addWidget(W.QLabel(task_summary(self.scene.task)))
        self.checks = W.QTableWidget(0, 4)
        self.checks.setHorizontalHeaderLabels(
            ["镜头参数", "Tik 设定", "工程实际值", "结果"]
        )
        self.checks.setEditTriggers(W.QAbstractItemView.NoEditTriggers)
        self.checks.horizontalHeader().setSectionResizeMode(W.QHeaderView.Stretch)
        self.checks.setMaximumHeight(155)
        layout.addWidget(self.checks)
        self.details = W.QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setPlaceholderText("仅读取已保存版本。请使用可信工程。")
        layout.addWidget(self.details)
        form = W.QFormLayout()
        self.exports, self.first, self.last = (
            W.QComboBox(),
            W.QLineEdit(),
            W.QLineEdit(),
        )
        self.exports.setSizeAdjustPolicy(
            W.QComboBox.AdjustToMinimumContentsLengthWithIcon
        )
        self.exports.setMinimumWidth(250)
        self.first.setMaximumWidth(70)
        self.last.setMaximumWidth(70)
        self.queue_button = TikButton(
            text="加入 USD 导出队列" if self.export_index is None else "保存导出设置"
        )
        self.queue_button.setEnabled(False)
        self.queue_button.clicked.connect(self.queue_export)
        row = W.QHBoxLayout()
        for w in (
            self.exports,
            W.QLabel("起止帧"),
            self.first,
            self.last,
            self.queue_button,
        ):
            row.addWidget(w)
        form.addRow("导出相机、几何集合或 Solaris 节点", row)
        self.sources, self.bindings = W.QComboBox(), W.QComboBox()
        form.addRow("已接收的同镜头、同工种文件", self.sources)
        form.addRow("写入位置", self.bindings)
        layout.addLayout(form)
        self.status = W.QLabel("准备就绪")
        self.status.setWordWrap(True)
        self.status.setTextFormat(QtCore.Qt.PlainText)
        layout.addWidget(self.status)
        self.inspect_button = TikButton(text="检查已保存场景")
        self.inspect_button.clicked.connect(self.inspect)
        self.apply_button = TikButton(text="更新引用并另存下一版")
        self.apply_button.clicked.connect(self.apply)
        self.apply_button.setEnabled(False)
        self.sources.currentIndexChanged.connect(self.binding_list)
        self.bindings.currentIndexChanged.connect(self.describe)
        bar = W.QHBoxLayout()
        bar.addWidget(self.inspect_button)
        bar.addWidget(self.apply_button)
        layout.addLayout(bar)

    def queue_export(self):
        try:
            if self.exports.currentIndex() < 0:
                raise ValueError("请先选择要导出的对象")
            kind, key = self.exports.currentData()
            spec = dict(
                kind=kind,
                key=key,
                start=int(self.first.text()),
                end=int(self.last.text()),
            )
            manager = self.scene.manager
            if self.export_index is None:
                manager.queue(self.scene.path, "Publish", export=spec)
                self.export_index = len(manager.rows) - 1
            else:
                manager.check()
                manager.validate_export(spec)
                row = manager.rows[self.export_index]
                if row.get("output"):
                    row.setdefault("published_export", row["export"].copy())
                row["export"] = spec
                manager.save()
            self.queued = True
            self.queue_button.setEnabled(False)
            self.status.setText(f"{key} 已加入队列")
        except Exception as exc:
            self.status.setText(str(exc))

    def run_host(self, command, env, timeout, log):
        return run_process(self, command, env, timeout, log)

    def inspect(self):
        self.apply_button.setEnabled(False)
        self.queue_button.setEnabled(False)
        self.exports.clear()
        self.sources.clear()
        self.bindings.clear()
        self.checks.setRowCount(0)
        self.details.clear()
        try:
            report = self.scene.inspect()
            self.show_report(report)
            titles = {"camera": "相机", "collection": "集合", "lop": "Solaris"}
            for kind, key in report["exports"]:
                self.exports.addItem(titles[kind] + " · " + key, [kind, key])
                if key == report.get("camera") or key.split("/")[-1].startswith("OUT_"):
                    self.exports.setCurrentIndex(self.exports.count() - 1)
            self.first.setText(str(int(report["range"][0])))
            self.last.setText(str(int(report["range"][1])))
            if self.export_index is not None:
                previous = self.scene.manager.rows[self.export_index]["export"]
                index = next(
                    (
                        i
                        for i in range(self.exports.count())
                        if self.exports.itemData(i)
                        == [previous["kind"], previous["key"]]
                    ),
                    -1,
                )
                self.exports.setCurrentIndex(index)
                self.first.setText(str(previous["start"]))
                self.last.setText(str(previous["end"]))
                if index == -1:
                    self.exports.setPlaceholderText("原导出对象已缺失，请重新选择")
            self.queue_button.setEnabled(bool(report["exports"]) and not self.queued)
            for row, source in self.scene.inputs():
                state = input_status(self.scene.manager, self.scene.task, row)
                suffix = "" if state == "已完成" else "  ·  " + state
                name = (
                    f"组装 v{row['version']:03d} · {source.name}"
                    if row["action"] == "Assembly"
                    else source.name
                )
                self.sources.addItem(name + suffix, (row, str(source)))
            if not self.sources.count():
                self.status.setText("此工种暂无接收文件")
            else:
                self.binding_list()
        except Exception as exc:
            self.details.setPlainText(str(exc))
            self.status.setText("检查失败，工程未改动")

    def show_report(self, report):
        self.checks.setRowCount(3)
        for i, values in enumerate(compare_spec(shot_spec(self.scene.task), report)):
            for j, value in enumerate(values):
                self.checks.setItem(
                    i, j, W.QTableWidgetItem("—" if value is None else str(value))
                )
        lines = []
        if "objects" in report:
            lines.append(
                f"相机 {report['camera']}   ·   {report['objects']} 个物体   ·   "
                f"分辨率比例 {report['percentage']}%"
            )
        if "prims" in report:
            lines.append(str(report["prims"]))
        lines.extend(["缺失  " + v for v in report["missing"]])
        lines.extend([r["key"] + "  →  " + r["path"] for r in report["refs"]])
        lines.extend(
            [
                "依赖  " + v
                for v in report["dependencies"]
                if not any(r["path"] == v for r in report["refs"])
            ]
        )
        self.details.setPlainText("\n".join(lines) or "无可识别的文件引用")

    def binding_list(self, *args):
        self.bindings.clear()
        data = self.sources.currentData()
        if not data or not self.scene.report:
            return
        options = binding_options(self.scene.path, Path(data[1]), self.scene.report)
        self.bindings.addItem("请选择要更新的引用或新建输入…", None)
        for name, spec in options:
            self.bindings.addItem(name, spec)
        self.describe()

    def describe(self, *args):
        binding = self.bindings.currentData()
        data = self.sources.currentData()
        self.apply_button.setEnabled(False)
        if (
            data
            and input_status(self.scene.manager, self.scene.task, data[0]) != "已完成"
        ):
            self.status.setText("文件或版本有变化，请先在队列更新接收步骤。")
            return
        if not data or not binding:
            self.status.setText("选择写入位置查看变更")
            return
        old = binding.get("old")
        if (old and Path(old).resolve() == Path(data[1]).resolve()) or (
            not old
            and any(
                Path(ref["path"]).resolve() == Path(data[1]).resolve()
                for ref in self.scene.report["refs"]
            )
        ):
            self.status.setText("场景已引用此版本")
            return
        self.status.setText(
            f"{old or '新增'}  →  {data[1]}\n将另存 {self.scene.next_path().name}"
        )
        self.apply_button.setEnabled(True)

    def apply(self):
        if not self.apply_button.isEnabled():
            return
        try:
            row = self.sources.currentData()[0]
            self.new_file, result = self.scene.apply(row, self.bindings.currentData())
            self.show_report(result)
            self.status.setText("已验证并登记 " + str(self.new_file))
            for widget in (
                self.sources,
                self.bindings,
                self.apply_button,
                self.inspect_button,
                self.queue_button,
            ):
                widget.setEnabled(False)
        except Exception as exc:
            self.details.setPlainText(str(exc))
            self.status.setText("更新未完成，请查看详情")


def run_process(parent, command, env, timeout, log):
    proc = QtCore.QProcess()
    proc.setWorkingDirectory(str(log.parent))
    config = QtCore.QProcessEnvironment()
    for k, value in env.items():
        config.insert(k, value)
    proc.setProcessEnvironment(config)
    proc.setProcessChannelMode(QtCore.QProcess.MergedChannels)
    proc.setStandardOutputFile(str(log))
    tool = Path(command[0]).stem
    label = {
        "ffmpeg": "正在编码 MP4",
        "ffprobe": "正在验证 MP4",
        "husk": "正在本机渲染 Karma",
    }.get(tool.lower(), f"{tool} · 正在读取工程")
    request = {}
    if timeout is None and env.get("TIK_SHOT_REQUEST"):
        request = json.loads(Path(env["TIK_SHOT_REQUEST"]).read_text(encoding="utf-8"))
    camera_job = bool(request.get("media"))
    if camera_job:
        from tik_manager4.ui.dialog.shot_progress import OutputProgress

        progress = OutputProgress(request, parent)
    else:
        progress = W.QProgressDialog(label + "…", "取消", 0, 0, parent)
        progress.setAutoClose(False)
        progress.setAutoReset(False)
        progress.setMinimumWidth(360)
        progress.setWindowTitle("Tik Manager")
        progress.setMinimumDuration(0)
    progress.setWindowModality(QtCore.Qt.ApplicationModal)
    progress.show()
    start = last_poll = time.monotonic()
    offset = 0
    try:
        proc.start(command[0], command[1:])
        if not proc.waitForStarted(10000):
            raise RuntimeError(proc.errorString())
        while proc.state() != QtCore.QProcess.NotRunning:
            proc.waitForFinished(60)
            W.QApplication.processEvents()
            now = time.monotonic()
            cancelled = progress.cancelled if camera_job else progress.wasCanceled()
            if cancelled or (timeout is not None and now - start > timeout):
                proc.kill()
                proc.waitForFinished(5000)
                raise RuntimeError("已取消或超时，本步骤未登记新版本")
            if camera_job and now - last_poll > 0.12:
                last_poll = now
                try:
                    with log.open("rb") as stream:
                        stream.seek(offset)
                        data = stream.read()
                        offset += data.rfind(b"\n") + 1
                except OSError:
                    continue
                events = re.findall(
                    rb"TIK_(FRAME|DONE) (\d+) (\d+) (-?\d+)[\r\n]", data
                )
                if events:
                    kind, i, total, frame = events[-1]
                    progress.update_frame(
                        int(i), int(total), int(frame), kind == b"DONE"
                    )
        return proc.exitCode()
    finally:
        if proc.state() != QtCore.QProcess.NotRunning:
            proc.kill()
            proc.waitForFinished(5000)
        if camera_job:
            progress.shutdown()
        else:
            progress.close()
        progress.deleteLater()
