"""Local, versioned renders and camera playblasts."""

from fractions import Fraction
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import struct
from tempfile import TemporaryDirectory

from tik_manager4.objects.shot_profile import frames
from tik_manager4.objects.shot_exr import read_header

ACTIONS = {"Render": "渲染", "Playblast": "拍屏"}
FORMATS = {"png": "PNG", "exr": "EXR", "multi": "多层 EXR", "mp4": "MP4"}
ENGINES = {
    ("blender", "Render"): {
        "scene": "沿用工程",
        "cycles": "Cycles",
        "eevee": "EEVEE",
        "workbench": "Workbench",
    },
    ("blender", "Playblast"): {
        "material": "实体 · 材质色",
        "solid": "实体 · 灰模",
        "wire": "线框",
    },
    ("houdini", "Render"): {"karma": "Karma CPU"},
    ("houdini", "Playblast"): {
        "smooth": "平滑着色",
        "flat": "平面着色",
        "wire": "线框",
    },
}
MANIFEST = ".tik-media.json"
LIGHT_PASSES = {
    "diffuse_direct": "漫反射直接光",
    "diffuse_indirect": "漫反射间接光",
    "glossy_direct": "高光直接光",
    "glossy_indirect": "高光间接光",
    "emit": "自发光",
}


def host_for(source):
    if source.suffix.lower() in (".hip", ".hiplc"):
        return "houdini"
    if source.suffix.lower() == ".blend":
        return "blender"
    raise ValueError("请先选择 Blender 或 Houdini 工作场景")


def description(spec):
    width, height = spec["size"]
    return (
        f"{spec['name']}  ·  {spec['camera']}  ·  "
        f"{spec.get('layer') or spec.get('node')}\n"
        f"{width} × {height}  ·  {spec['fps']:g} fps  ·  "
        f"F{spec['frames']}  ·  {FORMATS[spec['format']]}"
    )


def formats(host, action):
    if action == "Playblast":
        return ("mp4", "png")
    return ("png", "exr", "multi") if host == "blender" else ("exr",)


def validate(source, action, spec):
    from tik_manager4.objects.shot_states import token

    host = host_for(source)
    if action not in ACTIONS or not isinstance(spec, dict):
        raise ValueError("出图步骤无效")
    for key in ("name", "camera", "frames", "engine", "format"):
        if not isinstance(spec.get(key), str) or not spec[key].strip():
            raise ValueError(f"缺少出图设置 {key}")
    token(spec["name"])
    if spec["engine"] not in ENGINES[host, action] or spec["format"] not in formats(
        host, action
    ):
        raise ValueError("检查引擎或输出格式")
    size = spec.get("size")
    if (
        not isinstance(size, list)
        or len(size) != 2
        or not all(type(x) is int and 4 <= x <= 65536 for x in size)
    ):
        raise ValueError("输出宽高须在 4–65536 之间")
    if spec["format"] == "mp4" and any(x % 2 for x in size):
        raise ValueError("H.264 输出宽高需为偶数")
    if type(spec.get("samples")) is not int or not 0 <= spec["samples"] <= 65536:
        raise ValueError("采样值无效")
    fps = spec.get("fps")
    if type(fps) not in (float, int) or not math.isfinite(fps) or not 0 < fps <= 240:
        raise ValueError("帧率无效")
    if host == "blender":
        if not isinstance(spec.get("layer"), str) or not spec["layer"]:
            raise ValueError("请指定视图层")
    else:
        node = spec.get("node")
        if not isinstance(node, str) or (
            node != "/obj" and not re.fullmatch(r"/stage/[^/]+", node)
        ):
            raise ValueError("请选择顶层 Solaris 输出或 /obj")
        if node == "/obj" and action == "Render":
            raise ValueError("Karma 渲染请选择 Solaris 输出")
        if not spec["camera"].startswith("/"):
            raise ValueError("请选择场景中的相机路径")
    numbers = frames(spec["frames"])
    extra = spec.get("passes", [])
    if (
        not isinstance(extra, list)
        or any(not isinstance(p, str) or p not in LIGHT_PASSES for p in extra)
        or extra
        and (spec["format"] != "multi" or spec["engine"] not in ("scene", "cycles"))
    ):
        raise ValueError("附加灯光通道需要 Cycles 多层 EXR")
    if (spec.get("audio") or spec.get("stamp")) and spec["format"] != "mp4":
        raise ValueError("声音和帧号仅用于 MP4 拍屏")
    if spec.get("stamp") and fps > 100:
        raise ValueError("烧录帧号支持最高 100 fps")
    if spec.get("audio") and (
        host != "blender" or any(b - a != 1 for a, b in zip(numbers, numbers[1:]))
    ):
        raise ValueError("音轨仅支持 Blender 连续帧段")
    return numbers


