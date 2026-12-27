"""The undo journal outside the import (library repair, the KiCad API switch), KiChow's own files in one
folder, and what the router and the installer leave behind.

Runs with pytest or plainly:  python tests/test_journal.py
Everything happens in temp sandboxes (see test_install.Sandbox); the real home folder, KiCad settings and
~/.kichow are never touched.
"""
from __future__ import annotations

import contextlib
import dataclasses
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))
os.environ.setdefault("COPPER_HOME", tempfile.mkdtemp(prefix="copper-journal-state-"))

from test_install import K, Sandbox, _has_kicad, _tree, env, kicad_setup  # noqa: E402
from copper_kicad.agent import accounts, sessions, usage  # noqa: E402
from copper_kicad.host import rendezvous  # noqa: E402
from copper_kicad.kicad import libs  # noqa: E402
from copper_kicad.pcb import freerouting  # noqa: E402

STALE = [(f"Gone{i}", f"C:/nope/Gone{i}.kicad_sym") for i in range(8)]


def _table(kind: str, rows) -> bytes:
    body = "".join(f'\t(lib (name "{n}") (type "KiCad") (uri "{u}") (options "") (descr ""))\n' for n, u in rows)
    return f"({kind}_lib_table\n\t(version 7)\n{body})\n".encode("utf-8")


@contextlib.contextmanager
def _stock(sb):
    """The installed KiCad with a small stock of its own: one symbol library and the two table templates."""
    share = sb.dir / "share"
    (share / "symbols").mkdir(parents=True)
    (share / "template").mkdir()
    (share / "symbols" / "Device.kicad_sym").write_text("(kicad_symbol_lib)", encoding="utf-8")
    (share / "template" / "sym-lib-table").write_bytes(_table("sym", [("Device", "${KICAD10_SYMBOL_DIR}/Device.kicad_sym")]))
    (share / "template" / "fp-lib-table").write_bytes(_table("fp", []))
    real = env.kicad
    fake = dataclasses.replace(real(), share=share)
    env.kicad = lambda: fake
    try:
        yield
    finally:
        env.kicad = real


def _own(sb, n: int) -> list:
    d = sb.dir / "own"
    d.mkdir()
    for i in range(n):
        (d / f"Mine{i}.kicad_sym").write_text("(kicad_symbol_lib)", encoding="utf-8")
    return [(f"Mine{i}", (d / f"Mine{i}.kicad_sym").as_posix()) for i in range(n)]


def test_library_repair_is_undone_byte_for_byte():
    if not _has_kicad():
        return
    with Sandbox() as sb, _stock(sb):
        sb.k10.mkdir(parents=True)
        table = sb.k10 / "sym-lib-table"
        table.write_bytes(_table("sym", STALE + _own(sb, 1)).replace(b"\n", b"\r\n"))
        before = _tree(sb.k10)
        dropped = [{"name": n, "uri": u} for n, u in STALE]
        assert libs.repair_tables(dry_run=True)["dropped"] == dropped and _tree(sb.k10) == before
        r = libs.repair_tables(dry_run=False)
        assert r["dropped"] == dropped, r
        assert [a["action"] for a in r["actions"]] == ["replace-with-template", "create-from-template"], r
        text = table.read_text(encoding="utf-8")
        assert "Mine0" in text and "Gone0" not in text
        assert K.history()[-1]["kind"] == "library repair"
        u = K.undo()
        assert u["kept"] == [] and "library repair" in u["detail"], u
        assert _tree(sb.k10) == before, "the table, the created table and the backup file"


