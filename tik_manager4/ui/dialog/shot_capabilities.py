"""Show registered Tik plugins separately from tools discovered on this machine."""

from tik_manager4 import management
from tik_manager4.objects import shot_exr, shot_outputs
from tik_manager4.objects.scene_handoff import executable
from tik_manager4.ui.Qt import QtCore, QtWidgets as W
from tik_manager4.ui.widgets.common import TikButton


def capabilities(dcc):
    for name, plugins in (
        ("导入", dcc.ingests),
        ("导出", dcc.extracts),
        ("检查", dcc.validations),
        ("宿主菜单", dcc.extensions),
        ("项目管理", management.ui_extensions),
    ):
        yield (
            name,
            f"已注册 {len(plugins)}",
            "、".join(sorted(plugins)) or "当前宿主无此类插件",
        )

    try:
        from pxr import Usd, UsdGeom
    except (ImportError, OSError) as exc:
        yield "USD 结构", "不可用", f"当前 Python 需要 OpenUSD (pxr) · {exc}"
    else:
        yield "USD 结构", "已加载", f"{Usd.GetVersion()} · {UsdGeom.__name__}"
    for name, lookup, hint in (
        ("Blender", lambda: executable("blender"), "设置 TIK_BLENDER_EXE"),
        ("Houdini", lambda: executable("hython"), "设置 TIK_HYTHON_EXE"),
        ("Karma", shot_outputs.husk_tool, "检查 Houdini 安装目录中的 husk"),
        ("视频编码", lambda: shot_outputs.ffmpeg_tool("ffmpeg"), "将 ffmpeg 加入 PATH"),
        (
            "视频信息",
            lambda: shot_outputs.ffmpeg_tool("ffprobe"),
            "将 ffprobe 加入 PATH",
        ),
    ):
        try:
            path = lookup()
        except OSError:
            yield name, "未找到", hint
        else:
            yield name, "已找到", str(path)
    decoder, config = shot_exr.tools()
    for name, path, hint in (
        ("EXR 分层", decoder, "需要 oiiotool 或 Houdini 的 hoiiotool"),
        ("显示变换", config, "检查 Blender 的 config.ocio"),
    ):
        yield name, "已找到" if path else "未找到", str(path or hint)
    yield "剪辑时间线", "可用", "本地 OTIO 文件读写，含直切、空段、音视频轨和图像序列"
    if dcc.name.lower() == "blender":
        import bpy

        try:
            for op in (bpy.ops.wm.otio_import, bpy.ops.wm.otio_export):
                op.get_rna_type()
        except (AttributeError, RuntimeError):
            yield (
                "剪辑场景",
                "未找到",
                "当前 Blender 缺少原生 OTIO 操作，可通过文件交换",
            )
        else:
            yield "剪辑场景", "已注册", "在播放列表的 OTIO 菜单创建新场景或读取当前剪辑"


class Capabilities(W.QDialog):
    def __init__(self, tik, parent):
        super().__init__(parent)
        self.dcc = tik.dcc
        self.setWindowTitle(f"插件与依赖 · {self.dcc.name}")
        self.resize(880, 530)
        layout = W.QVBoxLayout(self)
        self.table = W.QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["功能", "状态", "插件、路径或配置方法"])
        self.table.setSelectionBehavior(W.QAbstractItemView.SelectRows)
        self.table.setEditTriggers(W.QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.table)
        row = W.QHBoxLayout()
        row.addWidget(W.QLabel(f"当前宿主  {self.dcc.name}     Qt {QtCore.qVersion()}"))
        row.addStretch()
        for text, slot in (
            ("复制所选", self.copy),
            ("重新检查", self.refresh),
            ("关闭", self.accept),
        ):
            button = TikButton(text=text)
            button.clicked.connect(slot)
            row.addWidget(button)
        layout.addLayout(row)
        self.refresh()

    def refresh(self):
        rows = list(capabilities(self.dcc))
        self.table.setRowCount(len(rows))
        for i, values in enumerate(rows):
            for j, value in enumerate(values):
                cell = W.QTableWidgetItem(value)
                cell.setToolTip(value)
                self.table.setItem(i, j, cell)
        self.table.resizeRowsToContents()
        self.table.selectRow(0)

    def copy(self):
        rows = sorted({item.row() for item in self.table.selectedItems()})
        if rows:
            W.QApplication.clipboard().setText(
                "\n".join(
                    "\t".join(self.table.item(i, j).text() for j in range(3))
                    for i in rows
                )
            )
