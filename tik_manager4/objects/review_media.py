"""Frame-aware media discovery, shared between review and editorial."""

from fractions import Fraction
import json
import math
import re
import subprocess

from tik_manager4.objects import editorial as ed
from tik_manager4.objects.editorial import MOVIES, STILLS
from tik_manager4.objects.shot_profile import frames, shot_spec
from tik_manager4.objects.shot_outputs import MANIFEST, ffmpeg_tool

SEQUENCE = re.compile(r"^(.*?[_.\-])(-?\d{3,8})$")


def product(path):
    """Read a Tik frame map or retain the timing of unmanaged media."""
    manifest = path.parent / MANIFEST
    if not manifest.is_file():
        return {}
    try:
        if manifest.stat().st_size > 32 * 1024**2:
            raise ValueError
        data = json.loads(manifest.read_text(encoding="utf-8"))
        if path.name not in data["files"]:
            return {}
        settings = data["settings"]
        rate = settings["fps"]
        if (
            not math.isfinite(rate)
            or not 0 < rate <= 240
            or data["frames"] != frames(settings["frames"])
        ):
            raise ValueError
        return {
            "indices": {n: i for i, n in enumerate(data["frames"])},
            "settings": settings,
            "record": data,
        }
    except (KeyError, TypeError, ValueError, OverflowError, OSError, AttributeError):
        return {"invalid": True}


def collect(manager, task):
    """Group numbered frames while keeping versions like v001 separate."""
    singles, groups = [], {}
    visited = set()
    for role in ("Review", "Render"):
        folder = manager.folder(task, role)
        if not folder.is_dir():
            continue
        for path in sorted(folder.rglob("*")):
            ext = path.suffix.lower()
            if (
                ext not in MOVIES | STILLS
                or not path.is_file()
                or any(
                    p.startswith(".tik-output-") for p in path.relative_to(folder).parts
                )
            ):
                continue
            try:
                real = manager.path(path)
            except ValueError:
                continue
            if real in visited:
                continue
            visited.add(real)
            match = SEQUENCE.fullmatch(path.stem)
            if ext in STILLS and match:
                group = path.with_name(match[1] + "#" * len(match[2].lstrip("-")) + ext)
                groups.setdefault((role, folder, group), {})[int(match[2])] = real
            else:
                singles.append((role, path.relative_to(folder).as_posix(), real))
    for (role, folder, group), sequence in groups.items():
        if len(sequence) == 1:
            path = next(iter(sequence.values()))
            singles.append((role, path.name, path))
        else:
            relative = group.relative_to(folder).as_posix()
            name = f"{relative}  [{min(sequence)}–{max(sequence)}]"
            singles.append((role, name, sequence))
    return sorted(singles, key=lambda item: (item[0], item[1].casefold()))


