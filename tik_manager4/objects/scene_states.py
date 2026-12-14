"""Work-version state lists driven by Tik's existing handoff and publishing engine."""

from copy import deepcopy
import json
from pathlib import Path
from uuid import uuid4

from tik_manager4.objects import shot_outputs
from tik_manager4.objects.production import ProjectFile, timestamp, title
from tik_manager4.objects.shot_states import ShotStates, published_elements

KEY = "tik_scene_states_v1"
SCHEMA = "tik.scene.1"
FIELDS = {
    "source",
    "action",
    "dest",
    "element",
    "policy",
    "enabled",
    "export",
    "media",
    "comment",
    "folder",
    "label",
    "uid",
}


def active_file(dcc):
    if dcc and dcc.name.lower() in ("blender", "houdini"):
        path = dcc.get_scene_file()
        if path:
            return Path(path).resolve()
    return None


def scene_property(dcc, text=None):
    """Read or set a portable snapshot. Never issue a host save from here."""
    if dcc.name.lower() == "blender":
        import bpy

        scene = bpy.context.scene
        if text is not None:
            scene[KEY] = text
        return scene.get(KEY)
    if dcc.name.lower() == "houdini":
        import hou

        root = hou.node("/")
        if text is not None:
            root.setUserData(KEY, text)
        return root.userData(KEY)
    raise ValueError("请在 Blender 或 Houdini 中打开当前工作版本")


def ingestors(dcc, path, reference=False):
    flag = "referencable" if reference else "importable"
    return {
        name: cls
        for name, cls in dcc.ingests.items()
        if not getattr(cls, "bundle", False)
        and getattr(cls, flag, False)
        and path.suffix.lower() in cls.valid_extensions
    }


def ingest_file(
    dcc, path, category, metadata, namespace, element=None, reference=False
):
    """Use the current host registry, including compatible Commons extensions."""
    if not path.is_file():
        raise FileNotFoundError(path)
    if active_file(dcc) == path:
        raise ValueError("不能将场景导入自身")
    choices = ingestors(dcc, path, reference)
    if element not in choices:
        if len(choices) != 1:
            raise ValueError("无法确定兼容的宿主导入器，请检查插件与依赖")
        element = next(iter(choices))
    plugin = choices[element]()
    plugin.category = category
    plugin.metadata = metadata
    plugin.namespace = namespace
    plugin.ingest_path = str(path)
    if reference:
        plugin.reference()
    else:
        plugin.bring_in()
    if plugin.state != "success":
        raise RuntimeError(getattr(plugin, "message", "") or "宿主未完成导入")