def test_two_repairs_are_undone_in_turn():
    if not _has_kicad():
        return
    with Sandbox() as sb, _stock(sb):
        sb.k10.mkdir(parents=True)
        table = sb.k10 / "sym-lib-table"
        table.write_bytes(_table("sym", STALE + _own(sb, 7)))
        first = table.read_bytes()
        libs.repair_tables(dry_run=False)
        second = table.read_bytes()
        shutil.rmtree(sb.dir / "own")                     # the kept rows go stale too
        assert [d["name"] for d in libs.repair_tables(dry_run=False)["dropped"]] == [f"Mine{i}" for i in range(7)]
        assert table.read_bytes() not in (first, second)
        assert table.with_name("sym-lib-table.kichow-backup").read_bytes() == first, "the first copy was overwritten"
        assert K.undo()["kept"] == [] and table.read_bytes() == second
        assert K.undo()["kept"] == [] and table.read_bytes() == first
        assert sorted(_tree(sb.k10)) == ["sym-lib-table"]


_COMMON = {"environment": {"vars": {"TENVAR": "C:/ten"}}, "api": {"enable_server": False}, "appearance": {"x": 1}}


def _common_variants() -> list:
    return [(json.dumps(_COMMON, indent=2) + "\n").encode(),
            json.dumps(_COMMON, indent=2).replace("\n", "\r\n").encode(),
            json.dumps(_COMMON, indent=4).encode(),
            json.dumps({"appearance": {"x": 1}}).encode()]


def test_api_switch_leaves_the_file_as_it_was():
    if not _has_kicad():
        return
    for original in _common_variants():
        with Sandbox() as sb:
            sb.k10.mkdir(parents=True)
            common = sb.k10 / "kicad_common.json"
            common.write_bytes(original)
            env.refresh()
            before = _tree(sb.k10)
            assert kicad_setup.set_api(True)["changed"] and common.read_bytes() != original
            assert K.history()[-1]["kind"] == "KiCad API"
            u = K.undo()
            assert u["kept"] == [] and "KiCad API" in u["detail"], u
            assert _tree(sb.k10) == before, original
            assert kicad_setup.set_api(True)["changed"]
            off = kicad_setup.set_api(False)
            assert off["changed"] and not off["enabled"] and K.history()[-1]["undone"], off
            assert _tree(sb.k10) == before, original
    with Sandbox() as sb:                                  # it was on before KiChow came: off means off
        sb.k10.mkdir(parents=True)
        (sb.k10 / "kicad_common.json").write_text('{"api": {"enable_server": true}}', encoding="utf-8")
        env.refresh()
        assert kicad_setup.set_api(False)["changed"] and not kicad_setup.api_status()["enabled"]
        assert K.history() == []


def test_undo_of_the_api_switch_changes_only_api():
    if not _has_kicad():
        return
    with Sandbox() as sb:
        sb.k10.mkdir(parents=True)
        common = sb.k10 / "kicad_common.json"
        common.write_text(json.dumps(_COMMON, indent=2), encoding="utf-8")
        env.refresh()
        kicad_setup.set_api(True)
        d = json.loads(common.read_text(encoding="utf-8"))
        d["appearance"]["x"] = 2                           # changed in KiCad afterwards
        common.write_text(json.dumps(d, indent=2), encoding="utf-8")
        assert K.undo()["kept"] == []
        assert json.loads(common.read_text(encoding="utf-8")) == {**_COMMON, "appearance": {"x": 2}}


def test_import_api_and_repair_are_undone_in_turn():
    if not _has_kicad():
        return
    with Sandbox(kicad9=True) as sb:
        sb.k10.mkdir(parents=True)
        (sb.k10 / "sym-lib-table").write_bytes(_table("sym", STALE))
        (sb.k10 / "kicad_common.json").write_bytes(json.dumps(
            {"api": {"enable_server": False}}, indent=4).replace("\n", "\r\n").encode())
        env.refresh()
        trees = [_tree(sb.k10)]
        res = K.apply({"sym_libs": True, "env_vars": True, "hotkeys": True}, source="9.0")
        assert res["results"]["sym_libs"]["added"] and res["results"]["env_vars"], res
        trees.append(_tree(sb.k10))
        assert kicad_setup.set_api(True, force=True)["changed"]
        trees.append(_tree(sb.k10))
        with _stock(sb):
            assert libs.repair_tables(dry_run=False)["dropped"]
        for kind, want in (("library repair", trees[2]), ("KiCad API", trees[1]), ("KiCad import", trees[0])):
            u = K.undo()
            assert u["kept"] == [] and kind in u["detail"], u
            assert _tree(sb.k10) == want, kind


