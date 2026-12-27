"""`kichow uninstall --all`: everything KiChow made goes, nothing of the user goes. All in temporary folders.

    python tests/test_remove.py [part of a test name ...]
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import signal
import subprocess
import sys
import tempfile
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("COPPER_HOME", tempfile.mkdtemp(prefix="copper-test-home-"))

import test_install as T  # noqa: E402  (puts src on the path)

from copper_kicad import cli, project as P  # noqa: E402
from copper_kicad.install import clients, kicad_import as K, kicad_setup, remove  # noqa: E402
from copper_kicad.kicad import env  # noqa: E402
from copper_kicad.link import github, store  # noqa: E402

SERVER = "kichow"
CODEX = '# my codex\nmodel = "o4"\n\n[mcp_servers.other]\ncommand = "other"\n\n'      # blank line at the end
ZED = '{\n  // my settings\n  "theme": "x",\n  "vim_mode": true,\n}\n'               # trailing comma
ACCOUNTS = json.dumps([{"id": "a1", "kind": "x", "label": "Mine", "created": "2026"}])
CHAT = '{"kind": "meta", "v": 1, "conversation": "c"}\n'
HOST = '{"port": 1, "token": "t", "pid": 0, "protocol": 1}'
CURSOR = '{\n  "mcpServers": {\n    "other": {"command": "other"}\n  }\n}\n'


class Box(T.Sandbox):
    """The sandbox of the install tests, in a home whose name has spaces and 中文."""

    def __enter__(self):
        super().__enter__()
        new = self.dir / "Jo Doe 中文"
        self.home.rename(new)
        self.home = new
        os.environ["COPPER_CONFIG_HOME_OVERRIDE"] = str(new)
        os.environ["COPPER_HOME"] = str(new / ".kichow")
        os.environ["KICAD_CONFIG_HOME"] = str(new / "kicad")
        P.STATE_DIR, P.STATE_FILE = new / ".kichow", new / ".kichow" / "state.json"
        env.refresh()
        store.reset_cache()
        return self

    def write(self, rel: str, text: str) -> Path:
        p = self.home / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(text.encode("utf-8"))
        return p

    def user(self) -> None:
        """What a user has before KiChow: AI apps with other servers, a project, a launcher and temp folder."""
        self.write(".cursor/mcp.json", CURSOR)
        self.write(".codex/config.toml", CODEX)
        zed = clients._zed_settings()
        zed.parent.mkdir(parents=True, exist_ok=True)
        zed.write_bytes(ZED.encode("utf-8"))
        (self.home / ".gemini").mkdir()                        # no settings file: KiChow creates one
        (self.home / "tmp").mkdir()
        (self.home / ".local" / "share" / "applications").mkdir(parents=True)

    def install(self) -> None:
        res = clients.install(["cursor", "codex", "zed", "gemini"], launcher=sys.executable)
        assert [c["action"] for c in res["changes"]] == ["added"] * 4, res["changes"]


def _snap(d: Path) -> dict:
    return {p.relative_to(d).as_posix(): p.read_bytes() if p.is_file() else None for p in sorted(d.rglob("*"))}


def _diff(a: dict, b: dict) -> list[str]:
    return ([f"+ {k}" for k in sorted(b.keys() - a.keys())] + [f"- {k}" for k in sorted(a.keys() - b.keys())]
            + [f"~ {k}" for k in sorted(a.keys() & b.keys()) if a[k] != b[k]])


def _all(*more) -> dict:
    r = T._cli("uninstall", "--all", "--yes", "--json", *more)
    assert r.returncode in (0, 1), r.stdout + r.stderr
    out = json.loads(r.stdout)
    out["code"] = r.returncode
    assert not {*out["remove"]} & {k["path"] for k in out["kept"]}, out
    return out


def _why(out: dict, path) -> list[str]:
    return [k["why"] for k in out["kept"] if Path(k["path"]) == Path(path)]


def test_full_install_and_uninstall_all_leaves_the_state_before():
    with Box() as sb:
        sb.user()
        sb.write("proj one/.copper/checkpoints/1.json", "{}")                       # old name
        before = _snap(sb.home)
        sb.install()
        data = sb.home / ".kichow"
        for rel in ("sessions/s.json", "runtime/r/x.pyd", "agent/usage.jsonl", "conversations/c.jsonl",
                    "hosts/h.json", "tools/freerouting.jar", "results/r.json", "focus/f.canvas.json"):
            sb.write(f".kichow/{rel}", "{}")
        sb.write(".kichow/state.json", json.dumps({"recent": [str(sb.home / "proj one")]}))
        # the agent files of an earlier version, written where the program of the other author writes too
        sb.write(".copper/agent/accounts.json",                                     # old name
                 json.dumps([{"id": "a1", "kind": "x", "label": "Mine", "created": "2026"}]))
        sb.write(".copper/conversations/c.jsonl", CHAT)                             # old name
        sb.write(".copper/hosts/1.json", HOST)                                      # old name
        sb.write(".local/share/applications/kichow-setup.desktop", "[Desktop Entry]\nExec=/x/kichow setup --web\n")
        sb.write("tmp/freerouting/freerouting.json", "{}")
        sb.write("tmp/freerouting/freerouting.log", "")
        old = _snap(sb.home)
        dry = _all("--dry-run")
        assert _diff(old, _snap(sb.home)) == [], "the dry run changed something"
        out = _all()
        assert out["code"] == 0, out
        assert out["remove"] == dry["remove"] and out["kept"] == dry["kept"], (dry, out)
        assert _diff(before, _snap(sb.home)) == [], (_diff(before, _snap(sb.home)), out)
        assert str(sb.home / "proj one" / ".copper") in out["projects"], out        # old name
        again = T._cli("uninstall", "--all", "--yes")
        assert again.returncode == 0 and "nothing to remove" in again.stdout, again.stdout + again.stderr
        assert _diff(before, _snap(sb.home)) == []


def test_kicad_import_is_undone():
    if not T._has_kicad():
        return
    with Box() as sb:
        sb.user()
        sb.make_kicad9()
        before = _snap(sb.home)
        sb.install()
        K.apply({k: True for k in K.ORDER})
        assert sb.k10.exists()
        out = _all()
        assert out["code"] == 0 and out["import"], out
        assert _diff(before, _snap(sb.home)) == [], (_diff(before, _snap(sb.home)), out)


def test_a_linked_table_stays_a_link():
    if os.name == "nt" or not T._has_kicad():
        return
    with Box() as sb:
        sb.user()
        sb.make_kicad9()
        real = sb.write("dotfiles/sym-lib-table", "(sym_lib_table\n\t(version 7)\n)\n")
        link = sb.home / "kicad" / sb.k10.name / "sym-lib-table"
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(real)
        before = _snap(sb.home)
        K.apply({k: True for k in K.ORDER}, source="9.0")
        assert link.is_symlink() and real.read_bytes() != before["dotfiles/sym-lib-table"], "the import did not write it"
        out = _all()
        assert out["code"] == 0 and link.is_symlink(), out
        assert _diff(before, _snap(sb.home)) == [], (_diff(before, _snap(sb.home)), out)


def test_a_kicad_file_changed_after_us_is_kept_with_its_original():
    if not T._has_kicad():
        return
    with Box() as sb:
        sb.user()
        sb.make_kicad9()
        mine = sb.write(f"kicad/{sb.k10.name}/user.hotkeys", "mine before\n")
        K.apply({k: True for k in K.ORDER}, source="9.0")
        assert mine.read_bytes() != b"mine before\n", "the import did not change the file"
        mine.write_bytes(b"mine after\n")
        out = _all()
        assert mine.read_bytes() == b"mine after\n", out
        kept = sb.home / "Documents" / "KiChow-kept"
        originals = [p for p in kept.rglob("*") if p.is_file() and p.read_bytes() == b"mine before\n"]
        assert originals, (list(kept.rglob("*")), out)
        why = " ".join(_why(out, mine))
        assert "changed since the import" in why and str(originals[0]) in why, out
        assert not (sb.home / ".kichow").exists(), list((sb.home / ".kichow").rglob("*"))


def test_keep_kicad_settings_leaves_the_import():
    if not T._has_kicad():
        return
    with Box() as sb:
        sb.make_kicad9()
        K.apply({k: True for k in K.ORDER})
        imported = _snap(sb.k10)
        out = _all("--keep-kicad-settings")
        assert _snap(sb.k10) == imported, _diff(imported, _snap(sb.k10))
        assert any("not undone" in k["why"] for k in out["kept"]), out


def _common(sb, name: str, api: bool, **more) -> Path:
    v = {"api": {"enable_server": api, "interpreter_path": ""}, "environment": {"vars": {"MYLIBS": "/x/中文"}}, **more}
    return sb.write(f"kicad/10.0/{name}", json.dumps(v))


def test_the_api_switch_of_an_older_kichow_goes_back():
    """Before 1.2.3 there was no journal for it, only the backup; KiCad has saved its file again since."""
    with Box() as sb:
        live = _common(sb, "kicad_common.json", True, system={"working_dir": "/new"})
        bak = _common(sb, "kicad_common.json.kichow-backup", False)
        kicad_setup.running_kicad = lambda: ["kicad"]       # Box.__exit__ restores it
        assert remove.run()["refuse"] and bak.exists() and json.loads(live.read_text())["api"]["enable_server"]
        kicad_setup.running_kicad = lambda: []
        plan = remove.plan()
        assert bak.exists() and str(bak) in plan["remove"], plan
        res = remove.run()
        now = json.loads(live.read_text(encoding="utf-8"))
        assert now == {"api": {"enable_server": False, "interpreter_path": ""}, "system": {"working_dir": "/new"},
                       "environment": {"vars": {"MYLIBS": "/x/中文"}}}, now
        assert not bak.exists() and res["remove"] == plan["remove"] and not res["failed"], (res, plan)


def test_an_api_the_user_had_on_stays_on():
    with Box() as sb:
        kicad_setup.running_kicad = lambda: ["kicad"]       # nothing to change in KiCad: no refusal
        live = _common(sb, "kicad_common.json", True, system={"working_dir": "/new"})
        bak, was = _common(sb, "kicad_common.json.kichow-backup", True), live.read_bytes()
        res = remove.run()
        assert not res["refuse"] and live.read_bytes() == was and not bak.exists(), res


def test_an_app_config_changed_after_us_is_kept_and_named():
    with Box() as sb:
        sb.user()
        sb.install()
        cur = sb.home / ".cursor" / "mcp.json"
        d = json.loads(cur.read_text(encoding="utf-8"))
        d["mcpServers"]["later"] = {"command": "later"}
        cur.write_text(json.dumps(d, indent=2), encoding="utf-8")
        out = _all()
        assert set(json.loads(cur.read_text(encoding="utf-8"))["mcpServers"]) == {"other", "later"}
        bak = cur.with_name(cur.name + clients.BACKUP_SUFFIX)
        assert bak.read_bytes() == CURSOR.encode() and _why(out, bak), out
        assert (sb.home / ".codex" / "config.toml").read_bytes() == CODEX.encode()


def test_uninstall_without_all_gives_the_exact_file_back_and_says_how_to_remove_all():
    with Box() as sb:
        sb.user()
        before = _snap(sb.home)
        sb.install()
        r = T._cli("uninstall")
        assert r.returncode == 0 and "kichow uninstall --all" in r.stdout, r.stdout + r.stderr
        assert _diff(before, _snap(sb.home)) == []


def test_own_files_stay_and_go_with_delete_my_data():
    with Box() as sb:
        own = [sb.write(f".kichow/{n}", "mine") for n in ("parts.csv", "parts.json", "fabs/f.json", "config.json")]
        sb.write(".kichow/sessions/s.json", "{}")
        out = _all()
        assert out["code"] == 0 and all(p.read_text() == "mine" for p in own), out
        assert _why(out, sb.home / ".kichow" / "parts.csv") and not (sb.home / ".kichow" / "sessions").exists(), out
        out = _all("--delete-my-data")
        assert out["code"] == 0 and not (sb.home / ".kichow").exists(), out


def test_the_folder_of_the_other_program_stays():
    with Box() as sb:
        sb.write(".copper/state.json", "theirs")                                    # old name
        sb.write(".copper/agent/accounts.json", '{"theirs": 1}')                    # old name
        sb.write(".copper/conversations/c.jsonl", "theirs")                         # old name
        before = _snap(sb.home)
        out = _all()
        assert out["code"] == 0 and _diff(before, _snap(sb.home)) == [], out
        assert _why(out, sb.home / ".copper" / "conversations"), out                # old name
        # that program writes accounts and chats of the same form: its state.json shows whose folder it is
        sb.write(".copper/agent/accounts.json", ACCOUNTS)                           # old name
        sb.write(".copper/conversations/c.jsonl", CHAT)                             # old name
        before = _snap(sb.home)
        out = _all()
        assert _diff(before, _snap(sb.home)) == [] and _why(out, sb.home / ".copper" / "agent"), out     # old name
        # only our three folders: KiChow before 1.2.3 wrote them. A file of another form stays
        (sb.home / ".copper" / "state.json").unlink()                               # old name
        sb.write(".copper/conversations/notes.txt", "theirs")                       # old name
        _all()
        left = _snap(sb.home / ".copper")                                           # old name
        assert sorted(left) == ["conversations", "conversations/notes.txt"], left


def test_damaged_files_do_not_stop_it():
    with Box() as sb:
        sb.user()
        sb.install()
        before = {k for k in _snap(sb.home) if not k.startswith(".kichow")}
        sb.write(".kichow/state.json", '{"active": 3, "recent": 5}')
        sb.write(".kichow/hosts/a.json", "[]")
        sb.write(".kichow/focus/a.canvas.json", '"x"')
        sb.write(".kichow/onboard.json", '{"port": "x", "token": "t"}')
        sb.write(".kichow/kicad-import/journal.json", '{"runs": [{"id": "r1", "ops": 7}]}')
        out = _all()
        # a change that cannot be undone: the journal stays and is named, for a second try; the rest goes
        assert out["code"] == 1 and any("kicad-import" in k["path"] for k in out["kept"]), out
        assert {p.name for p in (sb.home / ".kichow").iterdir()} == {"kicad-import"}, out
        assert not [k for k in _snap(sb.home) if "kichow-backup" in k] and before, out


def test_a_junction_goes_and_its_target_stays():
    if os.name != "nt":
        return
    import _winapi
    with Box() as sb:
        keep = sb.write("mine/letter.txt", "mine").parent
        sb.write(".kichow/cache/x.json", "{}")
        for link in (".kichow/tools", ".kichow/cache/deep"):
            _winapi.CreateJunction(str(keep), str(sb.home / link))
        out = _all()
        assert out["code"] == 0 and not (sb.home / ".kichow").exists(), out
        assert (keep / "letter.txt").read_text(encoding="utf-8") == "mine"


@contextlib.contextmanager
def _copper_home(home: Path):
    """As COPPER_HOME does, for this process only."""
    old, clients.copper_home = clients.copper_home, lambda: home
    store.reset_cache()
    try:
        yield home
    finally:
        clients.copper_home = old
        store.reset_cache()


def test_a_folder_of_the_user_named_by_copper_home():
    from copper_kicad.install import linkcli
    with Box() as sb:
        home = sb.write("work/letter.txt", "mine").parent
        mine = [sb.write(f"work/{n}/mine.txt", "mine") for n in linkcli.COMMON_NAMES]
        ours = sb.write("work/update.json", "{}")
        with _copper_home(home):
            res = linkcli.purge()
            assert not ours.exists() and all(p.exists() for p in mine) and len(res["left"]) == len(mine) + 1, res
            (home / "letter.txt").unlink()              # nothing of another name: still a folder of the user
            res = linkcli.purge()
            assert all(p.exists() for p in mine) and len(res["left"]) == len(mine), res


def test_a_folder_that_the_other_program_uses_too():
    """COPPER_HOME for both programs, and the secrets in a key file there: Copper keeps its accounts."""      # old name
    accounts = [{"id": "claude-1a2b3c", "kind": "claude", "label": "Theirs", "created": 1, "has_secret": True}]
    both = json.loads(CURSOR)
    both["mcpServers"].update(copper={"command": "copper"}, kichow={"command": "kichow"})                     # old name
    with Box() as sb, _copper_home(sb.home / "shared") as home:
        cursor = sb.write(".cursor/mcp.json", json.dumps(both))
        sb.write("shared/agent/accounts.json", json.dumps(accounts))
        sb.write("shared/links.json", json.dumps({"version": 1, "links": {github.NAME: {"user": "me"}}}))
        sb.write("shared/clients.json", json.dumps({"cursor": {str(cursor): {"command": "copper"}}, "zed": {"z": {}}}))
        st = store.get_store()
        st.set("agent.claude-1a2b3c", "sk-theirs")
        st.set(github.NAME, "gho_theirs")
        before = _snap(home)
        assert _purge("--dry-run")["secrets"] == [] == _purge()["secrets"]
        said = _said("uninstall", "--purge")
        assert "stays: COPPER_HOME" in said and "was not linked" not in said, said
        dry, out = remove.plan(), remove.run()
        assert not out["failed"] and dry["kept"] == out["kept"] and dry["remove"] == out["remove"], (dry, out)
        assert st.get("agent.claude-1a2b3c") == "sk-theirs" and st.get(github.NAME) == "gho_theirs", out
        after = _snap(home)
        assert json.loads(after.pop("clients.json")) == {"cursor": {str(cursor): {"command": "copper"}}}, after
        assert before.pop("clients.json") and after == before, _diff(before, after)
        assert {Path(k["path"]).name for k in out["kept"]} >= {"credentials.bin", "credentials.key", "links.json", "agent"}, out
        assert set(json.loads(cursor.read_text(encoding="utf-8"))["mcpServers"]) == {"other", "copper"}       # old name


@contextlib.contextmanager
def _store(home: Path, st):
    """The credential store of the system instead of the key file of the sandbox; None = it does not answer."""
    def get_store(allow_weak=False):
        if st is None and not allow_weak:
            raise store.StoreError("no keyring")
        return st or store.KeyFile(home)
    real, store.get_store = store.get_store, get_store
    try:
        yield st
    finally:
        store.get_store = real


def test_a_link_record_of_the_other_program_stays():
    links = json.dumps({"version": 1, "links": {github.NAME: {"via": "device", "user": "me"}}})
    with Box() as sb, _copper_home(sb.home / "shared") as home, _store(home, store.MemoryStore()) as st:
        f = sb.write("shared/links.json", links)
        st.set(github.NAME, "gho_ours")
        said = _said("uninstall", "--purge", "--dry-run")
        assert "the GitHub token: would be removed" in said and st.get(github.NAME), said
        said = _said("uninstall", "--purge")
        assert "the GitHub token: removed" in said and "stays: COPPER_HOME" in said, said
        assert st.get(github.NAME) is None and f.read_text(encoding="utf-8") == links
        said = _said("uninstall", "--accounts")                   # the user asks for it
        assert "the GitHub link: removed" in said and github.load_links()["links"] == {}, said


def test_secrets_are_named_when_the_store_does_not_answer():
    """Also in a folder that COPPER_HOME names, where no key file was ever written."""
    accounts = [{"id": "claude-1a2b3c", "kind": "claude", "label": "Mine", "created": 1, "has_secret": True}]
    for name in ("mydata", ".kichow"):
        with Box() as sb, _copper_home(sb.home / name) as home, _store(home, None):
            sb.write(f"{name}/agent/accounts.json", json.dumps(accounts))
            sb.write(f"{name}/links.json", json.dumps({"version": 1, "links": {github.NAME: {"via": "device"}}}))
            said = _said("uninstall", "--purge", "--dry-run")
            assert said.count(remove.NO_STORE) == 2 and "claude-1a2b3c" in said, said
            dry, out = remove.plan(), remove.run()
            for res in (dry, out):
                named = {k["path"] for k in res["kept"] if k["why"] == remove.NO_STORE}
                assert res["failed"] and named == {"GitHub token", "agent.claude-1a2b3c"}, (name, res)
                assert not any("token" in x for x in res["remove"]), (name, res)       # it did not go


def _link(link: Path, target: Path) -> None:
    link.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target)


def test_links_inside_the_data_folder_name_their_targets():
    with Box() as sb:
        sb.write(".kichow/state.json", "{}")
        big = {n: sb.write(f"big/{n}/{f}", text).parent for n, f, text in (
            ("chats", "c.jsonl", CHAT), ("cache", "x.bin", "x"), ("deep", "y.bin", "y"), ("agent", "accounts.json", ACCOUNTS))}
        _link(sb.home / ".kichow" / "conversations", big["chats"])
        _link(sb.home / ".kichow" / "cache", big["cache"])
        _link(sb.home / ".kichow" / "tools" / "deep", big["deep"])
        _link(sb.home / ".copper" / "agent", big["agent"])                      # old name
        _link(sb.home / ".kichow" / "logs", sb.write(".kichow/results/r.txt", "r").parent)     # inside: goes too
        purge = _purge("--dry-run")
        assert sorted(purge["linked"]) == sorted(os.path.realpath(big[n]) for n in ("chats", "cache", "deep")), purge
        dry, out = _all("--dry-run"), _all()
        assert dry["remove"] == out["remove"] and dry["kept"] == out["kept"] and out["code"] == 0, (dry, out)
        assert sorted(k["path"] for k in out["kept"] if k["path"] != "the program") == sorted(os.path.realpath(d) for d in big.values()), out
        assert not (sb.home / ".kichow").exists() and not (sb.home / ".copper").exists(), out                  # old name
        assert all(any(d.iterdir()) for d in big.values()), out


def test_a_data_folder_that_is_a_link_names_its_target():
    with Box() as sb:
        real = sb.write("disk/kichow data/parts.csv", "mine").parent
        link = sb.home / ".kichow"
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(str(real), str(link))
        else:
            link.symlink_to(real)
        for more in (("--dry-run",), ()):
            out = _all(*more)
            assert any("was a link" in w for w in _why(out, real.resolve())), out
        assert not os.path.lexists(link) and (real / "parts.csv").read_text() == "mine", out


def test_dry_run_and_real_run_say_the_same_for_several_changes():
    if not T._has_kicad():
        return
    for order in (("repair", "api", "import", "repair"), ("import", "repair"), ("api", "import", "repair"), ("import", "api")):
        with Box() as sb:
            sb.user()
            sb.make_kicad9()
            table = sb.write(f"kicad/{sb.k10.name}/sym-lib-table", '(sym_lib_table\n\t(version 7)\n)\n')
            _common(sb, "kicad_common.json", False)
            for i, what in enumerate(order):
                if what == "repair":
                    new = f'(sym_lib_table\n\t(version 7)\n\t(lib (name "R{i}")))\n'.encode()
                    if not clients.backup_of(table).exists():            # as the repair does
                        clients.backup_of(table).write_bytes(table.read_bytes())
                    K.record_replace(K.REPAIR_KIND, [(table, new, "sym_libs")])
                elif what == "api":
                    kicad_setup.set_api(True, force=True)            # no change when the import turned it on
                else:
                    K.apply({k: True for k in K.ORDER}, source="9.0")
            dry, out = _all("--dry-run"), _all()
            assert dry["remove"] == out["remove"] and dry["kept"] == out["kept"] and out["code"] == 0, (order, dry, out)


def test_what_cannot_be_undone_is_a_failure():
    if not T._has_kicad():
        return
    with Box() as sb:
        table = sb.write(f"kicad/{sb.k10.name}/sym-lib-table", "(sym_lib_table)\n")
        K.record_replace(K.REPAIR_KIND, [(table, b"(sym_lib_table (version 7))\n", "sym_libs")])
        for f in (K.work_dir() / "backups").rglob("*sym-lib-table"):
            f.unlink()
        out = _all()
        assert out["code"] == 1 and K.NO_BACKUP in _why(out, table), out
    with Box() as sb:
        journal = sb.write(".kichow/kicad-import/journal.json", '{"runs": [{"id": ')
        out = _all()
        assert out["code"] == 1 and "damaged" in " ".join(_why(out, "KiCad settings")) and not journal.exists(), out


def test_the_question_comes_after_the_list():
    import builtins
    with Box() as sb:
        sb.write(".kichow/sessions/s.json", "{}")
        seen, out = [], io.StringIO()
        old = builtins.input, cli._interactive_stdin
        builtins.input, cli._interactive_stdin = lambda q: seen.append((q, out.getvalue())) or "n", lambda: True
        try:
            with contextlib.redirect_stdout(out):
                rc = cli.main(["uninstall", "--all"])
        finally:
            builtins.input, cli._interactive_stdin = old
        assert rc == 2 and len(seen) == 1 and "Would remove" in seen[0][1] and "sessions" in seen[0][1], seen
        assert (sb.home / ".kichow" / "sessions" / "s.json").exists()


def test_the_running_kichow_is_found_and_stopped():
    from copper_kicad.host import rendezvous
    sleeper = "import time; time.sleep(60)"
    child = subprocess.Popen([sys.executable, "-c", "import subprocess, sys; print(subprocess.Popen([sys.executable, '-c', "
                              f"'{sleeper}']).pid, flush=True); {sleeper}"], stdout=subprocess.PIPE, text=True)
    opened = int(child.stdout.readline())            # as a browser that KiChow opened: it goes on
    real = clients.override_home, kicad_setup.processes
    try:
        rows = [r for r in kicad_setup.processes() if r[0] in (child.pid, os.getpid())]
        assert {r[0] for r in rows} == {child.pid, os.getpid()}, rows
        # only these two: a test must never end another program that runs from this Python
        clients.override_home = lambda: None
        kicad_setup.processes = lambda: [r for r in real[1]() if r[0] in (child.pid, os.getpid())]
        old, sys.prefix = sys.prefix, str(Path(next(c for p, _, c in rows if p == child.pid).split(" -c ")[0]).parent)
        try:
            assert remove._running("uv") == [child.pid] and remove._running("checkout") == []
            assert remove._stop("uv") == [] and child.wait(10) is not None
            assert rendezvous.pid_alive(opened)
        finally:
            sys.prefix = old
    finally:
        clients.override_home, kicad_setup.processes = real
        os.kill(opened, signal.SIGTERM)
        child.kill()
        child.wait()
        child.stdout.close()


def test_a_router_of_a_running_kichow_is_found():
    with Box() as sb:
        real = clients.override_home, kicad_setup.processes
        rows = [(999999, 1, f"{sb.home / name / 'tools' / 'jre' / 'java'} -jar router.jar") for name in (".kichow", "mine")]
        clients.override_home, kicad_setup.processes = lambda: None, lambda: rows[:1]
        try:
            assert remove._running("uv") == [999999] and remove._running("checkout") == []
            kicad_setup.processes = lambda: rows[1:]
            with _copper_home(sb.home / "mine"):         # another program can run its router from there
                assert remove._running("uv") == []
        finally:
            clients.override_home, kicad_setup.processes = real


def test_a_running_kicad_stops_it_and_nothing_changes():
    if not T._has_kicad():
        return
    with Box() as sb:
        sb.user()
        sb.make_kicad9()
        sb.install()
        K.apply({k: True for k in K.ORDER})
        before = _snap(sb.home)
        kicad_setup.running_kicad = lambda: ["kicad"]       # Box.__exit__ restores it
        err = io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            rc = cli.main(["uninstall", "--all", "--yes"])
        assert rc == 2 and "Close KiCad first." in err.getvalue(), (rc, err.getvalue())
        assert _diff(before, _snap(sb.home)) == []


def test_dry_run_and_refusals_change_nothing():
    with Box() as sb:
        sb.user()
        sb.install()
        sb.write(".kichow/sessions/s.json", "{}")
        before = _snap(sb.home)
        r = T._cli("uninstall", "--all", "--dry-run")
        assert r.returncode == 0 and "Would remove" in r.stdout and "sessions" in r.stdout, r.stdout + r.stderr
        r = T._cli("uninstall", "--all", input="")
        assert r.returncode == 2 and "--yes" in r.stderr, r.stdout + r.stderr
        r = T._cli("uninstall", "--all", "--yes", "--client", "cursor")
        assert r.returncode == 2, r.stdout + r.stderr
        assert _diff(before, _snap(sb.home)) == []


def test_secrets_go():
    from copper_kicad.agent import accounts, drivers
    with Box() as sb:
        drivers.describe()
        acc = accounts.add(next(k for k in drivers.DRIVERS if k != "none"), label="Mine", secret="sk-test-1234567890")
        st = store.get_store()
        st.set(github.NAME, "gho_test1234567890")
        assert st.get(accounts._secret_name(acc["id"]))
        res = remove.run()
        assert st.get(github.NAME) is None and st.get(accounts._secret_name(acc["id"])) is None, res
        assert not res["failed"] and "the GitHub link and its token" in res["remove"], res
        assert not (sb.home / ".kichow").exists(), list((sb.home / ".kichow").rglob("*"))


def test_purge_takes_the_agent_secrets_with_the_list_of_accounts():
    with Box() as sb:
        accounts = [{"id": "claude-1a2b3c", "kind": "claude", "label": "Mine", "created": 1, "has_secret": True}]
        f = sb.write(".kichow/agent/accounts.json", json.dumps(accounts))
        st = store.get_store()
        st.set("agent.claude-1a2b3c", "sk-test-1234567890")
        assert "'Mine'" in _purge("--dry-run")["secrets"][0] and f.exists() and st.get("agent.claude-1a2b3c")
        assert "'Mine'" in _purge()["secrets"][0] and not f.exists()
        assert st.get("agent.claude-1a2b3c") is None


def _said(*args) -> str:
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        assert cli.main(list(args)) == 0
    return out.getvalue()


def _purge(*more) -> dict:
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        assert cli.main(["uninstall", "--purge", "--json", *more]) == 0
    return json.loads(out.getvalue())["purge"]


# ── the program itself (never a real uv) ──────────────────────────────────
def _fake(base: Path):
    """uv, told where its folders are."""
    def runner(cmd, **kw):
        out = str(base / "uv" / "tools") if cmd[1:] == ["tool", "dir"] else str(base / "uv" / "cache")
        return subprocess.CompletedProcess(cmd, 0, out + "\n", "")
    return runner


def _program(base: Path, rel: str, *files: str) -> dict:
    prefix = base / rel
    prefix.mkdir(parents=True)
    for f in files:
        (prefix / f).write_text("x")
    module = prefix / "lib" / "site-packages" / "copper_kicad" / "install" / "remove.py"
    uv = str(base / "O'Neil 中文" / "uv")
    return remove.program(prefix, module, which=lambda n: uv if n == "uv" else str(base / n), runner=_fake(base))


def _remove_program(info: dict, windows: bool = False, code: int = 0):
    ran, spawned = [], []

    def runner(cmd, **kw):
        ran.append(cmd)
        return subprocess.CompletedProcess(cmd, code, "", "")
    out = {"remove": [], "todo": [], "failed": False}
    remove.remove_program(info, out, runner=runner, spawn=lambda cmd, **kw: spawned.append(cmd), windows=windows)
    return out, ran, spawned


def test_program_step_for_uv_pipx_uvx_setup_and_checkout():
    with tempfile.TemporaryDirectory(prefix="kichow-program-") as tmp:
        base = Path(tmp).resolve() / "Jo Doe 中文"
        base.mkdir()

        info = _program(base, "uv/tools/kichow")
        assert info["how"] == "uv", info
        out, ran, spawned = _remove_program(info)
        assert [c[1:] for c in ran] == [["tool", "uninstall", "kichow"], ["cache", "clean", "kichow"],
                                        ["cache", "prune"]] and not spawned and not out["failed"], (ran, out)
        assert all(c[0] == info["tool"] for c in ran) and "nothing uses" in out["remove"][-1], out
        out, ran, spawned = _remove_program(info, windows=True)
        script = spawned[0][-1]
        assert not ran and f"Wait-Process -Id {os.getpid()}" in script, script
        assert "O''Neil 中文" in script and "'tool' 'uninstall' 'kichow'" in script, script
        out, ran, _ = _remove_program(info, code=1)
        assert out["failed"] and "uv tool uninstall kichow" in out["todo"], out

        info = _program(base, "pipx/venvs/kichow", "pipx_metadata.json")
        assert info["how"] == "pipx", info
        _, ran, _ = _remove_program(info)
        assert [c[1:] for c in ran] == [["uninstall", "kichow"]], ran

        for rel, how in (("uv/cache/archive-v0/abc", "uvx"), ("KiChow app/tools/kichow", "setup")):
            if how == "setup":
                (base / "KiChow app").mkdir()
                (base / "KiChow app" / "uv.exe").write_text("x")
            info = _program(base, rel)
            assert info["how"] == how, info
            out, ran, spawned = _remove_program(info, windows=True)
            assert not ran and not spawned and out["todo"], out

        info = remove.program(base / "venv", remove.__file__, which=lambda n: "", runner=_fake(base))
        assert info["how"] == "checkout", info
        out, ran, spawned = _remove_program(info)
        assert not ran and not spawned and "source folder" in out["todo"][0], out


def _main() -> int:
    only = sys.argv[1:]
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)
             and (not only or any(o in n for o in only))]
    failed = 0
    for n, f in tests:
        try:
            f()
            print(f"PASS {n}")
        except Exception:  # noqa: BLE001
            failed += 1
            print(f"FAIL {n}\n{traceback.format_exc()}")
    print(f"\n{len(tests) - failed}/{len(tests)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(_main())
