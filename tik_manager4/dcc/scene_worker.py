"""Headless shot checks. Executed by Blender or hython, never by a shell.

Request and response are local JSON files, not project-defined commands.
Only new, adjacent staging scenes can be saved. The main process registers
a normal Tik work version after the staged copy survives a fresh read.
"""

import json
import os
from pathlib import Path
from runpy import run_path


def same_path(left, right):
    return Path(left).resolve() == Path(right).resolve()


def dependency_paths(paths):
    """Include referenced USD layers and assets even if the root is unchanged."""
    files = set(paths)
    missing = {p for p in files if not Path(p).exists()}
    for name in list(files - missing):
        path = Path(name)
        if path.suffix.lower() not in {".usd", ".usda", ".usdc"} or not path.is_file():
            continue
        from pxr import UsdUtils

        layers, assets, unresolved = UsdUtils.ComputeAllDependencies(str(path))
        files.update(
            str(Path(layer.realPath).resolve()) for layer in layers if layer.realPath
        )
        files.update(str(Path(asset).resolve()) for asset in assets)
        missing.update(f"{path.name} · {asset}" for asset in unresolved)
    return sorted(files), sorted(missing)


def dependency_stamps(paths):
    """Small file signatures for known scene inputs, not an exhaustive resolver."""
    stamps = {}
    for path in set(paths):
        try:
            stat = Path(path).stat()
            stamps[path] = [stat.st_size, stat.st_mtime_ns]
        except FileNotFoundError:
            stamps[path] = None
    return stamps


def export_with_dependencies(request, inspect, export):
    paths = inspect()["dependencies"]
    before = dependency_stamps(paths)
    report = export(request["export"], Path(request["result_usd"]))
    if before != dependency_stamps(paths):
        raise RuntimeError("External inputs changed during USD export")
    report["dependencies"] = before
    return report


def build_scene(request):
    """Build a private staging file without opening an existing scene."""
    import re
    from math import ceil

    path = Path(request["scene"]).resolve()
    if (
        not re.fullmatch(r"TIKstage_[a-f0-9]{32}\.(blend|hip|hiplc)", path.name)
        or path.exists()
    ):
        raise ValueError("Invalid new scene path")
    files = [Path(p).resolve(strict=True) for p in request["inputs"]]
    spec = request["build"]
    start = spec["start_frame"] - spec["pre_handle"]
    end = spec["end_frame"] + spec["post_handle"]
    fps = spec["fps"]
    if path.suffix == ".blend":
        import bpy

        bpy.ops.wm.read_factory_settings(use_empty=True)
        s = bpy.context.scene
        s.frame_end = end
        s.frame_start = start
        s.frame_end = end
        s.render.fps = ceil(fps)
        s.render.fps_base = ceil(fps) / fps
        s.render.resolution_x, s.render.resolution_y = spec["resolution"]
        s.render.resolution_percentage = 100
        s.frame_set(start)
        for src in files:
            relative = bpy.path.relpath(str(src), start=str(path.parent))
            import_collection(
                dict(kind="new", name=src.stem.rsplit("_v", 1)[0]), src, relative
            )
        cameras = [o for o in s.objects if o.type == "CAMERA"]
        if len(cameras) == 1:
            s.camera = cameras[0]
        bpy.context.preferences.filepaths.save_version = 0
        bpy.ops.wm.save_as_mainfile(filepath=str(path), relative_remap=False)
        return blender({}, path, None)

    import hou

    hou.hipFile.clear(suppress_save_prompt=True)
    hou.setFps(fps)
    hou.playbar.setFrameRange(start, end)
    hou.playbar.setPlaybackRange(start, end)
    hou.setFrame(start)
    network = hou.node("/stage")
    previous = None
    for src in files:
        layer = network.createNode("sublayer", "IN_" + src.stem.rsplit("_v", 1)[0])
        if previous is not None:
            layer.setInput(0, previous)
        relative = Path(os.path.relpath(src, path.parent)).as_posix()
        layer.parm("filepath1").set("$HIP/" + relative)
        previous = layer
    settings = network.createNode("rendersettings", "TIK_SETTINGS")
    # A fresh Houdini 22 LOP derives height from the initial aspect ratio.
    # Author explicit shot dimensions on our newly created node only.
    for parm, value in zip(settings.parmTuple("resolution"), spec["resolution"]):
        if parm.isLocked():
            parm.lock(False)
        parm.deleteAllKeyframes()
        parm.set(value)
    if previous is not None:
        settings.setInput(0, previous)
    out = settings.createOutputNode("null", "OUT_" + request["shot"])
    out.setDisplayFlag(True)
    network.layoutChildren()
    key = out.path()
    hou.hipFile.save(str(path))
    report = houdini({}, path, None)
    output = hou.node(key)
    stage = output.stage()
    if stage is None or output.errors() or stage.GetCompositionErrors():
        raise RuntimeError("Solaris output did not compose")
    prim = stage.GetPrimAtPath(hou.parm("/stage/TIK_SETTINGS/primpath").eval())
    if not prim or list(prim.GetAttribute("resolution").Get()) != spec["resolution"]:
        raise RuntimeError("Missing Solaris resolution")
    return report