def inspect(manager, source, runner=None):
    from tik_manager4.objects.scene_handoff import run_worker, _run

    source = manager.path(source)
    host_for(source)
    manager.resolve(dict(source=str(source)))
    return run_worker(dict(scene=str(source), inspect_media=True), runner or _run)


def layer_steps(spec):
    """Only the new-step dialog sends a group. Saved steps always have one layer."""
    layers = spec.get("layer")
    if not isinstance(layers, list):
        return [dict(spec)]
    if not layers or len(layers) != len(set(layers)):
        raise ValueError("未选中可用的视图层")
    return [
        dict(spec, layer=layer, name=f"{spec['name']}_L{i:02d}")
        for i, layer in enumerate(layers, 1)
    ]


def queue(manager, source, action, spec, comment="", index=None, version_up=False):
    manager.check()
    src = manager.path(source)
    steps = layer_steps(spec)
    if isinstance(spec.get("layer"), list) and (
        host_for(src) != "blender" or action != "Render" or index is not None
    ):
        raise ValueError("仅新建 Blender 渲染步骤时可同时加入多个视图层")
    key = src.relative_to(manager.root).as_posix()
    taken = {
        row["media"]["name"].casefold()
        for i, row in enumerate(manager.rows)
        if i != index and row["source"] == key and row["action"] == action
    }
    records = []
    for item in steps:
        validate(src, action, item)
        data = dict(
            source=key, action=action, media=item, comment=comment.strip(), enabled=True
        )
        manager.resolve(data)
        if item["name"].casefold() in taken:
            raise ValueError(
                f"同名步骤 {item['name']} 已存在，请编辑该步骤或改用其他名称"
            )
        records.append(data)
    updated = manager.rows.copy()
    if index is None:
        index = len(updated)
        updated.extend(records)
    else:
        row = updated[index]
        if row["action"] != action or row["source"] != key:
            raise ValueError("出图步骤已变更，请刷新")
        records[0]["enabled"] = row["enabled"]
        if version_up:
            records[0]["revision"] = row.get("revision", 0) + 1
        updated[index] = {**row, **records[0]}
    old_rows = manager.rows
    manager.rows = updated
    try:
        manager.save()
    except Exception:
        manager.rows = old_rows
        raise
    return index


def signature(row):
    payload = json.dumps(
        [row["action"], row["media"], row.get("revision", 0)], sort_keys=True
    ).encode()
    return hashlib.sha256(payload).hexdigest()


def base_path(manager, work, row):
    role = "Review" if row["action"] == "Playblast" else "Render"
    return manager.path(
        manager.folder(work.parent_task, role) / work.name / row["media"]["name"]
    )


def next_folder(parent, reserved=()):
    highest = max(
        (
            int(p.name[1:])
            for p in parent.glob("v*")
            if re.fullmatch(r"v[0-9]+", p.name)
        ),
        default=0,
    )
    target = parent / f"v{highest + 1:03d}"
    while target in reserved:
        highest += 1
        target = parent / f"v{highest + 1:03d}"
    return target


def filenames(work, row, folder, numbers):
    spec = row["media"]
    prefix = f"{work.parent_task.name}_{spec['name']}_{folder.name}"
    if spec["format"] == "mp4":
        return [prefix + ".mp4"]
    ext = "png" if spec["format"] == "png" else "exr"
    return [f"{prefix}.{number:06d}.{ext}" for number in numbers]


