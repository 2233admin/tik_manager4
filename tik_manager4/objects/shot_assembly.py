"""Compose pinned Tik publishes into versioned USD department layers."""

from collections import defaultdict
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from uuid import uuid4

from tik_manager4.objects.shot_profile import shot_spec
from tik_manager4.objects.shot_states import digest, published_elements

MODES = ("all", "camera", "scene")
SCHEMA = "tik.shot.1"


def _usd():
    try:
        from pxr import Sdf, Tf, Usd, UsdGeom, UsdUtils
    except (ImportError, OSError) as exc:
        raise RuntimeError("USD 组装需要当前 Python 提供 OpenUSD（pxr）") from exc
    return Sdf, Tf, Usd, UsdGeom, UsdUtils


def _relative(path, parent):
    return Path(os.path.relpath(path, parent)).as_posix()


def _check_stage(stage):
    if not stage:
        raise ValueError("无法打开 USD")
    errors = stage.GetCompositionErrors()
    if errors:
        raise ValueError(str(errors[0]))


def _timing(spec):
    first, last = spec["start_frame"], spec["end_frame"]
    if (
        not isinstance(first, int)
        or not isinstance(last, int)
        or first > last
        or not spec["fps"]
    ):
        raise ValueError("请先设置镜头帧段和帧率")
    return first - spec["pre_handle"], last + spec["post_handle"], spec["fps"]


def _metadata(layer, spec, axis, meters):
    first, last, fps = _timing(spec)
    layer.defaultPrim = "Shot"
    layer.startTimeCode = first
    layer.endTimeCode = last
    layer.framesPerSecond = layer.timeCodesPerSecond = fps
    layer.pseudoRoot.SetInfo("upAxis", axis)
    layer.pseudoRoot.SetInfo("metersPerUnit", meters)


def _inspect(path, mode, spec):
    _, _, Usd, UsdGeom, UsdUtils = _usd()
    stage = Usd.Stage.Open(str(path))
    _check_stage(stage)
    root = stage.GetRootLayer()
    first, last, fps = _timing(spec)
    if stage.HasAuthoredTimeCodeRange() and (
        stage.GetStartTimeCode() > first or stage.GetEndTimeCode() < last
    ):
        raise ValueError(f"{path.name} 未覆盖 {first}–{last}")
    if root.HasFramesPerSecond() or root.HasTimeCodesPerSecond():
        if not all(
            math.isclose(n, fps)
            for n in (stage.GetTimeCodesPerSecond(), stage.GetFramesPerSecond())
        ):
            raise ValueError(f"{path.name} 帧率与镜头 {fps} fps 不符")
    layers, assets, missing = UsdUtils.ComputeAllDependencies(str(path))
    if missing:
        raise ValueError(f"{path.name} 缺少依赖 · {missing[0]}")
    dependencies = {Path(layer.realPath) for layer in layers if layer.realPath}
    dependencies.update(Path(asset) for asset in assets)
    dependencies.add(path)
    cameras = [p.GetPath() for p in stage.Traverse() if p.IsA(UsdGeom.Camera)]
    if mode == "camera" and len(cameras) != 1:
        raise ValueError(f"{path.name} 需有且仅有一台相机，实际 {len(cameras)} 台")
    roots = [p.GetPath() for p in stage.GetPseudoRoot().GetChildren()]
    muted = []
    if mode == "scene":
        muted = cameras
    elif mode == "camera":
        # Keep every ancestor transform, including animated camera rigs.
        for ancestor in cameras[0].GetPrefixes():
            parent = stage.GetPrimAtPath(ancestor.GetParentPath())
            muted.extend(
                child.GetPath()
                for child in parent.GetChildren()
                if child.GetPath() != ancestor
            )
        muted.extend(
            child.GetPath() for child in stage.GetPrimAtPath(cameras[0]).GetChildren()
        )
    roots = [r for r in roots if r not in muted]
    if not roots:
        raise ValueError(f"{path.name} 没有可引用的根图元")
    return dict(
        roots=[str(r) for r in roots],
        muted=[str(p) for p in muted if p.pathElementCount > 1],
        cameras=[] if mode == "scene" else [str(c) for c in cameras],
        axis=str(UsdGeom.GetStageUpAxis(stage)),
        meters=UsdGeom.GetStageMetersPerUnit(stage),
    ), dependencies


