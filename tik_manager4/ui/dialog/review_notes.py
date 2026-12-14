"""Shot-frame notes shared through the existing project database."""

import json
import re
from pathlib import Path
from uuid import uuid4

from tik_manager4.ui.Qt import QtCore, QtWidgets as W
from tik_manager4.ui.dialog.shot_options import button


class ReviewNotes(W.QWidget):
    def __init__(self, panel):
        super().__init__(panel)
        self.panel = panel
        self.file = (
            Path(panel.manager.project.database_path)
            / "review_notes"
            / f"{panel.task.id}.json"
        )
        self.original = self.file.read_bytes() if self.file.exists() else None
        self.notes = json.loads(self.original) if self.original else {}
        if not isinstance(self.notes, dict) or not all(
            re.fullmatch(r"-?[0-9]{1,8}", k) and k == str(int(k)) and isinstance(v, str)
            for k, v in self.notes.items()
        ):
            raise ValueError("镜头批注记录无效")
        bar = W.QHBoxLayout(self)
        bar.setContentsMargins(0, 0, 0, 0)
        self.bookmarks = W.QComboBox()
        self.bookmarks.setMinimumContentsLength(20)
        self.bookmarks.setSizeAdjustPolicy(
            W.QComboBox.AdjustToMinimumContentsLengthWithIcon
        )
        self.bookmarks.activated.connect(self.jump)
        self.edit_button = button("添加批注", self.edit)
        bar.addWidget(self.bookmarks, 1)
        bar.addWidget(self.edit_button)
        self.populate()

    def populate(self):
        self.bookmarks.clear()
        self.bookmarks.addItem(f"镜头批注  ·  {len(self.notes)} 帧", None)
        for n in sorted(map(int, self.notes)):
            text = self.notes[str(n)]
            self.bookmarks.addItem(f"F{n}    {text}", n)
            self.bookmarks.setItemData(
                self.bookmarks.count() - 1, text, QtCore.Qt.ToolTipRole
            )

    def select_frame(self, current):
        index = self.bookmarks.findData(current)
        self.bookmarks.setCurrentIndex(max(0, index))
        self.bookmarks.setToolTip(
            self.notes.get(str(current), "选择批注可跳到对应工程帧")
        )
        self.edit_button.setText(f"{'编辑' if index > 0 else '批注'} F{current}")

    def jump(self, index):
        value = self.bookmarks.itemData(index)
        if value is None:
            return
        self.panel.play_loop.setChecked(False)
        if value not in self.panel.span:
            old = self.panel.expression.text()
            self.panel.expression.setText(f"{old},{value}")
            self.panel.change_span()
            if value not in self.panel.span:
                self.panel.expression.setText(old)
                return
        self.panel.slider.setValue(self.panel.span.index(value))
        self.select_frame(value)

    def edit(self):
        self.panel.play_loop.setChecked(False)
        number = self.panel.span[self.panel.slider.value()]
        old = self.notes.get(str(number), "")
        text, ok = W.QInputDialog.getText(
            self,
            f"{self.panel.task.name}  ·  F{number}",
            "写入镜头批注，清空并保存可移除此帧批注",
            W.QLineEdit.Normal,
            old,
        )
        if ok and text.strip() != old:
            try:
                self.save(number, text.strip())
            except Exception as error:
                self.panel.info.setText(str(error))

    def save(self, number, text):
        self.panel.manager.check_project()
        if (self.file.read_bytes() if self.file.exists() else None) != self.original:
            raise RuntimeError("批注已在其他窗口更新，请重新打开审片窗口")
        updated = self.notes.copy()
        if text:
            updated[str(number)] = text
        else:
            updated.pop(str(number), None)
        data = json.dumps(updated, ensure_ascii=False, indent=2).encode()
        self.file.parent.mkdir(exist_ok=True)
        tmp = self.file.with_suffix("." + uuid4().hex + ".tmp")
        try:
            tmp.write_bytes(data)
            tmp.replace(self.file)
        finally:
            tmp.unlink(missing_ok=True)
        self.original, self.notes = data, updated
        self.populate()
        self.select_frame(number)