def inspect_usd(path, spec, fps):
    from pxr import Usd, UsdGeom

    stage = Usd.Stage.Open(str(path))
    if not stage:
        raise ValueError("Failed to read the exported USD")
    types = {}
    for prim in stage.Traverse():
        key = prim.GetTypeName() or "Prim"
        types[key] = types.get(key, 0) + 1
    if not types or (spec["kind"] == "camera" and not types.get("Camera")):
        raise ValueError("USD output has no selected data")
    if (stage.GetStartTimeCode(), stage.GetEndTimeCode()) != (
        spec["start"],
        spec["end"],
    ):
        raise ValueError("Exported USD has unexpected frame range")
    if abs(stage.GetTimeCodesPerSecond() - fps) > 0.001:
        raise ValueError("Exported USD has unexpected frame rate")
    return dict(
        prims=types,
        fps=fps,
        axis=str(UsdGeom.GetStageUpAxis(stage)),
        meters=UsdGeom.GetStageMetersPerUnit(stage),
    )


def export_blender(spec, target):
    import bpy

    s = bpy.context.scene
    camera = spec["kind"] == "camera"
    if camera:
        obj = s.objects.get(spec["key"])
        if not obj or obj.type != "CAMERA":
            raise ValueError("Camera no longer exists")
        bpy.ops.object.select_all(action="DESELECT")
        obj.hide_set(False)
        obj.hide_select = False
        obj.select_set(True)
        if list(bpy.context.selected_objects) != [obj]:
            raise RuntimeError("Unable to isolate selected camera")
    elif spec["kind"] != "collection" or spec["key"] not in bpy.data.collections:
        raise ValueError("Select a camera or collection")
    s.frame_start, s.frame_end = spec["start"], spec["end"]
    # This copy lives in an isolated subprocess. Never write the open .blend.
    result = bpy.ops.wm.usd_export(
        filepath=str(target),
        export_animation=True,
        selected_objects_only=camera,
        collection="" if camera else spec["key"],
        export_materials=False,
        convert_world_material=False,
        export_lights=False,
        export_hair=False,
        export_volumes=False,
        export_meshes=not camera,
        export_curves=not camera,
        export_armatures=False,
        convert_orientation=True,
        export_global_up_selection="Y",
    )
    if "FINISHED" not in result:
        raise RuntimeError("Blender export did not finish")
    return inspect_usd(target, spec, s.render.fps / s.render.fps_base)


def export_stage(spec, target):
    import hou

    node = hou.node(spec["key"])
    if not node or node.parent() != hou.node("/stage") or spec["kind"] != "lop":
        raise ValueError("Select a top-level Solaris output")
    if (
        node.type().category() != hou.lopNodeTypeCategory()
        or node.type().name() == "usd_rop"
    ):
        raise ValueError("Not a LOP output")
    stage = node.stage()
    if not stage or node.errors() or stage.GetCompositionErrors():
        raise ValueError("Solaris node has an invalid USD composition")
    rop = node.createOutputNode("usd_rop", "TIK_EXPORT")
    rop.parm("lopoutput").set(target.as_posix())
    rop.parm("savestyle").set("flattenstage")
    rop.parm("trange").set("normal")
    rop.parm("savetimeinfo").set(True)
    for key, value in (("f1", spec["start"]), ("f2", spec["end"]), ("f3", 1)):
        rop.parm(key).deleteAllKeyframes()
        rop.parm(key).set(value)
    rop.parm("execute").pressButton()
    if rop.errors():
        raise RuntimeError("\n".join(rop.errors()))
    return inspect_usd(target, spec, hou.fps())


