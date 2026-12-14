"""Create portable Tik LIVE / PROMOTED layers without flattening artist data."""

import os
import logging
from pathlib import Path
from uuid import uuid4

from tik_manager4.core import utils

STAGE_FIELDS = (
    "defaultPrim",
    "startTimeCode",
    "endTimeCode",
    "framesPerSecond",
    "timeCodesPerSecond",
    "metersPerUnit",
    "upAxis",
    "kilogramsPerUnit",
)


def inspect_layer(path, limit=5000):
    """Snapshot the composed hierarchy without loading payloads or modifying a layer."""
    try:
        from pxr import Usd, UsdGeom
    except ImportError as exc:
        raise RuntimeError("检查 USD 需要当前 Python 环境提供 OpenUSD（pxr）") from exc
    stage = Usd.Stage.Open(str(Path(path).resolve(strict=True)), Usd.Stage.LoadNone)
    if not stage:
        raise ValueError(f"无法读取 {path}")
    root = stage.GetRootLayer()
    tree, types = [], {}
    truncated = False
    for prim in stage.TraverseAll():
        if len(tree) >= limit:
            truncated = True
            break
        kind = prim.GetTypeName() or "Prim"
        types[kind] = types.get(kind, 0) + 1
        tree.append((str(prim.GetPath()), kind, prim.HasPayload(), prim.IsActive()))
    layers = []
    stack = stage.GetLayerStack(False)
    for layer in list(stack) + sorted(
        (
            layer
            for layer in stage.GetUsedLayers()
            if layer not in stack and not layer.anonymous
        ),
        key=lambda layer: layer.identifier,
    ):
        role = "根层" if layer == root else "子层" if layer in stack else "引用"
        layers.append((role, layer.realPath or layer.identifier))
    return dict(
        tree=tree,
        types=types,
        truncated=truncated,
        layers=layers,
        range=[stage.GetStartTimeCode(), stage.GetEndTimeCode()]
        if stage.HasAuthoredTimeCodeRange()
        else None,
        fps=stage.GetTimeCodesPerSecond()
        if root.HasTimeCodesPerSecond() or root.HasFramesPerSecond()
        else None,
        axis=str(UsdGeom.GetStageUpAxis(stage))
        if stage.HasAuthoredMetadata("upAxis")
        else None,
        meters=UsdGeom.GetStageMetersPerUnit(stage)
        if stage.HasAuthoredMetadata("metersPerUnit")
        else None,
        default_prim=str(stage.GetDefaultPrim().GetPath())
        if stage.GetDefaultPrim()
        else "",
        errors=[str(error) for error in stage.GetCompositionErrors()],
    )


def alias_text(source, target):
    """Copy stage metadata and write relative POSIX paths."""
    relative = Path(os.path.relpath(source, target.parent)).as_posix()
    try:
        from pxr import Sdf
    except ImportError:
        logging.getLogger(__name__).warning(
            "OpenUSD unavailable: %s references a sublayer without root timing",
            target,
        )
        if "@" in relative:
            raise ValueError("USD paths containing @ require OpenUSD")
        return f"#usda 1.0\n(\n    subLayers = [@{relative}@]\n)\n"
    # Anonymous opening prevents reusing a cached layer from an older version.
    original = Sdf.Layer.OpenAsAnonymous(str(source))
    if not original:
        raise ValueError(f"Unable to read USD layer {source}")
    layer = Sdf.Layer.CreateAnonymous(".usda")
    layer.subLayerPaths = [relative]
    for key in STAGE_FIELDS:
        if original.pseudoRoot.HasInfo(key):
            layer.pseudoRoot.SetInfo(key, original.pseudoRoot.GetInfo(key))
    return layer.ExportToString()


def write_alias(source, target):
    """Atomically replace only the alias, preserving Tik's write protection."""
    text = alias_text(source, target)
    tmp = target.with_name(f".{target.name}.{uuid4().hex}.tmp")
    try:
        tmp.write_text(text, encoding="utf-8")
        if target.exists():
            utils.write_unprotect(target)
        tmp.replace(target)
    finally:
        if target.is_file():
            utils.write_protect(target)
        tmp.unlink(missing_ok=True)
