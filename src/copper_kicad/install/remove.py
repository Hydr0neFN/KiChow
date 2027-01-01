"""``kichow uninstall --all``: everything KiChow made goes, nothing of the user goes.

    plan(keep_kicad=False, delete_data=False) -> dict     what run() would do; writes nothing
    run(keep_kicad=False, delete_data=False) -> dict      do it, in this order: the journal of KiCad changes, the
        entries in the AI apps, KiChow processes that run, secrets, the data folder, launcher and temporary files, the program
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
import signal
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from .. import programs
from ..kicad import env
from . import clients, kicad_import as K, kicad_setup, linkcli, onboard
from .linkcli import delete, is_link, link_targets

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
        targets = link_targets(path, path)
        if do and not delete(path):
            self.fail(path, "could not be deleted")
        else:
            self["remove"].append(str(path))
            self.linked(path, targets)

    def linked(self, path, targets: list[str]):
        for t in targets:
            self.keep(t, f"only the link to it went ({path}): delete it when you do not need it")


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
    over: dict = {}                  # a dry run: what the undone files would hold
    # a step can take away more than its own files: what is here now and gone at the end is listed as removed
    had = None if is_link(home) or not home.is_dir() else {p: link_targets(p, home) for p in sorted(home.iterdir())}
    pairs = [(name, *pair) for name in KICAD_BACKUPS for pair in _backups(name)]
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

    safe = bool(step("the changes in KiCad", _undo, runs, undo, over))
    step("the AI apps", _apps)
    step("the running KiChow", _servers, home)
    step("the backups of KiCad's settings", _kicad_backups, pairs, over)
    step("the sign-ins", _secrets, home, legacy)
    step(str(home), _data, home, had, delete_data, safe)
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


# ── the KiChow that runs ──────────────────────────────────────────────────
def _running(how: str) -> list[int]:
    """Other processes of the KiChow that this command runs from: the servers of the AI apps, a setup page. Only
    where the folder holds nothing but KiChow; a venv or a source folder can run programs of the user."""
    if clients.override_home() or how not in ("uv", "pipx", "uvx", "setup"):
        return []
    rows = kicad_setup.processes()
    parent = {pid: up for pid, up, _ in rows}
    own, pid = set(), os.getpid()
    while pid and pid not in own:                # this command and what started it
        own.add(pid)
        pid = parent.get(pid)
    roots = [os.path.join(sys.prefix, "")]
    home = clients.copper_home()
    if home.name == ".kichow":                   # the router that a server started
        roots.append(os.path.join(str(home), "tools", ""))
    if clients.IS_WIN:
        roots, rows = [r.lower() for r in roots], [(p, up, c.lower()) for p, up, c in rows]
    return [p for p, _, c in rows if p not in own and c.startswith(tuple(roots))]


def _stop(how: str) -> list[int]:
    """End them; what still runs after that."""
    for force in (False, True):
        for pid in _running(how):
            try:
                if clients.IS_WIN:              # no /T: a browser that KiChow opened can be its child
                    subprocess.run([programs.system("taskkill"), "/F", "/PID", str(pid)], capture_output=True, timeout=15,
                                   creationflags=0x08000000)
                else:
                    os.kill(pid, signal.SIGKILL if force else signal.SIGTERM)
            except (OSError, subprocess.SubprocessError):
                pass
        for _ in range(20):
            if not _running(how):
                return []
            time.sleep(0.2)
    return _running(how)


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
    how = program()["how"]
    mine = _running(how)
    left = _stop(how) if do else []
    if left:
        out.fail("the running KiChow", f"could not be stopped (process {', '.join(map(str, left))})")
    elif mine:
        out["remove"].append(f"the running KiChow of your AI apps ({len(mine)} process{'es' if len(mine) > 1 else ''}, stopped)")
    for f in home.glob("focus/*.canvas.json"):
        info = _json(f)
        if isinstance(info, dict) and info.get("pid") not in mine and canvas._alive(info):
            out["todo"].append(f"end the running KiChow canvas (process {info.get('pid')}, port {info.get('port')})")
    for f in home.glob("hosts/*.json"):
        info = _json(f)
        if isinstance(info, dict) and info.get("pid") not in [os.getpid(), *mine] and rendezvous.pid_alive(
                info.get("pid")):
            out["todo"].append(f"end the running KiChow host (process {info.get('pid')}); an editor or app started it")


# ── the journal of KiCad changes ───────────────────────────────────────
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


def _undo(do: bool, out: _Report, runs: list[dict], undo: list[dict], over: dict) -> bool:
    """Undo, then move the originals that are still needed out of the data folder. True when none is left there."""
    if K._journal_damaged():
        out.fail("KiCad settings", "the journal of `kichow setup` is damaged: what it changed in KiCad stays as it is now")
    restored, safe = {r["id"] for r in K.history() if r.get("undone")}, True
    for r in undo:
        try:
            res = K.undo(r["id"], dry_run=not do, over=over)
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
        for k in res.get("kept") or []:
            (out.fail if k["why"] == K.NO_BACKUP else out.keep)(k["path"], k["why"])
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


# ── AI apps, and the other backups ─────────────────────────────────────
def _same(a: bytes | None, b: bytes | None, name: str) -> bool:
    """The KiCad file says what its backup says."""
    if a is None or b is None or a == b:
        return a is not None and a == b
    if not name.endswith(".json"):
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


def _kicad_backups(do: bool, out: _Report, pairs: list[tuple], over: dict):
    for live in _old_api():
        v = _json(live)
        v["api"]["enable_server"] = False
        try:
            if do:
                K._replace(live, (json.dumps(v, indent=2) + "\n").encode("utf-8"))
            out["remove"].append(f"the switch of KiCad's scripting API in {live} (off, as before)")
        except OSError as e:
            out.fail(live, str(e))
    for name, live, bak in pairs:
        # KiCad writes kicad_common.json again on each exit. KiChow changes single values in it, and those are
        # back by now: the backup holds nothing that is lost
        now = over[str(live)] if str(live) in over else K._bytes(live)
        if not bak.exists() or over.get(str(bak), b"") is None:
            out["remove"].append(str(bak))         # the undo took it away
        elif name == "kicad_common.json" and isinstance(_json(live), dict) or _same(now, K._bytes(bak), name):
            out.drop(bak, do)
        else:
            out.keep(bak, f"{name} differs from this backup: compare them, then delete it")


# ── secrets ────────────────────────────────────────────────────────────
NO_STORE = "the credential store does not answer: delete KiChow's entry there by hand"


def _records(f: Path) -> list[dict]:
    v = _json(f)
    return [a for a in v if isinstance(a, dict) and a.get("id") not in (None, "none")] if isinstance(v, list) else []


def shared_key_file(home: Path) -> bool:
    """The secrets lie in a file in a folder that COPPER_HOME names: the program Copper reads the same file."""  # old name
    from ..link import store
    try:
        return home.name != ".kichow" and isinstance(store.get_store(), store.KeyFile)
    except store.StoreError:         # no store answers, and there is no key file either
        return False


def github_link(do: bool, home: Path, accounts: bool = False) -> dict:
    """Take the GitHub link back. In a folder that COPPER_HOME names, another program can use the link too: only KiChow's
    own token goes, unless the user asks for the link (``accounts``)."""
    from ..link import github, store
    linked = github.load_links()["links"].get(github.NAME)
    shared = home.name != ".kichow" and not accounts
    if shared and shared_key_file(home):
        return {"removed": "", "failed": False, "kept": bool(linked)}
    try:
        token, silent = store.get_store().get(github.NAME), False
    except Exception:  # noqa: BLE001 - StoreError and backend failures
        token, silent = None, True
    if do and (token or linked):
        github._forget_token() if shared else github.unlink()
    if shared:
        removed = "the GitHub token" if token else ""
    else:
        removed = "the GitHub link and its token" if token else "the GitHub link" if linked else ""
    return {"removed": removed, "failed": bool(silent and linked and linked.get("via") != "gh"),
            "kept": bool(shared and linked)}


def _secrets(do: bool, out: _Report, home: Path, legacy: Path | None):
    if shared_key_file(home):
        return                       # the file stays, and _data names it
    link = github_link(do, home)
    if link["removed"]:
        out["remove"].append(link["removed"])
    if link["failed"]:
        out.fail("GitHub token", NO_STORE)
    # the credential store keeps KiChow's secrets under its own name: Copper's are not touched (old name)
    files = [d / "agent" / "accounts.json" for d in (home, legacy) if d]
    gone, failed = agent_secrets({a["id"]: a for f in files for a in _records(f)}.values(), do)
    out["remove"] += gone
    for name in failed:
        out.fail(name, NO_STORE)


def agent_secrets(records, do: bool = True) -> tuple[list[str], list[str]]:
    """Delete the secrets of these agent accounts: (what went, the entries the store did not answer for)."""
    from ..link import store
    gone, failed = [], []
    for a in records:
        name = f"agent.{a['id']}"          # agent/accounts.py _secret_name; nothing outside agent/ imports that package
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


# ── the data folder, and the old one ───────────────────────────────────
def _data(do: bool, out: _Report, home: Path, had: dict | None, delete_data: bool, safe: bool):
    target = str(home.resolve()) if is_link(home) else None
    res = linkcli.purge(dry_run=not do, user_data=delete_data, originals_safe=safe)
    gone = sorted({*res["removed"], *(str(p) for p in had or {} if not os.path.lexists(p))})
    out["remove"] += gone
    for p, targets in (had or {}).items():
        if str(p) in gone:
            out.linked(p, targets)
    if had == {}:
        out["remove"].append(str(home))
    for p in res["left"]:
        name = Path(p).name
        if p == target:
            out.keep(p, f"{home} was a link to this folder, which holds KiChow's data: delete it when you do not need it")
        elif name == "kicad-import" and not safe:
            out.fail(p, "holds originals of your KiCad files")
        elif name in linkcli.USER_NAMES:
            out.keep(p, "your own file: --delete-my-data removes it")
        elif name in linkcli.COMMON_NAMES:
            out.keep(p, "COPPER_HOME names this folder, so it is not only KiChow's: delete this one when neither you "
                        "nor the program Copper needs it")                                          # old name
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
    from ..host import rendezvous
    return not is_link(legacy) and not rendezvous.other_program(legacy)


def _wrote(f: Path) -> bool:
    """The file has the form that KiChow writes there."""
    from ..host import rendezvous
    if f.parent.name == "hosts":
        return rendezvous._is_host_file(f)
    if f.name == "accounts.json":
        v = _json(f)
        return isinstance(v, list) and all(isinstance(a, dict) and {"id", "kind", "label", "created"} <= a.keys() for a in v)
    try:
        with f.open(encoding="utf-8") as h:
            v = json.loads(h.readline() or "{}")
    except (OSError, ValueError):
        return False
    return isinstance(v, dict) and (f.name == "usage.jsonl" or v.get("conversation") == f.stem)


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
        files = [f for pattern in wrote[n] for f in d.glob(pattern) if f.is_file() and _wrote(f)] if d.is_dir() else []
        others = set(d.iterdir()) - set(files) if d.is_dir() else {d}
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


# ── launcher and temporary files ─────────────────────────────────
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


# ── the program ────────────────────────────────────────────────────────
def _find(name: str) -> str:
    local = Path.home() / ".local" / "bin" / (name + (".exe" if clients.IS_WIN else ""))
    return programs.which(name) or (str(local) if local.is_file() else "")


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
            spawn([programs.system("powershell"), "-NoProfile", "-NonInteractive", "-Command", script], stdin=subprocess.DEVNULL,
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
    left = _running(info["how"]) if do else []          # an AI app can have started it again
    if left:
        out.fail("the program", f"KiChow still runs (process {', '.join(map(str, left))})")
        out["todo"].append("close your AI apps, then run `kichow uninstall --all` again")
        return
    if do or not info["tool"]:
        remove_program(info, out)
    else:
        out["remove"].append(f"the program ({'; '.join(' '.join(c) for c in info['commands'])})")
    if info["how"] == "uv" and info["tool"]:
        out.keep("the download cache of uv", "uv shares it between programs; `uv cache clean` empties it")