def state(manager, work, row, source, read_hash=None):
    """Use file stamps for UI refresh. Verify the manifest and hashes before a skip."""
    if not row.get("output"):
        return "待执行"
    if row.get("output_spec") != signature(row):
        return (
            "已请求新版"
            if row.get("revision", 0) != row.get("completed_revision", 0)
            else "设置已修改"
        )
    if any(manager.changed_dependencies(row)):
        return "外部依赖已变更"
    path = manager.path(row["output"])
    if path.parent.parent != base_path(manager, work, row):
        return "模板已修改"
    if read_hash:
        if read_hash(source) != row.get("source_hash"):
            return "有更新"
    elif source.stat().st_mtime_ns != row.get("stamp"):
        return "有更新"
    manifest = path.parent / MANIFEST
    if not path.is_file() or not manifest.is_file():
        return "产物缺失"
    if not read_hash:
        if path.stat().st_mtime_ns != row.get("output_stamp"):
            return "产物已变动"
        if row["media"]["format"] != "mp4":
            expected = set(
                filenames(work, row, path.parent, frames(row["media"]["frames"]))
            )
            expected.difference_update(p.name for p in path.parent.iterdir())
            if expected:
                return "序列缺帧或已变动"
        return "已完成"
    if read_hash(manifest) != row.get("manifest_hash"):
        return "清单已变动"
    files = json.loads(manifest.read_text(encoding="utf-8"))["files"]
    for name, expected in files.items():
        item = manager.path(path.parent / name)
        if not item.is_file() or read_hash(item) != expected:
            return "序列缺帧或已变动"
    return "已完成"


def ffmpeg_tool(name):
    tool = shutil.which(name)
    if not tool or Path(tool).resolve().parent == Path.cwd().resolve():
        raise FileNotFoundError(f"找不到 {name}，请检查 PATH")
    # Run the binary directly when PATH points at a Scoop shim. Cancelling
    # QProcess must terminate the encoder too.
    if os.name == "nt" and Path(tool).parent.name.lower() == "shims":
        binary = (
            Path(tool).parents[1]
            / "apps"
            / "ffmpeg"
            / "current"
            / "bin"
            / (name + ".exe")
        )
        if binary.is_file():
            return str(binary)
    return tool


def husk_tool():
    from tik_manager4.objects.scene_handoff import executable

    exe = executable("hython").with_name("husk.exe" if os.name == "nt" else "husk")
    if not exe.is_file():
        raise FileNotFoundError(exe)
    return str(exe)


def preview(manager, row, work, source, read_hash, reserved):
    from tik_manager4.objects.scene_handoff import executable, HOSTS

    numbers = validate(source, row["action"], row["media"])
    if state(manager, work, row, source, read_hash) == "已完成":
        return manager.path(row["output"]), "内容一致，跳过"
    executable(HOSTS[source.suffix.lower()])
    if row["media"]["format"] == "mp4":
        ffmpeg_tool("ffmpeg")
        ffmpeg_tool("ffprobe")
    if row["media"]["engine"] == "karma":
        husk_tool()
    parent = base_path(manager, work, row)
    if parent.exists() and not parent.is_dir():
        raise FileExistsError(parent)
    folder = next_folder(parent, reserved)
    reserved.add(folder)
    target = folder / filenames(work, row, folder, numbers)[0]
    return target, f"{folder.name} · {len(numbers)} 帧"


def run_command(command, folder, runner, name):
    log = folder / (name + ".log")
    env = os.environ.copy()
    for key in (
        "PYTHONHOME",
        "PYTHONPATH",
        "QT_PLUGIN_PATH",
        "QT_QPA_PLATFORM",
        "TIK_DCC",
        "TIK_EXTERNAL_SOURCES",
    ):
        env.pop(key, None)
    for key in ("HOME", "USERPROFILE"):
        if env.get("TIK_ORIGINAL_" + key):
            env[key] = env["TIK_ORIGINAL_" + key]
    code = runner(command, env, None, log)
    if code:
        tail = (
            log.read_bytes()[-1450:].decode("utf-8", "replace") if log.exists() else ""
        )
        raise RuntimeError(f"{name} 退出码 {code}\n{tail}")
    return log


def verify_image(path, size):
    if not path.is_file() or path.stat().st_size < 64:
        raise IOError(f"没有完整输出 {path.name}")
    if path.suffix == ".exr":
        try:
            actual, groups, _ = read_header(path)
        except ValueError as error:
            raise IOError(f"EXR 文件不完整 {path.name}") from error
        if actual != size or not groups:
            raise IOError(f"EXR 尺寸或 RGB 通道错误 {path.name}")
        return
    with path.open("rb") as stream:
        header = stream.read(24)
        if path.suffix == ".png":
            stream.seek(-8, 2)
            if (
                header[:8] != b"\x89PNG\r\n\x1a\n"
                or tuple(size) != struct.unpack(">II", header[16:24])
                or stream.read(4) != b"IEND"
            ):
                raise IOError(f"PNG 不完整或尺寸错误 {path.name}")


