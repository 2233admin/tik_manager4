"""Versioned project assets and read-only mounts for shared studio folders."""

from copy import deepcopy
import hashlib
from pathlib import Path
import re
import shutil
from uuid import uuid4

from tik_manager4.objects.production import ProjectFile, timestamp, title
from tik_manager4.objects.shot_states import digest, FORMATS

TYPES = {
    "模型与场景": set(FORMATS)
    | {".ply", ".stl", ".gltf", ".ma", ".mb", ".c4d", ".max", ".hipnc"},
    "图像与贴图": {
        ".jpg",
        ".jpeg",
        ".png",
        ".tif",
        ".tiff",
        ".bmp",
        ".webp",
        ".exr",
        ".hdr",
        ".tx",
        ".tga",
        ".psd",
    },
    "材质": {".mtlx", ".sbsar", ".sbs", ".osl", ".mdl"},
    "视频": {".mp4", ".mov", ".avi", ".mkv", ".m4v", ".webm"},
    "音频": {".wav", ".ogg", ".mp3", ".aif", ".aiff", ".flac"},
    "剪辑": {".otio", ".edl", ".xml"},
}


def kind(path):
    return next((k for k, v in TYPES.items() if path.suffix.lower() in v), "其他")


class Library(ProjectFile):
    def __init__(self, project):
        super().__init__(
            project,
            "asset_library.json",
            {
                "schema": 1,
                "files": [],
                "roots": {},
                "tags": {},
                "favorites": {},
            },
        )

    def mount(self, directory):
        self.check(2)
        path = Path(directory).resolve(strict=True)
        if not path.is_dir():
            raise ValueError("请选择文件夹")
        changed = deepcopy(self.data)
        for key, name in changed["roots"].items():
            if Path(name) == path:
                return key
        key = uuid4().hex
        changed["roots"][key] = str(path)
        self.commit(changed, 2)
        return key

    def unmount(self, key):
        changed = deepcopy(self.data)
        del changed["roots"][key]
        self.commit(changed, 2)

    def shared(self, key):
        """Yield relative files, including a heartbeat for empty directories."""
        root = Path(self.data["roots"][key])
        if not root.is_dir():
            raise FileNotFoundError(f"共享目录离线 · {root}")
        root = root.resolve()
        stack = [root]
        while stack:
            directory = stack.pop()
            try:
                for path in directory.iterdir():
                    try:
                        if (
                            path.name.startswith(".")
                            or path.is_symlink()
                            or getattr(path, "is_junction", lambda: False)()
                        ):
                            continue
                        if path.is_dir():
                            stack.append(path)
                        elif path.is_file():
                            relative = path.relative_to(root).as_posix()
                            uid = hashlib.sha256(relative.encode()).hexdigest()
                            yield {
                                "id": f"{key}/{uid}",
                                "root": key,
                                "path": relative,
                                "name": path.name,
                                "type": kind(path),
                            }
                    except OSError:
                        continue
            except OSError:
                if directory == root:
                    raise
            yield None

    def path(self, item):
        directory = (
            self.data["roots"].get(item["root"])
            if item.get("root")
            else self.root / "Library"
        )
        if not directory:
            raise ValueError("共享目录已移除")
        folder = Path(directory).resolve()
        if not item.get("root"):
            folder.relative_to(self.root)
        path = (folder / item["path"]).resolve()
        path.relative_to(folder)
        return path

    def ingest(self, paths):
        self.check()
        changed = deepcopy(self.data)
        created, accepted = [], []
        try:
            for candidate in paths:
                src = Path(candidate).resolve(strict=True)
                if not src.is_file():
                    raise ValueError("只收录文件，共享文件夹请用「挂载目录」")
                checksum = digest(src)
                earlier = [
                    f
                    for f in changed["files"]
                    if f["name"].casefold() == src.name.casefold()
                ]
                match = next(
                    (
                        f
                        for f in earlier
                        if f["hash"] == checksum
                        and self.path(f).is_file()
                        and digest(self.path(f)) == checksum
                    ),
                    None,
                )
                if match:
                    accepted.append(match)
                    continue
                uid = uuid4().hex
                item = dict(
                    id=uid,
                    name=src.name,
                    path=f"{uid}/{src.name}",
                    type=kind(src),
                    hash=checksum,
                    version=len(earlier) + 1,
                    author=self.user,
                    added=timestamp(),
                )
                dest = self.path(item)
                dest.parent.mkdir(parents=True, exist_ok=False)
                created.append(dest)
                with src.open("rb") as reader, dest.open("xb") as writer:
                    shutil.copyfileobj(reader, writer, 1048576)
                if digest(dest) != checksum:
                    raise IOError(f"复制期间文件发生变化 · {src.name}")
                accepted.append(item)
                changed["files"].append(item)
            if created:
                self.commit(changed)
        except Exception:
            for file in created:
                file.unlink(missing_ok=True)
                file.parent.rmdir()
            raise
        return accepted

    def verified(self, item):
        """Check the project copy before work creation or scene import."""
        path = self.path(item)
        if not path.is_file():
            raise FileNotFoundError(path)
        if item.get("hash") and digest(path) != item["hash"]:
            raise ValueError("项目库文件已变动，请从原件重新收录")
        return path

    def annotate(self, item, labels=None, favorite=None):
        key = item["id"]
        data = deepcopy(self.data)
        if labels is not None:
            values = [title(v, 48) for v in re.split(r"[,，;；]", labels) if v.strip()]
            data["tags"][key] = list(dict.fromkeys(values))
        if favorite is not None:
            stars = data["favorites"].setdefault(self.user, [])
            if favorite and key not in stars:
                stars.append(key)
            elif not favorite and key in stars:
                stars.remove(key)
        self.commit(data)

    def matches(self, item, query="", category="", starred=False, latest=False):
        key = item["id"]
        if category and item["type"] != category:
            return False
        if starred and key not in self.data["favorites"].get(self.user, []):
            return False
        if (
            latest
            and "version" in item
            and self.newest.get(item["name"].casefold()) != key
        ):
            return False
        text = " ".join(
            [item["path"], item["type"], *self.data["tags"].get(key, [])]
        ).casefold()
        return all(q in text for q in query.casefold().split())

    @property
    def newest(self):
        if getattr(self, "_cached_data", None) is not self.data:
            self._cached_data = self.data
            self._latest = {f["name"].casefold(): f["id"] for f in self.data["files"]}
        return self._latest