def test_setup_page_names_the_change_that_undo_takes_back():
    js = (SRC / "copper_kicad" / "install" / "static" / "onboard.js").read_text(encoding="utf-8")
    labels = js.split("var UNDO = {", 1)[1].split("}", 1)[0]
    for kind in (K.IMPORT_KIND, K.API_KIND, K.REPAIR_KIND):
        assert f'"{kind}": "Undo the ' in labels, kind
    assert f'u.kind === "{K.IMPORT_KIND}"' in js       # only an import marks the import step as done


@contextlib.contextmanager
def _home_folder():
    """A temporary home folder with COPPER_HOME unset, as a user has it."""
    keys = ("HOME", "USERPROFILE", "COPPER_HOME", "COPPER_CONFIG_HOME_OVERRIDE")
    old = {k: os.environ.get(k) for k in keys}
    d = Path(tempfile.mkdtemp(prefix="copper-journal-home-"))
    try:
        os.environ["HOME"] = os.environ["USERPROFILE"] = str(d)
        os.environ.pop("COPPER_HOME", None)
        os.environ.pop("COPPER_CONFIG_HOME_OVERRIDE", None)
        assert Path.home() == d, "this test must not see the real home folder"
        yield d
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(d, ignore_errors=True)


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


_CID = "20260101-000000-abcdef"
_ACCOUNTS = json.dumps([{"id": "cli-abc123", "kind": "cli", "label": "Mine", "created": 1}])
_OURS = {"agent/accounts.json": _ACCOUNTS, "agent/usage.jsonl": "{}\n",
         f"conversations/{_CID}.jsonl": json.dumps({"kind": "meta", "v": sessions.VERSION, "conversation": _CID}) + "\n",
         "hosts/0123456789abcdef.json": json.dumps({"port": 1, "token": "t", "pid": 2, "protocol": 1})}


def _use_own_files(project: Path) -> None:
    accounts._file()
    usage.path()
    sessions.Store(None)
    rendezvous.path(project)


def test_own_files_move_out_of_the_copper_folder():
    with _home_folder() as home:
        for rel, text in _OURS.items():
            _write(home / ".copper" / rel, text)           # old name
        _use_own_files(home / "proj")
        assert {r: (home / ".kichow" / r).read_text(encoding="utf-8") for r in _OURS} == _OURS
        assert not (home / ".copper").exists()             # old name


def test_the_other_programs_files_stay():
    foreign = {"agent/notes.txt": "n", "conversations/theirs.jsonl": '{"kind": "meta"}\n',
               "hosts/theirs.json": '{"port": 1}'}
    with _home_folder() as home:
        old = home / ".copper"                             # old name
        for rel, text in {**_OURS, **foreign}.items():
            _write(old / rel, text)
        _use_own_files(home / "proj")
        assert set(_tree(old)) == set(foreign)
        assert (home / ".kichow" / "agent" / "accounts.json").exists()
    with _home_folder() as home:                           # an agent folder that is not proven ours
        old = home / ".copper"                             # old name
        _write(old / "agent" / "accounts.json", '{"accounts": []}')
        _write(old / "agent" / "usage.jsonl", "{}\n")
        _use_own_files(home / "proj")
        assert sorted(_tree(old)) == ["agent/accounts.json", "agent/usage.jsonl"]


def test_the_folder_of_the_program_copper_is_only_read():
    """Its accounts and chats have the same form as KiChow's: state.json shows that the folder is not ours."""
    with _home_folder() as home:
        old = home / ".copper"                             # old name
        for rel, text in {**_OURS, "state.json": "{}"}.items():
            _write(old / rel, text)
        before = {p: p.read_bytes() for p in old.rglob("*") if p.is_file()}
        _use_own_files(home / "proj")
        assert [a["id"] for a in accounts.list_accounts()] == ["none", "cli-abc123"], "KiChow must still see its accounts"
        assert {p: p.read_bytes() for p in old.rglob("*") if p.is_file()} == before
        assert not list((home / ".kichow" / "hosts").glob("*")), "the note of a program that runs is not copied"