def probe(path):
    """Read the actual movie duration, independent of shot handles."""
    result = subprocess.run(
        [
            ffmpeg_tool("ffprobe"),
            "-v",
            "error",
            "-protocol_whitelist",
            "file,pipe",
            "-show_entries",
            "stream=codec_type,avg_frame_rate,nb_frames,duration,width,height",
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
        timeout=25,
        check=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    streams = json.loads(result.stdout)["streams"]
    stream = next((s for s in streams if s["codec_type"] == "video"), None)
    if not stream:
        raise ValueError("文件没有视频流")
    fps = float(Fraction(stream["avg_frame_rate"]))
    duration = stream.get("nb_frames", "N/A")
    count = (
        int(duration) if duration != "N/A" else round(float(stream["duration"]) * fps)
    )
    sound = any(s["codec_type"] == "audio" for s in streams)
    return fps, count, sound, [stream["width"], stream["height"]]


def sequence_ref(paths, root, fps):
    """Use native image sequence references only if every filename can round-trip."""
    numbers = sorted(paths)
    first = numbers[0]
    step = numbers[1] - first
    name = paths[first]
    match = SEQUENCE.fullmatch(name.stem)
    if not match:
        raise ValueError("图像序列需要数字帧号")
    ref = dict(
        OTIO_SCHEMA="ImageSequenceReference.1",
        metadata={},
        name=name.stem,
        target_url_base=name.parent.relative_to(root).as_posix() + "/",
        name_prefix=match[1],
        name_suffix=name.suffix,
        start_frame=first,
        frame_step=step,
        frame_zero_padding=len(match[2].lstrip("-")),
        # OTIO computes the image rate as reference rate / frame step.
        rate=fps * step,
        missing_frame_policy="error",
        available_range=ed.span(0, len(numbers), fps),
    )
    sample = ed.clip("", ref, len(numbers), fps)
    if any(ed.media_path(sample, root, i) != paths[n] for i, n in enumerate(numbers)):
        raise ValueError("序列不连续或命名不一致，请检查缺帧")
    return ref


def make_clip(manager, task, entry, selection=None):
    role, label, asset = entry
    spec = shot_spec(task)
    fps = spec.get("fps") or 25
    first = spec.get("start_frame")
    first = first if first is not None else 1
    sequence = isinstance(asset, dict)
    path = asset[min(asset)] if sequence else asset
    path = manager.path(path)
    if not path.is_file():
        raise FileNotFoundError(path)
    info = product(path)
    if info.get("invalid"):
        raise ValueError("媒体清单损坏")
    numbers = list(info.get("indices", {}))
    sound = False
    size = info.get("settings", {}).get("size")
    if numbers:
        fps = info["settings"]["fps"]
        first = numbers[0]
    if sequence:
        if numbers and numbers != sorted(asset):
            raise ValueError("图像序列与出图清单帧号不同")
        numbers = sorted(asset)
        count, first = len(numbers), numbers[0]
        ref = sequence_ref(asset, manager.root, fps)
    else:
        if path.suffix.lower() in MOVIES:
            if numbers:
                count = len(numbers)
                sound = bool(info["settings"].get("audio"))
            else:
                fps, count, sound, size = probe(path)
        elif path.suffix.lower() in STILLS:
            count = max(1, round(fps * 2))
            suffix = re.search(r"(?:^|[_.-])F(-?\d+)$", path.stem, re.IGNORECASE)
            if not numbers and suffix:
                first = int(suffix[1])
        else:
            raise ValueError("请选择视频、图片或序列帧")
        ref = dict(
            OTIO_SCHEMA="ExternalReference.1",
            metadata={},
            name=path.name,
            target_url=path.relative_to(manager.root).as_posix(),
            available_range=ed.span(0, count, fps),
        )
    meta = dict(
        task_id=task.id,
        task_path=task.parent_sub.path,
        role=role,
        label=label,
        first=first,
    )
    if sound:
        meta["embedded_audio"] = True
    if size:
        meta["size"] = size
    if numbers and (sequence or path.suffix.lower() in MOVIES):
        meta["frames"] = numbers
    elif path.suffix.lower() in STILLS:
        meta["still"] = True
    start, duration = 0, count
    if selection is not None and not meta.get("still"):
        indices = {n: i for i, n in enumerate(numbers)}
        picks = [indices.get(n, -1) if numbers else n - first for n in selection]
        if (
            not picks
            or picks[0] < 0
            or picks[-1] >= count
            or picks != list(range(picks[0], picks[0] + len(picks)))
        ):
            raise ValueError("当前帧段无法连续播放，请选连续帧段或添加完整版本")
        start, duration = picks[0], len(picks)
    name = (
        path.stem
        if path.stem.startswith(task.name + "_")
        else task.name + " · " + path.stem
    )
    return ed.clip(name, ref, duration, fps, start, meta)


def source_frame(item, index):
    if "target_url_base" in ed.reference(item):
        return ed.sequence_frame(item, index)
    meta = item.get("metadata", {}).get(ed.TAG, {})
    numbers = meta.get("frames")
    if numbers and index < len(numbers):
        return numbers[index]
    first = meta["first"] if "first" in meta else ed.timing(item).origin
    return first + (0 if meta.get("still") else index)
