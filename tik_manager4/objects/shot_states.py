"""Ordered, project-local handoffs using Tik work versions and published elements."""

import hashlib
import json
import os
import re
from pathlib import Path
from uuid import uuid4
import shutil
from tempfile import TemporaryDirectory

from tik_manager4.objects import shot_outputs
from tik_manager4.objects.shot_profile import check_spec, expand, profile, validate

CATEGORIES = ("Layout", "Animation", "Fx", "Lighting", "Comp")
FORMATS = {
    ".blend": "blender",
    ".hip": "houdini",
    ".hiplc": "houdini",
    ".casc": "standalone",
    ".usd": "standalone",
    ".usdc": "standalone",
    ".usda": "standalone",
    ".abc": "standalone",
    ".fbx": "standalone",
    ".glb": "standalone",
    ".obj": "standalone",
    ".vdb": "standalone",
    ".usdz": "standalone",
}


def token(value):
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,47}", value) or re.fullmatch(
        r"(?i:con|prn|aux|nul|com\d|lpt\d|.*_v\d+)", value
    ):
        raise ValueError(
            "名称需以英文字母开头，不加版本号，限英文、数字、下划线、短横线"
        )
    return value


def digest(path):
    result = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1048576), b""):
            result.update(chunk)
    return result.hexdigest()


