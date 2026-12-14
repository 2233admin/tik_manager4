"""Run the native standalone UI from a checkout or installed package."""

import sys

from tik_manager4._version import __version__


def main():
    """Use the same application and window for all standalone entry points."""
    if sys.argv[1:] == ["--version"]:
        print(__version__)
        return 0

    from tik_manager4.ui import main as ui
    from tik_manager4.ui.Qt import QtWidgets

    app = QtWidgets.QApplication(sys.argv)
    # Keep the top-level window alive until the Qt event loop ends.
    app.tik_window = ui.launch()
    return app.exec() if hasattr(app, "exec") else app.exec_()


if __name__ == "__main__":
    sys.exit(main())
