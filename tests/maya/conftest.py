"""Pytest configuration for Maya tests."""

import pytest


@pytest.fixture(scope='session', autouse=True)
def initialize():
    """Initialize Maya standalone session before running tests."""
    import maya.standalone
    try:
        maya.standalone.initialize()
    except RuntimeError:
        # Maya is already initialized
        pass
    yield
    maya.standalone.uninitialize()


@pytest.fixture
def tik(tmp_path):
    """Use the shared isolated profile fixture and a fresh Maya Commons."""
    import tik_manager4

    commons = tmp_path / "mockup_common"
    commons.mkdir()
    return tik_manager4.initialize("Maya", common_folder=str(commons))
