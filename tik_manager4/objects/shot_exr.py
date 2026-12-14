"""Bounded OpenEXR header inspection and optional OpenImageIO preview commands."""

from functools import lru_cache
import os
from pathlib import Path
import shutil
import struct


def read_header(path):
    """Find RGB groups and part numbers without loading image pixels.

    See https://openexr.com/en/latest/OpenEXRFileLayout.html. Channel order is
    not assumed. Never pass attribute values through a shell or an evaluator.
    """

    def read(count):
        if count < 0 or stream.tell() + count > 16 * 1024**2:
            raise ValueError("EXR header exceeds preview limit")
        value = stream.read(count)
        if len(value) != count:
            raise ValueError("Incomplete EXR header")
        return value

    def name():
        buf = bytearray()
        while len(buf) <= 255:
            char = read(1)
            if char == b"\0":
                return bytes(buf)
            buf.extend(char)
        raise ValueError("EXR attribute name too long")

    groups = []
    size = None
    space = ""
    with path.open("rb") as stream:
        if read(4) != b"\x76\x2f\x31\x01":
            raise ValueError("Not OpenEXR")
        multipart = struct.unpack("<I", read(4))[0] & 0x1000
        part = 0
        while True:
            field = name()
            if not field:
                break
            channels = {}
            while field:
                kind = name()
                value = read(struct.unpack("<I", read(4))[0])
                if (
                    field == b"dataWindow"
                    and kind == b"box2i"
                    and len(value) == 16
                    and not part
                ):
                    x, y, right, top = struct.unpack("<4i", value)
                    size = [right - x + 1, top - y + 1]
                if field == b"colorInteropID" and not part:
                    space = value.rstrip(b"\0").decode("ascii", "replace")
                if field == b"channels" and kind == b"chlist":
                    pos = 0
                    while pos < len(value) and value[pos]:
                        end = value.index(b"\0", pos)
                        if end + 17 > len(value):
                            raise ValueError("Truncated EXR channel")
                        key, _, color = (
                            value[pos:end].decode("utf-8", "replace").rpartition(".")
                        )
                        channels.setdefault(key, set()).add(color)
                        pos = end + 17
                field = name()
            for key, colors in channels.items():
                if {"R", "G", "B"} <= colors:
                    groups.append((part, key))
            if not multipart:
                break
            part += 1
        if not size or min(size) <= 0 or not stream.read(1):
            raise ValueError("Missing EXR data window or image data")
    groups.sort(key=lambda pair: 0 if pair[1].endswith(".Combined") else 1)
    return size, groups, space


@lru_cache(maxsize=1)
def tools():
    """OpenImageIO and Blender's own OCIO config are optional and machine-local."""
    from tik_manager4.objects.scene_handoff import executable

    decoder = shutil.which("oiiotool")
    if decoder and Path(decoder).resolve().parent == Path.cwd().resolve():
        decoder = None
    if not decoder:
        try:
            tool = executable("hython").with_name(
                "hoiiotool.exe" if os.name == "nt" else "hoiiotool"
            )
            if tool.is_file():
                decoder = str(tool)
        except FileNotFoundError:
            pass
    config = None
    try:
        base = executable("blender").parent
        config = next(base.glob("*/datafiles/colormanagement/config.ocio"), None)
    except FileNotFoundError:
        pass
    return decoder, config


def preview(path, target, header, index, view=""):
    """Return argument tokens for one selected RGB group. Write only a temporary PNG."""
    exe, config = tools()
    if not exe:
        raise FileNotFoundError("未发现 OpenImageIO")
    size, groups, space = header
    part, key = groups[index]
    if any(char in key for char in ("=", ",", "\n", "\r")):
        raise ValueError("通道名无法直接预览，请用外部播放器")
    # Blender 5.x writes each pass as an individual RGB(A) part. OIIO orders
    # those channels RGB(A), but can parse "01 Layer.Combined.R" as index 1.
    # Requesting that spelling three times silently produces a grayscale image.
    if sum(p == part for p, _ in groups) == 1:
        channels = "0,1,2"
    elif key[:1].isdigit():
        raise ValueError("该 EXR 混用了多组数字通道名，无法直接预览")
    else:
        channels = ",".join((key + "." if key else "") + c for c in "RGB")
    command = [exe, "--evaloff", "--wildcardoff", "--threads", "2"]
    if view:
        if not config or view not in ("AgX", "Standard") or space not in COLOR_SPACES:
            raise ValueError("无法应用指定显示变换")
        command.extend(("--colorconfig", str(config)))
    command.extend(
        (str(path), "--subimage", str(part), "--ch", channels, "--chnames", "R,G,B")
    )
    if size[0] > 1600 or size[1] > 900:
        command.extend(
            ("--resize", "1600x0" if size[0] * 9 > size[1] * 16 else "0x900")
        )
    if view:
        command.extend((f"--ociodisplay:from={space}", "sRGB", view))
    command.extend(("-d", "uint8", "--eraseattrib", ".*", "-o", str(target)))
    return command


COLOR_SPACES = {"lin_ap1_scene", "lin_rec709_scene", "lin_ap0_scene"}
