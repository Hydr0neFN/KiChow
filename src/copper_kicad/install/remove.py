"""``kichow uninstall --all``: everything KiChow made goes, nothing of the user goes.

    plan(keep_kicad=False, delete_data=False) -> dict     what run() would do; writes nothing
    run(keep_kicad=False, delete_data=False) -> dict      do it, in this order: servers with a note, the journal of
        KiCad changes, the entries in the AI apps, secrets, the data folder, launcher and temporary files, the program
    program() -> dict / remove_program(info, report)      how KiChow is installed, and the last step

Both plan() and run() return {"remove": [str], "kept": [{"path", "why"}], "todo": [str], "projects": [str],
"failed": bool, "refuse": str | None, "import": bool, "my_data": [str]}. Nothing is deleted through a link, and
nothing that is not proven KiChow's.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

from ..kicad import env
from . import clients, kicad_import as K, kicad_setup, linkcli, onboard
from .linkcli import delete, is_link

QUESTION = "Remove KiChow from this computer?"
PROJECTS = ("Your projects stay as they are. In a project folder, .copper/ holds your checkpoints and chats: "  # old name
            "delete it when you do not need them.")
KICAD_BACKUPS = ("kicad_common.json", "sym-lib-table", "fp-lib-table")
_SEXPR = rb'"(?:\\.|[^"\\])*"|[()]|[^\s()"]+'


class _Report(dict):
    def __init__(self):
        super().__init__({"remove": [], "kept": [], "todo": [], "projects": [], "failed": False, "refuse": None,
                          "import": False, "my_data": []})

    def keep(self, path, why: str):
        self["kept"].append({"path": str(path), "why": why})

    def fail(self, path, why: str):
        self.keep(path, why)
        self["failed"] = True

    def drop(self, path: Path, do: bool):
        if do and not delete(path):
            self.fail(path, "could not be deleted")
        else:
            self["remove"].append(str(path))


def plan(keep_kicad: bool = False, delete_data: bool = False) -> dict:
    return _go(False, keep_kicad, delete_data)


def run(keep_kicad: bool = False, delete_data: bool = False) -> dict:
    return _go(True, keep_kicad, delete_data)


def _go(do: bool, keep_kicad: bool, delete_data: bool) -> dict:
    from ..link import apps
    out = _Report()
    home = clients.copper_home()
    legacy = _legacy()
    ours = legacy is not None and _ours(legacy)
    out["projects"] = _projects(home)
    runs = [r for r in reversed(K.history()) if not r.get("undone")]      # newest first
    out["import"] = any(map(_is_import, runs))
    undo = [r for r in runs if not (keep_kicad and _is_import(r))]
    touches = bool(_old_api()) or any(
        op.get("item") in K.KICAD_ITEMS and not op.get("undone") for r in undo for op in _ops(r))
    if touches and kicad_setup.running_kicad():
        out["refuse"] = "Close KiCad first."
        if do:
            return out
    def step(what: str, f, *args):
        """One damaged file must not stop the rest: the end names the step that failed."""
        try:
            return f(do, out, *args)
        except Exception as e:  # noqa: BLE001
            out.fail(what, f"could not be finished: {type(e).__name__}: {e}")

    step("the running KiChow servers", _servers, home)
    safe = bool(step("the changes in KiCad", _undo, runs, undo))
    step("the AI apps", _apps)
    step("the backups of KiCad's settings", _kicad_backups, undo)
    step("the sign-ins", _secrets, home, legacy if ours else None)
    step(str(home), _data, home, delete_data, safe)
    if legacy is not None:
        step(str(legacy), _legacy_files, legacy, ours)
    step("the launcher and temporary files", _files)
    if apps.plugin_installed():
        out["todo"].append("claude plugin uninstall kichow@kichow && claude plugin marketplace remove kichow")
    step("the program", _program, safe)
    return out


def _json(p: Path):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return None


def _ops(run: dict) -> list[dict]:
    ops = run.get("ops")
    return [op for op in ops if isinstance(op, dict)] if isinstance(ops, list) else []


def _projects(home: Path) -> list[str]:
    """The .copper folders of the projects the data folder knows. Only read."""             # old name
    state = _json(home / "state.json")
    state = state if isinstance(state, dict) else {}
    recent = state.get("recent")
    seen = [state.get("active"), *(recent if isinstance(recent, list) else [])]
    for pattern, key in (("hosts/*.json", "project_dir"), ("focus/*.canvas.json", "project")):
        for f in home.glob(pattern):
            v = _json(f)
            seen.append(v.get(key) if isinstance(v, dict) else None)
    dirs = [Path(s).parent if s.endswith(".kicad_pro") else Path(s) for s in seen if isinstance(s, str) and s]
    return sorted({str(d / ".copper") for d in dirs if (d / ".copper").is_dir()})           # old name


# ── 1. servers with a note in the data folder ─────────────────────────────
def _servers(do: bool, out: _Report, home: Path):
    from ..focus import canvas
    from ..host import rendezvous
    info = _json(home / "onboard.json")
    if isinstance(info, dict) and info.get("port") and info.get("token") and onboard._alive(info):
        try:
            if do:
                req = urllib.request.Request(f"http://127.0.0.1:{int(info['port'])}/api/done", data=b"{}",
                                             headers={"X-Copper-Token": str(info["token"]),
                                                      "Content-Type": "application/json"})
                urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=5).close()
            out["remove"].append("the running KiChow setup page (stopped)")
        except (OSError, ValueError):
            out["todo"].append(f"close the KiChow setup page (process {info.get('pid')})")
    for f in home.glob("focus/*.canvas.json"):
        info = _json(f)
        if isinstance(info, dict) and canvas._alive(info):
            out["todo"].append(f"end the running KiChow canvas (process {info.get('pid')}, port {info.get('port')})")
    for f in home.glob("hosts/*.json"):
        info = _json(f)
        if isinstance(info, dict) and info.get("pid") != os.getpid() and rendezvous.pid_alive(info.get("pid")):
            out["todo"].append(f"end the running KiChow host (process {info.get('pid')}); an editor or app started it")


# ── 2. the journal of KiCad changes ───────────────────────────────────────
def _is_import(run: dict) -> bool:
    """An import of the settings of an older KiCad (not only the API switch or a repaired table)."""
    return bool(re.fullmatch(r"\d+(\.\d+)*", str(run.get("source") or ""))) and any(
        op.get("item") != "api" for op in _ops(run))


def _documents() -> Path:
    o = clients.override_home()
    if o:
        return o / "Documents"
    if os.environ.get("KICAD_DOCUMENTS_HOME"):      # that names <Documents>/KiCad, KiCad's own folder
        return Path.home() / "Documents"
    return env.documents_dir()


def _undo(do: bool, out: _Report, runs: list[dict], undo: list[dict]) -> bool:
    """Undo, then move the originals that are still needed out of the data folder. True when none is left there."""
    restored, safe = {r["id"] for r in K.history() if r.get("undone")}, True
    for r in undo:
        try:
            res = K.undo(r["id"], dry_run=not do)
        except Exception as e:  # noqa: BLE001
            out.fail(K.journal_path(), f"could not undo the change {r['id']}: {type(e).__name__}: {e}")
            safe = False
            continue
        if do and res.get("refused"):
            out.fail(K.journal_path(), res["refused"])
            safe = False
            continue
        if res.get("restored") or res.get("removed") or res.get("notes"):
            out["remove"].append(f"the changes of `kichow setup` run {r['id']} (put back as before)")
        out["kept"] += [dict(k) for k in res.get("kept") or []]
        if not res.get("kept"):
            restored.add(r["id"])
    for r in runs:
        if r not in undo:
            out.keep(f"imported KiCad settings (run {r['id']})", "they stay as they are now: the import is not undone")
    backups = K.work_dir() / "backups"
    if not safe or is_link(K.work_dir()) or is_link(backups) or not backups.is_dir():
        return safe              # not safe: the journal and its originals stay, so that a second try can undo the rest
    for d in sorted(backups.iterdir()):
        if d.name in restored or (d.is_dir() and not any(d.iterdir())):
            continue
        dest, n = _documents() / "KiChow-kept" / d.name, 1
        while os.path.lexists(dest):
            n += 1
            dest = dest.with_name(f"{d.name}-{n}")
        if do:
            try:
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(d), str(dest))
            except (OSError, shutil.Error) as e:
                safe = False
                out.fail(d, f"could not move the originals out of the data folder: {e}")
                continue
        for k in out["kept"]:
            k["why"] = k["why"].replace(str(d), str(dest))
        out.keep(dest, "your KiCad files as they were before `kichow setup` changed them")
    return safe


# ── 3. AI apps, and the other backups ─────────────────────────────────────
def _same(live: Path, bak: Path) -> bool:
    """The KiCad file says what its backup says."""
    try:
        a, b = live.read_bytes(), bak.read_bytes()
    except OSError:
        return False
    if a == b:
        return True
    if live.suffix != ".json":
        return re.findall(_SEXPR, a) == re.findall(_SEXPR, b)
    try:
        return json.loads(a) == json.loads(b)
    except ValueError:
        return False


def _apps(do: bool, out: _Report):
    res = clients.uninstall("all", dry_run=not do)
    for c in res["changes"]:
        if c["action"] == "error":
            out.fail(c["path"], c.get("detail") or "could not be changed")
        elif c["action"] == "removed":
            out["remove"].append(f"the KiChow entry in {c['path']}")
    out["remove"] += res["spent"]
    for b in res["backups"]:
        out.keep(b, "your file differs from this backup: compare them, then delete it")


def _backups(name: str) -> list[tuple[Path, Path]]:
    """(file, its *.kichow-backup) in the settings folder of each KiCad version."""
    root = K.config_root()
    pairs = [(d / name, d / (name + clients.BACKUP_SUFFIX))
             for d in [root, *sorted(p for p in root.glob("*") if p.is_dir())]]
    return [(live, bak) for live, bak in pairs if bak.is_file()]


def _old_api() -> list[Path]:
    """The kicad_common.json files where KiChow before 1.2.3 turned the scripting API on: no journal, only a backup."""
    known = {str(op.get("path")) for r in K.history() for op in _ops(r) if op.get("item") == "api"}

    def on(p: Path) -> bool | None:
        v = _json(p)
        api = v.get("api") if isinstance(v, dict) else None
        return bool(api.get("enable_server")) if isinstance(api, dict) else False if isinstance(v, dict) else None
    return [live for live, bak in _backups("kicad_common.json")
            if str(live) not in known and on(live) and on(bak) is False]


def _kicad_backups(do: bool, out: _Report, undo: list[dict]):
    for live in _old_api():
        v = _json(live)
        v["api"]["enable_server"] = False
        try:
            if do:
                K._replace(live, (json.dumps(v, indent=2) + "\n").encode("utf-8"))
            out["remove"].append(f"the switch of KiCad's scripting API in {live} (off, as before)")
        except OSError as e:
            out.fail(live, str(e))
    then = {}                        # a dry run undoes nothing: the originals of the oldest run are what will be there
    if not do:
        held = {k["path"] for k in out["kept"]}
        then = {op["path"]: Path(op["backup"]) for r in undo for op in _ops(r)
                if op.get("backup") and not op.get("undone") and op["path"] not in held}
    for name in KICAD_BACKUPS:
        for live, bak in _backups(name):
            # KiCad writes kicad_common.json again on each exit. KiChow changes single values in it, and those are
            # back by now: the backup holds nothing that is lost
            if name == "kicad_common.json" and isinstance(_json(live), dict) or _same(then.get(str(live), live), bak):
                out.drop(bak, do)
            else:
                out.keep(bak, f"{name} differs from this backup: compare them, then delete it")


# ── 4. secrets ────────────────────────────────────────────────────────────
def _records(f: Path) -> list[dict]:
    v = _json(f)
    return [a for a in v if isinstance(a, dict) and a.get("id") not in (None, "none")] if isinstance(v, list) else []


def _secrets(do: bool, out: _Report, home: Path, legacy: Path | None):
    from ..agent import accounts
    from ..link import github, store
    linked = github.load_links()["links"].get(github.NAME)
    try:
        token, silent = store.get_store().get(github.NAME), False
    except Exception:  # noqa: BLE001 - StoreError and backend failures
        token, silent = None, True
    if linked or token:
        out["remove"].append("the GitHub link and its token")
        if do:
            github.unlink()
        if silent and (linked or {}).get("via") != "gh":
            out.fail("GitHub token", "the credential store does not answer: delete KiChow's entry there by hand")
    files = [home / "agent" / "accounts.json"] + ([legacy / "agent" / "accounts.json"] if legacy else [])
    records = {a["id"]: a for a in [*accounts.list_accounts()[1:], *(a for f in files for a in _records(f))]}
    gone, failed = agent_secrets(records.values(), do)
    out["remove"] += gone
    for name in failed:
        out.fail(name, "the credential store does not answer: delete this entry there by hand")


def agent_secrets(records, do: bool = True) -> tuple[list[str], list[str]]:
    """Delete the secrets of these agent accounts: (what went, the entries the store did not answer for)."""
    from ..agent import accounts
    from ..link import store
    gone, failed = [], []
    for a in records:
        name = accounts._secret_name(a["id"])
        try:
            st = store.get_store()
            if st.get(name) is None:
                continue
            if do:
                st.delete(name)
            gone.append(f"the secret of the agent account '{a.get('label') or a['id']}'")
        except Exception:  # noqa: BLE001 - StoreError and backend failures
            if a.get("has_secret"):
                failed.append(name)
    return gone, failed


# ── 5. the data folder, and the old one ───────────────────────────────────
def _data(do: bool, out: _Report, home: Path, delete_data: bool, safe: bool):
    empty = home.is_dir() and not any(home.iterdir())
    res = linkcli.purge(dry_run=not do, user_data=delete_data, originals_safe=safe)
    out["remove"] += res["removed"] + ([str(home)] if empty else [])
    for p in res["left"]:
        name = Path(p).name
        if name == "kicad-import" and not safe:
            out.fail(p, "holds originals of your KiCad files")
        elif name in linkcli.USER_NAMES:
            out.keep(p, "your own file: --delete-my-data removes it")
        elif name in linkcli.COMMON_NAMES:
            out.keep(p, "COPPER_HOME names a folder of yours: delete this one when it holds nothing of yours")
        else:
            out.keep(p, "not something KiChow wrote")
    for p in res["failed"]:
        out.fail(p, "could not be deleted")
    out["my_data"] = [str(home / n) for n in linkcli.USER_NAMES if (home / n).exists()]


def _legacy() -> Path | None:
    """~/.copper, where agent files were written before. The program Copper uses it too."""   # old name
    given = os.environ.get("COPPER_HOME")
    if given and not (clients.override_home() and Path(given) == clients.copper_home()):
        return None                  # COPPER_HOME: only that folder counts
    d = clients.home() / ".copper"                                                            # old name
    return d if d.is_dir() else None


def _ours(legacy: Path) -> bool:
    if is_link(legacy) or is_link(legacy / "agent"):
        return False
    v = _json(legacy / "agent" / "accounts.json")
    return isinstance(v, list) and bool(v) and all(
        isinstance(a, dict) and {"id", "kind", "label", "created"} <= a.keys() for a in v)


def _legacy_files(do: bool, out: _Report, legacy: Path, ours: bool):
    """Only agent/, conversations/ and hosts/, and in them only the files KiChow writes."""
    wrote = {"agent": ("accounts.json", "usage.jsonl"), "conversations": ("*.jsonl",), "hosts": ("*.json",)}
    present = [n for n in wrote if os.path.lexists(legacy / n)]
    if not present:
        return
    if not ours:
        for n in present:
            out.keep(legacy / n, "the program Copper uses this folder too: cannot tell that KiChow wrote it")  # old name
        return
    emptied = True
    for n in present:
        d = legacy / n
        if is_link(d):
            out.drop(d, do)
            continue
        files = [f for pattern in wrote[n] for f in d.glob(pattern) if f.is_file()]
        others = set(d.iterdir()) - set(files)
        for f in files:
            out.drop(f, do)
        if others:
            out.keep(d, "holds files KiChow did not write")
            emptied = False
        else:
            out.drop(d, do)
    if emptied and do:
        try:
            legacy.rmdir()           # only when empty
        except OSError:
            pass


# ── 6 and 7. launcher and temporary files ─────────────────────────────────
def _files(do: bool, out: _Report):
    o = clients.override_home()
    data = o / ".local" / "share" if o else Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    f = data / "applications" / "kichow-setup.desktop"
    if f.is_file():
        lines = f.read_text(encoding="utf-8", errors="replace").splitlines()
        if any(x.startswith("Exec=") and "kichow" in x for x in lines):
            out.drop(f, do)
        else:
            out.keep(f, "it does not start KiChow")
    tmp = Path(tempfile.gettempdir())
    if o and o not in tmp.parents:
        tmp = o / "tmp"
    d = tmp / "freerouting"
    if d.is_dir() and not is_link(d):
        mine = not hasattr(os, "getuid") or d.stat().st_uid == os.getuid()
        if mine and all(p.name in ("freerouting.json", "freerouting.log") and p.is_file() and not is_link(p)
                        for p in d.iterdir()):
            out.drop(d, do)
        else:
            out.keep(d, "holds more than KiChow's router writes, or belongs to another user")


# ── 8. the program ────────────────────────────────────────────────────────
def _find(name: str) -> str:
    local = Path.home() / ".local" / "bin" / (name + (".exe" if clients.IS_WIN else ""))
    return shutil.which(name) or (str(local) if local.is_file() else "")


def program(prefix=None, module=None, which=_find, runner=subprocess.run) -> dict:
    """{"how": checkout|setup|uvx|pipx|uv|unknown, "tool": path of uv or pipx ("" = not found), "commands": [...]}"""
    p = Path(prefix or sys.prefix).resolve()
    src = Path(module or __file__).resolve()
    s = p.as_posix() + "/"

    def found(how, tool="", commands=()):
        return {"how": how, "tool": tool, "commands": [list(c) for c in commands]}

    def inside(tool, *args) -> bool:
        """``p`` lies in the folder that ``tool args`` prints."""
        try:
            r = runner([tool, *args], capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.SubprocessError):
            return False
        return r.returncode == 0 and bool(r.stdout.strip()) and Path(r.stdout.strip()).resolve() in p.parents

    if p not in src.parents and len(src.parents) > 3 and (src.parents[3] / "pyproject.toml").is_file():
        return found("checkout")
    # Setup.exe and the portable zip: <root>/tools/kichow beside uv.exe (kichow.nsi, build_release.py)
    if p.parent.name == "tools" and any((p.parent.parent / n).exists()
                                        for n in ("uv.exe", "nosystem.flag", "Uninstall.exe")):
        return found("setup")
    uv = which("uv")
    if any(m in s for m in ("/archive-v0/", "/uv/cache/", "/.cache/uv/")) or uv and inside(uv, "cache", "dir"):
        return found("uvx")
    if (p / "pipx_metadata.json").is_file():
        return found("pipx", which("pipx"), [["pipx", "uninstall", "kichow"]])
    if (inside(uv, "tool", "dir") if uv else "/uv/tools/" in s):
        return found("uv", uv, [["uv", "tool", "uninstall", "kichow"], ["uv", "cache", "clean", "kichow"],
                                ["uv", "cache", "prune"]])
    return found("unknown")


def remove_program(info: dict, out: dict, runner=subprocess.run, spawn=subprocess.Popen, windows=clients.IS_WIN):
    how, tool, commands = info["how"], info["tool"], info["commands"]
    lines = [" ".join(c) for c in commands]
    if how == "checkout":
        out["todo"].append("this KiChow runs from a source folder: delete that folder")
    elif how == "setup":
        out["todo"].append("the program: Windows Settings > Apps > KiChow > Uninstall (portable zip: delete its folder)")
    elif how == "uvx":
        out["todo"].append("uv cache clean kichow && uv cache prune")
    elif how == "unknown":
        out["todo"].append(f"remove the package with the tool that installed it, such as: {sys.executable} -m pip "
                           "uninstall kichow")
    elif not tool:
        out["todo"] += lines
    elif windows:
        # Windows cannot delete a running program: a hidden process waits for this one to end
        quoted = ["& " + " ".join("'" + a.replace("'", "''") + "'" for a in [tool, *c[1:]]) for c in commands]
        script = "; ".join([f"Wait-Process -Id {os.getpid()} -ErrorAction SilentlyContinue", "Start-Sleep 2", *quoted])
        try:
            spawn(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], stdin=subprocess.DEVNULL,
                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=tempfile.gettempdir(),
                  creationflags=0x08000000 | 0x00000200)     # no window, own process group
        except OSError:
            out["todo"] += lines
            out["failed"] = True
            return
        out["remove"].append(f"the program, a few seconds after this command ends ({'; '.join(lines)})")
    else:
        for c, line in zip(commands, lines):
            try:
                ok = runner([tool, *c[1:]], capture_output=True, text=True, timeout=120).returncode == 0
            except (OSError, subprocess.SubprocessError):
                ok = False
            if not ok:
                out["todo"].append(line)
                out["failed"] = True
            elif c[1:] == ["cache", "prune"]:
                out["remove"].append(f"{line} (deletes only cache entries that nothing uses)")
            else:
                out["remove"].append(line)


def _program(do: bool, out: _Report, undone: bool):
    if clients.override_home():
        out.keep("the program", "sandbox or demo: it is not removed")
        return
    if not undone:
        out["todo"].append("KiChow itself stays, because a change in KiCad could not be undone (see above): "
                           "solve that, then run `kichow uninstall --all` again")
        return
    info = program()
    if do or not info["tool"]:
        remove_program(info, out)
    else:
        out["remove"].append(f"the program ({'; '.join(' '.join(c) for c in info['commands'])})")
