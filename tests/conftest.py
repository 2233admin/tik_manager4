"""Configuration for pytest."""
import os
import stat
import shutil
from tempfile import TemporaryDirectory

import pytest


def pytest_configure(config):
    """Isolate file logs created during test collection, before fixtures run."""
    profile = TemporaryDirectory(prefix="tik-collection-")
    config.add_cleanup(profile.cleanup)
    env = pytest.MonkeyPatch()
    config.add_cleanup(env.undo)
    env.setenv("TIK_PROFILE_ROOT", os.path.abspath(profile.name))


@pytest.fixture(autouse=True)
def isolated_profile(tmp_path_factory, monkeypatch):
    """Keep settings and default projects away from the artist's profile."""
    profile = tmp_path_factory.mktemp("tik-profile")
    monkeypatch.setenv("TIK_PROFILE_ROOT", str(profile))
    return profile


@pytest.fixture
def tik(tmp_path):
    """Initialize the standalone app with disposable Commons and settings."""
    import tik_manager4

    commons = tmp_path / "mockup_common"
    commons.mkdir()
    return tik_manager4.initialize("Standalone", common_folder=str(commons))


@pytest.fixture(scope='session', autouse=True)
def files():
    """Fixture to handle files."""
    return Files()


class Files:
    def _onerror_handler(self, func, path, exc_info):
        """
        Error handler for shutil.rmtree to handle read-only files.
        """

        # If the error is due to a permission error and the file is read-only
        if issubclass(exc_info[0], PermissionError):
            os.chmod(path, stat.S_IWRITE)  # Give write permission
            func(path)  # Retry the original function
        else:
            raise  # Re-raise the original exception if it's not a permission error

    def force_remove_directory(self, directory_path):
        """
        Forcefully remove a directory along with read-only files.
        """
        try:
            shutil.rmtree(str(directory_path), onerror=self._onerror_handler)
            print(f"Successfully removed {directory_path}.")
        except Exception as e:
            print(f"Error removing {directory_path}: {e}")
