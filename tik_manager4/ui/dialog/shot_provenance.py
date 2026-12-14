"""Read the selected frame's production record without changing it."""

from pathlib import Path

from tik_manager4.objects.shot_exr import read_header
from tik_manager4.objects.shot_outputs import MANIFEST
from tik_manager4.objects.shot_states import digest
from tik_manager4.ui.dialog.shot_media import product
from tik_manager4.ui.dialog.shot_options import button
from tik_manager4.ui.Qt import QtWidgets as W


class Provenance(W.QDialog):
    def __init__(self, review, path, frame):
        super().__init__(review)
        self.setWindowTitle(f"来源与依赖 · {review.task.name} · F{frame}")
        self.resize(920, 520)
        self.manager = review.manager
        self.path = path
        self.jump = None
        self.targets = []
        layout = W.QVBoxLayout(self)
        self.table = W.QTreeWidget()
        self.table.setHeaderLabels(["项目", "记录", "校验"])
        self.table.setColumnWidth(0, 120)
        self.table.setColumnWidth(1, 570)
        self.table.setRootIsDecorated(False)
        self.table.setSelectionMode(W.QAbstractItemView.ExtendedSelection)
        layout.addWidget(self.table)
        row = W.QHBoxLayout()
        layout.addLayout(row)
        row.addStretch()
        row.addWidget(button("复制所选", self.copy))
        self.check = button("核对源文件与当前帧", self.verify)
        row.addWidget(self.check)
        self.locate = button("在版本栏查看", self.select_work)
        self.locate.hide()
        row.addWidget(self.locate)
        row.addWidget(button("关闭", self.accept))
        self.add("画面", path.name)
        self.add("位置", path.parent)
        try:
            self.populate(frame)
        except (ValueError, TypeError, OSError, KeyError, AttributeError) as exc:
            self.add("读取失败", str(exc))
        self.check.setEnabled(bool(self.targets))

    def add(self, title, value, status=""):
        text = str(value)
        item = W.QTreeWidgetItem(self.table, [title, text, status])
        item.setToolTip(1, text)
        return item

    def populate(self, frame):
        if self.path.suffix.lower() == ".exr" and self.path.is_file():
            size, groups, space = read_header(self.path)
            self.add("EXR", f"{size[0]} × {size[1]}    {space or ''}")
            self.add("RGB 通道", "、".join(group or "RGB" for _, group in groups))
        metadata = product(self.path)
        data = metadata.get("record")
        if not data:
            self.add(
                "出图记录",
                "文件清单无效" if metadata.get("invalid") else "没有关联的出图记录",
            )
            return
        spec = data["settings"]
        self.add("出图", f"{data['engine']}    {spec['frames']}    {spec['fps']} fps")
        self.add("相机", spec.get("camera") or "未记录")
        if spec.get("node"):
            self.add("节点", spec["node"])
        if data.get("notes"):
            self.add("说明", data["notes"])
        if frame not in metadata["indices"]:
            self.add("帧段", f"本版未输出 F{frame}")
        source = self.manager.path(data["source"])
        self.add("工作版本", data["source"])
        for title, path, expected in (
            ("源文件 SHA-256", source, data["source_hash"]),
            ("产物 SHA-256", self.path, data["files"][self.path.name]),
        ):
            self.targets.append((self.add(title, expected), path, expected))
        checksum = digest(self.path.parent / MANIFEST)
        review = self.parentWidget()
        number = data.get("work_version")
        workspace = getattr(review.window(), "workspace", None)
        if (
            workspace is not None
            and type(number) is int
            and frame in metadata["indices"]
        ):
            self.source = source, number, checksum
            self.locate.show()
        # Only the local queue knows about dependencies outside this project.
        stored = next(
            (
                r["media_info"].get("dependencies", {})
                for r in self.manager.rows
                if r.get("manifest_hash") == checksum and r.get("media_info")
            ),
            None,
        )
        deps = stored if stored is not None else data.get("dependencies")
        if deps is None:
            self.add("依赖", "此版本未记录依赖")
            return
        self.add("依赖", f"{len(deps)} 个文件 · 按大小和修改时间比对")
        for name, stamp in sorted(deps.items()):
            external = Path(name).is_absolute()
            if external and stored is None:
                self.add("项目外", name, "未核对")
                continue
            path = Path(name) if external else self.manager.path(name)
            if path.is_file():
                stat = path.stat()
                state = (
                    "未变化" if [stat.st_size, stat.st_mtime_ns] == stamp else "已变化"
                )
            else:
                state = "缺失"
            self.add("项目外" if external else path.suffix or "文件", name, state)

    def select_work(self):
        """Return to the exact work version recorded for this task."""
        source, number, checksum = self.source
        project = self.manager.project
        try:
            if Path(project.absolute_path).resolve() != self.manager.root:
                raise ValueError("项目已切换")
            if digest(self.path.parent / MANIFEST) != checksum:
                raise ValueError("出图记录已更新，请重新查看来源")
            work, version = project.find_work_by_absolute_path(str(source))
            if (
                not work
                or version != number
                or work.task_id != self.parentWidget().task.id
            ):
                raise ValueError("工作版本与当前镜头或出图记录不符")
        except (ValueError, OSError) as error:
            self.add("无法定位", error)
            self.locate.setEnabled(False)
            return
        self.jump = work, version
        self.accept()

    def verify(self):
        for item, path, expected in self.targets:
            try:
                state = "一致" if digest(path) == expected else "已变化"
            except OSError:
                state = "无法读取"
            item.setText(2, state)

    def copy(self):
        rows = [
            "\t".join(item.text(i) for i in range(3))
            for item in self.table.selectedItems()
        ]
        if rows:
            W.QApplication.clipboard().setText("\n".join(rows))
