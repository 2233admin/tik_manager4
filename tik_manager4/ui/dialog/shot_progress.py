"""In-app progress and last-complete-frame preview for a local camera output."""

from pathlib import Path
import time

from tik_manager4.objects.shot_outputs import description
from tik_manager4.ui.Qt import QtCore, QtWidgets as W
from tik_manager4.ui.dialog.shot_media import MediaView
from tik_manager4.ui.dialog.shot_options import button


class OutputProgress(W.QDialog):
    """The decoder only reads files reported complete by the isolated worker."""

    def __init__(self, request, parent):
        super().__init__(parent)
        self.request = request
        self.folder = Path(request["media_folder"])
        self.spec = request["media"]
        self.reference = None
        self.start = time.monotonic()
        self.cancelled = False
        self.last = -1
        self.setMinimumWidth(560)
        self.setWindowTitle(
            ("本地渲染" if request["action"] == "Render" else "视口拍屏")
            + "  ·  "
            + self.spec["name"]
        )
        layout = W.QVBoxLayout(self)
        for line in (Path(request["scene"]).name, description(self.spec)):
            title = W.QLabel()
            title.setTextFormat(QtCore.Qt.PlainText)
            title.setWordWrap(True)
            title.setText(line)
            layout.addWidget(title)
        self.preview = MediaView([], 1, self.spec["fps"], self)
        self.preview.hide()
        self.image = W.QLabel("正在载入场景…")
        self.image.setAlignment(QtCore.Qt.AlignCenter)
        self.image.setMinimumHeight(170)
        self.image.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Ignored)
        layout.addWidget(self.image, 1)
        self.preview.updated.connect(self.update_image)
        self.bar = W.QProgressBar()
        self.bar.setRange(0, 0)
        layout.addWidget(self.bar)
        row = W.QHBoxLayout()
        self.counter = W.QLabel("准备本地输出")
        self.elapsed = W.QLabel()
        row.addWidget(self.counter, 1)
        row.addWidget(self.elapsed)
        row.addWidget(button("取消本步", self.reject))
        layout.addLayout(row)
        self.clock = QtCore.QTimer(self)
        self.clock.timeout.connect(self.tick)
        self.clock.start(500)
        self.tick()

    def tick(self):
        seconds = int(time.monotonic() - self.start)
        self.elapsed.setText(f"已用时 {seconds // 60:02d}:{seconds % 60:02d}")

    def reject(self):
        self.cancelled = True
        super().reject()

    def update_image(self):
        if self.preview.pixmap:
            self.image.setPixmap(
                self.preview.pixmap.scaled(
                    self.image.size(),
                    QtCore.Qt.KeepAspectRatio,
                    QtCore.Qt.SmoothTransformation,
                )
            )

    def update_frame(self, index, total, frame, done):
        self.bar.setRange(0, total)
        self.bar.setValue(index + int(done))
        self.counter.setText(
            f"{'已完成' if done else '处理中'}  F{frame}    ·    {index + 1} / {total}"
        )
        if self.last < 0:
            self.image.setText(f"正在处理 F{frame}…")
        previous = index if done else index - 1
        if previous <= self.last or self.preview.proc:
            return
        ext = "exr" if self.spec["format"] in ("multi", "exr") else "png"
        path = self.folder / f"frame_{previous:06d}.{ext}"
        if not path.is_file():
            return
        self.last = previous
        self.preview.items = [("Render", path.name, path)]
        self.preview.frame = self.request["numbers"][previous]
        self.preview.cache.clear()
        self.preview.cache_bytes = 0
        if not self.preview.choice.count():
            self.preview.choice.addItem("预览")
        else:
            self.preview.render()

    def shutdown(self):
        self.clock.stop()
        self.preview.stop()
        self.close()
