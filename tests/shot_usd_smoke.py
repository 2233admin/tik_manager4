"""Run in clean Blender, hython, Blender processes with PHASE Layout, Fx, Check."""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
folder = Path(os.environ["TIK_SMOKE_DIR"]).resolve()
folder.mkdir(parents=True, exist_ok=True)
os.environ["TIK_PROFILE_ROOT"] = str(folder)
phase = os.environ["PHASE"]
os.environ["TIK_DCC"] = "houdini" if phase == "Fx" else "blender"
if phase == "Fx":
    import hou
    from pxr import Usd as USD
    from tik_manager4.dcc.houdini.extract.usd import Usd
    from tik_manager4.dcc.houdini.ingest.usd import Usd as Importer
    hou.setFps(25)
    ref = Importer()
    ref.ingest_path = (folder / "USD_Layout_v001.usd").as_posix()
    ref._reference_default()
    stage = hou.node("/stage").children()[-1].stage()
    assert any(p.GetTypeName() == "Mesh" for p in stage.Traverse())
    obj = hou.node("/obj").createNode("geo")
    obj.createNode("box").parm("tx").setExpression("$F-59")
else:
    if os.getenv("TIK_TEST_QT"):
        sys.path.insert(0, os.environ["TIK_TEST_QT"])
    import bpy
    from tik_manager4.dcc.blender.extract.usd import Usd
    from tik_manager4.dcc.blender.ingest.usd import Usd as Importer
    scene = bpy.context.scene
    scene.render.fps = 25
    if phase == "Layout":
        for frame in (59, 61):
            bpy.context.object.location.x = frame - 59
            bpy.context.object.keyframe_insert("location", frame=frame)
    else:
        bpy.ops.wm.read_factory_settings(use_empty=True)
        ref = Importer()
        ref.ingest_path = (folder / "USD_Fx_v001.usd").as_posix()
        ref._bring_in_default()
        assert any(o.type == "MESH" for o in bpy.context.scene.objects)
        scene = bpy.context.scene
        assert (scene.frame_start, scene.frame_end) == (59, 61)
        mesh = next(o for o in scene.objects if o.type == "MESH")
        from mathutils import Vector
        centers = []
        for frame in (59, 60, 61):
            scene.frame_set(frame)
            obj = mesh.evaluated_get(bpy.context.evaluated_depsgraph_get())
            centers.append(sum((obj.matrix_world @ Vector(v)).x for v in obj.bound_box) / 8)
        print("PASS return", centers)
        assert all(abs(x - i) < 1e-4 for i, x in enumerate(centers))

if phase in ("Layout", "Fx"):
    ex = Usd()
    ex.category = phase
    ex.extract_name = phase
    ex.extract_folder = str(folder)
    ex.version_string = "v001"
    for key, value in (("start_frame", 59), ("end_frame", 61)):
        ex.settings[phase].edit_property(key, value)
    ex.extract()
    assert ex.state == "success", ex.message
    assert Path(ex.resolve_output()).is_file()
    if phase == "Layout":
        assert (scene.frame_start, scene.frame_end) == (1, 250)
    else:
        for path in (ref.ingest_path, ex.resolve_output()):
            data = USD.Stage.Open(path)
            print(path, data.GetStartTimeCode(), data.GetEndTimeCode(), data.GetTimeCodesPerSecond())
            assert data.GetTimeCodesPerSecond() == 25
            assert (data.GetStartTimeCode(), data.GetEndTimeCode()) == (59, 61)
    print("PASS", ex.resolve_output())
