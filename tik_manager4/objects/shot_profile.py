"""Safe, project-local output templates. Native Tik work paths stay authoritative."""

import json
import math
import re
from pathlib import Path
from uuid import uuid4

DEFAULTS = {
    "label": "@name@",
    "input": "Inputs/@department@/@work@_v@version@.@ext@",
    "cache": "Cache",
    "render": "Render",
    "review": "Review",
    "assembly": "Assembly",
}
REQUIRED = {"input": {"department", "work", "version", "ext"}, "label": {"name"}}
CONTEXT = {"sequence", "shot"}
OPTIONAL = {"label": {"category"}, "input": set()}
INVALID = re.compile(r'[<>:"\\|?*\x00-\x1f]')
RESERVED = re.compile(r"(?i)(?:CON|PRN|AUX|NUL|COM[0-9]|LPT[0-9])(?:\..*)?")
SAMPLE = dict(
    sequence="Street",
    shot="SH046",
    category="Layout",
    name="RainProxy",
    department="Fx",
    work="SH046_Layout_RainProxy",
    version="001",
    ext="usdc",
)


def expand(key, pattern, **values):
    if not isinstance(pattern, str) or len(pattern) > 220:
        raise ValueError("模板需为 220 个字符以内的相对路径")
    fields = set(re.findall(r"@([a-z]+)@", pattern))
    required = REQUIRED.get(key, set())
    if not required.issubset(fields):
        raise ValueError(f"{key} 缺少变量 " + ", ".join(sorted(required - fields)))
    unknown = fields - (required | CONTEXT | OPTIONAL.get(key, set()))
    if unknown:
        raise ValueError("不支持的变量 " + ", ".join(sorted(unknown)))
    for field in fields:
        value = str(values[field])
        if not value or any(c in value for c in "@/\\"):
            raise ValueError(f"无效的模板参数 {field}")
        pattern = pattern.replace(f"@{field}@", value)
    if "@" in pattern or INVALID.search(pattern):
        raise ValueError("路径中有无效字符或未闭合的变量")
    for part in pattern.split("/"):
        if (
            not part
            or part.startswith(".")
            or part != part.strip()
            or part.endswith(".")
            or RESERVED.fullmatch(part)
        ):
            raise ValueError(f"目录或名称无效 · {part!r}")
    if key == "label" and not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,47}", pattern):
        raise ValueError("工作名限 48 位英文、数字、下划线或短横线，以字母开头")
    if key == "input" and (
        not pattern.startswith("Inputs/")
        or not pattern.endswith("." + str(values["ext"]))
    ):
        raise ValueError("接收路径须以 Inputs/ 开头，并保留扩展名")
    return pattern


def profile(project):
    path = Path(project.database_path) / "shot_templates.json"
    result = DEFAULTS.copy()
    if path.is_file():
        settings = json.loads(path.read_text(encoding="utf-8"))
        result.update({key: settings[key] for key in result if key in settings})
    return result


def validate(settings, sequence=SAMPLE["sequence"], shot=SAMPLE["shot"], categories=()):
    sample = dict(SAMPLE, sequence=sequence, shot=shot)
    preview = {key: expand(key, settings[key], **sample) for key in DEFAULTS}
    reserved = {
        "inputs",
        "tikdatabase",
        "layout",
        "animation",
        "fx",
        "lighting",
        "comp",
    }
    reserved.update(c.casefold() for c in categories)
    directories = ("cache", "render", "review", "assembly")
    for key in directories:
        if preview[key].split("/")[0].casefold() in reserved:
            raise ValueError("输出目录不能和工种或接收目录重合")
    names = [preview[k].casefold() + "/" for k in directories]
    if any(
        p.startswith(q)
        for i, p in enumerate(names)
        for j, q in enumerate(names)
        if i != j
    ):
        raise ValueError("缓存、渲染、审片和组装需使用独立路径")
    return preview


def save_profile(project, settings, previous):
    if project.check_permissions(level=3) != 1:
        raise PermissionError("项目模板需要管理员权限")
    validate(settings)
    if profile(project) != previous:
        raise RuntimeError("项目模板已被修改，请重新打开")
    path = Path(project.database_path) / "shot_templates.json"
    tmp = path.with_suffix("." + uuid4().hex + ".tmp")
    tmp.write_text(json.dumps(settings, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def shot_spec(task):
    metadata = task.metadata
    return {
        key: metadata.get_value(key, default)
        for key, default in (
            ("start_frame", None),
            ("end_frame", None),
            ("fps", None),
            ("resolution", None),
            ("pre_handle", 0),
            ("post_handle", 0),
        )
    }


def check_spec(spec, allow_inherited_resolution=False):
    start, end = spec["start_frame"], spec["end_frame"]
    if not all(isinstance(x, int) for x in (start, end)) or start > end:
        raise ValueError("帧段不合法")
    fps = spec["fps"]
    if not fps or not math.isfinite(fps) or not 0 < fps <= 240:
        raise ValueError("帧率需大于 0 且不超过 240")
    if not all(0 <= spec[k] <= 10000 for k in ("pre_handle", "post_handle")):
        raise ValueError("预留帧需为 0–10000")
    if allow_inherited_resolution and "resolution" not in spec:
        return
    if (
        not spec["resolution"]
        or len(spec["resolution"]) != 2
        or not all(1 <= n <= 65536 for n in spec["resolution"])
    ):
        raise ValueError("检查分辨率")


def compare_spec(spec, actual):
    """Return rows for UI display even if a host cannot supply every field."""
    expected = {}
    if spec.get("start_frame") is not None and spec.get("end_frame") is not None:
        expected["range"] = [
            spec["start_frame"] - spec["pre_handle"],
            spec["end_frame"] + spec["post_handle"],
        ]
    expected.update(fps=spec.get("fps"), resolution=spec.get("resolution"))
    for key, label in (
        ("range", "帧段（含预留）"),
        ("fps", "帧率"),
        ("resolution", "分辨率"),
    ):
        want, got = expected.get(key), actual.get(key)
        if want is None or got is None:
            result = "未指定" if want is None else "未读取"
        else:
            same = abs(want - got) < 0.001 if key == "fps" else list(want) == list(got)
            result = "一致" if same else "有差异"
        yield label, want, got, result


def frames(expression, limit=100000):
    """Inclusive frame ranges and stride. Preserve order; never evaluate expressions."""
    values = {}
    for span in expression.split(","):
        match = re.fullmatch(
            r"\s*(-?\d{1,8})(?:\s*-\s*(-?\d{1,8})(?:\s*[xX](\d{1,6}))?)?\s*", span
        )
        if not match:
            raise ValueError("例如 59-99x4,84 或 59-99")
        start = int(match[1])
        stop = int(match[2]) if match[2] is not None else start
        step = int(match[3] or 1)
        if stop < start or step < 1 or (stop - start) // step + 1 + len(values) > limit:
            raise ValueError("检查帧段方向、步长和总帧数")
        values.update(dict.fromkeys(range(start, stop + 1, step)))
    return list(values)