def import_collection(request, src, relative):
    """Keep imported content under one managed, locally owned collection."""
    import bpy

    kind, key = request["kind"], request.get("key", "")
    s = bpy.context.scene
    active_name = None
    if kind == "collection":
        col = bpy.data.collections[key]
        owned = list(col.objects)
        if (
            not col.get("tik_owner")
            or col.children
            or not owned
            or any(
                ob.get("tik_owner") != col.get("tik_owner")
                or len(ob.users_collection) != 1
                or any(child not in owned for child in ob.children)
                for ob in owned
            )
        ):
            raise RuntimeError(
                "Collection contains untracked objects or external children"
            )
        if s.camera in owned:
            active_name = s.camera.name
        # Reject external constraints, drivers and cross-scene references.
        permitted = set(owned) | {col, s}
        if any(
            set(users) - permitted for users in bpy.data.user_map(subset=owned).values()
        ):
            raise RuntimeError("External data depends on the managed objects")
        for obj in owned:
            bpy.data.objects.remove(obj, do_unlink=True)
    else:
        from uuid import uuid4

        col = bpy.data.collections.new("TIK_" + request["name"])
        col["tik_owner"] = uuid4().hex
        s.collection.children.link(col)
    # Release orphaned cache datablocks before re-importing a managed product.
    for cache in list(bpy.data.cache_files):
        if (
            kind == "collection"
            and not cache.users
            and cache.filepath
            and same_path(bpy.path.abspath(cache.filepath), request["old"])
        ):
            bpy.data.batch_remove(ids=[cache])
    existing = {o.as_pointer() for o in bpy.data.objects}
    start, end, current, camera = s.frame_start, s.frame_end, s.frame_current, s.camera
    fps, base = s.render.fps, s.render.fps_base
    if src.suffix.lower() == ".abc":
        result = bpy.ops.wm.alembic_import(filepath=str(src), set_frame_range=False)
    else:
        result = bpy.ops.wm.usd_import(
            filepath=str(src), set_frame_range=False, import_usd_preview=True
        )
    imported = [o for o in bpy.data.objects if o.as_pointer() not in existing]
    if "FINISHED" not in result or not imported:
        raise RuntimeError("No objects were imported")
    if active_name:
        camera = next(
            (o for o in imported if o.type == "CAMERA" and o.name == active_name), None
        )
        if not camera:
            raise RuntimeError("The updated product must preserve the active camera")
    for obj in imported:
        parents = list(obj.users_collection)
        if col not in parents:
            col.objects.link(obj)
        for parent in parents:
            if parent != col:
                parent.objects.unlink(obj)
        obj["tik_owner"] = col["tik_owner"]
    col["tik_input_path"] = relative
    key, kind = col.name, "collection"
    s.camera = camera
    s.frame_start, s.frame_end = start, end
    s.render.fps, s.render.fps_base = fps, base
    s.frame_set(current)
    return key, kind


