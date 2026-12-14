"""Local render and camera playblast steps in the native State Manager."""

from tik_manager4.objects import shot_outputs as jobs
from tik_manager4.objects.shot_profile import shot_spec
from tik_manager4.ui.dialog.shot_options import button
from tik_manager4.ui.Qt import QtCore, QtWidgets as W


def line(*items):
    layout = W.QHBoxLayout()
    for item in items:
        layout.addWidget(W.QLabel(item) if isinstance(item, str) else item)
    return layout


def spin(minimum, value):
    pick = W.QSpinBox()
    pick.setButtonSymbols(W.QAbstractSpinBox.NoButtons)
    pick.setRange(minimum, 65536)
    pick.setValue(value)
    return pick


class Output(W.QDialog):
    """Pick a saved camera/layer without running anything in the user's open scene."""

    def __init__(self, manager, source, action, report, index=None, parent=None):
        super().__init__(parent)
        self.manager, self.source, self.action, self.index = (
            manager,
            source,
            action,
            index,
        )
        self.host = jobs.host_for(source)
        self.work, _, _ = manager.resolve({"source": str(source)})
        task = self.work.parent_task
        shot = shot_spec(task)
        self.options = report["output"]
        self.fps = report["fps"]
        row = manager.rows[index] if index is not None else {}
        saved = row.get("media", {})
        play = action == "Playblast"
        blender = self.host == "blender"
        mode = "视口拍屏" if play else "本地渲染"
        self.setWindowTitle(f"{task.name}  ·  {mode}")
        self.setMinimumWidth(590)
        layout = W.QVBoxLayout(self)
        header = W.QLabel(f"{source.name}    ·    {self.fps:g} fps")
        header.setTextFormat(QtCore.Qt.PlainText)
        header.setToolTip(str(source))
        layout.addWidget(header)

        form = W.QFormLayout()
        form.setFieldGrowthPolicy(W.QFormLayout.AllNonFixedFieldsGrow)
        layout.addLayout(form)
        self.label = W.QLineEdit(saved.get("name", "Viewport" if play else "Beauty"))
        self.label.setMaxLength(48)
        self.layer, self.camera = W.QComboBox(), W.QComboBox()
        self.layer.setSizeAdjustPolicy(
            W.QComboBox.AdjustToMinimumContentsLengthWithIcon
        )
        self.camera.setSizeAdjustPolicy(
            W.QComboBox.AdjustToMinimumContentsLengthWithIcon
        )
        if blender:
            for name, enabled in self.options["layers"]:
                self.layer.addItem(
                    name + ("" if enabled else "  ·  工程中已关闭"), name
                )
            active = next(
                (name for name, enabled in self.options["layers"] if enabled),
                self.layer.currentData(),
            )
            self.layer.setCurrentIndex(self.layer.findData(saved.get("layer", active)))
            if not play and index is None and self.layer.count() > 1:
                layers = self.options["layers"]
                self.layer.insertSeparator(self.layer.count())
                enabled = [name for name, use in layers if use]
                if enabled:
                    self.layer.addItem(
                        f"全部已启用层  ·  分为 {len(enabled)} 步", enabled
                    )
                self.layer.addItem(
                    f"所有视图层（含关闭层）  ·  分为 {len(layers)} 步",
                    [n for n, _ in layers],
                )
        else:
            for path, cameras in self.options["sources"].items():
                if cameras and (path != "/obj" or play):
                    self.layer.addItem(path, path)
            if saved:
                self.layer.setCurrentIndex(self.layer.findData(saved["node"]))
            self.layer.setToolTip("\n".join(self.options.get("issues", [])))
            self.layer.currentIndexChanged.connect(self.cameras)
        self.cameras()
        selected = saved.get("camera", report.get("camera"))
        if selected and (saved or self.camera.findText(selected) >= 0):
            self.camera.setCurrentIndex(self.camera.findText(selected))
        form.addRow("输出名", self.label)
        form.addRow("视图层" if blender else "场景输出", self.layer)
        form.addRow("相机", self.camera)

        self.engine, self.format = W.QComboBox(), W.QComboBox()
        for key, title in jobs.ENGINES[self.host, action].items():
            if key == "scene":
                title += "  ·  " + self.options["engine"]
            self.engine.addItem(title, key)
        for key in jobs.formats(self.host, action):
            self.format.addItem(jobs.FORMATS[key], key)
        if saved:
            self.engine.setCurrentIndex(self.engine.findData(saved["engine"]))
            self.format.setCurrentIndex(self.format.findData(saved["format"]))
        form.addRow("着色" if play else "引擎", line(self.engine, "格式", self.format))
        self.samples = spin(0, saved.get("samples", 0))
        self.samples.setSpecialValueText("沿用工程" if blender else "Karma 默认")
        if not play:
            form.addRow("像素采样", self.samples)
        self.passes = {}
        if blender and not play:
            self.light_group = W.QGroupBox("追加灯光通道")
            checks = W.QGridLayout(self.light_group)
            for i, (key, title) in enumerate(jobs.LIGHT_PASSES.items()):
                check = W.QCheckBox(title)
                check.setChecked(key in saved.get("passes", []))
                self.passes[key] = check
                checks.addWidget(check, i // 3, i % 3)
            form.addRow(self.light_group)
        self.sizes = report["resolution"] or shot["resolution"] or [1920, 1080]
        width, height = saved.get("size", self.sizes)
        self.width_input, self.height_input = spin(4, width), spin(4, height)
        form.addRow(
            "尺寸",
            line(
                self.width_input,
                "×",
                self.height_input,
                button("原尺寸", lambda: self.scale(1)),
                button("80%", lambda: self.scale(0.8)),
                button("50%", lambda: self.scale(0.5)),
            ),
        )
        start, end = map(int, report["range"])
        first = start if shot["start_frame"] is None else int(shot["start_frame"])
        last = end if shot["end_frame"] is None else int(shot["end_frame"])
        head, tail = (
            first - (shot["pre_handle"] or 0),
            last + (shot["post_handle"] or 0),
        )
        current = str(self.options["current"])
        self.range = W.QLineEdit(
            saved.get("frames", f"{first}-{last}" if play else current)
        )
        self.range.setToolTip("例如 59-99、59-99x4,84 或 84")
        spans = W.QComboBox()
        spans.addItem("套用帧段…", "")
        for label, expr in (
            ("工程当前帧", current),
            ("工程范围", f"{start}-{end}"),
            ("镜头范围", f"{first}-{last}"),
            ("含预留", f"{head}-{tail}"),
        ):
            spans.addItem(f"{label}   {expr}", expr)

        def apply_span(index):
            if index > 0:
                self.range.setText(spans.itemData(index))
                spans.setCurrentIndex(0)

        spans.activated.connect(apply_span)
        form.addRow("出图帧", line(self.range, spans))
        self.stamp = W.QCheckBox("烧录镜头、版本和帧号")
        self.stamp.setChecked(saved.get("stamp", True))
        self.audio = W.QCheckBox("混入场景声音")
        self.audio.setChecked(saved.get("audio", False))
        if play:
            if blender:
                if not self.options["audio"]:
                    self.audio.setText("未检测到声音条")
                form.addRow("MP4", line(self.stamp, self.audio))
            else:
                form.addRow("MP4", self.stamp)
        self.comment = W.QLineEdit(row.get("comment", ""))
        self.comment.setPlaceholderText("可选，写入版本清单")
        form.addRow("备注", self.comment)
        self.another = W.QCheckBox("强制另出一版")
        if index is not None:
            form.addRow(self.another)
        self.info = W.QLabel()
        self.info.setTextFormat(QtCore.Qt.PlainText)
        self.info.setWordWrap(True)
        self.info.setMinimumHeight(60)
        self.info.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        layout.addWidget(self.info)
        self.save = button("添加到队列" if index is None else "保存步骤", self.commit)
        buttons = W.QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(button("取消", self.reject))
        buttons.addWidget(self.save)
        layout.addLayout(buttons)
        for pick in (self.camera, self.layer, self.engine, self.format):
            pick.currentIndexChanged.connect(self.update_preview)
        for field in (self.range, self.label):
            field.textChanged.connect(self.update_preview)
        for spin_box in (self.width_input, self.height_input, self.samples):
            spin_box.valueChanged.connect(self.update_preview)
        for check in (self.audio, self.stamp, self.another, *self.passes.values()):
            check.toggled.connect(self.update_preview)
        self.update_preview()

    def cameras(self, *_):
        selected = self.camera.currentText()
        self.camera.clear()
        if self.host == "blender":
            self.camera.addItems(self.options["cameras"])
        else:
            self.camera.addItems(
                self.options["sources"].get(self.layer.currentData(), [])
            )
        if selected:
            self.camera.setCurrentText(selected)

    def scale(self, factor):
        for field, size in zip((self.width_input, self.height_input), self.sizes):
            value = round(size * factor)
            if self.format.currentData() == "mp4":
                value += value % 2
            field.setValue(value)

    def settings(self):
        values = dict(
            name=self.label.text().strip(),
            camera=self.camera.currentText(),
            frames=self.range.text().strip(),
            fps=self.fps,
            format=self.format.currentData(),
            engine=self.engine.currentData(),
            size=[self.width_input.value(), self.height_input.value()],
            samples=self.samples.value() if self.samples.isEnabled() else 0,
            stamp=self.stamp.isEnabled() and self.stamp.isChecked(),
            audio=self.audio.isEnabled() and self.audio.isChecked(),
        )
        values["layer" if self.host == "blender" else "node"] = self.layer.currentData()
        extra = [
            key
            for key, check in self.passes.items()
            if check.isEnabled() and check.isChecked()
        ]
        if extra:
            values["passes"] = extra
        return values

    def update_preview(self, *_):
        engine = self.engine.currentData()
        self.samples.setEnabled(
            engine in ("cycles", "karma")
            or (engine == "scene" and self.options.get("engine") == "CYCLES")
        )
        if self.passes:
            enabled = self.format.currentData() == "multi" and self.samples.isEnabled()
            self.light_group.setVisible(enabled)
            self.light_group.setEnabled(enabled)
        mp4 = self.format.currentData() == "mp4"
        self.stamp.setEnabled(mp4)
        self.audio.setEnabled(bool(mp4 and self.options.get("audio")))
        self.save.setEnabled(False)
        try:
            if not self.layer.currentData() or not self.camera.currentText():
                raise ValueError(
                    "请选择可用的视图层或场景输出及相机。"
                    "Karma 需要含相机的 Solaris 输出。"
                )
            steps = jobs.layer_steps(self.settings())
            spec = steps[0]
            numbers = jobs.validate(self.source, self.action, spec)
            row = dict(action=self.action, media=spec)
            parent = jobs.base_path(self.manager, self.work, row)
            folder = jobs.next_folder(parent)
            relative = folder.relative_to(self.manager.root).as_posix()
            text = f"{len(numbers)} 帧  ·  {relative}"
            if isinstance(self.layer.currentData(), list):
                text = (
                    f"{len(steps)} 层 × {len(numbers)} 帧  ·  分别加入队列\n"
                    + "   /   ".join(
                        f"{item['name']} → {item['layer']}" for item in steps
                    )
                )
            if self.index is not None and not self.another.isChecked():
                old = self.manager.rows[self.index]
                if spec == old["media"] and self.manager.status(old) == "已完成":
                    text = f"复用  ·  {old['output']}"
            self.info.setText(text)
            self.save.setEnabled(True)
        except (OSError, ValueError) as error:
            self.info.setText(str(error))

    def commit(self):
        try:
            self.count = len(jobs.layer_steps(self.settings()))
            self.index = jobs.queue(
                self.manager,
                self.source,
                self.action,
                self.settings(),
                self.comment.text(),
                self.index,
                self.another.isChecked(),
            )
        except Exception as error:
            self.info.setText(str(error))
            return
        self.accept()