def render_karma(folder, spec, numbers, runner):
    """Run husk in batches to keep each command line bounded."""
    renderer = husk_tool()
    for start in range(0, len(numbers), 500):
        stop = start + 500
        batch = numbers[start:stop]
        command = [
            renderer,
            "-R",
            "BRAY_HdKarma",
            "-r",
            *map(str, spec["size"]),
            "-c",
            spec["camera"],
        ]
        if spec["samples"]:
            command += ["-p", str(spec["samples"])]
        command += [
            "--frame-list",
            *map(str, batch),
            "-o",
            "beauty_$F4.exr",
            "render.usdc",
        ]
        run_command(command, folder, runner, "Karma")
        for i, frame in enumerate(batch, start):
            (folder / f"beauty_{frame:04d}.exr").rename(folder / f"frame_{i:06d}.exr")


def write_stamp(folder, label, numbers, fps):
    """ASS events are timed from output indices and show the actual shot frame."""

    def at(i):
        # Events use centiseconds. Place each boundary between frame PTSs,
        # so 24/30/60 fps labels cannot lag by one frame after rounding.
        value = max(0, math.floor((i - 0.5) * 100 / fps + 0.5))
        minutes, hundredths = divmod(value, 6000)
        hours, minutes = divmod(minutes, 60)
        return f"{hours}:{minutes:02d}:{hundredths // 100:02d}.{hundredths % 100:02d}"

    header = (
        "[Script Info]\nScriptType: v4.00+\nPlayResY: 540\nPlayResX: 960\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
        "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, "
        "ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, "
        "MarginL, MarginR, MarginV, Encoding\n"
        "Style: Info,Arial,22,&H00FFFFFF,&H000000FF,&H90000000,&H90000000,"
        "0,0,0,0,100,100,0,0,3,2,0,1,12,12,12,1\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, "
        "Effect, Text\n"
    )
    safe_label = re.sub(r"[^\w.-]", "_", label)
    with (folder / "stamp.ass").open("w", encoding="utf-8") as stream:
        stream.write(header)
        for i, frame in enumerate(numbers):
            stream.write(
                f"Dialogue: 0,{at(i)},{at(i + 1)},Info,,0,0,0,,"
                f"{safe_label}   F{frame}   {fps:g} fps\n"
            )


def encode_movie(folder, spec, numbers, name, runner):
    fps = Fraction(float(spec["fps"])).limit_denominator(100000)
    command = [
        ffmpeg_tool("ffmpeg"),
        "-nostdin",
        "-v",
        "error",
        "-n",
        "-framerate",
        str(fps),
        "-start_number",
        "0",
        "-i",
        "frame_%06d.png",
    ]
    if spec.get("audio"):
        command += [
            "-i",
            "mix.wav",
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-af",
            "apad",
            "-t",
            f"{len(numbers) / float(fps):.9f}",
        ]
    if spec.get("stamp"):
        write_stamp(folder, Path(name).stem, numbers, float(fps))
        command += ["-vf", "ass=stamp.ass"]
    command += [
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-crf",
        "17",
        "-movflags",
        "+faststart",
        "preview.mp4",
    ]
    run_command(command, folder, runner, "FFmpeg")
    info = run_command(
        [
            ffmpeg_tool("ffprobe"),
            "-v",
            "quiet",
            "-show_entries",
            "stream=codec_type,width,height,nb_frames,avg_frame_rate",
            "-of",
            "json",
            "preview.mp4",
        ],
        folder,
        runner,
        "FFprobe",
    )
    streams = json.loads(info.read_text(encoding="utf-8"))["streams"]
    videos = [s for s in streams if s["codec_type"] == "video"]
    sound = any(s["codec_type"] == "audio" for s in streams)
    if (
        len(videos) != 1
        or sound != bool(spec.get("audio"))
        or int(videos[0]["nb_frames"]) != len(numbers)
        or [videos[0]["width"], videos[0]["height"]] != spec["size"]
        or abs(Fraction(videos[0]["avg_frame_rate"]) - fps) > 0.001
    ):
        raise IOError("拍屏编码后的尺寸、帧数、帧率或音轨不符")
    return folder / "preview.mp4"