def blender(request, scene, output):
    import bpy

    def inspect():
        s = bpy.context.scene
        refs = []
        for kind, items in (
            ("cache", bpy.data.cache_files),
            ("library", bpy.data.libraries),
        ):
            for item in items:
                if getattr(item, "library", None) or getattr(item, "parent", None):
                    continue
                if not item.filepath:
                    continue
                path = Path(bpy.path.abspath(item.filepath)).resolve()
                refs.append(
                    dict(kind=kind, key=item.name, path=str(path), exists=path.exists())
                )
        for col in bpy.data.collections:
            if col.library or not col.get("tik_input_path"):
                continue
            path = Path(bpy.path.abspath(col["tik_input_path"])).resolve()
            refs.append(
                dict(
                    kind="collection",
                    key=col.name,
                    path=str(path),
                    exists=path.exists(),
                )
            )
        deps = {
            str(Path(p).resolve())
            for p in bpy.utils.blend_paths(absolute=True, packed=False)
            if p
        }
        exports = [("camera", o.name) for o in s.objects if o.type == "CAMERA"]
        exports += [
            ("collection", c.name)
            for c in s.collection.children_recursive
            if c.all_objects and not c.library
        ]
        deps.update(r["path"] for r in refs)
        deps, missing = dependency_paths(deps)
        return dict(
            exports=exports,
            range=[s.frame_start, s.frame_end],
            fps=s.render.fps / s.render.fps_base,
            resolution=[s.render.resolution_x, s.render.resolution_y],
            percentage=s.render.resolution_percentage,
            camera=s.camera.name if s.camera else "",
            objects=len(s.objects),
            refs=refs,
            missing=missing,
            dependencies=deps,
        )

    def load(path):
        bpy.ops.wm.open_mainfile(filepath=str(path), load_ui=False, use_scripts=False)
        if not same_path(bpy.data.filepath, path):
            raise RuntimeError("Blender did not open the requested scene")

    load(scene)
    if request.get("inspect_media") or request.get("media"):
        return media_module()["execute"](request, inspect(), dependency_stamps)
    if request.get("export"):
        return export_with_dependencies(request, inspect, export_blender)
    before = inspect()
    if not output:
        return before
    src = Path(request["input"]).resolve(strict=True)
    relative = bpy.path.relpath(str(src), start=str(scene.parent))
    kind, key = request["kind"], request.get("key", "")
    if kind != "new":
        check_binding(before, request)
    if kind == "library" and src.suffix.lower() == ".blend":
        lib = bpy.data.libraries[key]
        lib.filepath = relative
        lib.reload()
        if any(o.is_missing for o in bpy.data.objects if o.library == lib):
            raise ValueError("New library is missing linked objects")
    elif kind == "cache" and src.suffix.lower() in (".abc", ".usd", ".usdc", ".usda"):
        cache = bpy.data.cache_files[key]
        cache.filepath = relative
    elif kind in ("collection", "new") and src.suffix.lower() in (
        ".usda",
        ".usd",
        ".usdc",
        ".abc",
    ):
        key, kind = import_collection(request, src, relative)
    else:
        raise ValueError("Unsupported Blender binding or product format")
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.wm.save_as_mainfile(filepath=str(output), copy=True, relative_remap=False)
    load(output)
    after = inspect()
    if not any(
        r["kind"] == kind
        and same_path(r["path"], src)
        and (kind == "library" or r["key"] == key)
        for r in after["refs"]
    ):
        raise RuntimeError("Blender reference did not survive reload")
    if set(after["missing"]) - set(before["missing"]):
        raise RuntimeError("Missing dependencies after save")
    if any(after[k] != before[k] for k in ("fps", "range", "resolution", "camera")):
        raise RuntimeError("Input changed shot settings")
    return after


def check_binding(before, request):
    for ref in before["refs"]:
        if ref["kind"] == request["kind"] and ref["key"] == request["key"]:
            if same_path(ref["path"], request["old"]):
                return
            break
    raise ValueError("Binding changed. Inspect the scene again.")


