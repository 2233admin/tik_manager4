"""Version-aware shot media browser. Decodes existing media, never submits renders."""

import json
from pathlib import Path
import re
import shutil
from uuid import uuid4

from tik_manager4.objects.shot_profile import frames, shot_spec
from tik_manager4.ui.Qt import QtCore, QtGui, QtWidgets as W
from tik_manager4.ui.widgets.common import TikButton

MOVIES = {".mov", ".mp4", ".mkv", ".webm", ".avi", ".m4v"}
STILLS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp", ".exr", ".dpx"}
SEQUENCE = re.compile(r"^(.*?[_.\-])(\d{3,8})$")


def collect(manager, task):
    """Enumerate ordinary files and group frame sequences without grouping v001 versions."""
    singles, groups = [], {}
    visited = set()
    for role in ("Review", "Render"):
        folder = manager.folder(task, role)
        if not folder.is_dir():
            continue
        for path in sorted(folder.rglob("*")):
            ext = path.suffix.lower()
            if ext not in MOVIES | STILLS or not path.is_file():
                continue
            try:
                real = manager.path(path)
            except ValueError:
                continue
            if real in visited:
                continue
            visited.add(real)
            match = SEQUENCE.fullmatch(path.stem)
            if ext in STILLS and match:
                group = path.with_name(match[1] + "#" * len(match[2]) + ext)
                groups.setdefault((role, folder, group), {})[int(match[2])] = real
            else:
                singles.append((role, path.relative_to(folder).as_posix(), real))
    for (role, folder, group), sequence in groups.items():
        if len(sequence) == 1:
            path = next(iter(sequence.values()))
            singles.append((role, path.name, path))
        else:
            name = f"{group.relative_to(folder).as_posix()}  [{min(sequence)}–{max(sequence)}]"
            singles.append((role, name, sequence))
    return sorted(singles, key=lambda item: (item[0], item[1].casefold()))


class Reference:
    """Per-shot alignment of a source movie, indexed from frame one."""

    def __init__(self, manager, task, first):
        self.manager, self.first = manager, first
        self.file = Path(manager.project.database_path) / "shot_media" / f"{int(task.id)}.json"
        self.original = self.file.read_bytes() if self.file.is_file() else None
        self.data = json.loads(self.original) if self.original else {}
        self.path = None
        if self.data:
            candidate = Path(self.data["movie"])
            if candidate.suffix.lower() not in MOVIES or type(self.data["offset"]) is not int:
                raise ValueError("原片对齐设置无效")
            self.path = candidate if candidate.is_absolute() else manager.path(candidate)

    def frame(self, number):
        return number + self.data.get("offset", 1 - self.first)

    def save(self, path=None, source_frame=1, partner=""):
        self.manager.check_project()
        if (self.file.read_bytes() if self.file.exists() else None) != self.original:
            raise RuntimeError("原片设置已被修改，请重新打开媒体对照")
        data = {}
        if path:
            path = Path(path).resolve(strict=True)
            if not path.is_file() or path.suffix.lower() not in MOVIES:
                raise ValueError("请选择视频文件")
            if type(source_frame) is not int or source_frame < 1:
                raise ValueError("原片帧号从 1 开始")
            movie = path.relative_to(self.manager.root) if path.is_relative_to(self.manager.root) else path
            data = dict(movie=movie.as_posix(), offset=source_frame - self.first, partner=partner)
        payload = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
        self.file.parent.mkdir(exist_ok=True)
        tmp = self.file.with_suffix("." + uuid4().hex + ".tmp")
        try:
            tmp.write_bytes(payload)
            tmp.replace(self.file)
        finally:
            tmp.unlink(missing_ok=True)
        self.data, self.path, self.original = data, path, payload


