"""``kichow _takeover UV``: the last step of Setup.exe when `uv tool install kichow` was there before.

Two copies confuse: PATH and the AI apps can start the old one. The AI apps that start the copy of uv get the entry of this
KiChow, and then the copy of uv goes. An installation from a source folder (`--editable`) stays. KiChow's data folder belongs
to both, so nothing in it changes.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from .. import programs
from . import clients, kicad_setup

_NO_WINDOW = 0x08000000 if clients.IS_WIN else 0


def _uv(uv: str, *args) -> tuple[int, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("UV_")}      # Setup.exe points these at its own folder
    try:
        r = subprocess.run([uv, *args], capture_output=True, text=True, errors="replace", timeout=120, env=env,
                           creationflags=_NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return 1, ""
    return r.returncode, r.stdout.strip()


def _below(path: str, folder: Path) -> bool:
    try:
        return Path(os.path.normcase(folder)) in Path(os.path.normcase(path)).parents
    except (OSError, ValueError):
        return False


def _command(entry: dict | None) -> str:
    c = (entry or {}).get("command")
    c = c[0] if isinstance(c, list) and c else c
    return c if isinstance(c, str) else ""


def run(uv: str, install=clients.install, entries=clients.entries, call=_uv, processes=kicad_setup.processes) -> str:
    """What was done, as one line; "" when there is no copy of uv."""
    code, tools = call(uv, "tool", "dir")
    _, bins = call(uv, "tool", "dir", "--bin")
    old = Path(tools) / "kichow" if code == 0 and tools else None
    if old is None or not old.is_dir() or old.resolve() in Path(sys.prefix).resolve().parents or old.resolve() == Path(sys.prefix).resolve():
        return ""
    try:
        receipt = (old / "uv-receipt.toml").read_text(encoding="utf-8")
    except OSError:
        return ""
    if "editable" in receipt:
        return f"kept: {old} runs from a source folder"
    exe = Path(bins) / ("kichow.exe" if clients.IS_WIN else "kichow") if bins else None
    mine = [e["client"] for e in entries()
            if _command(e["entry"]) and (_below(_command(e["entry"]), old) or exe is not None
                                         and os.path.normcase(_command(e["entry"])) == os.path.normcase(str(exe)))]
    moved = sorted(set(mine))
    if moved:
        res = install(moved)
        if any(ch["action"] == "error" for ch in res["changes"]):
            return "kept: an AI app could not be moved to this KiChow"     # its entry still needs the old copy
    for pid, _, command in processes():
        if pid != os.getpid() and (_below(command.split(" ")[0] if not clients.IS_WIN else command, old)
                                   or exe is not None and os.path.normcase(command) == os.path.normcase(str(exe))):
            if clients.IS_WIN:                                       # a running program cannot be deleted
                subprocess.run([programs.system("taskkill"), "/F", "/PID", str(pid)], capture_output=True, timeout=15,
                               creationflags=_NO_WINDOW)
    code, _ = call(uv, "tool", "uninstall", "kichow")
    return (f"removed the copy that uv installed ({old})" if code == 0 else f"the copy that uv installed stays: {old}") + (
        f"; moved: {', '.join(moved)}" if moved else "")


def main(argv: list[str]) -> int:
    said = run(argv[0]) if len(argv) == 1 else ""
    if said:
        print(said)
    return 0
