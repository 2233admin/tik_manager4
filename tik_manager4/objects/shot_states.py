"""Ordered, project-local handoffs using Tik work versions and snapshot publishes."""
import hashlib
import json
import re
from pathlib import Path
from uuid import uuid4

CATEGORIES = ("Layout", "Animation", "Fx", "Lighting", "Comp")
FORMATS = {".blend": "blender", ".hip": "houdini", ".hiplc": "houdini",
           ".casc": "standalone", ".usd": "standalone", ".usdc": "standalone",
           ".usda": "standalone", ".abc": "standalone", ".fbx": "standalone"}


def token(value):
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,47}", value) or re.fullmatch(
            r"(?i:con|prn|aux|nul|com\d|lpt\d|.*_v\d+)", value):
        raise ValueError("名称需以英文字母开头，不加版本号，限英文、数字、下划线、短横线")
    return value


def digest(path):
    result = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1048576), b""):
            result.update(chunk)
    return result.hexdigest()


class ShotStates:
    def __init__(self, project):
        self.project = project
        self.root = Path(project.absolute_path).resolve()
        self.file = Path(project.database_path) / "shot_states.json"
        self.original = self.file.read_bytes() if self.file.exists() else None
        self.rows = json.loads(self.original) if self.original else []

    def path(self, relative):
        path = (self.root / relative).resolve()
        path.relative_to(self.root)
        return path

    def check(self):
        if Path(self.project.absolute_path).resolve() != self.root:
            raise RuntimeError("已切换项目，请重新打开")
        if (self.file.read_bytes() if self.file.exists() else None) != self.original:
            raise RuntimeError("状态已被其他窗口更新，请重新打开")
        if self.project.check_permissions(level=1) == -1:
            raise PermissionError("请登录有写权限的 Tik 用户")

    def save(self):
        self.check()
        tmp = self.file.with_suffix("." + uuid4().hex + ".tmp")
        data = json.dumps(self.rows, ensure_ascii=False, indent=2).encode()
        tmp.write_bytes(data)
        tmp.replace(self.file)
        self.original = data

    def shot(self, sequence, shot, start, end, fps):
        self.check()
        token(sequence)
        if not re.fullmatch(r"SH[0-9]{3,6}", shot) or start > end or not 0 < fps <= 240:
            raise ValueError("检查镜头号 SH046、帧段和帧率")
        parent = "Sequences/" + sequence
        if self.project.find_sub_by_path("Sequences") in (None, -1):
            raise ValueError("请先使用 Asset-Sequence 模板建项目")
        if self.project.find_sub_by_path(parent) in (None, -1):
            self.project.create_sub_project(sequence, parent_path="Sequences", mode="shot")
        sub = self.project.find_sub_by_path(parent)
        sub.scan_tasks()
        if shot in sub.tasks:
            raise ValueError("镜头已存在，原数据保留")
        task = self.project.create_task(shot, categories=list(CATEGORIES), parent_path=parent,
            metadata_overrides=dict(start_frame=start, end_frame=end, fps=fps))
        if not task or task == -1:
            raise RuntimeError("无法创建镜头，请检查项目权限")
        for name in (*CATEGORIES, "Inputs", "Cache", "Render", "Review"):
            self.path(f"{parent}/{shot}/{name}").mkdir(parents=True, exist_ok=True)
        return task

    def add(self, task, category, label, source):
        self.check()
        src = Path(source).resolve(strict=True)
        if not src.is_file() or src.suffix.lower() not in FORMATS:
            raise ValueError("不支持的文件")
        cat = task.categories[category]
        work = cat.create_work_from_path(token(label), str(src),
            override_dcc=FORMATS[src.suffix.lower()], notes="Imported: " + src.name)
        version = work.get_version(work.get_last_version())
        target = Path(work.get_abs_project_path(version.scene_path)).resolve()
        if digest(src) != digest(target):
            raise IOError("文件复制校验失败")
        return target

    def queue(self, file, action, dest="Fx"):
        self.check()
        source = Path(file).resolve().relative_to(self.root).as_posix()
        if action not in ("Publish", "Input") or dest not in CATEGORIES:
            raise ValueError(action)
        row = dict(source=source, action=action, dest=dest, enabled=True)
        self.resolve(row)
        if action == "Input" and len(Path(source).parts) < 5:
            raise ValueError("请选择镜头下的工作文件")
        if any(r["source"] == source and r["action"] == action and
               (action == "Publish" or dest == r["dest"]) for r in self.rows):
            raise ValueError("该步骤已存在")
        self.rows.append(row)
        self.save()

    def resolve(self, row):
        source = self.path(row["source"])
        if not source.is_file():
            raise FileNotFoundError(source)
        work, version = self.project.find_work_by_absolute_path(str(source))
        if not work:
            raise ValueError("请选择已入库的 Tik 工作版本")
        return work, version, source

    @staticmethod
    def snapshots(work):
        work.publish.scan_publish_versions()
        return sorted((p for p in work.publish.versions if p.version > 0 and p.get_element_path("snapshot")),
                      key=lambda p: p.version, reverse=True)

    def plan(self, row):
        work, version, source = self.resolve(row)
        if row["action"] == "Publish":
            return work, version, source
        pubs = self.snapshots(work)
        policy = row.get("policy", "latest")
        if policy == "promoted":
            pubs = [p for p in pubs if p.is_promoted()]
        elif policy != "latest":
            pubs = [p for p in pubs if p.version == policy]
        if not pubs:
            raise ValueError("等待上游快照发布" if policy == "latest" else "指定发布版不存在")
        pub = pubs[0]
        return work, pub.version, self.path(pub.get_element_path("snapshot", relative=False))

    def preflight(self, only=None):
        """Read-only checks. A preceding publish can supply a missing latest input."""
        self.check()
        pending, errors = set(), []
        for i, row in enumerate(self.rows):
            if not row["enabled"] or (only is not None and i != only):
                continue
            try:
                _, _, source = self.resolve(row)
                if row["action"] == "Publish":
                    pending.add(source.parent)
                else:
                    if row.get("policy", "latest") == "latest" and source.parent in pending:
                        continue
                    _, _, item = self.plan(row)
                    if not item.is_file():
                        raise FileNotFoundError(item)
            except (OSError, ValueError) as exc:
                errors.append(f"{i + 1} · {exc}")
        return errors

    def status(self, row):
        try:
            _, version, source = self.plan(row)
            if not source.is_file():
                return "上游文件缺失"
            if row.get("output") and self.path(row["output"]).is_file():
                if row.get("version") == version and row.get("stamp") == source.stat().st_mtime_ns:
                    return "已完成"
                return "有更新"
            return "待执行"
        except (ValueError, OSError) as exc:
            return str(exc)

    def run(self, only=None):
        self.check()
        for index, row in enumerate(self.rows):
            if only is not None and index != only:
                continue
            self.check()
            if not row["enabled"]:
                continue
            work, version, source = self.plan(row)
            checksum = digest(source)
            if row.get("output") and row.get("version") == version:
                old = self.path(row["output"])
                if old.is_file() and row.get("hash") == checksum == digest(old):
                    row["stamp"] = source.stat().st_mtime_ns
                    self.save()
                    continue
            if row["action"] == "Publish":
                pub = self.project.snapshot_publisher
                pub.work_object, pub.work_version, pub.source_path = work, version, str(source)
                pub.resolve()
                pub.reserve()
                try:
                    pub.extract()
                    extractor = pub.extractors["snapshot"]
                    if extractor.state != "success":
                        raise RuntimeError(extractor.message)
                    if digest(Path(extractor.resolve_output())) != checksum:
                        raise IOError("发布期间源文件有变化")
                except Exception:
                    pub.discard()
                    raise
                pub.publish(notes="State Manager: " + source.name)
                work.publish.scan_publish_versions()
                release = work.publish.get_version(pub.publish_version)
                target = self.path(release.get_element_path("snapshot", relative=False))
            else:
                dest = token(row["dest"])
                shot = self.path(row["source"]).parents[3]
                target = self.path(shot / "Inputs" / dest / (work.name + f"_v{version:03d}" + source.suffix))
                target.parent.mkdir(parents=True, exist_ok=True)
                if not target.exists():
                    import shutil
                    with target.open("xb") as out, source.open("rb") as src:
                        shutil.copyfileobj(src, out)
            if digest(target) != checksum:
                raise IOError(f"目标文件不一致，保留原件: {target}")
            row.update(version=version, hash=checksum, stamp=source.stat().st_mtime_ns,
                       output=target.relative_to(self.root).as_posix())
            self.save()