def published_elements(task):
    """Read the same numbered elements as the native publish browser."""
    for category in task.categories.values():
        for work in category.works.values():
            work.publish.scan_publish_versions()
            for pub in sorted(
                work.publish.get_versions(), key=lambda v: v.version, reverse=True
            ):
                if pub.version > 0:
                    for element in pub.elements:
                        path = Path(
                            pub.get_element_path(element["type"], relative=False)
                        )
                        yield work, pub, element, path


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

    def check_project(self):
        if Path(self.project.absolute_path).resolve() != self.root:
            raise RuntimeError("已切换项目，请重新打开")
        if self.project.check_permissions(level=1) == -1:
            raise PermissionError("请登录有写权限的 Tik 用户")

    def check(self):
        self.check_project()
        if (self.file.read_bytes() if self.file.exists() else None) != self.original:
            raise RuntimeError("状态已被其他窗口更新，请重新打开")

    def save(self):
        self.check()
        tmp = self.file.with_suffix("." + uuid4().hex + ".tmp")
        data = json.dumps(self.rows, ensure_ascii=False, indent=2).encode()
        tmp.write_bytes(data)
        tmp.replace(self.file)
        self.original = data

    def departments(self):
        definitions = self.project.category_definitions.properties
        allowed = [
            name
            for name, data in definitions.items()
            if data.get("type") == "shot" and not data.get("archived")
        ]
        return [c for c in CATEGORIES if c in allowed] + [
            c for c in allowed if c not in CATEGORIES
        ]

    def shot(self, sequence, shot, start, end, fps, categories=None, settings=None):
        self.check()
        if self.project.settings.get("management_driven", False):
            raise PermissionError("请在项目关联的管理平台中创建镜头")
        token(sequence)
        if not re.fullmatch(r"SH[0-9]{3,6}", shot) or start > end or not 0 < fps <= 240:
            raise ValueError("检查镜头号 SH046、帧段和帧率")
        allowed = self.departments()
        categories = list(allowed if categories is None else categories)
        if not categories or any(c not in allowed for c in categories):
            raise ValueError("至少选择一个当前项目可用的镜头工种")
        for name in categories:
            token(name)
            if name.casefold() in ("inputs", "tikdatabase"):
                raise ValueError("工种与系统目录冲突")
        metadata = dict(start_frame=start, end_frame=end, fps=fps)
        if settings is not None:
            metadata.update(
                pre_handle=settings.get("pre_handle", 0),
                post_handle=settings.get("post_handle", 0),
            )
            if "resolution" in settings:
                metadata["resolution"] = settings["resolution"]
            check_spec(metadata, allow_inherited_resolution=True)
        rules = profile(self.project)
        paths = validate(rules, sequence, shot, categories)
        folders = [paths[key] for key in ("render", "cache", "review", "assembly")]
        parent = "Sequences/" + sequence
        if self.project.find_sub_by_path("Sequences") in (None, -1):
            raise ValueError("请先使用 Asset-Sequence 模板建项目")
        if self.project.find_sub_by_path(parent) in (None, -1):
            self.project.create_sub_project(
                sequence, parent_path="Sequences", mode="shot"
            )
        sub = self.project.find_sub_by_path(parent)
        sub.scan_tasks()
        if shot in sub.tasks:
            raise ValueError("镜头已存在，原数据保留")
        task = self.project.create_task(
            shot, categories=categories, parent_path=parent, metadata_overrides=metadata
        )
        if not task or task == -1:
            raise RuntimeError("无法创建镜头，请检查项目权限")
        for name in (*categories, "Inputs", *folders):
            self.path(f"{parent}/{shot}/{name}").mkdir(parents=True, exist_ok=True)
        return task

    def folder(self, task, name=""):
        context = dict(shot=task.name, sequence=task.parent_sub.name)
        if name.lower() in ("render", "cache", "review", "assembly"):
            key = name.lower()
            name = validate(
                profile(self.project), categories=task.categories, **context
            )[key]
        return self.path(Path(task.parent_sub.path) / task.name / name)

    def work_label(self, task, category, label):
        return token(
            expand(
                "label",
                profile(self.project)["label"],
                shot=task.name,
                sequence=task.parent_sub.name,
                category=category,
                name=token(label),
            )
        )

    def predict(self, task, category, label, source):
        suffix = Path(source).suffix.lower()
        if suffix not in FORMATS:
            raise ValueError("不支持的文件")
        cat = task.categories[category]
        name = cat.construct_name(self.work_label(task, category, label))
        dcc = FORMATS[suffix]
        existing = next(
            (w for w in cat.all_works.values() if w.dcc == dcc and w.name == name), None
        )
        version = existing.get_last_version() + 1 if existing else 1
        return self.path(
            Path(cat.get_relative_work_path(override_dcc=dcc))
            / name
            / f"{name}_v{version:03d}{Path(source).suffix}"
        )

    def add(self, task, category, label, source, notes=""):
        self.check()
        src = Path(source).resolve(strict=True)
        if not src.is_file() or src.suffix.lower() not in FORMATS:
            raise ValueError("不支持的文件")
        cat = task.categories[category]
        target = self.predict(task, category, label, src)
        if target.exists():
            raise FileExistsError(f"版本路径已被占用，保留原文件 {target}")
        work = cat.create_work_from_path(
            self.work_label(task, category, label),
            str(src),
            override_dcc=FORMATS[src.suffix.lower()],
            notes=notes.strip() or "Imported: " + src.name,
        )
        version = work.get_version(work.get_last_version())
        target = Path(work.get_abs_project_path(version.scene_path)).resolve()
        if digest(src) != digest(target):
            raise IOError("文件复制校验失败")
        return target

    def queue(
        self,
        file,
        action,
        dest="Fx",
        element="snapshot",
        policy="latest",
        comment="",
        export=None,
    ):
        self.check()
        source = Path(file).resolve().relative_to(self.root).as_posix()
        if action not in ("Publish", "Input"):
            raise ValueError(action)
        row = dict(source=source, action=action, dest=dest, enabled=True)
        row["comment"] = comment.strip()
        if action == "Input":
            row.update(element=token(element), policy=policy)
        if export is not None:
            if action != "Publish" or Path(source).suffix.lower() not in (
                ".blend",
                ".hip",
                ".hiplc",
            ):
                raise ValueError("请选择 Blender 或 Houdini 工作版本")
            self.validate_export(export)
            element = "usd"
            row.update(export=export, element=element)
        work, _, _ = self.resolve(row)
        if action == "Input" and token(dest) not in work.parent_task.categories:
            raise ValueError("接收工种不属于来源镜头")
        if action == "Input" and len(Path(source).parts) < 5:
            raise ValueError("请选择镜头下的工作文件")
        if any(
            r["source"] == source
            and r["action"] == action
            and r.get("element", "snapshot") == element
            and (action == "Publish" or dest == r["dest"])
            for r in self.rows
        ):
            raise ValueError("该步骤已存在")
        self.rows.append(row)
        self.save()

    @staticmethod
    def validate_export(spec):
        if (
            spec.get("kind") not in ("camera", "collection", "lop")
            or not isinstance(spec.get("key"), str)
            or not spec["key"]
            or any(type(spec.get(k)) is not int for k in ("start", "end"))
            or not 0 <= spec["end"] - spec["start"] < 100000
        ):
            raise ValueError("检查 USD 导出目标和帧段")

    def resolve(self, row):
        if row.get("export"):
            self.validate_export(row["export"])
        source = self.path(row["source"])
        if row.get("action") in shot_outputs.ACTIONS:
            shot_outputs.validate(source, row["action"], row.get("media"))
        if not source.is_file():
            raise FileNotFoundError(source)
        work, version = self.project.find_work_by_absolute_path(str(source))
        if not work:
            raise ValueError("请选择已入库的 Tik 工作版本")
        return work, version, source

    @staticmethod
    def snapshots(work, element="snapshot"):
        work.publish.scan_publish_versions()
        return sorted(
            (
                p
                for p in work.publish.versions
                if p.version > 0 and p.get_element_path(element)
            ),
            key=lambda p: p.version,
            reverse=True,
        )

    def plan(self, row):
        work, version, source = self.resolve(row)
        if row["action"] == "Publish" or row["action"] in shot_outputs.ACTIONS:
            return work, version, source
        element = row.get("element", "snapshot")
        pubs = self.snapshots(work, element)
        policy = row.get("policy", "latest")
        if policy == "promoted":
            pubs = [p for p in pubs if p.is_promoted()]
        elif policy != "latest":
            pubs = [p for p in pubs if p.version == policy]
        if not pubs:
            raise ValueError(
                f"等待上游发布 {element}" if policy == "latest" else "指定发布版不存在"
            )
        pub = pubs[0]
        return (
            work,
            pub.version,
            self.path(pub.get_element_path(element, relative=False)),
        )

    def destination(self, row, work, version, source):
        dest = token(row["dest"])
        if dest not in work.parent_task.categories:
            raise ValueError("未知接收工种")
        shot = self.path(row["source"]).parents[3]
        element = token(row.get("element", "snapshot"))
        product = work.name if element == "snapshot" else f"{work.name}_{element}"
        rule = profile(self.project)["input"]
        path = expand(
            "input",
            rule,
            department=dest,
            work=product,
            version=f"{version:03d}",
            ext=source.suffix.lstrip("."),
            shot=shot.name,
            sequence=shot.parent.name,
        )
        return self.path(shot / path)

    def publish_path(self, row, work, source, number):
        prefix, suffix = (
            ("USD", ".usdc") if row.get("export") else ("SNAPSHOT", source.suffix)
        )
        return self.path(
            Path(work.publish.get_publish_project_folder())
            / f"{prefix}_{work.name}_v{number:03d}{suffix}"
        )

    def store_dependencies(self, report):
        """Keep project paths relative so copied projects stay self-contained."""
        stored = {}
        for name, stamp in report.get("dependencies", {}).items():
            path = Path(name)
            if path.is_relative_to(self.root):
                path = path.relative_to(self.root)
            stored[path.as_posix()] = stamp
        report["dependencies"] = stored

    def changed_dependencies(self, row):
        info = row.get("media_info", row.get("usd_info", {}))
        for name, previous in info.get("dependencies", {}).items():
            path = Path(name)
            if not path.is_absolute():
                path = self.path(path)
            try:
                stat = path.stat()
                current = [stat.st_size, stat.st_mtime_ns]
            except FileNotFoundError:
                current = None
            if current != previous:
                yield name

    def unchanged(self, row, work, version, source, checksum, read_hash=digest):
        """Use the same skip decision for execution and preview."""
        if not row.get("output") or row.get("version") != version:
            return False
        old = self.path(row["output"])
        if row["action"] == "Input" and old != self.destination(
            row, work, version, source
        ):
            return False
        if row.get("export") and (
            row.get("published_export", row["export"]) != row["export"]
            or any(self.changed_dependencies(row))
        ):
            return False
        return (
            old.is_file()
            and row.get("source_hash", row.get("hash")) == checksum
            and row.get("hash") == read_hash(old)
        )

    @staticmethod
    def selected(index, only):
        return only is None or (
            index == only if isinstance(only, int) else index in only
        )

    def preview(self, only=None):
        """Preview version numbers for enabled rows without reserving them."""
        self.check()
        pending, counters, hashes, destinations = {}, {}, {}, {}
        media_targets = set()

        def read_hash(path):
            if path not in hashes:
                hashes[path] = digest(path)
            return hashes[path]

        for i, row in enumerate(self.rows):
            if not row["enabled"] or not self.selected(i, only):
                continue
            source = target = None
            try:
                work, version, source = self.resolve(row)
                if row["action"] in shot_outputs.ACTIONS:
                    target, status = shot_outputs.preview(
                        self, row, work, source, read_hash, media_targets
                    )
                    yield i, source, target, status, None
                    continue
                group = (source.parent, row.get("element", "snapshot"))
                if row["action"] == "Publish":
                    checksum = read_hash(source)
                    if self.unchanged(row, work, version, source, checksum, read_hash):
                        yield (
                            i,
                            source,
                            self.path(row["output"]),
                            "内容一致，跳过",
                            None,
                        )
                        continue
                    work.publish.scan_publish_versions()
                    number = (
                        counters.get(source.parent, work.publish.get_last_version()) + 1
                    )
                    target = self.publish_path(row, work, source, number)
                    if target.exists():
                        raise ValueError(f"发布路径已被占用 {target}")
                    counters[source.parent] = number
                    pending[group] = (
                        number,
                        target,
                        None if row.get("export") else checksum,
                    )
                    status = f"将发布 v{number:03d}"
                else:
                    if row.get("policy", "latest") == "latest" and group in pending:
                        version, source, checksum = pending[group]
                    else:
                        work, version, source = self.plan(row)
                        checksum = read_hash(source)
                    target = self.destination(row, work, version, source)
                    if target in destinations and destinations[target] != source:
                        raise ValueError(f"多个不同产物指向同一文件 {target}")
                    destinations[target] = source
                    status = f"将接收 v{version:03d}"
                    if target.exists():
                        if checksum is None or read_hash(target) != checksum:
                            raise ValueError(f"接收路径已被占用 {target}")
                        status = "内容一致，复用"
                yield i, source, target, status, None
            except (OSError, ValueError) as exc:
                yield i, source, target, "需处理", f"{i + 1} · {exc}"

    def preflight(self, only=None):
        return [error for *_, error in self.preview(only) if error]

    def status(self, row):
        try:
            work, version, source = self.plan(row)
            if not source.is_file():
                return "上游文件缺失"
            if row["action"] in shot_outputs.ACTIONS:
                return shot_outputs.state(self, work, row, source)
            if row.get("output") and self.path(row["output"]).is_file():
                if (
                    row.get("export")
                    and row.get("published_export", row["export"]) != row["export"]
                ):
                    return "导出设置已变更"
                if row.get("export") and any(self.changed_dependencies(row)):
                    return "外部依赖已变更"
                if row["action"] == "Input" and self.path(
                    row["output"]
                ) != self.destination(row, work, version, source):
                    return "有更新"
                stat = self.path(row["output"]).stat()
                if "output_stamp" in row and row["output_stamp"] != stat.st_mtime_ns:
                    return "产物已变动"
                if (
                    row.get("version") == version
                    and row.get("stamp") == source.stat().st_mtime_ns
                ):
                    return "已完成"
                return "有更新"
            return "待执行"
        except (ValueError, OSError) as exc:
            return str(exc)

    def _publish(self, work, version, source, row, comment, runner):
        from tik_manager4.objects.publisher import SnapshotPublisher

        with TemporaryDirectory(prefix="tik-publish-") as folder:
            product, element = source, "snapshot"
            if row.get("export"):
                from tik_manager4.objects.scene_handoff import export_product

                product, report = export_product(source, row["export"], folder, runner)
                element = "usd"
                self.check()
                if digest(source) != row["source_hash"]:
                    raise IOError("导出过程中源场景改变")
                self.store_dependencies(report)
                row["usd_info"] = report
                if any(self.changed_dependencies(row)):
                    raise IOError("导出后外部依赖已变化，请重新检查")
                row["published_export"] = row["export"].copy()
            checksum = digest(product)
            # The native version panel reuses the project's publisher without
            # resetting source_path. Keep our temporary export local to this step.
            pub = SnapshotPublisher(self.project)
            pub.work_object, pub.work_version, pub.source_path = (
                work,
                version,
                str(product),
            )
            pub.resolve(element_type=element)
            target = self.publish_path(row, work, source, pub.publish_version)
            if target.exists():
                raise FileExistsError(f"发布路径已被占用 {target}")
            pub.reserve()
            try:
                pub.extract()
                extractor = pub.extractors[element]
                if extractor.state != "success":
                    raise RuntimeError(extractor.message)
                if digest(Path(extractor.resolve_output())) != checksum:
                    raise IOError("发布期间源文件有变化")
            except Exception:
                pub.discard()
                raise
            pub.publish(
                notes=row.get("comment", "").strip()
                or comment.strip()
                or "State Manager: " + source.name
            )
            work.publish.scan_publish_versions()
            release = work.publish.get_version(pub.publish_version)
            row["published"] = pub.publish_version
            return self.path(
                release.get_element_path(element, relative=False)
            ), checksum

    def run(self, only=None, comment="", runner=None):
        self.check()
        for index, row in enumerate(self.rows):
            if not self.selected(index, only):
                continue
            self.check()
            if not row["enabled"]:
                continue
            work, version, source = self.plan(row)
            checksum = digest(source)
            if row["action"] in shot_outputs.ACTIONS:
                shot_outputs.run(
                    self, work, version, source, row, checksum, comment, runner
                )
                continue
            if self.unchanged(row, work, version, source, checksum):
                old = self.path(row["output"])
                stamps = dict(
                    stamp=source.stat().st_mtime_ns, output_stamp=old.stat().st_mtime_ns
                )
                if any(row.get(k) != v for k, v in stamps.items()):
                    row.update(stamps)
                    self.save()
                continue
            if row["action"] == "Publish":
                staged = dict(row, source_hash=checksum)
                target, checksum = self._publish(
                    work, version, source, staged, comment, runner
                )
                row.update(staged)
            else:
                target = self.destination(row, work, version, source)
                target.parent.mkdir(parents=True, exist_ok=True)
                if not target.exists():
                    temp = target.with_name(f".tik-{uuid4().hex}.part")
                    try:
                        with temp.open("xb") as out, source.open("rb") as src:
                            shutil.copyfileobj(src, out)
                        if digest(temp) != checksum:
                            raise IOError("接收过程中上游文件已变化")
                        # Install without replacement. Windows rename also works on
                        # SMB volumes that do not expose NTFS hard links.
                        if os.name == "nt":
                            temp.rename(target)
                        else:
                            target.hardlink_to(temp)
                    finally:
                        temp.unlink(missing_ok=True)
            if digest(target) != checksum:
                raise IOError(f"目标文件不一致，保留原件: {target}")
            if row["action"] == "Input":
                row["source_hash"] = checksum
            row.update(
                version=version,
                hash=checksum,
                stamp=source.stat().st_mtime_ns,
                output_stamp=target.stat().st_mtime_ns,
                output=target.relative_to(self.root).as_posix(),
            )
            self.save()
