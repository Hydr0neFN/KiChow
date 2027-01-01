"""Regression tests for link.redact.safe_url and mcp.server.Server.log edge cases."""
from __future__ import annotations

import io
import json
import os
import sys
import tempfile
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src"
sys.path.insert(0, str(SRC))

# Isolate KiChow state before importing copper_kicad (required by test_test_modules_isolate_copper_home).
os.environ.setdefault("COPPER_HOME", tempfile.mkdtemp(prefix="copper-test-home-"))

from copper_kicad.link import redact  # noqa: E402
from copper_kicad.mcp.server import Server  # noqa: E402


def test_safe_url_preserves_ipv6_brackets():
    assert redact.safe_url("http://[2001:db8::1]:8080/path?token=abc") == "http://[2001:db8::1]:8080/path?token=…"
    assert redact.safe_url("https://user:pass@[::1]/api?k=v") == "https://[::1]/api?k=…"
    assert redact.safe_url("https://example.com:8443/x?a=1") == "https://example.com:8443/x?a=…"


def test_mcp_server_log_ignores_unknown_level():
    buf = io.StringIO()
    srv = Server(stdout=buf)
    srv.log("verbose", "ignored")
    assert buf.getvalue() == ""
    srv.log("warning", "shown")
    assert "warning" in buf.getvalue()


ROOT = Path(__file__).resolve().parents[1]


def _mini(folder="p", name="b"):
    import tempfile
    from copper_kicad import project as P
    d = Path(tempfile.mkdtemp(prefix="kc-guard-")) / folder
    d.mkdir(parents=True)
    (d / f"{name}.kicad_pro").write_text("{}", encoding="utf-8")
    (d / f"{name}.kicad_sch").write_text('(kicad_sch (version 20250114) (generator "eeschema"))', encoding="utf-8")
    (d / f"{name}.kicad_pcb").write_text('(kicad_pcb (version 20241229) (generator "pcbnew"))', encoding="utf-8")
    return P.Project(d, name)


def test_checkpoint_never_follows_a_linked_store():
    from copper_kicad import project as P
    from copper_kicad.mcp.registry import ToolError
    for part in ("snapshots", ".copper"):
        pr = _mini()
        victim = pr.dir.parent / "victim"
        (victim / "snapshots").mkdir(parents=True)
        target = victim if part == ".copper" else victim / "snapshots"
        for i in range(70):
            (victim / "snapshots" / f"keep{i:02d}").mkdir()
        link = pr.dir / ".copper" if part == ".copper" else pr.dir / ".copper" / "snapshots"
        link.parent.mkdir(exist_ok=True)
        try:
            os.symlink(target, link, target_is_directory=True)
        except OSError:
            import subprocess
            if os.name != "nt" or subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)],
                                                 capture_output=True).returncode:
                print("SKIP links are not possible here")
                return
        try:
            P.checkpoint(pr, "x", dedupe=False)
            raise AssertionError(f"followed the link {part}")
        except ToolError as e:
            assert e.code == "BAD_PATH", e.to_dict()
        assert len(list((victim / "snapshots").iterdir())) == 70, part


def test_server_survives_a_reply_that_is_not_utf8():
    import io
    from copper_kicad.mcp import server
    raw = io.BytesIO()
    s = server.Server(stdin=io.StringIO(), stdout=io.TextIOWrapper(raw, encoding="utf-8"))
    s.reply(1, {"x": "bad\ud83d"})
    s.reply(2, {"x": "ok"})
    got = [json.loads(line) for line in raw.getvalue().decode("utf-8").splitlines()]
    assert [g["id"] for g in got] == [1, 2] and not s._closed.is_set(), got


def test_children_get_no_node_modules_bin_of_the_project():
    import subprocess
    import tempfile
    d = Path(tempfile.mkdtemp(prefix="kc-guard-"))
    own = d / "node_modules" / ".bin"
    own.mkdir(parents=True)
    env = dict(os.environ, PYTHONPATH=str(ROOT / "src"), PATH=str(own) + os.pathsep + os.environ.get("PATH", ""))
    r = subprocess.run([sys.executable, "-c", "import os, copper_kicad.programs; print(os.environ['PATH'])"], cwd=d, env=env,
                       capture_output=True, text=True)
    assert r.returncode == 0 and r.stdout.strip() and "node_modules" not in r.stdout, r.stdout + r.stderr


