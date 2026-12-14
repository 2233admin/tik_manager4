"""Version-aware shot media browser. Decodes existing media, never submits renders."""

import json
from collections import OrderedDict
from pathlib import Path
import re
import math
from tempfile import TemporaryDirectory
from uuid import uuid4

from tik_manager4.objects import shot_exr
from tik_manager4.objects.shot_profile import frames, shot_spec
from tik_manager4.objects.shot_outputs import MANIFEST, ffmpeg_tool
from tik_manager4.ui.Qt import QtCore, QtGui, QtWidgets as W
from tik_manager4.ui.widgets.common import TikButton
from tik_manager4.ui.dialog.review_compare import CompareCanvas, InspectImage
from tik_manager4.ui.dialog.review_cache import MovieCache
from tik_manager4.ui.dialog.review_notes import ReviewNotes

MOVIES = {".mov", ".mp4", ".mkv", ".webm", ".avi", ".m4v"}
STILLS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp", ".exr", ".dpx"}
SEQUENCE = re.compile(r"^(.*?[_.\-])(-?\d{3,8})$")


def product(path):
    """Read a Tik output's exact frame map. Unmanaged media keeps its original timing."""
    manifest = path.parent / MANIFEST
    if not manifest.is_file():
        return {}
    try:
        if manifest.stat().st_size > 32 * 1024**2:
            raise ValueError
        data = json.loads(manifest.read_text(encoding="utf-8"))
        if path.name not in data["files"]:
            return {}
        settings = data["settings"]
        rate = settings["fps"]
        if not math.isfinite(rate) or not 0 < rate <= 240 or data["frames"] != frames(settings["frames"]):
            raise ValueError
        return {
            "indices": {n: i for i, n in enumerate(data["frames"])},
            "settings": settings,
            "record": data,
        }
    except (KeyError, TypeError, ValueError, OverflowError, OSError, AttributeError):
        return {"invalid": True}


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
            if (
                ext not in MOVIES | STILLS
                or not path.is_file()
                or any(p.startswith(".tik-output-") for p in path.relative_to(folder).parts)
            ):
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
        self.note = W.QLabel("原片从第 1 帧计。请选与镜头同帧率的恒帧率视频。")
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


class FrameImage(W.QLabel):
    inspect = QtCore.Signal()

    def mouseDoubleClickEvent(self, event):
        if event.button() == QtCore.Qt.LeftButton:
            self.inspect.emit()


