"""Named project playlists backed by editable, round-trippable OTIO timelines."""

from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path
from uuid import uuid4

from tik_manager4.objects import editorial as ed
from tik_manager4.objects.production import ProjectFile, timestamp, title


def instance(item):
    """Give each use of the same clip a distinct key for unsaved review notes."""
    copy = deepcopy(item)
    copy.setdefault("metadata", {}).setdefault(ed.TAG, {})["occurrence"] = uuid4().hex
    return copy


class Playlists(ProjectFile):
    statuses = ("待审", "通过", "需修改", "暂缓")

    def __init__(self, project):
        super().__init__(project, "playlists.json", {"schema": 1, "lists": {}})

    @property
    def lists(self):
        return self.data["lists"]

    def timeline(self, key):
        if key not in self.lists:
            raise ValueError("请先选择或新建播放列表")
        return self.lists[key]["timeline"]

    def check_name(self, name, exclude=None):
        name = title(name)
        if any(
            k != exclude and data["timeline"]["name"].casefold() == name.casefold()
            for k, data in self.lists.items()
        ):
            raise ValueError("已存在同名列表")
        return name

    def create(self, name, fps=25, start=1, timeline=None):
        name = self.check_name(name)
        data = deepcopy(timeline) if timeline is not None else ed.new(name, fps, start)
        data["name"] = name
        for track in ed.validate(data):
            video = data["tracks"]["children"][track]
            video["children"] = [instance(item) for item in video["children"]]
        edited = deepcopy(self.data)
        key = uuid4().hex
        edited["lists"][key] = dict(
            timeline=data,
            creator=self.user,
            author=self.user,
            updated=timestamp(),
            revision=1,
        )
        self.commit(edited)
        return key

    def import_file(self, path, external=False):
        data = ed.read(path, self.root, external=external)
        name = title((data.get("name") or Path(path).stem).strip()[:84])
        used = {record["timeline"]["name"].casefold() for record in self.lists.values()}
        candidate, n = name, 1
        while candidate.casefold() in used:
            n += 1
            candidate = f"{name} ({n})"
        return self.create(candidate, timeline=data)

    def export(self, key, path, absolute=False):
        return ed.write(ed.with_sound(self.timeline(key)), path, self.root, absolute)

    def delete(self, key):
        self.timeline(key)
        level = 1 if self.lists[key]["creator"] == self.user else 2
        edited = deepcopy(self.data)
        del edited["lists"][key]
        self.commit(edited, level)

    @contextmanager
    def edit(self, key):
        self.timeline(key)
        self.check()
        edited = deepcopy(self.data)
        entry = edited["lists"][key]
        yield entry["timeline"]
        ed.validate(entry["timeline"])
        entry.update(
            author=self.user, updated=timestamp(), revision=entry["revision"] + 1
        )
        self.commit(edited)

    def rename(self, key, name):
        with self.edit(key) as timeline:
            timeline["name"] = self.check_name(name, key)

    def extract_track(self, key, track, name):
        timeline = deepcopy(self.timeline(key))
        if track not in ed.validate(timeline):
            raise ValueError("请选择视频轨道")
        timeline["tracks"]["children"] = [timeline["tracks"]["children"][track]]
        return self.create(name, timeline=timeline)

    def set_start(self, key, start):
        if not isinstance(start, int):
            raise ValueError("请输入起始帧")
        with self.edit(key) as timeline:
            timeline["global_start_time"] = ed.rational(start, ed.frame_rate(timeline))

    @contextmanager
    def cut(self, key):
        with self.edit(key) as timeline:
            tracks = timeline["tracks"]["children"]
            if len(tracks) != 1:
                raise ValueError("多轨时间线保留同步关系，请先将当前视频轨另存为列表")
            yield tracks[0]["children"]

    def append(self, key, item):
        with self.cut(key) as children:
            children.append(instance(item))

    def insert_gap(self, key, index, frames):
        with self.cut(key) as children:
            children.insert(
                index, instance(ed.gap(frames, ed.frame_rate(self.timeline(key))))
            )

    def move(self, key, index, target):
        with self.cut(key) as children:
            if not (0 <= index < len(children) and 0 <= target < len(children)):
                raise ValueError("已到列表边界")
            children.insert(target, children.pop(index))

    def remove(self, key, index):
        with self.cut(key) as children:
            if not 0 <= index < len(children):
                raise ValueError("请选择片段")
            del children[index]

    def duplicate(self, key, index):
        with self.cut(key) as children:
            children.insert(index + 1, instance(children[index]))

    def trim(self, key, index, first, last):
        """Both boundaries are inclusive, zero-based media indices."""
        with self.cut(key) as children:
            item = children[index]
            src = ed.timing(item)
            if (
                first < 0
                or first > last
                or (not ed.is_gap(item) and last >= src.capacity)
            ):
                raise ValueError("请检查入点、出点和媒体时长")
            item["source_range"] = ed.span(
                first + src.origin, last - first + 1, src.fps
            )

    def split(self, key, index, offset):
        with self.cut(key) as children:
            item = children[index]
            src = ed.timing(item)
            if not 0 < offset < src.duration:
                raise ValueError("请将播放头移到片段内部")
            tail = instance(item)
            item["source_range"] = ed.span(src.origin + src.offset, offset, src.fps)
            tail["source_range"] = ed.span(
                src.origin + src.offset + offset, src.duration - offset, src.fps
            )
            children.insert(index + 1, tail)

    def review(self, key, track, index, status, note, frame):
        if status not in self.statuses:
            raise ValueError("请选择审片状态")
        with self.edit(key) as timeline:
            item = timeline["tracks"]["children"][track]["children"][index]
            if ed.is_gap(item):
                raise ValueError("空段不能提交审片意见")
            info = item.setdefault("metadata", {}).setdefault(ed.TAG, {})
            info["status"] = status
            info.setdefault("history", []).append(
                dict(
                    author=self.user,
                    time=timestamp(),
                    status=status,
                    frame=frame,
                    note=title(note, 4000) if note.strip() else "",
                )
            )

    def relink(self, key, track, index, path):
        """Change just the selected occurrence, retaining trims, timing and comments."""
        path = Path(path).resolve(strict=True)
        with self.edit(key) as timeline:
            item = timeline["tracks"]["children"][track]["children"][index]
            ref = ed.reference(item)
            name = (
                path.relative_to(self.root) if path.is_relative_to(self.root) else path
            )
            if ref.get("OTIO_SCHEMA") == "ImageSequenceReference.1":
                if not path.is_dir():
                    raise ValueError("请选择序列帧所在的目录")
                ref["target_url_base"] = name.as_posix().rstrip("/") + "/"
                for cursor, _ in ed.sequence_samples(item):
                    source = ed.media_path(item, self.root, cursor)
                    if not source.is_file():
                        raise FileNotFoundError(f"序列缺帧 {source.name}")
                return
            if ed.is_gap(item) or ref.get("OTIO_SCHEMA") not in (
                "ExternalReference.1",
                "MissingReference.1",
            ):
                raise ValueError("请选择可关联的媒体片段")
            if not path.is_file() or path.suffix.lower() not in ed.MOVIES | ed.STILLS:
                raise ValueError("请指定视频或图片")
            ref.update(OTIO_SCHEMA="ExternalReference.1", target_url=name.as_posix())
            meta = item.setdefault("metadata", {}).setdefault(ed.TAG, {})
            for field in (
                "task_id",
                "task_path",
                "frames",
                "first",
                "still",
                "role",
                "label",
                "embedded_audio",
                "size",
            ):
                meta.pop(field, None)
