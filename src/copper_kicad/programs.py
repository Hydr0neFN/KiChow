"""The programs that KiChow starts, and never one of the project folder.

An AI app starts KiChow in the project folder, and that project can be another person's. Windows looks for a program in
the current folder before the PATH, and Python looks there for modules after ``-c`` and ``-m``. Every start of a
program by its name goes through this module. The import sets the switch that turns the search of Windows off, also for
the programs that our programs start (the ``.cmd`` file of an npm program starts ``node``), and takes the relative folders out of
PYTHONPATH for the Pythons that we start.
"""
from __future__ import annotations

import os
import shutil

IS_WIN = os.name == "nt"
# in front of the code of `python -c`: no modules of the current folder. An empty or "." entry of PYTHONPATH is in
# sys.path as the full path of that folder.
NO_CWD = "import os, sys; sys.path[:] = [p for p in sys.path if p and os.path.abspath(p) != os.getcwd()]; "


def clean_pythonpath(environ) -> None:
    """Keep only the absolute folders of PYTHONPATH in ``environ``: a relative one is a folder of the project."""
    kept = [p for p in environ.pop("PYTHONPATH", "").split(os.pathsep) if os.path.isabs(p)]
    if kept:
        environ["PYTHONPATH"] = os.pathsep.join(kept)


if IS_WIN:
    os.environ["NoDefaultCurrentDirectoryInExePath"] = "1"
clean_pythonpath(os.environ)      # every child gets this environment, also the Pythons that our programs start


def path_folders() -> list[str]:
    """The folders of the PATH that are not the project's: absolute ones, without the ``node_modules/.bin`` of the
    current folder and of its parents (``npx`` puts them on the PATH)."""
    try:
        here = os.path.join(os.path.realpath(os.getcwd()), "").lower()
    except OSError:         # the current folder was deleted
        here = ""
    kept = []
    for folder in os.environ.get("PATH", os.defpath).split(os.pathsep):
        if IS_WIN:
            folder = folder.strip('"')
        if not os.path.isabs(folder):
            continue
        bin_ = os.path.normpath(folder)
        modules = os.path.dirname(bin_)
        if (os.path.basename(modules).lower(), os.path.basename(bin_).lower()) == ("node_modules", ".bin")                 and here.startswith(os.path.join(os.path.realpath(os.path.dirname(modules)), "").lower()):
            continue
        kept.append(folder)
    return kept


def which(name: str) -> str | None:
    """The program ``name`` (or the full path ``name``) as the PATH gives it, or None. ``shutil.which`` looks in the
    current folder too: always on Windows before Python 3.12, and everywhere for a relative path."""
    whole = os.path.isabs(name)
    if os.path.dirname(name) and not whole:
        return None
    if not IS_WIN:
        return shutil.which(name, path=os.pathsep.join(path_folders()))
    endings = [e for e in os.environ.get("PATHEXT", "").split(";") if e] or [".COM", ".EXE", ".BAT", ".CMD"]
    names = [name] if name.lower().endswith(tuple(e.lower() for e in endings)) else [name + e for e in endings]
    folders = [""] if whole else path_folders()
    paths = (os.path.join(f, n) for f in folders for n in names)
    return next((p for p in paths if os.path.exists(p) and not os.path.isdir(p)), None)


def system(name: str) -> str:
    """The full path of a program of Windows: ``system("taskkill")``."""
    folder = os.path.join(os.environ.get("SystemRoot") or r"C:\Windows", "System32")
    if name == "powershell":
        folder = os.path.join(folder, "WindowsPowerShell", "v1.0")
    return os.path.join(folder, name + ".exe")


if "PATH" in os.environ:        # the programs that our programs start must not come from the project either
    os.environ["PATH"] = os.pathsep.join(path_folders())
