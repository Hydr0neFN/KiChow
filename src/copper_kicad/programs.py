"""The programs that KiChow starts, and never one of the project folder.

An AI app starts KiChow in the project folder, and that project can be another person's. Windows looks for a program in
the current folder before the PATH, and Python looks there for modules after ``-c`` and ``-m``. Every start of a
program by its name goes through this module. The import sets the switch that turns the search of Windows off, also for
the programs that our programs start (the ``claude.cmd`` of npm starts ``node``).
"""
from __future__ import annotations

import os
import shutil

IS_WIN = os.name == "nt"
# in front of the code of `python -c`: no modules of the current folder
NO_CWD = "import sys; sys.path[:] = [p for p in sys.path if p]; "

if IS_WIN:
    os.environ["NoDefaultCurrentDirectoryInExePath"] = "1"


def which(name: str) -> str | None:
    """The program ``name`` (or the full path ``name``) as the PATH gives it, or None. ``shutil.which`` looks in the
    current folder too: always on Windows before Python 3.12, and everywhere for a relative path."""
    whole = os.path.isabs(name)
    if os.path.dirname(name) and not whole:
        return None
    if not IS_WIN:
        return shutil.which(name)
    endings = [e for e in os.environ.get("PATHEXT", "").split(";") if e] or [".COM", ".EXE", ".BAT", ".CMD"]
    names = [name] if name.lower().endswith(tuple(e.lower() for e in endings)) else [name + e for e in endings]
    folders = [""] if whole else [f for f in (p.strip('"') for p in os.environ.get("PATH", "").split(";")) if os.path.isabs(f)]
    paths = (os.path.join(f, n) for f in folders for n in names)
    return next((p for p in paths if os.path.exists(p) and not os.path.isdir(p)), None)


def system(name: str) -> str:
    """The full path of a program of Windows: ``system("taskkill")``."""
    folder = os.path.join(os.environ.get("SystemRoot") or r"C:\Windows", "System32")
    if name == "powershell":
        folder = os.path.join(folder, "WindowsPowerShell", "v1.0")
    return os.path.join(folder, name + ".exe")