def houdini(request, scene, output):
    import hou

    def inspect():
        refs = []
        for node in hou.node("/").allSubChildren(recurse_in_locked_nodes=False):
            if node.type().name().split("::")[0] not in (
                "sublayer",
                "reference",
                "usdimport",
                "alembic",
                "file",
            ):
                continue
            for parm in node.parms():
                if not (
                    parm.name() in ("file", "fileName")
                    or (
                        parm.name().startswith("filepath") and parm.name()[8:].isdigit()
                    )
                ):
                    continue
                value = parm.evalAsString()
                if not value or Path(value).suffix.lower() not in (
                    ".usdc",
                    ".usd",
                    ".usda",
                    ".abc",
                ):
                    continue
                path = Path(value)
                if not path.is_absolute():
                    path = Path(hou.getenv("HIP")) / path
                path = path.resolve()
                refs.append(
                    dict(
                        key=parm.path(),
                        kind="parm",
                        path=str(path),
                        exists=path.is_file(),
                        animated=bool(parm.keyframes()),
                    )
                )
        deps, missing = dependency_paths(r["path"] for r in refs)
        stage = hou.node("/stage")
        exports = (
            [
                ("lop", n.path())
                for n in stage.children()
                if n.type().category() == hou.lopNodeTypeCategory()
                and n.type().name() != "usd_rop"
            ]
            if stage
            else []
        )
        settings = hou.node("/stage/TIK_SETTINGS")
        resolution = (
            list(settings.parmTuple("resolution").eval())
            if (
                settings
                and settings.type().name().split("::")[0] == "rendersettings"
                and settings.parmTuple("resolution")
            )
            else None
        )
        return dict(
            exports=exports,
            range=list(hou.playbar.frameRange()),
            fps=hou.fps(),
            resolution=resolution,
            refs=refs,
            missing=missing,
            dependencies=deps,
        )

    def load(path):
        hou.hipFile.load(
            str(path), suppress_save_prompt=True, ignore_load_warnings=False
        )
        if not same_path(hou.hipFile.path(), path):
            raise RuntimeError("Houdini did not open the requested scene")

    load(scene)
    if request.get("inspect_media") or request.get("media"):
        return media_module()["execute"](request, inspect(), dependency_stamps)
    if request.get("export"):
        return export_with_dependencies(request, inspect, export_stage)
    before = inspect()
    if not output:
        return before
    src = Path(request["input"]).resolve(strict=True)
    ext = src.suffix.lower()
    usd = {".usd", ".usdc", ".usda"}
    if request["kind"] == "new" and ext in usd:
        node = hou.node("/stage").createNode("sublayer", "IN_" + request["name"])
        node.moveToGoodPosition()
        parm = node.parm("filepath1")
    else:
        check_binding(before, request)
        parm = hou.parm(request["key"])
        node = parm.node()
        old = Path(request["old"]).suffix.lower()
        if (
            parm.keyframes()
            or parm.isLocked()
            or not ((old in usd and ext in usd) or old == ext == ".abc")
        ):
            raise ValueError("Houdini parameter is locked, animated or incompatible")
    relative = Path(os.path.relpath(src, scene.parent)).as_posix()
    parm.set("$HIP/" + relative)
    parm_path = parm.path()

    def verify():
        p = hou.parm(parm_path)
        if not p or not same_path(p.evalAsString(), src):
            raise RuntimeError("Houdini binding changed on reload")
        n = p.node()
        summary = {}
        if n.type().category() == hou.lopNodeTypeCategory():
            stage = n.stage()
            if stage is None:
                raise RuntimeError("No USD stage")
            for prim in stage.Traverse():
                key = prim.GetTypeName() or "Prim"
                summary[key] = summary.get(key, 0) + 1
        else:
            n.cook(force=True)
        if n.errors():
            raise RuntimeError("\n".join(n.errors()))
        return summary

    verify()
    hou.hipFile.save(str(output))
    load(output)
    result = inspect()
    result["prims"] = verify()
    if result["range"] != before["range"] or result["fps"] != before["fps"]:
        raise RuntimeError("Shot range changed during Houdini save")
    return result


def media_module():
    return run_path(str(Path(__file__).with_name("media_worker.py")))


def main(request):
    if request.get("build"):
        return build_scene(request)
    scene = Path(request["scene"]).resolve(strict=True)
    output = Path(request["output"]).resolve() if request.get("output") else None
    if output and (
        output.parent != scene.parent
        or output.exists()
        or output.suffix != scene.suffix
        or not output.name.startswith("TIKstage_")
    ):
        raise ValueError("Invalid staging scene")
    if scene.suffix.lower() == ".blend":
        return blender(request, scene, output)
    if scene.suffix.lower() in (".hip", ".hiplc"):
        return houdini(request, scene, output)
    raise ValueError("Unsupported host")


if __name__ == "__main__":
    import traceback

    job = Path(os.environ["TIK_SHOT_REQUEST"])
    viewport = os.getenv("TIK_VIEWPORT_JOB") == "1"
    try:
        if viewport:
            media_module()["hide_viewport_window"]()
        result = main(json.loads(job.read_text(encoding="utf-8")))
        response = {"data": result}
    except Exception:
        response = {"error": traceback.format_exc()}
    job.with_suffix(".result").write_text(
        json.dumps(response, ensure_ascii=False), encoding="utf-8"
    )
    if viewport:
        media_module()["close_viewport"]()