def test_a_copper_folder_that_is_a_link_stays():
    """On Windows rmdir() of a junction deletes the link although its target is not empty: the chats would be lost."""
    with _home_folder() as home:
        disk = home / "disk"
        _write(disk / "agent" / "accounts.json", _ACCOUNTS)
        chat = _write(disk / "conversations" / "theirs.jsonl", '{"kind": "meta"}\n')
        old = home / ".copper"                             # old name
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(str(disk), str(old))
        else:
            old.symlink_to(disk)
        accounts._file()
        assert (home / ".kichow" / "agent" / "accounts.json").exists() and not (disk / "agent").exists()
        assert (old / "conversations" / "theirs.jsonl").samefile(chat)


def test_java_leaves_nothing_in_the_temporary_folder():
    real = (freerouting.ensure_java, freerouting.ensure_jar, freerouting.subprocess.Popen)
    seen = []

    def popen(cmd, **kw):
        seen.append(cmd)
        return real[2]([sys.executable, "-c", "open('b.ses', 'w').write('x')"], **kw)

    with Sandbox() as sb:
        freerouting.ensure_java = lambda progress=None: Path(sys.executable)
        freerouting.ensure_jar = lambda progress=None: Path("x.jar")
        freerouting.subprocess.Popen = popen
        (sb.dir / "b.dsn").write_text("a board", encoding="utf-8")
        try:
            r = freerouting.run(sb.dir / "b.dsn", sb.dir / "b.ses", timeout=30)
        finally:
            freerouting.ensure_java, freerouting.ensure_jar, freerouting.subprocess.Popen = real
        tmp = freerouting.tools_dir() / "tmp"
        java = seen[0][:seen[0].index("-jar")]
        assert "-XX:-UsePerfData" in java and f"-Djava.io.tmpdir={tmp}" in java and tmp.is_dir(), seen[0]
        assert "--gui.enabled=false" in seen[0] and r["command"].startswith("x.jar -de b.dsn"), r
    run, asked = freerouting.subprocess.run, []
    freerouting.subprocess.run = lambda cmd, **kw: asked.append(cmd) or run(
        [sys.executable, "-c", "import sys; sys.stderr.write('openjdk version \"25.0.1\"')"], **kw)
    try:
        assert freerouting._java_version("java") == 25
    finally:
        freerouting.subprocess.run = run
    assert "-XX:-UsePerfData" in asked[0], asked       # also when only its version is asked


def test_install_sh_parses():
    sh = shutil.which("sh")
    if not sh or (sys.platform == "win32" and Path(sh).parent.name.lower() in ("system32", "windowsapps")):
        print("  (skipped: no sh)")
        return
    r = subprocess.run([sh, "-n", str(ROOT / "installer" / "install.sh")], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_undo_gives_the_permissions_back():
    if os.name == "nt":
        return
    with Sandbox() as sb:
        p = sb.dir / "sym-lib-table"
        p.write_text("(sym_lib_table)")
        p.chmod(0o640)
        K.record_replace(K.REPAIR_KIND, [(p, b"(sym_lib_table (version 7))", "sym_libs")])
        K.undo(running_ok=True)
        assert p.read_text() == "(sym_lib_table)" and p.stat().st_mode & 0o777 == 0o640, oct(p.stat().st_mode)


def _main() -> int:
    only = sys.argv[1:]
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)
             and (not only or any(o in n for o in only))]
    failed = 0
    for n, f in tests:
        t = time.perf_counter()
        try:
            f()
            print(f"PASS {n}  ({time.perf_counter() - t:.1f}s)")
        except Exception:  # noqa: BLE001
            failed += 1
            print(f"FAIL {n}\n{traceback.format_exc()}")
    print(f"\n{len(tests) - failed}/{len(tests)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(_main())