class Assembly:
    def __init__(self, manager, task):
        self.manager, self.task = manager, task
        self.folder = manager.folder(task, "Assembly")
        self.filename = f"{task.name}.usda"
        self.entry = self.folder / self.filename
        self.spec = shot_spec(task)

    def catalog(self):
        """Group by Tik work and element, keeping the publish number explicit."""
        groups = defaultdict(list)
        for work, pub, element, path in published_elements(self.task):
            if element.get("bundled") or path.suffix.lower() not in (
                ".usd",
                ".usda",
                ".usdc",
            ):
                continue
            key = f"{work.id}/{element['type']}"
            groups[key].append(
                dict(
                    key=key,
                    version=pub.version,
                    work=work.name,
                    department=work.category,
                    element=element["type"],
                    creator=pub.creator,
                    promoted=pub.is_promoted(),
                    path=self.manager.path(path)
                    .relative_to(self.manager.root)
                    .as_posix(),
                )
            )
        return dict(groups)

    def versions(self):
        if not self.folder.is_dir():
            return []
        return sorted(
            int(p.name[1:])
            for p in self.folder.iterdir()
            if re.fullmatch(r"v\d{3,}", p.name) and (p / "manifest.json").is_file()
        )

    def directory(self, version):
        if not isinstance(version, int) or version < 1:
            raise ValueError("请选择组装版本")
        return self.manager.path(self.folder / f"v{version:03d}")

    def read(self, version):
        data = json.loads(
            (self.directory(version) / "manifest.json").read_text(encoding="utf-8")
        )
        if (
            data["schema"] != SCHEMA
            or data["task"] != self.task.id
            or data["version"] != version
        ):
            raise ValueError("组装清单与当前任务或版本不匹配")
        return data

    def _fingerprints(self, paths):
        result = {}
        for path in sorted(paths):
            file = self.manager.path(path)
            name = file.relative_to(self.manager.root)
            if {"LIVE", "PROMOTED"}.intersection(p.upper() for p in name.parts):
                raise ValueError(f"依赖指向可变别名，请指定编号版本 · {name}")
            if not file.is_file():
                raise FileNotFoundError(file)
            result[name.as_posix()] = digest(file)
        return result

    def plan(self, picks):
        """Resolve selections against the current task."""
        if not picks:
            raise ValueError("请至少选择一个已发布的 USD")
        _timing(self.spec)
        catalog = self.catalog()
        sources, dependencies, seen = [], set(), set()
        camera_count = 0
        for key, version, mode in picks:
            if key in seen or mode not in MODES:
                raise ValueError("同一工作和类型只能选一个版本")
            seen.add(key)
            entry = next(
                (e for e in catalog.get(key, ()) if e["version"] == version), None
            )
            if not entry:
                raise ValueError(f"本任务没有该发布 · {key} v{version:03d}")
            info, deps = _inspect(self.manager.path(entry["path"]), mode, self.spec)
            if sources and (
                info["axis"] != sources[0]["axis"]
                or not math.isclose(info["meters"], sources[0]["meters"])
            ):
                raise ValueError(f"{entry['work']} 轴向或长度单位与其他发布不符")
            camera_count += len(info["cameras"])
            sources.append(dict(entry, **info, mode=mode))
            dependencies.update(deps)
        if camera_count > 1:
            raise ValueError(
                f"选中了 {camera_count} 台相机。只保留一个相机来源，其他选「排除相机」"
            )
        return dict(
            schema=SCHEMA,
            task=self.task.id,
            spec=self.spec,
            sources=sources,
            dependencies=self._fingerprints(dependencies),
            camera_count=camera_count,
            axis=sources[0]["axis"],
            meters=sources[0]["meters"],
        )

    def _compose(self, directory, plan):
        Sdf, Tf, Usd, UsdGeom, _ = _usd()
        layers = directory / "layers"
        layers.mkdir()
        groups = defaultdict(list)
        for item in plan["sources"]:
            groups[item["department"]].append(item)
        root = Sdf.Layer.CreateAnonymous(".usda")
        _metadata(root, plan["spec"], plan["axis"], plan["meters"])
        files = []
        for dept, entries in sorted(groups.items()):
            name = Tf.MakeValidIdentifier(dept)
            target = layers / f"{name}.usda"
            if target.exists():
                raise ValueError(f"工种名转换成 USD 后重复 · {dept}")
            layer = Usd.Stage.CreateNew(str(target))
            layer.SetDefaultPrim(layer.DefinePrim("/Shot", "Xform"))
            _metadata(layer.GetRootLayer(), plan["spec"], plan["axis"], plan["meters"])
            mounts = set()
            for item in entries:
                mount = f"/Shot/{name}/" + Tf.MakeValidIdentifier(
                    item["work"] + "_" + item["element"]
                )
                if mount in mounts:
                    raise ValueError(f"图元名冲突 · {mount}")
                mounts.add(mount)
                path = self.manager.path(item["path"])
                relative = _relative(path, layers)
                for prim in item["roots"]:
                    # Keep animated parent transforms by referencing the root.
                    entry = layer.DefinePrim(mount + prim)
                    entry.GetReferences().AddReference(relative, Sdf.Path(prim))
                for prim in item["muted"]:
                    layer.OverridePrim(mount + prim).SetActive(False)
            _check_stage(layer)
            layer.GetRootLayer().Save()
            files.append(target.relative_to(directory).as_posix())
        root.subLayerPaths = files
        result = directory / self.filename
        root.Export(str(result))
        return files + [self.filename]

    @staticmethod
    def _readback(path, data):
        _, _, Usd, UsdGeom, _ = _usd()
        stage = Usd.Stage.Open(str(path))
        _check_stage(stage)
        cameras, meshes = [], 0
        for prim in stage.Traverse():
            if prim.IsA(UsdGeom.Camera):
                cameras.append(str(prim.GetPath()))
            if prim.IsA(UsdGeom.Mesh):
                meshes += 1
        if len(cameras) != data["camera_count"]:
            raise ValueError("合成相机数量与预检不符")
        if (
            stage.GetStartTimeCode(),
            stage.GetEndTimeCode(),
            stage.GetTimeCodesPerSecond(),
        ) != _timing(data["spec"]):
            raise ValueError("合成的帧段或帧率不符")
        return dict(cameras=cameras, meshes=meshes)

    def verify(self, version):
        data = self.read(version)
        directory = self.directory(version)
        for name, expected in data["layers"].items():
            path = self.manager.path(directory / name)
            path.relative_to(directory)
            if digest(path) != expected:
                raise ValueError(f"组装层已修改 · {name}")
        for name, expected in data["dependencies"].items():
            if digest(self.manager.path(name)) != expected:
                raise ValueError(f"发布文件或依赖已修改 · {name}")
        if self._readback(directory / self.filename, data) != data["result"]:
            raise ValueError("重开后场景内容与清单不符")
        return data

    def publish(self, picks, note="", expected=None):
        self.manager.check_project()
        if self.task.is_modified() or self.spec != shot_spec(self.task):
            raise RuntimeError("镜头参数已更改，请刷新")
        plan = self.plan(picks)
        if expected is not None and expected != plan:
            raise RuntimeError("检查后发布文件或参数有变，请重新检查")
        versions = self.versions()
        if versions:
            latest = self.read(versions[-1])
            if all(latest[key] == value for key, value in plan.items()):
                return self.verify(versions[-1])
        version = max(versions, default=0) + 1
        directory = self.directory(version)
        self.folder.mkdir(parents=True, exist_ok=True)
        if directory.exists():
            raise FileExistsError(directory)
        # Stage at the same depth as vNNN so all reference paths survive the rename.
        with TemporaryDirectory(dir=self.folder, prefix=".tik-stage-") as staging:
            temp = Path(staging)
            files = self._compose(temp, plan)
            result = self._readback(temp / self.filename, plan)
            data = dict(
                plan,
                version=version,
                note=note.strip(),
                result=result,
                author=str(self.task.guard.user),
                created=datetime.now(timezone.utc).isoformat(),
                layers={name: digest(temp / name) for name in files},
            )
            if self._fingerprints(plan["dependencies"]) != plan["dependencies"]:
                raise RuntimeError("写入时依赖发生变化，请重新检查")
            (temp / "manifest.json").write_text(
                json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            temp.rename(directory)
        return self.verify(version)

    def current(self):
        if not self.entry.exists():
            return None
        Sdf, *_ = _usd()
        root = Sdf.Layer.OpenAsAnonymous(str(self.entry))
        meta = root.customLayerData if root else {}
        if meta.get("tikTask") != str(self.task.id) or meta.get("schema") != SCHEMA:
            raise ValueError("当前入口文件不属于本任务的组装，已保留原文件")
        version = int(meta["tikVersion"])
        if list(root.subLayerPaths) != [f"v{version:03d}/{self.filename}"]:
            raise ValueError("组装入口被外部修改")
        return version

    def activate(self, version, expected):
        """Switch the small composition entry only. Numbered revisions never change."""
        self.manager.check_project()
        data = self.verify(version)
        Sdf, *_ = _usd()
        root = Sdf.Layer.CreateAnonymous(".usda")
        _metadata(root, data["spec"], data["axis"], data["meters"])
        root.customLayerData = dict(
            schema=SCHEMA, tikTask=str(self.task.id), tikVersion=version
        )
        root.subLayerPaths = [f"v{version:03d}/{self.filename}"]
        temp = self.folder / f".{uuid4().hex}.usda"
        lock = self.folder / ".tik-current.lock"
        lock.touch(exist_ok=False)
        try:
            if self.current() != expected:
                raise RuntimeError("当前组装已切换，请刷新后重试")
            root.Export(str(temp))
            self._readback(temp, data)
            temp.replace(self.entry)
        finally:
            temp.unlink(missing_ok=True)
            lock.unlink()
        return self.entry

    def package(self, version, destination):
        """Resolve a private copy with only pinned files before writing the ZIP."""
        from zipfile import ZIP_DEFLATED, ZipFile
        import shutil

        Sdf, _, _, _, UsdUtils = _usd()
        data = self.verify(version)
        destination = Path(destination)
        if destination.exists():
            raise FileExistsError(f"文件已存在 · {destination.name}")
        directory = self.directory(version)
        files = {self.manager.path(k): v for k, v in data["dependencies"].items()}
        files.update(
            {self.manager.path(directory / k): v for k, v in data["layers"].items()}
        )
        files[directory / "manifest.json"] = None
        with TemporaryDirectory(prefix="tik-shot-") as scratch:
            folder = Path(scratch).resolve()
            for source, expected in files.items():
                target = folder / source.relative_to(self.manager.root)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, target)
                if expected and digest(target) != expected:
                    raise RuntimeError(f"打包时文件发生变化 · {source.name}")
            root = Sdf.Layer.CreateAnonymous(".usda")
            _metadata(root, data["spec"], data["axis"], data["meters"])
            root.subLayerPaths = [
                (directory / self.filename).relative_to(self.manager.root).as_posix()
            ]
            entry = folder / self.filename
            if entry.exists():
                raise ValueError("入口名称与依赖文件冲突")
            root.Export(str(entry))
            layers, assets, missing = UsdUtils.ComputeAllDependencies(str(entry))
            paths = [layer.realPath for layer in layers if layer.realPath] + list(
                assets
            )
            if missing or any(
                not Path(p).resolve().is_relative_to(folder) for p in paths
            ):
                raise ValueError("组装含缺失或指向包外的依赖，请先修正源发布中的路径")
            if self._readback(entry, data) != data["result"]:
                raise ValueError("打包后的场景与组装清单不符")
            stream = destination.open("xb")
            try:
                with stream, ZipFile(stream, "w", compression=ZIP_DEFLATED) as archive:
                    for path in sorted(folder.rglob("*")):
                        if path.is_file():
                            archive.write(path, path.relative_to(folder).as_posix())
            except Exception:
                destination.unlink(missing_ok=True)
                raise
        return destination