class MediaView(W.QWidget):
    updated = QtCore.Signal()

    def __init__(self, items, first, fps, parent):
        super().__init__(parent)
        self.first, self.fps = first, fps
        self.choice = W.QComboBox()
        self.choice.setSizeAdjustPolicy(W.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.items = items
        self.record_path = self.record = None
        self.cache = OrderedDict()
        self.read_ahead = MovieCache(self)
        self.cache_bytes = 0
        self.scratch = self.output = self.cache_key = None
        self.rate = fps
        self.reference = parent.reference
        self.image = FrameImage("无媒体")
        self.image.setToolTip("双击放大")
        self.image.inspect.connect(self.inspect_image)
        self.image.setAlignment(QtCore.Qt.AlignCenter)
        self.image.setMinimumSize(230, 160)
        self.image.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Ignored)
        self.info = W.QLabel()
        self.info.setTextFormat(QtCore.Qt.PlainText)
        self.info.setWordWrap(True)
        box = W.QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        self.channel = W.QComboBox()
        self.channel.setMinimumContentsLength(12)
        self.channel.setSizeAdjustPolicy(W.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.transform = W.QComboBox()
        self.transform.addItems(["AgX", "Standard", "线性"])
        self.transform.setToolTip("EXR 快览 · Blender OCIO → sRGB，不套用工程曝光、Look 或曲线")
        title = W.QHBoxLayout()
        title.addWidget(self.choice, 3)
        title.addWidget(self.channel, 1)
        title.addWidget(self.transform)
        more = TikButton(text="画面")
        more.setAutoDefault(False)
        menu = W.QMenu(more)
        menu.addAction("放大检查").triggered.connect(self.inspect_image)
        menu.addAction("来源与依赖").triggered.connect(self.provenance)
        menu.addAction("复制路径").triggered.connect(self.copy)
        more.setMenu(menu)
        title.addWidget(more)
        self.channel.hide()
        self.transform.hide()
        box.addLayout(title)
        for widget in (self.image, self.info):
            box.addWidget(widget, 1 if widget is self.image else 0)
        self.proc = None
        self.frame = first
        self.pixmap = None
        self.choice.currentIndexChanged.connect(lambda *_: self.read_ahead.stop())
        self.choice.currentIndexChanged.connect(self.render)
        self.channel.currentIndexChanged.connect(self.render)
        self.transform.currentIndexChanged.connect(self.render)
        self.review = parent

    def provenance(self):
        from tik_manager4.ui.dialog.shot_provenance import Provenance

        path = self.current()
        if not path:
            self.info.setText("当前帧没有文件")
            return
        self.review.play_loop.setChecked(False)
        panel = Provenance(self.review, path, self.frame)
        panel.exec_()
        panel.deleteLater()
        if panel.jump:
            host = self.review.window()
            if not host.workspace.locate(*panel.jump):
                host.status_bar.showMessage("版本栏未找到出图记录中的工作版本", 5000)

    def current(self):
        if self.choice.currentIndex() < 0:
            return None
        record = self.items[self.choice.currentIndex()][2]
        return record.get(self.frame) if isinstance(record, dict) else record

    def original(self):
        index = self.choice.currentIndex()
        return index >= 0 and self.items[index][0] == "原片"

    def metadata(self):
        path = self.current()
        if not path or self.original():
            return {}
        if self.record_path != path.parent:
            self.record = product(path)
            self.record_path = path.parent
        return self.record

    def position(self):
        if self.original():
            return self.reference.frame(self.frame) - 1
        info = self.metadata()
        if info.get("invalid"):
            return -1
        if "indices" in info:
            return info["indices"].get(self.frame, -1)
        return self.frame - self.first

    def inspect_image(self):
        if self.pixmap:
            InspectImage.open_frame(self, self.pixmap, self.info.text())

    def prefetch(self, span):
        path = self.current()
        if not path or path.suffix.lower() not in MOVIES:
            return
        metadata = self.metadata()
        if self.original():
            indices = [self.reference.frame(n) - 1 for n in span]
        elif metadata.get("indices"):
            indices = [metadata["indices"][n] for n in span if n in metadata["indices"]]
        else:
            indices = [n - self.first for n in span]
        if indices:
            self.read_ahead.start(
                path, min(indices), max(indices), metadata.get("settings", {}).get("fps", self.fps)
            )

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
        if self.scratch:
            self.scratch.cleanup()
            self.scratch = self.output = None

    def render(self, *_):
        self.stop()
        self.pixmap = None
        self.channel.hide()
        self.transform.hide()
        self.cache_key = None
        self.updated.emit()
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
        info = self.metadata()
        if info.get("invalid"):
            self.image.setText("版本清单不可用，请检查后重新打开")
            return
        settings = info.get("settings", {})
        self.rate = settings.get("fps", self.fps)
        self.suffix = ""
        try:
            stamp = path.stat().st_mtime_ns
        except OSError as error:
            self.image.setText(str(error))
            return
        cursor = self.position() if ext in MOVIES else None
        self.cache_key = (path, stamp, cursor, self.rate)
        if ext == ".exr":
            try:
                if self.render_exr(path):
                    return
            except (ValueError, OSError, IndexError) as error:
                self.image.setText("EXR 无法预览")
                self.info.setText(str(error))
                return
        if self.recall():
            return
        if ext in MOVIES and self.cache_key in self.read_ahead.frames:
            pix = QtGui.QPixmap()
            if pix.loadFromData(self.read_ahead.frames[self.cache_key]):
                self.show_image(pix, self.frame_info())
                return
        if len(info.get("indices", {})) == 1 and ext in STILLS:
            self.suffix = f"   ·   静帧 F{next(iter(info['indices']))}"
        if ext in STILLS and ext not in (".dpx", ".exr"):
            pix = QtGui.QPixmap(str(path))
            if not pix.isNull():
                self.show_image(
                    pix,
                    self.suffix.strip(" ·") or "静帧"
                    if not isinstance(self.items[self.choice.currentIndex()][2], dict)
                    else f"第 {self.frame} 帧",
                )
                return
        try:
            exe = ffmpeg_tool("ffmpeg")
        except FileNotFoundError:
            self.image.setText("未找到 FFmpeg，无法解码视频")
            return
        self.image.setText("读取中…")
        args = ["-nostdin", "-v", "error", "-xerror", "-protocol_whitelist", "file,pipe"]
        if ext in MOVIES:
            offset = self.position()
            if offset < 0:
                self.image.setText("该帧未拍屏" if info else "超出片段范围")
                return
            args += ["-ss", f"{offset / self.rate:.8f}"]
        elif ext == ".exr":
            if settings.get("format") == "multi":
                args += ["-layer", str(settings.get("layer", "")) + ".Combined"]
            self.suffix += "   ·   EXR 快览，未应用工程色彩管理"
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
        self.begin(exe, args)

    def render_exr(self, path):
        exe, config = shot_exr.tools()
        if not exe:
            return False
        header = shot_exr.read_header(path)
        _, groups, space = header
        if not groups:
            return False
        current = self.channel.currentData()
        self.channel.blockSignals(True)
        self.channel.clear()
        for _, name in groups:
            self.channel.addItem(name.rsplit(".", 1)[-1] or "RGB", name)
            self.channel.setItemData(self.channel.count() - 1, name, QtCore.Qt.ToolTipRole)
        self.channel.setCurrentIndex(max(0, self.channel.findData(current)))
        self.channel.blockSignals(False)
        self.channel.setVisible(len(groups) > 1)
        color = bool(config and space in shot_exr.COLOR_SPACES)
        self.transform.setVisible(color)
        view = self.transform.currentText() if color and self.transform.currentIndex() < 2 else ""
        index = self.channel.currentIndex()
        self.cache_key += (index, view)
        if self.recall():
            return True
        self.suffix = f"   ·   {self.channel.currentText()}   ·   " + (
            f"{view} → sRGB 快览" if view else "线性快览"
        )
        self.scratch = TemporaryDirectory(prefix="tik-exr-")
        self.output = Path(self.scratch.name) / "review.png"
        command = shot_exr.preview(path, self.output, header, index, view)
        self.image.setText("读取 EXR…")
        self.begin(command[0], command[1:])
        return True

    def begin(self, exe, args):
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
            self.image.setText("解码失败或超时")

    def frame_info(self):
        label = f"原片 F{self.reference.frame(self.frame)}" if self.original() else f"工程 F{self.frame}"
        return f"{label}   ·   {self.rate:g} fps" + self.suffix

    def finished(self, proc):
        if proc is not self.proc:
            return
        pix = QtGui.QPixmap()
        if proc.exitCode() == 0 and (
            pix.load(str(self.output)) if self.output else pix.loadFromData(proc.readAllStandardOutput())
        ):
            self.show_image(pix, self.frame_info())
        else:
            self.image.setText("超出片段或无法解码")
            self.info.setText(bytes(proc.readAllStandardError()).decode("utf-8", "replace")[-210:].strip())
        self.stop()

    def recall(self):
        if self.cache_key not in self.cache:
            return False
        self.cache.move_to_end(self.cache_key)
        self.pixmap, text = self.cache[self.cache_key]
        self.info.setText(text)
        self.fit()
        self.updated.emit()
        return True

    def show_image(self, pix, info):
        if self.cache_key and self.cache_key not in self.cache:
            self.cache[self.cache_key] = (pix, info)
            self.cache_bytes += pix.width() * pix.height() * 4
            while self.cache_bytes > 96 * 1024 * 1024 and self.cache:
                old, _ = self.cache.popitem(last=False)[1]
                self.cache_bytes -= old.width() * old.height() * 4
        self.pixmap = pix
        self.info.setText(info)
        self.fit()
        self.updated.emit()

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
        self.resize(1240, 700)
        self.manager, self.task = manager, task
        spec = shot_spec(task)
        first = spec.get("start_frame") if spec.get("start_frame") is not None else 1
        last = spec.get("end_frame") if spec.get("end_frame") is not None else first
        fps = spec.get("fps") or 25
        self.local = collect(manager, task)
        self.extras = []
        self.reference = Reference(manager, task, first)
        layout = W.QVBoxLayout(self)
        self.two = W.QCheckBox("双栏同帧对照")
        self.direction = W.QComboBox()
        self.direction.addItems(["左右", "上下", "左右划像", "上下划像", "叠化", "差值"])
        self.direction.setCurrentIndex(1 if self.reference.path else 0)
        self.direction.currentIndexChanged.connect(self.arrange)
        self.align_button = TikButton(text="原片对齐…")
        self.align_button.setAutoDefault(False)
        self.align_button.clicked.connect(self.align)
        self.library_button = TikButton(text="素材库…")
        self.library_button.setAutoDefault(False)
        self.library_button.clicked.connect(self.library)
        self.total = W.QLabel()
        self.expression = W.QLineEdit(f"{first}-{last}" if first != last else str(first))
        self.expression.setToolTip("连续 59-99，隔帧 59-99x2，单帧 84")
        header = W.QHBoxLayout()
        for w in (
            self.total,
            self.library_button,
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
            view.updated.connect(self.update_compare)
            self.sides.addWidget(view, 1)
        layout.addLayout(self.sides, 1)
        self.canvas = CompareCanvas(self)
        layout.addWidget(self.canvas, 1)
        self.canvas.hide()
        self.slider = W.QSlider(QtCore.Qt.Horizontal)
        self.counter = W.QLabel()
        self.prev, self.next = TikButton(text="上一帧"), TikButton(text="下一帧")
        self.prev.clicked.connect(lambda: self.slider.setValue(self.slider.value() - 1))
        self.next.clicked.connect(lambda: self.slider.setValue(self.slider.value() + 1))
        bar = W.QHBoxLayout()
        self.loop = QtCore.QTimer(self)
        self.loop.setTimerType(QtCore.Qt.PreciseTimer)
        self.loop.setInterval(max(1, round(1000 / fps)))
        self.loop.timeout.connect(self.advance)
        self.play_loop = TikButton(text="循环")
        self.play_loop.setCheckable(True)
        self.play_loop.setToolTip("空格播放或暂停，方向键逐帧")
        self.play_loop.toggled.connect(self.play_pause)
        for view in self.views:
            view.choice.currentIndexChanged.connect(lambda *_: self.play_loop.setChecked(False))
        for w in (self.play_loop, self.prev, self.slider, self.next, self.counter):
            bar.addWidget(w, 1 if w is self.slider else 0)
        layout.addLayout(bar)
        self.info = W.QLabel()
        self.info.setTextFormat(QtCore.Qt.PlainText)
        self.info.setWordWrap(True)
        self.notes = ReviewNotes(self)
        footer = W.QHBoxLayout()
        footer.addWidget(self.info, 3)
        footer.addWidget(self.notes, 2)
        layout.addLayout(footer)
        self.debounce = QtCore.QTimer(self)
        self.debounce.setSingleShot(True)
        self.debounce.timeout.connect(self.decode)
        self.expression.editingFinished.connect(self.change_span)
        self.slider.valueChanged.connect(self.seek)
        self.two.toggled.connect(self.seek)
        self.two.toggled.connect(self.arrange)
        self.span = [first]
        self.slider.setRange(0, 0)
        self.populate()
        self.change_span()
        self.finished.connect(self.shutdown)

    def reject(self):
        if not self.isWindow():
            self.window().workspace.reset()
        else:
            super().reject()

    def library(self):
        from tik_manager4.ui.dialog.review_shelf import ReviewShelf

        self.play_loop.setChecked(False)
        try:
            shelf = ReviewShelf(self)
            shelf.exec_()
            shelf.deleteLater()
        except (ValueError, OSError, RuntimeError) as error:
            self.info.setText(str(error))

    def add_extra(self, entry):
        self.extras.append(entry)
        for view in self.views:
            view.choice.blockSignals(True)
            view.items = [*view.items, entry]
            view.choice.addItem(f"{entry[0]} / {entry[1]}")
            view.choice.blockSignals(False)
        self.total.setText(f"{len(self.views[0].items)} 组媒体    ·    {self.views[0].fps:g} fps")

    def select_output(self, path):
        """Show a specific queued version opposite the reference, using its own frame range."""
        view = self.views[1 if self.reference.path else 0]
        for i, (role, _, media) in enumerate(view.items):
            if role != "原片" and (media == path or isinstance(media, dict) and path in media.values()):
                view.choice.setCurrentIndex(i)
                settings = product(path).get("settings")
                if settings:
                    self.expression.setText(settings["frames"])
                    self.change_span()
                self.two.setChecked(bool(self.reference.path))
                self.seek()
                return
        raise ValueError("找不到选中产物，请检查文件和镜头目录模板")

    def populate(self):
        items = [*self.local, *self.extras]
        if self.reference.path:
            items.insert(0, ("原片", self.reference.path.name, self.reference.path))
        self.total.setText(f"{len(items)} 组媒体    ·    {self.views[0].fps:g} fps")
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
        mode = self.direction.currentIndex()
        wipe = self.two.isChecked() and mode >= 2
        self.canvas.setVisible(wipe)
        self.canvas.setCursor(QtCore.Qt.SplitVCursor if mode == 3 else QtCore.Qt.SplitHCursor)
        for view in self.views:
            view.image.setVisible(not wipe)
        self.layout().setStretchFactor(self.sides, 0 if wipe else 1)
        stacked = self.direction.currentIndex() == 1
        self.sides.setDirection(W.QBoxLayout.TopToBottom if stacked else W.QBoxLayout.LeftToRight)
        if stacked and self.height() < 760:
            self.resize(self.width(), min(760, self.screen().availableGeometry().height() - 80))
        self.update_compare()

    def update_compare(self):
        self.canvas.update()

    def play_pause(self, running):
        self.play_loop.setText("暂停" if running else "循环")
        if running:
            for i, view in enumerate(self.views):
                if i == 0 or self.two.isChecked():
                    view.prefetch(self.span)
            self.loop.start()
        else:
            self.loop.stop()
            for view in self.views:
                view.read_ahead.stop()

    def advance(self):
        if self.debounce.isActive() or any(view.proc for view in self.views):
            return
        self.slider.setValue((self.slider.value() + 1) % len(self.span))

    def keyPressEvent(self, event):
        if event.key() == QtCore.Qt.Key_Space and not self.expression.hasFocus():
            self.play_loop.click()
        elif event.key() in (QtCore.Qt.Key_Left, QtCore.Qt.Key_Right) and not self.expression.hasFocus():
            self.play_loop.setChecked(False)
            self.slider.setValue(self.slider.value() + (1 if event.key() == QtCore.Qt.Key_Right else -1))
        else:
            super().keyPressEvent(event)

    def align(self):
        if Alignment(self.reference, self.local, self).exec_():
            if self.reference.path:
                self.direction.setCurrentIndex(1)
            self.populate()

    def change_span(self):
        self.play_loop.setChecked(False)
        try:
            self.span = frames(self.expression.text())
        except ValueError as error:
            self.info.setText(str(error))
            return
        self.info.setText("空格  播放 / 暂停     ← →  逐帧")
        self.slider.setRange(0, len(self.span) - 1)
        self.slider.setValue(0)
        self.seek()

    def seek(self, *_):
        self.direction.setEnabled(self.two.isChecked())
        self.views[1].setVisible(self.two.isChecked())
        i = self.slider.value()
        self.counter.setText(f"F{self.span[i]}    {i + 1} / {len(self.span)}")
        self.notes.select_frame(self.span[i])
        self.debounce.start(0 if self.loop.isActive() else 80)

    def decode(self):
        for i, view in enumerate(self.views):
            view.frame = self.span[self.slider.value()]
            if i == 0 or self.two.isChecked():
                view.render()
            else:
                view.stop()

    def shutdown(self, *_):
        self.loop.stop()
        self.debounce.stop()
        for view in self.views:
            view.read_ahead.clear()
            view.stop()
            view.cache.clear()
            view.cache_bytes = 0
