"""Same-frame comparison with one shared display rectangle and movable wipe."""

from tik_manager4.ui.Qt import QtCore, QtGui, QtWidgets as W


class CompareCanvas(W.QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.panel = parent
        self.setMinimumHeight(190)
        self.position = 0.5
        self.setToolTip("拖动切换 A / B，双击回到中间。两幅画面等比居中显示。")
        self.setMouseTracking(True)

    def move_split(self, event):
        pos = event.position() if hasattr(event, "position") else event.pos()
        if self.panel.direction.currentIndex() == 3:
            split = pos.y() / max(1, self.height())
        else:
            split = pos.x() / max(1, self.width())
        self.position = max(0, min(split, 1))
        self.update()

    def mousePressEvent(self, event):
        if event.button() == QtCore.Qt.LeftButton:
            self.move_split(event)

    def mouseMoveEvent(self, event):
        if event.buttons() & QtCore.Qt.LeftButton:
            self.move_split(event)

    def mouseDoubleClickEvent(self, event):
        self.position = 0.5
        self.update()

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        try:
            painter.fillRect(self.rect(), self.palette().base())
            a, b = self.panel.views
            if a.frame != b.frame or not a.pixmap or not b.pixmap:
                message = next(
                    (v.image.text() for v in (a, b) if not v.pixmap and v.image.text()),
                    "等待同帧画面…",
                )
                painter.drawText(self.rect(), QtCore.Qt.AlignCenter, message)
                return
            painter.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, True)

            def draw(pix):
                bounds = QtCore.QRect(
                    QtCore.QPoint(),
                    pix.size().scaled(self.size(), QtCore.Qt.KeepAspectRatio),
                )
                bounds.moveCenter(self.rect().center())
                painter.drawPixmap(bounds, pix)

            mode = self.panel.direction.currentIndex()
            draw(a.pixmap)
            if mode == 5:
                painter.setCompositionMode(QtGui.QPainter.CompositionMode_Difference)
                draw(b.pixmap)
                return
            if mode == 4:
                painter.setOpacity(self.position)
                draw(b.pixmap)
                painter.setOpacity(1)
                painter.drawText(
                    10,
                    20,
                    f"A {100 - 100 * self.position:.0f}%    "
                    f"B {100 * self.position:.0f}%",
                )
                return
            horizontal = mode == 3
            x, y = (
                round(self.width() * self.position),
                round(self.height() * self.position),
            )
            painter.save()
            if horizontal:
                painter.setClipRect(0, y, self.width(), self.height() - y)
            else:
                painter.setClipRect(x, 0, self.width() - x, self.height())
            painter.fillRect(self.rect(), self.palette().base())
            draw(b.pixmap)
            painter.restore()
            painter.setPen(QtGui.QPen(self.palette().windowText(), 1))
            if horizontal:
                painter.drawLine(0, y, self.width(), y)
                mark = QtCore.QRect(12, y - 25, 22, 50)
            else:
                painter.drawLine(x, 0, x, self.height())
                mark = QtCore.QRect(x - 28, 12, 56, 24)
            painter.fillRect(mark, self.palette().base())
            painter.drawRect(mark)
            painter.drawText(
                mark, QtCore.Qt.AlignCenter, "A\nB" if horizontal else "A  ↔  B"
            )
        finally:
            painter.end()


class InspectImage(W.QGraphicsView):
    """Inspect the actual decoded image in the current application."""

    def __init__(self, pixmap, parent):
        super().__init__(parent)
        self.setScene(W.QGraphicsScene(self))
        self.scene().addPixmap(pixmap)
        self.setDragMode(W.QGraphicsView.ScrollHandDrag)
        self.setTransformationAnchor(W.QGraphicsView.AnchorUnderMouse)
        self.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, True)

    def fit(self):
        self.fitInView(self.sceneRect(), QtCore.Qt.KeepAspectRatio)

    def wheelEvent(self, event):
        change = 1.25 if event.angleDelta().y() > 0 else 0.8
        if 0.03 <= self.transform().m11() * change <= 16:
            self.scale(change, change)
        event.accept()

    def mouseDoubleClickEvent(self, event):
        self.fit()

    @staticmethod
    def open_frame(parent, pixmap, caption):
        from tik_manager4.ui.dialog.shot_options import button

        panel = W.QDialog(parent)
        panel.setWindowTitle(caption)
        panel.resize(1100, 660)
        layout = W.QVBoxLayout(panel)
        view = InspectImage(pixmap, panel)
        layout.addWidget(view, 1)
        bar = W.QHBoxLayout()
        bar.addWidget(
            W.QLabel(
                f"{pixmap.width()} × {pixmap.height()}   ·   "
                "滚轮缩放，拖动平移，双击适配"
            ),
            1,
        )
        bar.addWidget(button("适配", view.fit))
        bar.addWidget(button("1:1", view.resetTransform))
        bar.addWidget(button("关闭", panel.accept))
        layout.addLayout(bar)
        QtCore.QTimer.singleShot(0, view.fit)
        panel.exec_()