def test_sheet_in_a_subfolder_is_locked_with_its_root():
    from copper_kicad import project as P
    pr = _mini()
    sub = pr.dir / "sch" / "p.kicad_sch"
    sub.parent.mkdir()
    sub.write_text('(kicad_sch (version 20250114) (generator "eeschema"))', encoding="utf-8")
    pr.sch.write_text('(kicad_sch (version 20250114) (generator "eeschema") (sheet (property "Sheetname" "p") '
                      '(property "Sheetfile" "sch/p.kicad_sch")))', encoding="utf-8")
    assert P._lock_state(sub)[0] is None
    (pr.dir / "~b.kicad_sch.lck").write_text("{}", encoding="utf-8")
    fresh, is_root, _ = P._lock_state(sub)
    assert fresh is not None and is_root, fresh


def test_two_board_edits_do_not_run_at_one_time():
    import threading
    import time
    from copper_kicad.pcb import board, worker
    pr = _mini()
    busy, clash, old = [], [], worker.run

    def run(*_a, **_k):
        clash.append(len(busy))
        busy.append(1)
        time.sleep(0.3)
        busy.pop()
        return {"results": []}
    worker.run = run
    try:
        ts = [threading.Thread(target=board.run_ops, args=(pr, [{"op": "x"}])) for _ in range(3)]
        [x.start() for x in ts]
        [x.join() for x in ts]
    finally:
        worker.run = old
    assert clash == [0, 0, 0], clash


def test_pcb_setup_keeps_a_kicad_pro_that_was_saved_meanwhile():
    from copper_kicad.mcp import registry
    from copper_kicad.pcb import board
    import copper_kicad.tools.pcb_tools  # noqa: F401
    pr = _mini()
    old = board.run_ops

    def run(pr_, ops, **_k):
        pr.pro.write_text(json.dumps({"text_variables": {"REV": "B"}}), encoding="utf-8")
        return {"results": [{} for _ in ops]}
    board.run_ops = run
    read, board.read = board.read, lambda *_a, **_k: {"outline": {"bbox": [0, 0, 10, 10]}, "footprints": []}
    try:
        try:
            registry.call_tool("pcb_setup", {"project": str(pr.dir), "silk_text": 1.0, "default_track": 0.3, "render": False})
        except Exception as e:  # noqa: BLE001 - the report after the write needs a real board
            print("NOTE after the write:", type(e).__name__)
    finally:
        board.run_ops, board.read = old, read
    d = json.loads(pr.pro.read_text(encoding="utf-8"))
    assert d.get("text_variables") == {"REV": "B"} and d.get("net_settings"), d


def test_a_router_and_a_board_edit_do_not_run_at_one_time():
    import threading
    from copper_kicad import project as P
    from copper_kicad.mcp.registry import ToolError
    from copper_kicad.pcb import board, route
    from copper_kicad.pcb.guided import session
    pr = _mini()
    held, done, wait = threading.Event(), threading.Event(), board.BUSY_WAIT_S

    def hold():
        with board.board_lock(pr):
            held.set()
            done.wait(20)
    t = threading.Thread(target=hold)
    t.start()
    held.wait(20)
    board.BUSY_WAIT_S = 0.1
    try:
        for fn in (session.route, route.autoroute, lambda p: board.run_ops(p, [{"op": "x"}])):
            try:
                fn(pr)
                raise AssertionError("wrote the board during another write")
            except ToolError as e:
                assert e.code == "PROJECT_BUSY", e.to_dict()
        with P.project_lock(pr):        # an edit of the schematic does not wait for the board
            pass
    finally:
        board.BUSY_WAIT_S = wait
        done.set()
        t.join()


def test_start_in_a_deleted_folder():
    import subprocess
    if os.name == "nt":
        print("SKIP Windows does not delete the current folder")
        return
    code = ("import os, sys, tempfile; d = tempfile.mkdtemp(); os.chdir(d); os.rmdir(d); "
            "sys.path.insert(0, sys.argv[1]); import copper_kicad.programs")
    r = subprocess.run([sys.executable, "-c", code, str(ROOT / "src")], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_same_name_in_a_subfolder_is_another_design():
    from copper_kicad import project as P
    pr = _mini()
    old = pr.dir / "old" / pr.sch.name
    old.parent.mkdir()
    old.write_text(pr.sch.read_text(encoding="utf-8"), encoding="utf-8")
    (pr.dir / f"~{pr.sch.name}.lck").write_text("{}", encoding="utf-8")
    assert P._lock_state(old)[0] is None and P._lock_state(pr.sch)[0] is not None


if __name__ == "__main__":
    passed = failed = 0
    for name, fn in sorted((k, v) for k, v in dict(globals()).items() if k.startswith("test_") and callable(v)):
        try:
            fn()
            passed += 1
            print(f"PASS {name}")
        except Exception as e:  # noqa: BLE001
            failed += 1
            print(f"FAIL {name}: {type(e).__name__}: {e}")
    print(f"\n{passed} passed, {failed} failed")
    sys.exit(1 if failed else 0)
