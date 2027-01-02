"""``kichow _takeover UV``: the last step of Setup.exe. It clears what older versions left.

A copy from `uv tool install` or `pipx install` confuses: PATH and the AI apps can start the old one. The AI apps that start that
copy get the entry of this KiChow, and then the copy goes. Routers and Java runtimes of older versions go too. An installation from a
source folder (`--editable`) stays. The settings, parts and sign-ins in KiChow's data folder belong to all copies, so they stay.
"""
from __future__ import annotations

import os
import re
import shutil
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


def _copies(uv: str, call) -> list[tuple[Path, Path | None, list[str]]]:
    """(folder, launcher, command that removes it) of each copy that uv or pipx installed."""
    out = []
    name = "kichow.exe" if clients.IS_WIN else "kichow"
    code, tools = call(uv, "tool", "dir")
    if code == 0 and tools and (Path(tools) / "kichow" / "uv-receipt.toml").is_file():
        _, bins = call(uv, "tool", "dir", "--bin")
        out.append((Path(tools) / "kichow", Path(bins) / name if bins else None, [uv, "tool", "uninstall", "kichow"]))
    pipx = programs.which("pipx")
    if pipx:
        code, venvs = call(pipx, "environment", "--value", "PIPX_LOCAL_VENVS")
        if code == 0 and venvs and (Path(venvs) / "kichow" / "pipx_metadata.json").is_file():
            _, bins = call(pipx, "environment", "--value", "PIPX_BIN_DIR")
            out.append((Path(venvs) / "kichow", Path(bins) / name if bins else None, [pipx, "uninstall", "kichow"]))
    return out


def _editable(old: Path) -> bool:
    for name in ("uv-receipt.toml", "pipx_metadata.json"):
        try:
            text = (old / name).read_text(encoding="utf-8")
        except OSError:
            continue
        return "editable" in text if name.startswith("uv") else '"--editable"' in text or '"-e"' in text
    return True          # unknown: leave it alone


def _same(a: str, b: Path | None) -> bool:
    return b is not None and os.path.normcase(a) == os.path.normcase(str(b))


def run(uv: str, install=clients.install, entries=clients.entries, call=_uv, processes=kicad_setup.processes) -> list[str]:
    """What was done, one line for each copy."""
    said = []
    here = Path(sys.prefix).resolve()
    for old, exe, remove in _copies(uv, call):
        if old.resolve() == here or old.resolve() in here.parents:
            continue
        if _editable(old):
            said.append(f"kept: {old} runs from a source folder")
            continue
        moved = sorted({e["client"] for e in entries()
                        if _command(e["entry"]) and (_below(_command(e["entry"]), old) or _same(_command(e["entry"]), exe))})
        if moved and any(ch["action"] == "error" for ch in install(moved)["changes"]):
            said.append(f"kept: {old}, because an AI app could not be moved to this KiChow")     # its entry still needs it
            continue
        if clients.IS_WIN:                                           # a running program cannot be deleted
            for pid, _, command in processes():
                if pid != os.getpid() and (_below(command, old) or _same(command, exe)):
                    subprocess.run([programs.system("taskkill"), "/F", "/PID", str(pid)], capture_output=True, timeout=15,
                                   creationflags=_NO_WINDOW)
        code, _ = call(*remove)
        said.append((f"removed the older copy {old}" if code == 0 else f"the older copy stays: {old}")
                    + (f"; moved: {', '.join(moved)}" if moved else ""))
    return said


def clear_downloads() -> list[str]:
    """Delete the routers and Java runtimes that only older versions used, and what a stopped download left."""
    from ..pcb import freerouting as F

    if os.environ.get("COPPER_FREEROUTING_VERSION"):       # the user chose a version
        return []
    F._clear_leftovers()
    gone = []
    for p in F.tools_dir().iterdir():
        if re.fullmatch(r"freerouting-\d+(\.\d+)+\.jar", p.name) and p.name != f"freerouting-{F.FREEROUTING_VERSION}.jar":
            p.unlink(missing_ok=True)
        elif re.fullmatch(r"jre-\d+", p.name) and p.name != f"jre-{F.JAVA_MAJOR}" and not p.is_symlink():
            shutil.rmtree(p, ignore_errors=True)
        else:
            continue
        if not p.exists():
            gone.append(f"removed {p.name}, an older version")
    return gone


def main(argv: list[str]) -> int:
    for step in ((lambda: run(argv[0])) if len(argv) == 1 else list, clear_downloads):
        try:
            for line in step():
                print(line)
        except OSError as e:
            print(f"not cleared: {e}")
    return 0
