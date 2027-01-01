"""KiChow — an MCP server that turns AI agents into KiCad power users."""
import os
import sys

# `python -m copper_kicad...` puts the current folder in front of sys.path: the project, which can hold a json.py. Python
# imports this package before the module of -m, and argv[0] is still "-m" then.
if sys.argv[:1] == ["-m"] and sys.path and sys.path[0] in ("", os.getcwd()):
    del sys.path[0]

__version__ = "1.2.6"
SERVER_NAME = "kichow"
DISPLAY_NAME = "KiChow"
BRAND_ACCENT = "#C8783C"
BRAND_BG = "#16161A"
