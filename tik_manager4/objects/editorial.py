"""Read and write OTIO cuts in JSON, preserving track metadata."""

from copy import deepcopy
from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
import re
from urllib.parse import urlsplit, unquote
from uuid import uuid4

MOVIES = {".mov", ".mp4", ".mkv", ".webm", ".avi", ".m4v"}
STILLS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp", ".exr", ".dpx"}
AUDIO = {".wav", ".ogg", ".mp3", ".aif", ".aiff", ".flac", ".aac", ".m4a"}
TAG = "tik_review"
MAX_FRAMES = 10000000


def rational(value, fps):
    return dict(OTIO_SCHEMA="RationalTime.1", value=value, rate=fps)


def span(start, duration, fps):
    return dict(
        OTIO_SCHEMA="TimeRange.1",
        start_time=rational(start, fps),
        duration=rational(duration, fps),
    )


def node(schema, name, **fields):
    return dict(
        OTIO_SCHEMA=schema,
        name=name,
        metadata={},
        effects=[],
        markers=[],
        enabled=True,
        source_range=None,
        **fields,
    )


def new(name, fps, start=1):
    track = node("Track.1", "V1", kind="Video", children=[])
    return dict(
        OTIO_SCHEMA="Timeline.1",
        name=name,
        metadata={},
        global_start_time=rational(start, fps),
        tracks=node("Stack.1", "tracks", children=[track]),
    )


def clip(name, ref, duration, fps, offset=0, meta=None):
    item = node(
        "Clip.2",
        name,
        media_references={"DEFAULT_MEDIA": ref},
        active_media_reference_key="DEFAULT_MEDIA",
    )
    item["source_range"] = span(offset, duration, fps)
    item["metadata"][TAG] = meta or {}
    return item


def gap(duration, fps):
    item = node("Gap.1", "")
    item["source_range"] = span(0, duration, fps)
    return item


def is_gap(item):
    return item["OTIO_SCHEMA"] == "Gap.1"


def with_sound(timeline):
    """Add embedded audio for picture cuts while preserving existing tracks."""
    tracks = timeline["tracks"]["children"]
    if len(tracks) != 1 or tracks[0]["kind"] != "Video":
        return timeline
    cuts = tracks[0]["children"]
    if not any(
        item.get("metadata", {}).get(TAG, {}).get("embedded_audio") for item in cuts
    ):
        return timeline
    sound = []
    for item in cuts:
        meta = item.get("metadata", {}).get(TAG, {})
        if not is_gap(item) and meta.get("embedded_audio"):
            entry = deepcopy(item)
            entry["metadata"] = {}
            entry["markers"] = []
            sound.append(entry)
        else:
            src = timing(item)
            sound.append(gap(src.duration, src.fps))
    result = deepcopy(timeline)
    result["tracks"]["children"].append(
        node("Track.1", "A1", kind="Audio", children=sound)
    )
    return result


def refs(item):
    if is_gap(item):
        return []
    if item["OTIO_SCHEMA"] == "Clip.1":
        return [item["media_reference"]]
    if item["OTIO_SCHEMA"] != "Clip.2":
        raise ValueError("时间线仅支持直切和空段，请先展开嵌套或转场")
    return list(item["media_references"].values())


def reference(item):
    if is_gap(item) or item["OTIO_SCHEMA"] == "Clip.1":
        return item.get("media_reference") or {}
    return item["media_references"][item["active_media_reference_key"]]


def frame_rate(timeline):
    start = timeline.get("global_start_time") or {}
    if start.get("rate"):
        return rate(start)
    for track in timeline["tracks"]["children"]:
        if track.get("kind") == "Video":
            for item in track["children"]:
                source = item.get("source_range") or reference(item).get(
                    "available_range"
                )
                if source:
                    return rate(source["duration"])
    raise ValueError("时间线缺少帧率")


def rate(rt):
    r = float(rt["rate"])
    if not math.isfinite(r) or not 0 < r <= 768000:
        raise ValueError("无效的时间基准")
    return r


def units(rt, fps):
    if rt["OTIO_SCHEMA"] != "RationalTime.1":
        raise ValueError("无效的时间码")
    value = float(rt["value"]) * fps / rate(rt)
    if not math.isfinite(value) or abs(value) > 10**12:
        raise ValueError("时间码超出范围")
    return value


def whole(value):
    n = round(value)
    if abs(n - value) > 0.0001:
        raise ValueError("片段包含非整帧裁切，请先对齐到原素材帧")
    return n


@dataclass(frozen=True)
class Timing:
    origin: int
    offset: int
    duration: int
    capacity: int
    fps: float

    def source_index(self, position, timeline_rate):
        return self.offset + min(
            self.duration - 1,
            max(0, int(position * self.fps / timeline_rate + 0.000001)),
        )


