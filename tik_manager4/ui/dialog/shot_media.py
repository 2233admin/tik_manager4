"""Version-aware shot media browser. Decodes existing media, never submits renders."""

from pathlib import Path
import re
import shutil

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


class MediaView(W.QWidget):
    def __init__(self, items, first, fps, parent):
        super().__init__(parent)
        self.first, self.fps = first, fps
        self.choice = W.QComboBox()
        self.choice.setSizeAdjustPolicy(W.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.items = items
        for role, name, _ in items:
            self.choice.addItem(role + " / " + name)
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
            self.image.setText("该帧缺失" if self.items else "暂无审片或渲染文件")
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
            offset = self.frame - self.first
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
            self.show_image(pix, f"第 {self.frame} 帧 · 按镜头 {self.fps:g} fps 定位")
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
        items = collect(manager, task)
        layout = W.QVBoxLayout(self)
        self.two = W.QCheckBox("双栏同帧对照")
        self.two.setChecked(len(items) > 1)
        self.expression = W.QLineEdit(f"{first}-{last}" if first != last else str(first))
        self.expression.setToolTip("例如 59-99x4,84。仅定位已有媒体，不启动渲染。")
        header = W.QHBoxLayout()
        for w in (
            W.QLabel(f"{len(items)} 组媒体    ·    {fps:g} fps"),
            self.two,
            W.QLabel("审片帧段"),
            self.expression,
        ):
            header.addWidget(w)
        layout.addLayout(header)
        sides = W.QHBoxLayout()
        self.views = [MediaView(items, first, fps, self) for _ in range(2)]
        for view in self.views:
            sides.addWidget(view, 1)
        movies = [
            i
            for i, item in enumerate(items)
            if isinstance(item[2], Path) and item[2].suffix.lower() in MOVIES
        ]
        for i, view in enumerate(self.views):
            view.choice.blockSignals(True)
            view.choice.setCurrentIndex(movies[i] if i < len(movies) else min(i, len(items) - 1))
            view.choice.blockSignals(False)
        layout.addLayout(sides, 1)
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
        self.views[1].setVisible(self.two.isChecked())
        self.span = [first]
        self.slider.setRange(0, 0)
        self.change_span()
        self.finished.connect(self.shutdown)

    def change_span(self):
        try:
            self.span = frames(self.expression.text())
        except ValueError as error:
            self.info.setText(str(error))
            return
        self.info.setText("视频按镜头首帧对齐，静帧保持显示。帧段示例 59-99x4,84。")
        self.slider.setRange(0, len(self.span) - 1)
        self.slider.setValue(0)
        self.seek()

    def seek(self, *_):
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
