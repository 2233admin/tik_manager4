"""Run Tik Manager Standalone edition."""

# PyInstaller "tik_manager.py" -w -y --clean
# Move the executable and _internal folder to the root folder for the CSS to work

import sys

from tik_manager4.__main__ import main

if __name__ == "__main__":
    sys.exit(main())