class Alignment(W.QDialog):
    def __init__(self, reference, items, parent):
        super().__init__(parent)
        self.setWindowTitle("原片对齐")
        self.reference = reference
        self.setMinimumWidth(590)
        form = W.QFormLayout(self)
        row = W.QHBoxLayout()
        self.path = W.QLineEdit(str(reference.path or ""))
        browse = TikButton(text="选择视频…")
        browse.clicked.connect(self.browse)
        row.addWidget(self.path, 1)
        row.addWidget(browse)
        form.addRow("原片文件", row)
        self.start = W.QSpinBox()
        self.start.setRange(1, 99999999)
        self.start.setValue(reference.frame(reference.first))
        form.addRow(f"工程帧 {reference.first} 对应原片帧", self.start)
        self.partner = W.QComboBox()
        self.partner.setSizeAdjustPolicy(W.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.partner.addItem("自动选择", "")
        for role, name, _ in items:
            label = f"{role} / {name}"
            self.partner.addItem(label, label)
        self.partner.setCurrentIndex(max(0, self.partner.findData(reference.data.get("partner", ""))))
        form.addRow("默认对照", self.partner)
        self.note = W.QLabel(
            "原片第一帧记为 1。请使用与镜头同帧率的恒定帧率视频。仅将路径、帧差和对照选择写入项目。"
        )
        self.note.setWordWrap(True)
        self.note.setTextFormat(QtCore.Qt.PlainText)
        form.addRow(self.note)
        buttons = W.QHBoxLayout()
        clear = TikButton(text="解除关联")
        clear.setEnabled(reference.path is not None)
        clear.setAutoDefault(False)
        clear.clicked.connect(lambda: self.commit(clear=True))
        save = TikButton(text="保存对齐")
        save.clicked.connect(lambda: self.commit())
        buttons.addWidget(clear)
        buttons.addWidget(save)
        form.addRow(buttons)

    def browse(self):
        path = W.QFileDialog.getOpenFileName(
            self,
            "选择同帧率原片",
            self.path.text(),
            "视频 (" + " ".join("*" + ext for ext in sorted(MOVIES)) + ")",
        )[0]
        if path:
            self.path.setText(path)

    def commit(self, clear=False):
        try:
            if clear:
                self.reference.save()
            else:
                if not self.path.text().strip():
                    raise ValueError("请选择原片文件")
                self.reference.save(
                    Path(self.path.text().strip()), self.start.value(), self.partner.currentData()
                )
        except Exception as exc:
            self.note.setText(str(exc))
            return
        self.accept()


class MediaView(W.QWidget):
    def __init__(self, items, first, fps, parent):
        super().__init__(parent)
        self.first, self.fps = first, fps
        self.choice = W.QComboBox()
        self.choice.setSizeAdjustPolicy(W.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.items = items
        self.reference = parent.reference
        self.image = W.QLabel("无媒体")
        self.image.setAlignment(QtCore.Qt.AlignCenter)
        self.image.setMinimumSize(230, 160)
        self.image.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Ignored)
        self.info = W.QLabel()
        self.info.setTextFormat(QtCore.Qt.PlainText)
        self.info.setWordWrap(True)
        box = W.QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        for widget in (self.choice, self.image, self.info):
            box.addWidget(widget, 1 if widget is self.image else 0)
        bar = W.QHBoxLayout()
        for label, function in (("系统播放器", self.play), ("复制路径", self.copy)):
            button = TikButton(text=label)
            button.clicked.connect(function)
            bar.addWidget(button)
        box.addLayout(bar)
        self.proc = None
        self.frame = first
        self.pixmap = None
        self.choice.currentIndexChanged.connect(self.render)

    def current(self):
        if self.choice.currentIndex() < 0:
            return None
        record = self.items[self.choice.currentIndex()][2]
        return record.get(self.frame) if isinstance(record, dict) else record

    def original(self):
        index = self.choice.currentIndex()
        return index >= 0 and self.items[index][0] == "原片"

    def position(self):
        return self.reference.frame(self.frame) - 1 if self.original() else self.frame - self.first

    def play(self):
        path = self.current()
        if path and path.is_file():
            QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(path)))

    def copy(self):
        if self.current():
            W.QApplication.clipboard().setText(str(self.current()))

    def stop(self):
        proc, self.proc = self.proc, None
        if proc is not None:
            if proc.state() != QtCore.QProcess.NotRunning:
                proc.kill()
                proc.waitForFinished(1500)
            proc.deleteLater()

    def render(self, *_):
        self.stop()
        self.pixmap = None
        path = self.current()
        self.info.setText("")
        if not path or not path.is_file():
            self.image.setText(
                "原片不可用，请重新关联"
                if self.original()
                else "该帧缺失"
                if self.items
                else "暂无审片或渲染文件"
            )
            return
        ext = path.suffix.lower()
        if ext in STILLS and ext not in (".dpx", ".exr"):
            pix = QtGui.QPixmap(str(path))
            if not pix.isNull():
                self.show_image(
                    pix,
                    "静帧"
                    if not isinstance(self.items[self.choice.currentIndex()][2], dict)
                    else f"第 {self.frame} 帧",
                )
                return
        exe = shutil.which("ffmpeg")
        if not exe:
            self.image.setText("未找到 FFmpeg，请用系统播放器")
            return
        self.image.setText("读取中…")
        args = ["-nostdin", "-v", "error", "-protocol_whitelist", "file,pipe"]
        if ext in MOVIES:
            offset = self.position()
            if offset < 0:
                self.image.setText("超出片段范围")
                return
            args += ["-ss", f"{offset / self.fps:.8f}"]
        args += [
            "-i",
            str(path),
            "-an",
            "-frames:v",
            "1",
            "-vf",
            "scale=1600:900:force_original_aspect_ratio=decrease",
            "-f",
            "image2pipe",
            "-vcodec",
            "png",
            "pipe:1",
        ]
        proc = QtCore.QProcess(self)
        self.proc = proc
        proc.finished.connect(lambda *_: self.finished(proc))
        proc.errorOccurred.connect(lambda *_: self.failed(proc))
        timer = QtCore.QTimer(proc)
        timer.setSingleShot(True)
        timer.timeout.connect(lambda: self.failed(proc))
        timer.start(15000)
        proc.start(exe, args)

    def failed(self, proc):
        if proc is self.proc:
            self.stop()
            self.image.setText("解码失败，可用系统播放器打开")

    def finished(self, proc):
        if proc is not self.proc:
            return
        pix = QtGui.QPixmap()
        if pix.loadFromData(proc.readAllStandardOutput()):
            label = (
                f"原片 F{self.reference.frame(self.frame)}" if self.original() else f"工程 F{self.frame}"
            )
            self.show_image(pix, f"{label}   ·   {self.fps:g} fps")
        else:
            self.image.setText("超出片段或无法解码")
        self.stop()

    def show_image(self, pix, info):
        self.pixmap = pix
        self.info.setText(info)
        self.fit()

    def fit(self):
        if self.pixmap:
            self.image.setPixmap(
                self.pixmap.scaled(
                    self.image.size(), QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation
                )
            )

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit()


