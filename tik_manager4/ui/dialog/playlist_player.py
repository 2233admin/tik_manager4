"""Frame-accurate review over one OTIO video track, with the native review decoder."""

from bisect import bisect_right

from tik_manager4.objects import editorial as ed
from tik_manager4.objects.review_media import source_frame
from tik_manager4.ui.dialog.shot_media import MediaView
from tik_manager4.ui.dialog.shot_options import button
from tik_manager4.ui.Qt import QtCore, QtGui, QtWidgets as W

Qt = QtCore.Qt


class CutBar(W.QWidget):
    scrub = QtCore.Signal(int)

    def __init__(self):
        super().__init__()
        self.parts = []
        self.frame = 0
        self.setFixedHeight(54)
        self.setToolTip("单击或拖动定位帧")

    def paintEvent(self, event):
        if not self.parts:
            return
        p = QtGui.QPainter(self)
        palette = self.palette()
        start, end = self.parts[0][0], self.parts[-1][1]
        scale = self.width() / (end - start)
        previous = -50
        for a, b, item, _ in self.parts:
            x, right = round((a - start) * scale), round((b - start) * scale)
            selected = a <= self.frame < b
            if x - previous > 48:
                p.setPen(palette.text().color())
                p.drawText(x + 2, 13, str(a))
                previous = x
            rect = QtCore.QRect(x, 19, max(1, right - x - 1), 30)
            color = (
                palette.highlight()
                if selected
                else palette.base()
                if ed.is_gap(item)
                else palette.alternateBase()
            )
            p.fillRect(rect, color)
            if right - x >= 27:
                name = "空段" if ed.is_gap(item) else item.get("name") or "片段"
                p.setPen(
                    (palette.highlightedText() if selected else palette.text()).color()
                )
                text = p.fontMetrics().elidedText(name, Qt.ElideRight, right - x - 12)
                p.drawText(
                    rect.adjusted(6, 0, -4, 0), Qt.AlignVCenter | Qt.AlignLeft, text
                )
        x = int((self.frame - start) * scale)
        p.fillRect(x, 15, 2, 39, palette.text())
        p.end()

    def mousePressEvent(self, event):
        if self.parts and event.buttons() & Qt.LeftButton:
            a, b = self.parts[0][0], self.parts[-1][1]
            x = event.position().x() if hasattr(event, "position") else event.x()
            self.scrub.emit(
                min(b - 1, max(a, a + int(x * (b - a) / max(1, self.width()))))
            )

    mouseMoveEvent = mousePressEvent


class ClipView(MediaView):
    def position(self):
        return self.review.index

    def provenance(self):
        if not self.review.task:
            self.info.setText("此片段没有关联项目任务")
            return
        super().provenance()


