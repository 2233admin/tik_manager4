"""Test the new-project option with a disposable profile, never the artist's Commons."""
import os
import tempfile
from pathlib import Path
from copy import deepcopy

with tempfile.TemporaryDirectory() as root:
    os.environ.update(USERPROFILE=root, HOME=root, TIK_PROFILE_ROOT=root, QT_QPA_PLATFORM="offscreen")
    import tik_manager4
    from tik_manager4.ui.Qt import QtWidgets
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    commons = Path(root) / "Commons"
    commons.mkdir()
    tik = tik_manager4.initialize("Standalone", common_folder=str(commons))
    tik.user.set("Admin", "1234")
    from tik_manager4.ui.dialog.project_dialog import NewProjectDialog
    dialog = NewProjectDialog(tik)
    template = next(s for s in dialog.structure_list if s.get("usd_handoff"))
    before = deepcopy(tik.user.commons.category_definitions.properties)
    for name, data in (("USD", template), ("Standard", dialog.structure_list[0])):
        assert tik.create_project(str(Path(root) / name), structure_data=data) == 1
        cats = tik.project.category_definitions.properties
        for cat in ("Layout", "Fx"):
            assert cats[cat]["extracts"] == before[cat]["extracts"] + (["usd"] if name == "USD" else [])
        assert tik.user.commons.category_definitions.properties == before
        print("PASS", name, cats["Fx"]["extracts"])
