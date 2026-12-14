"""Run with python -I after installing the wheel. Never import the checkout."""

from importlib import metadata
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch


def verify(folder):
    os.environ.update(
        HOME=str(folder),
        USERPROFILE=str(folder),
        TIK_PROFILE_ROOT=str(folder),
        QT_QPA_PLATFORM="offscreen",
    )
    os.environ.pop("TIK_DCC", None)
    import tik_manager4
    from tik_manager4._version import __version__
    from tik_manager4.objects.preview import Preview
    from tik_manager4.ui import main
    from tik_manager4.ui.dialog.feedback import Feedback
    from tik_manager4.ui.Qt import QtCore

    dist = metadata.distribution("tik_manager4")
    module = Path(tik_manager4.__file__).resolve()
    assert module == dist.locate_file("tik_manager4/__init__.py").resolve()
    assert not module.is_relative_to(
        Path(__file__).resolve().parents[1] / "tik_manager4"
    )
    assert dist.version == __version__
    assert not any("BSD License" in x for x in dist.metadata.get_all("Classifier", []))
    assert dist.metadata["License-File"] == "LICENSE"
    for relative in (
        "defaults/users.json",
        "ui/theme/tikManager.qss",
        "ui/theme/rc/tik_main.ico",
        "dcc/scene_worker.py",
        "dcc/media_worker.py",
        "dcc/blender/setup/tik_4_init_windows.py",
        "dcc/houdini/hda/tik_lop_import.hda",
        "external/kitsu/certifi/cacert.pem",
        "management/shotgrid/settings_ui.json",
    ):
        assert (module.parent / relative).is_file(), relative
    assert not (module.parent / "external/site-packages").exists()
    assert not (module.parent / "external/ffmpeg/ffmpeg.exe").exists()
    with patch("platform.system", return_value="Windows"):
        tool = str(folder / "bin" / "ffmpeg.exe")
        with patch("shutil.which", return_value=tool):
            assert Preview._check_ffmpeg(None) == tool
        with patch("shutil.which", return_value=None):
            assert Preview._check_ffmpeg(None) is False
    version = subprocess.check_output(
        [sys.executable, "-I", "-m", "tik_manager4", "--version"],
        cwd=folder,
        text=True,
        timeout=20,
    )
    assert version.strip() == dist.version
    entry = next(
        ep
        for ep in dist.entry_points
        if ep.group == "console_scripts" and ep.name == "tik_manager4"
    )
    commons = folder / "Commons"
    commons.mkdir()
    launch = main.launch
    windows = []

    def launch_and_close():
        window = launch()
        windows.append(window)
        QtCore.QTimer.singleShot(0, window.close)
        return window

    # Answer only the first-run directory prompt. Run the real Qt event loop.
    with (
        patch.object(Feedback, "pop_info"),
        patch.object(Feedback, "browse_directory", return_value=str(commons)) as choose,
        patch.object(main, "launch", launch_and_close),
    ):
        result = entry.load()()
    choose.assert_called_once()
    assert result == 0 and len(windows) == 1
    window = windows[0]
    assert window.styleSheet() and window.workspace.count() == 11
    assert Path(window.tik.user.common_directory) == commons
    assert (commons / "users.json").is_file()
    print(
        "PASS installed standalone", dist.version, "11 tabs, Commons, theme and workers"
    )


if __name__ == "__main__":
    with TemporaryDirectory(prefix="tik-install-") as temp:
        verify(Path(temp).resolve())
