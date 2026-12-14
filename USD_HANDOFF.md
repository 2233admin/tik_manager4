# Blender / Houdini USD handoff

## Choose the path for the shot

Use **Asset-Sequence + USD** when creating a new project to opt into native USD extractors in Layout and Fx. The definitions are copied from the active Commons into the new project. The base template retains its original formats. Changes in Commons do not automatically propagate to that project copy.

For the **native DCC extractors**, publish Layout in Blender and reference the result in Solaris. The existing Houdini extractor uses object-level geometry under `/obj`. Keep reference geometry in `/stage`. Both extractors read the range of the active category.

For a **saved scene in State Manager**, select the Blender camera or local geometry collection, or choose the specific top-level Solaris LOP. This path supports a Solaris-only scene. The queue captures a continuous frame range and runs a separate process without opening a new application window. It publishes a numbered `usd` element from a temporary USDC after validation. Blender exports geometry or camera data without look development. The Solaris worker uses a flattened stage and can retain external dependencies such as referenced textures. Neither route bundles a complete asset tree.

## Shot assembly

The assembly page lists numbered USD elements for the selected Tik task. Pick a mode per work, verify dependencies, save a numbered composition and select the current revision. Each department owns a sublayer. Each work references source roots under its own namespace so parent camera transforms survive. Changing the current entry leaves previous revisions and existing scenes pinned. The dependency ZIP includes a top-level USDA and all project-relative files in the selected composition. Embedded absolute references that still resolve outside the staged package block export.