def timing(item):
    available = reference(item).get("available_range")
    region = item.get("source_range") or available
    if not region or region["OTIO_SCHEMA"] != "TimeRange.1":
        raise ValueError("片段缺少有效范围")
    fps = rate((available or region)["duration"])
    origin = whole(units(available["start_time"], fps)) if available else 0
    start = whole(units(region["start_time"], fps))
    length = whole(units(region["duration"], fps))
    capacity = whole(units(available["duration"], fps)) if available else start + length
    if length < 1 or start < origin or start - origin + length > capacity:
        raise ValueError("片段超出可用媒体范围")
    return Timing(origin, start - origin, length, capacity, fps)


def segments(timeline, track=0):
    """Compute cumulative boundaries to avoid drift when frame rates differ."""
    fps = frame_rate(timeline)
    start = timeline.get("global_start_time")
    cursor = units(start, fps) if start else 0
    for item in timeline["tracks"]["children"][track]["children"]:
        source = timing(item)
        end = cursor + source.duration * fps / source.fps
        if round(end) <= round(cursor) or round(end) - round(cursor) > MAX_FRAMES:
            raise ValueError("时间线片段长度无效")
        yield round(cursor), round(end), item, source
        cursor = end


def local_path(url, folder):
    """Accept plain local paths and file URIs, never fetch network resources."""
    if not isinstance(url, str) or not url or "\x00" in url:
        raise ValueError("缺少素材路径")
    if url.lower().startswith("file:"):
        file = urlsplit(url)
        if file.netloc not in ("", "localhost") or file.query or file.fragment:
            raise ValueError("请使用本地文件 URI")
        url = unquote(file.path)
        if os.name == "nt" and re.match(r"^/[A-Za-z]:", url):
            url = url[1:]
    if (
        re.match(r"^[A-Za-z][\w+.-]*:", url)
        and not re.match(r"^[A-Za-z]:[/\\]", url)
        or url.replace("\\", "/").startswith("//")
    ):
        raise ValueError("仅支持本地素材，请先映射在线文件")
    return (Path(folder) / url).resolve()


def image_rate(ref):
    return rate(ref) / ref.get("frame_step", 1)


def sequence_frame(item, index):
    """Convert a media time offset to a file number, including held image samples."""
    ref = reference(item)
    ordinal = math.floor(index * image_rate(ref) / timing(item).fps + 1e-7)
    return ref["start_frame"] + ordinal * ref.get("frame_step", 1)


def sequence_samples(item):
    """Yield the first media index and visible duration of each distinct image."""
    src = timing(item)
    ratio = image_rate(reference(item)) / src.fps
    cursor = src.offset
    stop = cursor + src.duration
    while cursor < stop:
        ordinal = math.floor(cursor * ratio + 1e-7)
        end = min(stop, max(cursor + 1, math.ceil((ordinal + 1) / ratio - 1e-7)))
        yield cursor, end - cursor
        cursor = end


def media_path(item, root, index=0):
    ref = reference(item)
    if "target_url_base" in ref:
        frame = sequence_frame(item, index)
        number = ("-" if frame < 0 else "") + str(abs(frame)).zfill(
            ref.get("frame_zero_padding", 0)
        )
        name = ref["name_prefix"] + number + ref["name_suffix"]
        if any(t in name for t in ("/", "\\", ":", "\x00")):
            raise ValueError("序列帧文件名不能包含目录")
        return local_path(ref["target_url_base"], root) / name
    if "target_url" in ref:
        return local_path(ref["target_url"], root)
    return None


def relocate(timeline, src, dst, absolute=False, external=False):
    """Rebase every reference, including inactive alternatives and audio."""
    result = deepcopy(timeline)
    for track in result["tracks"]["children"]:
        for item in track["children"]:
            for ref in refs(item):
                if not ref or ref["OTIO_SCHEMA"] == "MissingReference.1":
                    continue
                sequence = ref["OTIO_SCHEMA"] == "ImageSequenceReference.1"
                key = "target_url_base" if sequence else "target_url"
                path = local_path(ref[key], src)
                if not external and not path.is_relative_to(dst):
                    raise PermissionError("时间线含项目外的本地文件")
                name = path.as_posix()
                if not absolute:
                    try:
                        name = Path(os.path.relpath(path, dst)).as_posix()
                    except ValueError:  # Different Windows volumes.
                        pass
                ref[key] = name.rstrip("/") + "/" if sequence else name
    return result


