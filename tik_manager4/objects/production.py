"""Project records use Tik identities and the cross-process file lock."""

from copy import deepcopy
from datetime import date, datetime, timezone
import json
from pathlib import Path
from uuid import uuid4

from tik_manager4.external import filelock


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def title(value, limit=100):
    text = str(value).strip()
    if not text or len(text) > limit or any(ord(c) < 32 for c in text):
        raise ValueError(f"请填写 1 至 {limit} 个字符的单行名称")
    return text


def tasks(project):
    """Include both assets and shots, including nested sequences."""
    stack = [project]
    while stack:
        node = stack.pop()
        node.scan_tasks()
        yield from node.tasks.values()
        stack.extend(reversed(list(node.subs.values())))


def task_name(task):
    return f"{task.parent_sub.path} / {task.name}".strip(" /")


class ProjectFile:
    """A small JSON document, scoped to the original project even if the UI switches."""

    def __init__(self, project, filename, default):
        self.project = project
        self.root = Path(project.absolute_path).resolve()
        folder = Path(project.database_path).resolve()
        self.file = (folder / filename).resolve()
        self.file.relative_to(folder)
        self.original = self.read()
        self.data = (
            json.loads(self.original)
            if self.original is not None
            else deepcopy(default)
        )
        if (
            not isinstance(self.data, dict)
            or self.data.get("schema") != default["schema"]
        ):
            raise ValueError(f"无法读取 {self.file.name} 的数据版本")

    @property
    def user(self):
        return self.project.guard.user

    def read(self):
        try:
            return self.file.read_bytes()
        except FileNotFoundError:
            return None

    def check(self, level=1):
        if Path(self.project.absolute_path).resolve() != self.root:
            raise RuntimeError("已切换项目，请重新打开")
        if self.project.check_permissions(level) != 1:
            raise PermissionError("当前账号无此操作权限")
        if self.original != self.read():
            raise RuntimeError("其他窗口已修改记录，请刷新后重试")

    def commit(self, updated, level=1):
        self.check(level)
        payload = json.dumps(
            updated, indent=2, ensure_ascii=False, allow_nan=False
        ).encode("utf-8")
        self.file.parent.mkdir(parents=True, exist_ok=True)
        temp = self.file.with_suffix(f".{uuid4().hex}.tmp")
        with filelock.FileLock(str(self.file) + ".lock", timeout=3):
            self.check(level)
            try:
                temp.write_bytes(payload)
                temp.replace(self.file)
            finally:
                temp.unlink(missing_ok=True)
        self.data, self.original = updated, payload

    def task(self, task_id):
        task = self.project.find_task_by_id(task_id)
        if task in (None, -1):
            raise ValueError("原任务已删除或不可见")
        return task


class Assignments(ProjectFile):
    """One assignment per Tik task and department, independent of display names."""

    statuses = ("待开始", "进行中", "待审", "需修改", "已完成", "暂停")

    def __init__(self, project):
        super().__init__(project, "assignments.json", {"schema": 1, "items": {}})

    @property
    def users(self):
        commons = self.project.guard.commons
        return sorted(commons.get_users(), key=str.casefold)

    @staticmethod
    def key(task, category):
        return f"{task.id}/{category}"

    def save(self, task, category, artist, start="", due="", status="待开始", note=""):
        self.check()
        if self.project.settings.get("management_driven"):
            raise PermissionError("此项目由外部管理平台分派，请在原平台编辑")
        if category not in self.task(task.id).categories:
            raise ValueError("任务没有该工种")
        if status not in self.statuses:
            raise ValueError("无效的任务状态")
        key = self.key(task, category)
        edited = deepcopy(self.data)
        old = edited["items"].get(key)
        changes = {"artist": artist.strip(), "start": start.strip(), "due": due.strip()}
        scheduling = not old or any(v != old[k] for k, v in changes.items())
        if scheduling or old["artist"] != self.user or status == "已完成":
            self.check(2)
        if changes["artist"] and changes["artist"] not in self.users:
            raise ValueError("请在当前 Commons 中选择用户")
        try:
            first, last = (
                date.fromisoformat(changes[k]) if changes[k] else None
                for k in ("start", "due")
            )
            if any(
                dt and changes[key] != dt.isoformat()
                for dt, key in ((first, "start"), (last, "due"))
            ):
                raise ValueError
        except ValueError as error:
            raise ValueError("日期格式为 YYYY-MM-DD") from error
        if first and last and first > last:
            raise ValueError("截止日期早于开始日期")
        item = edited["items"].setdefault(
            key, {"task": task.id, "category": category, "history": []}
        )
        event = dict(actor=self.user, time=timestamp(), status=status, **changes)
        if note.strip():
            event["note"] = note.strip()[:4000]
        item.update(event)
        item["history"].append(event)
        self.commit(edited)
        return key

    def records(self, mine=False, status=None, overdue=False, today=None):
        today = (today or date.today()).isoformat()
        for key, item in self.data["items"].items():
            if (
                mine
                and item["artist"] != self.user
                or status
                and item["status"] != status
            ):
                continue
            late = bool(
                item["due"] and item["due"] < today and item["status"] != "已完成"
            )
            if not overdue or late:
                yield key, item, late