class ShotMedia(W.QDialog):
    def __init__(self, manager, task, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"{task.name} · 媒体与审片")
        self.resize(1080, 620)
        spec = shot_spec(task)
        first = spec.get("start_frame") if spec.get("start_frame") is not None else 1
        last = spec.get("end_frame") if spec.get("end_frame") is not None else first
        fps = spec.get("fps") or 25
        self.local = collect(manager, task)
        self.reference = Reference(manager, task, first)
        layout = W.QVBoxLayout(self)
        self.two = W.QCheckBox("双栏同帧对照")
        self.direction = W.QComboBox()
        self.direction.addItems(["左右", "上下"])
        self.direction.setCurrentIndex(1 if self.reference.path else 0)
        self.direction.currentIndexChanged.connect(self.arrange)
        self.align_button = TikButton(text="原片对齐…")
        self.align_button.setAutoDefault(False)
        self.align_button.clicked.connect(self.align)
        self.expression = W.QLineEdit(f"{first}-{last}" if first != last else str(first))
        self.expression.setToolTip("例如 59-99x4,84。仅定位已有媒体，不启动渲染。")
        header = W.QHBoxLayout()
        for w in (
            W.QLabel(f"{len(self.local)} 组媒体    ·    {fps:g} fps"),
            self.align_button,
            self.two,
            self.direction,
            W.QLabel("审片帧段"),
            self.expression,
        ):
            header.addWidget(w)
        layout.addLayout(header)
        self.sides = W.QHBoxLayout()
        self.views = [MediaView([], first, fps, self) for _ in range(2)]
        for view in self.views:
            self.sides.addWidget(view, 1)
        layout.addLayout(self.sides, 1)
        self.slider = W.QSlider(QtCore.Qt.Horizontal)
        self.counter = W.QLabel()
        self.prev, self.next = TikButton(text="上一帧"), TikButton(text="下一帧")
        self.prev.clicked.connect(lambda: self.slider.setValue(self.slider.value() - 1))
        self.next.clicked.connect(lambda: self.slider.setValue(self.slider.value() + 1))
        bar = W.QHBoxLayout()
        for w in (self.prev, self.slider, self.next, self.counter):
            bar.addWidget(w, 1 if w is self.slider else 0)
        layout.addLayout(bar)
        self.info = W.QLabel()
        layout.addWidget(self.info)
        self.debounce = QtCore.QTimer(self)
        self.debounce.setSingleShot(True)
        self.debounce.timeout.connect(self.decode)
        self.expression.editingFinished.connect(self.change_span)
        self.slider.valueChanged.connect(self.seek)
        self.two.toggled.connect(self.seek)
        self.span = [first]
        self.slider.setRange(0, 0)
        self.populate()
        self.change_span()
        self.finished.connect(self.shutdown)

    def populate(self):
        items = list(self.local)
        if self.reference.path:
            items.insert(0, ("原片", self.reference.path.name, self.reference.path))
        movies = [
            i
            for i, entry in enumerate(items)
            if isinstance(entry[2], Path) and entry[2].suffix.lower() in MOVIES
        ]
        order = movies + [i for i in range(len(items)) if i not in movies]
        for i, view in enumerate(self.views):
            view.stop()
            view.items = items
            view.choice.blockSignals(True)
            view.choice.clear()
            for role, name, _ in items:
                view.choice.addItem(f"{role} / {name}")
            index = order[min(i, len(order) - 1)] if order else -1
            if i and self.reference.data.get("partner"):
                saved = view.choice.findText(self.reference.data["partner"])
                if saved >= 0:
                    index = saved
            view.choice.setCurrentIndex(index)
            view.choice.blockSignals(False)
        self.two.setChecked(len(items) > 1)
        self.arrange()
        self.seek()

    def arrange(self, *_):
        stacked = self.direction.currentIndex() == 1
        self.sides.setDirection(W.QBoxLayout.TopToBottom if stacked else W.QBoxLayout.LeftToRight)
        if stacked and self.height() < 760:
            self.resize(self.width(), min(760, self.screen().availableGeometry().height() - 80))

    def align(self):
        if Alignment(self.reference, self.local, self).exec_():
            if self.reference.path:
                self.direction.setCurrentIndex(1)
            self.populate()

    def change_span(self):
        try:
            self.span = frames(self.expression.text())
        except ValueError as error:
            self.info.setText(str(error))
            return
        self.info.setText(
            "镜头视频从工程首帧开始，原片按设置的帧差定位，静帧保持显示。帧段示例 59-99x4,84。"
        )
        self.slider.setRange(0, len(self.span) - 1)
        self.slider.setValue(0)
        self.seek()

    def seek(self, *_):
        self.direction.setEnabled(self.two.isChecked())
        self.views[1].setVisible(self.two.isChecked())
        i = self.slider.value()
        self.counter.setText(f"F{self.span[i]}    {i + 1} / {len(self.span)}")
        self.debounce.start(100)

    def decode(self):
        for i, view in enumerate(self.views):
            view.frame = self.span[self.slider.value()]
            if i == 0 or self.two.isChecked():
                view.render()
            else:
                view.stop()

    def shutdown(self, *_):
        self.debounce.stop()
        for view in self.views:
            view.stop()