def spans(numbers):
    """Split ordered frames into ascending, equally spaced Houdini ROP calls."""
    start = 0
    while start < len(numbers):
        stop = start + 1
        if stop < len(numbers) and numbers[stop] > numbers[start]:
            stride = numbers[stop] - numbers[start]
            stop += 1
            while stop < len(numbers) and numbers[stop] - numbers[stop - 1] == stride:
                stop += 1
        yield start, numbers[start:stop]
        start = stop


def capture(request, folder, runner):
    from tik_manager4.objects.scene_handoff import run_worker

    if (
        request["action"] != "Playblast"
        or host_for(Path(request["scene"])) != "houdini"
    ):
        return run_worker(request, runner)
    report = None
    for start, batch in spans(request["numbers"]):
        with TemporaryDirectory(prefix="tik-frames-", dir=folder) as stage:
            result = run_worker(
                dict(request, numbers=batch, media_folder=stage), runner
            )
            if report is not None and report["dependencies"] != result["dependencies"]:
                raise IOError("拍屏帧段之间的外部依赖发生变化")
            report = result
            for i in range(len(batch)):
                (Path(stage) / f"frame_{i:06d}.png").rename(
                    folder / f"frame_{start + i:06d}.png"
                )
    return report


def run(manager, work, version, source, row, checksum, comment, runner):
    from tik_manager4.objects.scene_handoff import _run
    from tik_manager4.objects.shot_states import digest

    def read_hash(path):
        return checksum if path == source else digest(path)

    runner = runner or _run
    spec = row["media"]
    numbers = validate(source, row["action"], spec)
    if state(manager, work, row, source, read_hash) == "已完成":
        if row.get("stamp") != source.stat().st_mtime_ns:
            row["stamp"] = source.stat().st_mtime_ns
            manager.save()
        return
    parent = base_path(manager, work, row)
    target = next_folder(parent)
    names = filenames(work, row, target, numbers)
    with TemporaryDirectory(prefix="tik-frames-") as tmp:
        folder = Path(tmp)
        request = dict(
            scene=str(source),
            action=row["action"],
            media=spec,
            numbers=numbers,
            media_folder=str(folder),
        )
        report = capture(request, folder, runner)
        if spec["engine"] == "karma":
            render_karma(folder, spec, numbers, runner)
        extension = "exr" if spec["format"] in ("multi", "exr") else "png"
        results = [folder / f"frame_{i:06d}.{extension}" for i in range(len(numbers))]
        for item in results:
            verify_image(item, spec["size"])
        if spec["format"] == "mp4":
            results = [encode_movie(folder, spec, numbers, names[0], runner)]
        manager.store_dependencies(report)
        manager.check()
        parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix=".tik-output-", dir=parent) as pending:
            stage = Path(pending)
            hashes = {}
            for name, result in zip(names, results):
                hashes[name] = digest(result)
                shutil.copyfile(result, stage / name)
                if digest(stage / name) != hashes[name]:
                    raise IOError(f"写入校验失败 {name}")
            record = dict(
                schema=1,
                source=row["source"],
                work_version=version,
                action=row["action"],
                settings=spec,
                engine=report["engine"],
                frames=numbers,
                files=hashes,
                notes=row.get("comment", "").strip() or comment.strip(),
                source_hash=checksum,
                dependencies={
                    name: stamp
                    for name, stamp in report.get("dependencies", {}).items()
                    if not Path(name).is_absolute()
                },
            )
            manifest = stage / MANIFEST
            manifest.write_text(
                json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            manifest_hash = digest(manifest)
            manager.check()
            if target.exists() or target.parent != base_path(manager, work, row):
                raise FileExistsError("输出目录已被占用或模板已更改")
            if digest(source) != checksum or any(
                manager.changed_dependencies({"media_info": report})
            ):
                raise IOError("场景或外部依赖发生改变，未登记本次输出")
            stage.rename(target)
        first = target / names[0]
        row.update(
            version=version,
            output=first.relative_to(manager.root).as_posix(),
            source_hash=checksum,
            hash=hashes[names[0]],
            media_info=report,
            stamp=source.stat().st_mtime_ns,
            output_stamp=first.stat().st_mtime_ns,
            output_spec=signature(row),
            completed_revision=row.get("revision", 0),
            manifest_hash=manifest_hash,
        )
        manager.save()
