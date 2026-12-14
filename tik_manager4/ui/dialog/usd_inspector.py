"""Read-only USD hierarchy and shot timing for work and publish files."""

from tik_manager4.core.usd_layers import inspect_layer
from tik_manager4.objects.shot_profile import compare_spec, shot_spec
from tik_manager4.ui.Qt import QtCore, QtWidgets as W
from tik_manager4.ui.widgets.common import TikButton


class UsdInspector(W.QDialog):
    def __init__(self, path, task, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"USD 结构 · {path.name}")
        self.resize(910, 560)
        self.report = data = inspect_layer(path)
        layout = W.QVBoxLayout(self)
        title = W.QLabel(path.name)
        title.setTextFormat(QtCore.Qt.PlainText)
        title.setToolTip(str(path))
        layout.addWidget(title)
        values = []
        for label, _, got, result in compare_spec(shot_spec(task), data):
            if label == "分辨率":
                continue
            value = (
                "未写入"
                if got is None
                else "–".join(f"{v:g}" for v in got)
                if isinstance(got, list)
                else f"{got:g}"
            )
            values.append(f"{label}  {value}（{result}）")
        meters = data["meters"]
        values.extend(
            [
                f"向上轴  {data['axis'] or '未写入'}",
                f"米 / 单位  {meters if meters is not None else '未写入'}",
                "默认图元  " + (data["default_prim"] or "未指定"),
            ]
        )
        summary = W.QLabel("    ·    ".join(values))
        summary.setWordWrap(True)
        layout.addWidget(summary)
        self.search = W.QLineEdit()
        self.search.setPlaceholderText("按图元路径或类型搜索，如 Camera、Mesh")
        layout.addWidget(self.search)
        self.tree = W.QTreeWidget()
        self.tree.setHeaderLabels(["场景层级", "类型", "图元路径"])
        self.tree.setColumnWidth(0, 325)
        self.tree.setColumnWidth(1, 115)
        self.tree.setUniformRowHeights(True)
        layout.addWidget(self.tree, 1)
        self.nodes = {}
        for key, kind, payload, active in data["tree"]:
            parent_path, name = key.rsplit("/", 1)
            if payload:
                name += "  ·  Payload"
            if not active:
                name += "  ·  未激活"
            node = W.QTreeWidgetItem(
                self.nodes.get(parent_path, self.tree), [name, kind, key]
            )
            node.setToolTip(2, key)
            self.nodes[key] = node
        self.tree.expandToDepth(1)
        if self.nodes:
            self.tree.setCurrentItem(next(iter(self.nodes.values())))
        header = W.QHBoxLayout()
        self.count = W.QLabel()
        copy = TikButton(text="复制图元路径")
        copy.setAutoDefault(False)
        copy.clicked.connect(self.copy)
        header.addWidget(self.count, 1)
        header.addWidget(copy)
        layout.addLayout(header)
        self.layers = W.QPlainTextEdit()
        self.layers.setReadOnly(True)
        self.layers.setMaximumHeight(125)
        self.layers.setPlainText(
            "\n".join(
                [f"合成问题  {e}" for e in data["errors"]]
                + [f"{kind}    {p}" for kind, p in data["layers"]]
            )
        )
        layout.addWidget(self.layers)
        hint = "只读检查，未展开 Payload。图层列表仅含当前已组合的文件。"
        if data["truncated"]:
            hint += f"  图元列表和统计仅含前 {len(self.nodes)} 个。"
        layout.addWidget(W.QLabel(hint))
        self.search.textChanged.connect(self.filter_tree)
        self.filter_tree("")

    def filter_tree(self, query):
        words = query.casefold().split()
        visible = set()
        matches = []
        for path, item in self.nodes.items():
            if all(term in (path + " " + item.text(1)).casefold() for term in words):
                matches.append(item)
                while path and path not in visible:
                    visible.add(path)
                    path = path.rsplit("/", 1)[0]
        for path, item in self.nodes.items():
            item.setHidden(path not in visible)
            if words and path in visible:
                item.setExpanded(True)
        self.tree.setCurrentItem(matches[0] if matches else None)
        breakdown = "    ".join(
            f"{k} × {v}" for k, v in sorted(self.report["types"].items())
        )
        self.count.setText(
            f"匹配 {len(matches)} / {len(self.nodes)}    ·    {breakdown}"
        )
        self.count.setWordWrap(True)

    def copy(self):
        node = self.tree.currentItem()
        if node and not node.isHidden():
            W.QApplication.clipboard().setText(node.text(2))