See [USD composition in production](https://renderman.pixar.com/stories/pixars-usd-pipeline), the [OpenUSD shot example](https://openusd.org/release/tut_end_to_end.html) and [OpenEXR](https://openexr.com/en/latest/about.html) for the public reference material. The version manifest and checks are local to this fork.

## Scene construction and updates

Use the new-scene dialog to create the first version. Set shot metadata before building. Blender applies frame range, handles, FPS, full resolution and optional USD/Alembic collections. Houdini sets the timeline and chains optional USD sublayers through a new `/stage/TIK_SETTINGS` Render Settings LOP to an output. This does not start a render. An existing scene without that node may have no single resolution to report.

A receipt stages a versioned single file in Inputs. To update an existing scene, select the recipient's latest work, inspect, then explicitly choose a compatible binding or a new input. Blender tracks managed collections and checks ownership and external users before replacement. A replacement must preserve a managed active camera by name. A new independent Houdini sublayer does not change existing node wiring. File parameters with keyframes are excluded. A saved update is reopened and validated before Tik registers the next work version. Nothing is patched into an open viewport.

Use trusted projects and installed hosts. Loading a Houdini file can cook nodes. Check relative paths after moving projects. For an active workspace, new exports record size and modification time of recognized references. This covers known file parameters and Blender dependencies, not all implicit, recursive or time-dependent inputs.

## Runtime

- Install the [standalone app](README.md) in a virtual environment. Run `python -m tik_manager4 --version` to check which version is active. The pilot uses Python 3.13 with PySide6, Blender 5.3 and Houdini 22.0.466. The executable lookup honors `TIK_BLENDER_EXE` and `TIK_HYTHON_EXE` as absolute paths before Windows install discovery or PATH.
- Standalone OpenUSD bindings (`usd-core` providing `pxr`) enable inspection and root metadata copying for LIVE and PROMOTED. Without bindings, aliases retain a relative sublayer link only. Use numbered products if the downstream DCC needs explicit timing. The worker uses each DCC's own OpenUSD libraries.
- FFmpeg and FFprobe handle movie decoding and encoding. OpenImageIO or Houdini's hoiiotool enables EXR layer previews. The preview is for aligning existing frames. Use the production viewer for color-critical checks.
- The worker script must be available as `tik_manager4/dcc/scene_worker.py` to external Python interpreters. The two standalone PyInstaller specs include it as data. Frozen binaries are not part of the source delivery.

## Host plugins

Use the [Blender startup](tik_manager4/dcc/blender/setup/how-to-install.txt) or [Houdini shelf](tik_manager4/dcc/houdini/setup/how-to-install.txt) from the Git checkout. Set `tik_path` to the directory containing the `tik_manager4` package. Windows Blender uses the bundled Qt bindings. Houdini uses the Qt bindings supplied with the host. Keep the standalone environment's Qt libraries out of the DCC search path. The Python wheel omits the Windows Qt bundle and FFmpeg executable.

Use the native DCC installer or the host instructions, then inspect **UI Elements → 插件与依赖**. The standalone registry and each DCC registry differ.

Studio plugins remain under `Commons/plugins/<host>/<type>/` with one Python file per plugin. The host is lowercase and the type is `extract`, `ingest`, `validation` or `extension`. Use a trusted Commons. To isolate Tik settings, logs and the default project, set `TIK_PROFILE_ROOT` to an existing absolute directory before launching the process. Leave it unset for the native location.

## Reproducible checks

Run each script in a fresh process. From a clean virtual environment with the standalone package installed, run `python -m pip install "opentimelineio>=0.18,<0.19"` for the editorial test. Install the `usd` extra for the assembly test. The standalone tests allocate disposable profiles and projects. Use `python -I -X utf8` in place of `python` to check the installed package without importing from the checkout.

| Script | Verification |
| --- | --- |
| `python -I -X utf8 tests/installed_package_smoke.py` | Installed entry point, version, first-run Commons, native Qt window, bundled data and FFmpeg lookup |
| `python tests/project_usd_smoke.py` | Standard preset vs opt-in USD, unchanged Commons |
| `python tests/state_manager_smoke.py` | Native versions, snapshots, pins, Promote, repeat runs and missing sources |
| `python tests/shot_workflow_smoke.py` | Templates, scoped execution, collisions, notes, media grouping, optional USD inspection and aliases |
| `python tests/shot_workspace_smoke.py` | Original project/task selection, real Commons menu extension, project isolation and publish jumps |
| `python tests/shot_assembly_smoke.py` | USD camera ownership, version activation, missing inputs, digest checks and a relocated ZIP |
| `python tests/scene_states_smoke.py` | Work-scoped import and export groups, pinning, inheritance and stale edits |
| `python tests/studio_smoke.py` | Department permissions, history, user filters, shared mounts, version checks and work creation |
| `python tests/editorial_smoke.py` | Native playback, review notes, OTIO SDK round trips, source trims, gaps, image sequences, markers and sound |
| `tests/host_states_smoke.py` | Blender and hython live ingest, scene snapshot persistence, version selection and native Blender OTIO |
| `python tests/shot_scene_smoke.py` | Real Blender and licensed hython, first versions, replacement, active camera, saved-scene export and input updates |
| `python tests/shot_review_smoke.py` | Disposable images, both wipe directions, dissolve, difference, notes, tags, favorites, thumbnails and frame maps |
| `python tests/shot_output_smoke.py` | A temporary cube and sound strip in Blender, actual viewport capture, audio sample checks, Cycles and multilayer EXR. Requires a graphical session, FFmpeg and FFprobe |

On pushes to main, the fork's Windows job builds a wheel from the source archive and runs the launch test and nine workflow checks against the installed wheel. A successful run makes the wheel available as `tik-manager4-wheel`. The publisher's signing job stays on the upstream repository.

The editorial test uses OpenTimelineIO as an independent reader and writer. The app reads and writes OTIO JSON without requiring the SDK in the host. FFprobe detects duration, size and embedded audio on untracked movies.

Run `blender --background --factory-startup --disable-autoexec --python-exit-code 1 --python tests/host_states_smoke.py` and `hython tests/host_states_smoke.py` in separate clean processes. The scripts print their scratch directories. The Blender check uses bundled Qt or `TIK_TEST_QT`. On Blender 5.3 the check also creates and re-reads a Sequencer timeline with a leading gap and a nonzero starting time. No render is submitted.

For a separate native extractor/ingestor check, provide an empty `TIK_SMOKE_DIR` to three fresh processes. Set `TIK_TEST_QT` to compatible Qt bindings if necessary. Run `tests/shot_usd_smoke.py` first with `PHASE=Layout` under background Blender, then with `PHASE=Fx` under hython, then with `PHASE=Check` under background Blender. It measures a moving box at three frames. This test uses no production files.

[镜头与交接](STATE_MANAGER.md) · [工作流对照](PRISM_ALIGNMENT.md)
