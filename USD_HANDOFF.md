# Blender / Houdini USD handoff

Select **Asset-Sequence + USD** when creating a project. This option derives from the active Commons asset_sequence template. Layout and Fx gain the usd extractor in the new project only. Existing formats are retained. The project gets a snapshot of the category definitions and does not follow subsequent Commons category edits automatically.

Use Layout in Blender and reference the published USD in Houdini Solaris. This fork exports Houdini object-level geometry from /obj. Keep only intended geometry there, with reference geometry in /stage. A Solaris-only scene needs an object-level output for this exporter. Import the Fx USD in Blender. Exporters use each category's own frame range.

## Smoke tests

From the repo root with the repo on PYTHONPATH and Qt available, run python tests/project_usd_smoke.py in a fresh process. The test creates disposable profiles. For the DCC test use a fresh empty TIK_SMOKE_DIR shared by three clean processes. Set TIK_TEST_QT to a Blender-compatible PySide installation if necessary.

1. PHASE=Layout run blender -b --factory-startup --python-exit-code 1 -P tests/shot_usd_smoke.py
2. PHASE=Fx run hython tests/shot_usd_smoke.py
3. PHASE=Check run the same Blender command as step 1.

This tests USD extract and ingest directly, including a new moving box in Houdini. It does not run a production publish or simulate water.