class SceneStates(ShotStates):
    """Isolate the selected version. Import states resolve a different upstream work."""

    def __init__(self, manager, path, dcc=None):
        self.project, self.root = manager.project, manager.root
        self.scene = self.path(path)
        self.source = self.scene.relative_to(self.root).as_posix()
        self.work, self.version, _ = manager.resolve({"source": self.source})
        self.task = self.work.parent_task
        self.dcc = dcc
        self.document = self._file(self.version)
        self.file = self.document.file
        self.origin = "独立状态"
        if self.document.original is not None:
            self.rows = self._read(self.document.data)
        else:
            text = scene_property(dcc) if self.active else None
            self.rows = self._matching(manager)
            self.origin = "从交接队列读取" if self.rows else "未保存"
            if text:
                try:
                    self.rows = self._read(json.loads(text), rebase=True)
                    self.origin = "场景内快照"
                except (ValueError, TypeError, KeyError, AttributeError):
                    self.origin += " · 已略过不匹配的快照"
        self._order()

    def _file(self, number):
        path = (
            f"scene_states/{int(self.task.id)}/{int(self.work.id)}/"
            f"v{int(number):03d}.json"
        )
        return ProjectFile(self.project, path, {"schema": SCHEMA, "rows": []})

    @property
    def active(self):
        return active_file(self.dcc) == self.scene

    def _matching(self, manager):
        items = []
        for row in manager.rows:
            if row["action"] == "Input":
                if row["dest"] != self.work.category:
                    continue
                try:
                    source, *_ = manager.resolve(row)
                except (ValueError, OSError):
                    continue
                if source.task_id != self.task.id:
                    continue
            elif row["source"] != self.source:
                continue
            items.append(deepcopy(row))
        return items

    def _order(self):
        # Folder order is the visible execution order; imports always precede exports.
        groups = {True: {}, False: {}}
        seen = set()
        for row in self.rows:
            uid = row.setdefault("uid", uuid4().hex)
            if not isinstance(uid, str) or uid in seen:
                raise ValueError("状态标识冲突")
            seen.add(uid)
            key = row.get("folder", "")
            groups[row["action"] == "Input"].setdefault(key, []).append(row)
        self.rows[:] = [
            r
            for section in groups.values()
            for group in section.values()
            for r in group
        ]

    def _read(self, data, rebase=False):
        if (
            data.get("schema") != SCHEMA
            or data.get("task") != self.task.id
            or data.get("work") != self.work.id
        ):
            raise ValueError("状态不属于当前工作")
        if not rebase and data.get("version") != self.version:
            raise ValueError("工作版本与场景状态不符")
        result = []
        for item in data["rows"]:
            row = deepcopy(item)
            if rebase:
                row = {k: v for k, v in row.items() if k in FIELDS}
                if row["action"] != "Input":
                    row["source"] = self.source
            if row["action"] not in ("Input", "Publish", *shot_outputs.ACTIONS):
                raise ValueError("不支持的状态类型")
            if row["action"] != "Input" and row["source"] != self.source:
                raise ValueError("不能使用其他场景导出")
            if row["action"] == "Input" and row.get("dest") != self.work.category:
                raise ValueError("接收工种与当前工作不匹配")
            self.path(row["source"])
            result.append(row)
        return result

    def resolve(self, row):
        work, version, source = super().resolve(row)
        if row.get("action") == "Input":
            if work.task_id != self.task.id or row.get("dest") != self.work.category:
                raise ValueError("请选择当前任务的发布文件")
        elif source != self.scene:
            raise ValueError("导出工作版本不匹配")
        return work, version, source

    def check(self):
        self.document.check()

    def data(self, portable=False):
        rows = self.rows
        if portable:
            rows = [{k: v for k, v in row.items() if k in FIELDS} for row in rows]
        return dict(
            schema=SCHEMA,
            work=self.work.id,
            task=self.task.id,
            version=self.version,
            source=self.source,
            author=self.document.user,
            updated=timestamp(),
            rows=deepcopy(rows),
        )

    def save(self):
        self._order()
        self.document.commit(self.data())
        self.origin = "独立状态"

    def enable(self, checks):
        self.check()
        for i, flag in checks.items():
            self.rows[i]["enabled"] = bool(flag)
        self.save()

    def embed(self):
        if not self.active:
            raise ValueError("所选工作版本与当前宿主场景不一致")
        self.save()
        text = json.dumps(self.data(portable=True), ensure_ascii=False)
        if scene_property(self.dcc, text) != text:
            raise IOError("写入场景状态失败")

    def restore(self, queue=None, embedded=False):
        self.check()
        if queue is not None:
            rows = self._matching(queue)
        elif embedded:
            if not self.active or not (snapshot := scene_property(self.dcc)):
                raise ValueError("当前宿主场景没有状态快照")
            rows = self._read(json.loads(snapshot), rebase=True)
        else:
            versions = sorted(
                (v.version for v in self.work.versions if v.version < self.version),
                reverse=True,
            )
            previous = next(
                (d for n in versions if (d := self._file(n)).original is not None), None
            )
            if not previous:
                raise ValueError("没有可继承的先前版本")
            rows = self._read(previous.data, rebase=True)
        if not rows:
            raise ValueError("来源中没有适用于当前场景的步骤")
        self.rows = rows
        self.save()

    def products(self):
        for work, version, element, path in published_elements(self.task):
            if element.get("bundled") or not path.is_file():
                continue
            origin = work.get_version(version.get_property("work_version"))
            if origin is not None:
                yield (
                    work.get_abs_project_path(origin.scene_path),
                    version.version,
                    element["type"],
                    path,
                )

    def add_input(self, product, policy=None):
        source, version, element, _ = product
        self.queue(
            source,
            "Input",
            self.work.category,
            element,
            version if policy is None else policy,
        )

    def edit(self, indices, operation, value=None):
        self.check()
        selected = sorted(set(indices))
        if not selected or selected[0] < 0 or selected[-1] >= len(self.rows):
            raise ValueError("请选择状态或分组")
        updated = deepcopy(self.rows)
        if operation == "move_folder":
            first, last = selected[0], selected[-1]
            if value not in (-1, 1) or selected != list(range(first, last + 1)):
                raise ValueError("请选择完整分组")

            def group(index):
                row = updated[index]
                return row["action"] == "Input", row.get("folder", "")

            current = group(first)
            if not current[1] or selected != [
                i for i in range(len(updated)) if group(i) == current
            ]:
                raise ValueError("请选择完整分组")
            adjacent = first - 1 if value < 0 else last + 1
            if not 0 <= adjacent < len(updated) or group(adjacent)[0] != current[0]:
                return
            other = [i for i in range(len(updated)) if group(i) == group(adjacent)]
            a, b = sorted((selected, other))
            start, stop = a[0], b[-1] + 1
            updated[start:stop] = [updated[i] for i in b + a]
        elif operation == "move":
            i = selected[0]
            j = i + value
            if len(selected) != 1 or not 0 <= j < len(updated):
                return
            if (updated[j]["action"] == "Input") != (
                updated[i]["action"] == "Input"
            ) or updated[j].get("folder", "") != updated[i].get("folder", ""):
                raise ValueError("只能在同一个分组内移动")
            updated.insert(j, updated.pop(i))
        elif operation == "delete":
            for i in reversed(selected):
                del updated[i]
        else:
            for i in selected:
                row = updated[i]
                if operation == "enabled":
                    row["enabled"] = bool(value)
                elif operation == "policy" and row["action"] == "Input":
                    row["policy"] = value
                    self.plan(row)
                elif operation in ("label", "folder", "comment"):
                    row[operation] = (
                        title(value, 4000 if operation == "comment" else 100)
                        if value.strip()
                        else ""
                    )
                else:
                    raise ValueError("不支持此操作")
        self.rows = updated
        self.save()

    def preview(self, only=None):
        for i, src, dst, state, error in super().preview(only):
            if (
                not error
                and self.rows[i]["action"] != "Input"
                and self.active
                and self.dcc.is_modified()
            ):
                state, error = "需保存", "宿主场景有未保存的修改，请先保存工作版本"
            yield i, src, dst, state, error

    def run(self, only=None, comment="", runner=None):
        errors = self.preflight(only)
        if errors:
            raise ValueError("\n".join(errors))
        if not self.document.original:
            self.save()
        super().run(only, comment, runner)

    def ingest(self, index, reference=False):
        self.check()
        if not self.active:
            raise ValueError("请先在宿主打开此工作版本")
        row = self.rows[index]
        if not row["enabled"] or row["action"] != "Input":
            raise ValueError("请选择启用的导入状态")
        work, number, published = self.plan(row)
        ingest_file(
            self.dcc,
            published,
            work.category,
            work.get_metadata(work.parent_task),
            work.publish.name,
            row["element"],
            reference,
        )
        row["ingested"] = {
            "version": number,
            "path": published.relative_to(self.root).as_posix(),
            "reference": reference,
            "time": timestamp(),
        }
        self.save()
        return published