class PlaylistPlayer(W.QWidget):
    changed = QtCore.Signal(int)

    def __init__(self, parent):
        super().__init__(parent)
        self.owner = parent
        self.manager, self.reference, self.task = parent.manager, None, None
        self.row, self.index = -1, 0
        self.rate = 25
        self.parts = []
        self.starts = []
        self.loop = QtCore.QTimer(self)
        self.loop.setTimerType(Qt.PreciseTimer)
        self.loop.timeout.connect(self.advance)
        layout = W.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.name = W.QLabel()
        self.name.setTextFormat(Qt.PlainText)
        self.name.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Preferred)
        self.view = ClipView([], 0, 25, self, title_widget=self.name)
        self.view.image.setText("将镜头或 OTIO 时间线加入播放列表")
        layout.addWidget(self.view, 1)
        self.bar = CutBar()
        layout.addWidget(self.bar)
        self.slider = W.QSlider(Qt.Horizontal)
        self.slider.valueChanged.connect(self.show_frame)
        self.slider.sliderPressed.connect(self.pause)
        self.bar.scrub.connect(self.scrub)
        layout.addWidget(self.slider)
        line = W.QHBoxLayout()
        self.counter = W.QLabel()
        self.play_loop = button("播放", lambda: None)
        self.play_loop.setCheckable(True)
        self.play_loop.toggled.connect(self.toggle)
        self.repeat = W.QCheckBox("循环")
        line.addWidget(button("上一帧", lambda: self.step(-1)))
        line.addWidget(self.play_loop)
        line.addWidget(button("下一帧", lambda: self.step(1)))
        line.addWidget(self.repeat)
        line.addStretch()
        line.addWidget(self.counter)
        layout.addLayout(line)

    def reset(self, parts, rate, frame=None):
        self.shutdown()
        self.parts, self.starts, self.rate = parts, [p[0] for p in parts], rate
        self.bar.parts = parts
        self.bar.update()
        self.row = -1
        self.task = None
        self.view.choice.blockSignals(True)
        self.view.choice.clear()
        self.view.choice.blockSignals(False)
        self.view.items = []
        self.name.clear()
        self.view.info.clear()
        self.view.image.setText("暂无片段")
        self.view.pixmap = None
        self.counter.clear()
        self.slider.setEnabled(bool(parts))
        self.play_loop.setEnabled(bool(parts))
        self.slider.blockSignals(True)
        if parts:
            self.slider.setRange(parts[0][0], parts[-1][1] - 1)
            self.slider.setValue(parts[0][0] if frame is None else frame)
        else:
            self.slider.setRange(0, 0)
        self.slider.blockSignals(False)
        self.show_frame()

    def scrub(self, frame):
        self.pause()
        self.slider.setValue(frame)

    def step(self, n):
        self.scrub(self.slider.value() + n)

    def choose(self, row):
        if 0 <= row < len(self.parts):
            self.scrub(self.parts[row][0])

    def pause(self):
        self.play_loop.setChecked(False)

    def toggle(self, running):
        self.play_loop.setText("暂停" if running else "播放")
        if running and self.parts:
            if self.slider.value() >= self.slider.maximum():
                self.slider.setValue(self.slider.minimum())
            self.prime()
            self.loop.start(max(1, round(1000 / self.rate)))
        else:
            self.loop.stop()
            self.view.read_ahead.stop()

    def prime(self):
        if self.row < 0:
            return
        _, _, item, src = self.parts[self.row]
        path = ed.media_path(item, self.manager.root, self.index)
        if path and path.is_file() and path.suffix.lower() in ed.MOVIES:
            self.view.read_ahead.start(
                path, self.index, src.offset + src.duration - 1, src.fps
            )

    def advance(self):
        if self.view.proc or not self.parts:
            return
        if (
            self.view.pixmap is None
            and not ed.is_gap(self.parts[self.row][2])
            and self.visible_item()
        ):
            self.pause()
            return
        if self.slider.value() < self.slider.maximum():
            self.slider.setValue(self.slider.value() + 1)
        elif self.repeat.isChecked():
            self.slider.setValue(self.slider.minimum())
        else:
            self.pause()

    def visible_item(self):
        return self.parts[self.row][2].get("enabled", True)

    def show_frame(self, *_):
        if not self.parts:
            return
        pos = self.slider.value()
        self.bar.frame = pos
        self.bar.update()
        row = bisect_right(self.starts, pos) - 1
        changed = row != self.row
        self.row = row
        a, b, item, src = self.parts[row]
        self.index = src.source_index(pos - a, self.rate)
        path = ed.media_path(item, self.manager.root, self.index)
        v = self.view
        if changed:
            v.stop()
            v.read_ahead.stop()
            v.choice.blockSignals(True)
            v.choice.clear()
            v.choice.addItem("空段" if ed.is_gap(item) else item.get("name") or "片段")
            v.choice.blockSignals(False)
            self.name.setText(v.choice.currentText())
            self.name.setToolTip(str(path or ""))
            v.record_path = None
            v.fps = src.fps
            self.task = self.owner.linked_task(item, path)
        v.items = [("Review", item.get("name", ""), path)]
        v.frame = source_frame(item, self.index)
        self.counter.setText(
            f"时间线 {pos}  ·  {pos - a + 1}/{b - a}  ·  {self.rate:g} fps"
        )
        if ed.is_gap(item) or not self.visible_item() or not path or not path.is_file():
            v.stop()
            v.pixmap = None
            v.info.clear()
            v.channel.hide()
            v.transform.hide()
            if ed.is_gap(item) or not self.visible_item():
                v.image.setText("")
            else:
                self.pause()
                v.image.setText("媒体离线，请重新关联")
        else:
            v.render()
            if changed and self.loop.isActive():
                self.prime()
            elif (
                self.loop.isActive()
                and self.index > src.offset
                and (self.index - src.offset) % 220 == 0
            ):
                self.prime()
        if changed:
            self.changed.emit(row)

    def shutdown(self):
        self.pause()
        self.loop.stop()
        self.view.stop()
        self.view.read_ahead.clear()
        self.view.cache.clear()
        self.view.cache_bytes = 0