def validate_review(item):
    """A malformed annotation must not break subsequent list selection."""
    data = item.get("metadata", {}).get(TAG, {})
    if not isinstance(data, dict):
        raise ValueError("审片元数据无效")
    if "first" in data and type(data["first"]) is not int:
        raise ValueError("工程起始帧无效")
    if "task_id" in data and type(data["task_id"]) is not int:
        raise ValueError("关联任务编号无效")
    if "status" in data and not isinstance(data["status"], str):
        raise ValueError("审片状态无效")
    if "occurrence" in data and not isinstance(data["occurrence"], str):
        raise ValueError("片段编号无效")
    if "size" in data and (
        not isinstance(data["size"], list)
        or len(data["size"]) != 2
        or not all(type(n) is int and 0 < n <= 65536 for n in data["size"])
    ):
        raise ValueError("素材尺寸无效")
    frames = data.get("frames", [])
    if not isinstance(frames, list) or not all(type(i) is int for i in frames):
        raise ValueError("工程帧映射无效")
    history = data.get("history", [])
    if not isinstance(history, list):
        raise ValueError("审片记录无效")
    for note in history:
        if (
            not all(
                isinstance(note[key], str)
                for key in ("time", "status", "author", "note")
            )
            or type(note["frame"]) is not int
        ):
            raise ValueError("审片意见格式无效")


def validate(timeline):
    try:
        stack = timeline["tracks"]
        if (
            timeline["OTIO_SCHEMA"] != "Timeline.1"
            or stack["OTIO_SCHEMA"] != "Stack.1"
            or stack.get("source_range")
            or stack.get("effects")
        ):
            raise ValueError("仅支持未裁切的 OTIO 时间线")
        if not isinstance(timeline.get("name", ""), str) or frame_rate(timeline) > 240:
            raise ValueError("请检查视频时间基准")
        video = []
        for i, track in enumerate(stack["children"]):
            if (
                track["OTIO_SCHEMA"] != "Track.1"
                or not isinstance(track.get("name", ""), str)
                or track.get("source_range")
                or track.get("effects")
                or track["kind"] not in ("Video", "Audio")
            ):
                raise ValueError("仅支持普通视频和音频轨道")
            if track["kind"] == "Video":
                video.append(i)
            for item in track["children"]:
                if not isinstance(item.get("name", ""), str):
                    raise ValueError("片段名称无效")
                if item.get("effects"):
                    raise ValueError("含变速或特效的片段请先烘焙")
                for ref in refs(item):
                    if not ref or ref.get("OTIO_SCHEMA") == "MissingReference.1":
                        continue
                    if ref["OTIO_SCHEMA"] not in (
                        "ExternalReference.1",
                        "ImageSequenceReference.1",
                    ):
                        raise ValueError("请使用外部文件或图像序列引用")
                    if ref["OTIO_SCHEMA"] == "ImageSequenceReference.1":
                        if (
                            type(ref["start_frame"]) is not int
                            or type(ref.get("frame_step", 1)) is not int
                            or ref.get("frame_step", 1) < 1
                            or type(ref.get("frame_zero_padding", 0)) is not int
                            or not 0 <= ref.get("frame_zero_padding", 0) <= 16
                        ):
                            raise ValueError("图像序列步长或补零位数无效")
                path = media_path(item, Path.cwd())
                if path and path.suffix.lower() not in MOVIES | STILLS | AUDIO:
                    raise ValueError(f"不支持的素材格式 {path.suffix}")
                validate_review(item)
                if track["kind"] == "Video" and timing(item).fps > 240:
                    raise ValueError("视频帧率超出范围")
            if track["kind"] == "Video":
                for a, b, _, _ in segments(timeline, i):
                    if a < -2147483647 or b > 2147483647:
                        raise ValueError("时间线帧号超出可播放范围")
        if not video:
            raise ValueError("时间线没有视频轨道")
        return video
    except (KeyError, TypeError, AttributeError, OverflowError, IndexError) as exc:
        raise ValueError("无法解析 OTIO 轨道或时间范围") from exc


def read(path, root, external=False):
    path = Path(path).resolve()
    if path.stat().st_size > 64 * 1024**2:
        raise ValueError("时间线超过 64 MB")
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    validate(data)
    return relocate(data, path.parent, root, external=external)


def write(timeline, path, root, absolute=False):
    path = Path(path).resolve()
    if path.suffix.lower() != ".otio":
        raise ValueError("请选择 .otio 文件")
    validate(timeline)
    data = relocate(timeline, root, path.parent, absolute=absolute, external=True)
    temp = path.with_suffix(f".{uuid4().hex}.tmp")
    try:
        temp.write_text(
            json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False),
            encoding="utf-8",
        )
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)
    return path
