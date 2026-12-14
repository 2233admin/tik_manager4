# Blender / Houdini USD handoff

## Choose the path for the shot

Use **Asset-Sequence + USD** when creating a new project to opt into native USD extractors in Layout and Fx. The definitions are copied from the active Commons into the new project. The base template retains its original formats. Changes in Commons do not automatically propagate to that project copy.

For the **native DCC extractors**, publish Layout in Blender and reference the result in Solaris. The existing Houdini extractor uses object-level geometry under `/obj`. Keep reference geometry in `/stage`. Both extractors read the range of the active category.

For a **saved scene in State Manager**, select the Blender camera or local geometry collection, or choose the specific top-level Solaris LOP. This path supports a Solaris-only scene. The queue captures a continuous frame range and runs a separate process without opening a new application window. It publishes a numbered `usd` element from a temporary USDC after validation. Blender exports geometry or camera data without look development. The Solaris worker uses a flattened stage and can retain external dependencies such as referenced textures. Neither route bundles a complete asset tree.

## Scene construction and updates

Use the new-scene dialog to create the first version. Set shot metadata before building. Blender applies frame range, handles, FPS, full resolution and optional USD/Alembic collections. Houdini sets the timeline and chains optional USD sublayers through a new `/stage/TIK_SETTINGS` Render Settings LOP to an output. This does not start a render. An existing scene without that node may have no single resolution to report.

A receipt stages a versioned single file in Inputs. To update an existing scene, select the recipient's latest work, inspect, then explicitly choose a compatible binding or a new input. Blender tracks managed collections and checks ownership and external users before replacement. A replacement must preserve a managed active camera by name. A new independent Houdini sublayer does not change existing node wiring. File parameters with keyframes are excluded. A saved update is reopened and validated before Tik registers the next work version. Nothing is patched into an open viewport.

Use trusted projects and installed hosts. Loading a Houdini file can cook nodes. Check relative paths after moving projects. For an active workspace, new exports record size and modification time of recognized references. This covers known file parameters and Blender dependencies, not all implicit, recursive or time-dependent inputs.

## Runtime

- Run from a source checkout with the repository root on `PYTHONPATH`. The pilot uses Python 3.13 with PySide6, Blender 5.3 and Houdini 22.0.466. The executable lookup honors `TIK_BLENDER_EXE` and `TIK_HYTHON_EXE` as absolute paths before Windows install discovery or PATH.
- Standalone OpenUSD bindings (`usd-core` providing `pxr`) enable inspection and root metadata copying for LIVE and PROMOTED. Without bindings, aliases retain a relative sublayer link only. Use numbered products if the downstream DCC needs explicit timing. The worker uses each DCC's own OpenUSD libraries.
- FFmpeg on PATH handles movie frames, EXR and DPX in the media dialog. The preview is for aligning existing frames. Use the production viewer for color-critical checks.
- The worker script must be available as `tik_manager4/dcc/scene_worker.py` to external Python interpreters. The two standalone PyInstaller specs include it as data. Frozen binaries are not part of the source delivery.

## Reproducible checks

Run each script in a fresh process. The standalone tests allocate disposable profiles and projects.

| Script | Verification |
| --- | --- |
| `python tests/project_usd_smoke.py` | Standard preset vs opt-in USD, unchanged Commons |
| `python tests/state_manager_smoke.py` | Native versions, snapshots, pins, Promote, repeat runs and missing sources |
| `python tests/shot_workflow_smoke.py` | Templates, scoped execution, collisions, notes, media grouping, optional USD inspection and aliases |
| `python tests/shot_scene_smoke.py` | Real Blender and licensed hython, first versions, replacement, active camera, saved-scene export and input updates |
| `python tests/shot_review_smoke.py` | Disposable images, both wipe directions, dissolve, difference, notes, tags, favorites, thumbnails and frame maps |
| `python tests/shot_output_smoke.py` | A temporary cube and sound strip in Blender, actual viewport capture, audio sample checks, Cycles and multilayer EXR. Requires a graphical session, FFmpeg and FFprobe |

The Windows fork workflow runs the standalone project, queue, workflow and review checks. The publisher's signed release job stays on the source repository. Real DCC tests are opt-in on a workstation with the required software.

For a separate native extractor/ingestor check, provide an empty `TIK_SMOKE_DIR` to three fresh processes. Set `TIK_TEST_QT` to compatible Qt bindings if necessary. Run `tests/shot_usd_smoke.py` first with `PHASE=Layout` under background Blender, then with `PHASE=Fx` under hython, then with `PHASE=Check` under background Blender. It measures a moving box at three frames. This test uses no production files.

[镜头与交接](STATE_MANAGER.md) · [工作流对照](PRISM_ALIGNMENT.md)
