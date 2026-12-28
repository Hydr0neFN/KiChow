"""`kichow tool`: the server's tools from the shell. Needs no KiCad."""
from __future__ import annotations

import io
import json
import os
import sys
import tempfile
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
_TMP = Path(tempfile.mkdtemp(prefix="copper-test-cli-tool-"))
os.environ["COPPER_HOME"] = str(_TMP / "home")
os.environ["COPPER_NO_UPDATE_CHECK"] = "1"
from copper_kicad import cli  # noqa: E402


def run(*argv, stdin: str = ""):
    out, err, old = io.StringIO(), io.StringIO(), sys.stdin
    sys.stdin = io.StringIO(stdin)
    try:
        with redirect_stdout(out), redirect_stderr(err):
            args = cli.build_parser().parse_args(["tool", *argv])
            rc = args.fn(args)
    finally:
        sys.stdin = old
    return rc, out.getvalue(), err.getvalue()


def test_lists_every_tool():
    from copper_kicad.mcp import registry
    rc, out, _ = run()
    assert rc == 0 and {ln.split()[0] for ln in out.splitlines()} == set(registry.TOOLS)


def test_arguments_are_json_when_they_are_json_and_text_otherwise():
    f = _TMP / "a.json"
    f.write_text('{"width": 60, "name": "x"}', encoding="utf-8")
    assert cli._tool_args([f"@{f}", "what=[\"erc\"]", "force=true", "note=a=b c", "width=70"]) == {
        "width": 70, "name": "x", "what": ["erc"], "force": True, "note": "a=b c"}


def test_errors_reach_the_exit_code_and_stay_json():
    rc, out, _ = run("project_summary", f"project={_TMP / 'nope'}")
    assert rc == 1 and json.loads(out)["error"], out
    rc, out, err = run("nope")
    assert rc == 2 and not out and "nope" in err
    rc, out, err = run("verify", "erc")
    assert rc == 2 and not out and "key=value" in err
    bad = _TMP / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    rc, out, err = run("verify", f"@{bad}")
    assert rc == 2 and not out and err.strip(), (rc, out, err)
    rc, out, err = run("intent", "--help-tool")
    assert rc == 0 and "Serves" in out and not err


def test_help_lists_subcommands():
    out = cli.build_parser().format_help()
    for cmd in ("serve", "setup", "link", "install", "uninstall", "doctor", "status", "config",
                "render", "tool", "kicad-api", "freerouting", "canvas", "credits", "version"):
        assert cmd in out, f"missing subcommand {cmd!r} in --help"


def test_stdin_and_manual():
    rc, out, _ = run("project_summary", "-", stdin=json.dumps({"project": str(_TMP / "nope")}))
    assert rc == 1 and json.loads(out)["error"], out
    rc, out, _ = run("intent", "--help-tool")
    assert rc == 0 and "Serves" in out


def test_status_checks_working_kicad():
    from types import SimpleNamespace
    from unittest import mock
    from copper_kicad.kicad import compat, env

    def run_status(*argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            args = cli.build_parser().parse_args(["status", *argv])
            rc = args.fn(args)
        return rc, out.getvalue(), err.getvalue()

    working = SimpleNamespace(full_version="10.0.9", ver=compat.parse_version("10.0.9"),
                              cli=Path("/usr/bin/kicad-cli"), reason="PATH")
    broken = SimpleNamespace(full_version="", ver=None, cli=Path("/bad/kicad-cli"), reason="COPPER_KICAD_CLI")
    with mock.patch.object(env, "kicad", return_value=working), \
         mock.patch("copper_kicad.kicad.compat_report.update_check", return_value=[]):
        rc, out, _ = run_status("--json")
        assert rc == 0 and json.loads(out)["kicad"]["version"] == "10.0.9", out
        rc, out, _ = run_status()
        assert rc == 0 and "10.0.9" in out and "✓" in out, out
    with mock.patch.object(env, "kicad", return_value=broken), \
         mock.patch.dict(os.environ, {"COPPER_KICAD_CLI": "/bad/kicad-cli"}):
        rc, out, _ = run_status("--json")
        kd = json.loads(out)["kicad"]
        assert rc == 0 and "version" not in kd and "does not run" in kd["error"] and "COPPER_KICAD_CLI" in kd["fix"], kd
        rc, out, _ = run_status()
        assert rc == 0 and "✓ KiCad" not in out and "does not run" in out and "COPPER_KICAD_CLI" in out, out


def test_render_2d_views():
    from unittest import mock
    from copper_kicad import render
    from copper_kicad.mcp.registry import Image

    pcb = _TMP / "board.kicad_pcb"
    pcb.write_text('(kicad_pcb (version 20260206) (generator "pcbnew"))', encoding="utf-8")
    calls = []

    def fake_layers(f, out, layers=None, width=1600, mirror=False, name="pcb", **kw):
        calls.append({"layers": layers, "mirror": mirror, "name": name, "width": width})
        return Image(path=str(out / f"{name}.png"))

    def run_render(*argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            args = cli.build_parser().parse_args(["render", str(pcb), *argv])
            rc = args.fn(args)
        return rc, out.getvalue(), err.getvalue()

    with mock.patch.object(render, "pcb_layers", side_effect=fake_layers):
        rc, out, _ = run_render("--view", "bottom")
        assert rc == 0 and calls[-1] == {
            "layers": ["B.Cu", "B.SilkS", "B.Mask", "Edge.Cuts"],
            "mirror": True, "name": "board-pcb-bottom", "width": 1600,
        }, (rc, calls)
        rc, out, _ = run_render("--view", "bottom", "--layers", "B.Cu,Edge.Cuts")
        assert rc == 0 and calls[-1]["layers"] == ["B.Cu", "Edge.Cuts"] and calls[-1]["mirror"] is True, calls
        rc, out, _ = run_render()
        assert rc == 0 and calls[-1]["mirror"] is False and calls[-1]["name"] == "board-pcb", calls
        rc, out, _ = run_render("--view", "top")
        assert rc == 0 and calls[-1]["mirror"] is False and calls[-1]["name"] == "board-pcb", calls
        for v in ("front", "iso_bottom"):
            rc, out, _ = run_render("--view", v)
            assert rc == 2 and f"--view {v} needs --3d" in out, (v, rc, out)


def test_tool_sets_default_call_budget():
    from unittest import mock
    from copper_kicad.mcp import registry

    seen = []

    def fake_call(name, params, progress):
        seen.append(os.environ.get("COPPER_CALL_BUDGET_S"))
        return {"structuredContent": {"ok": True}, "isError": False}

    with mock.patch.object(registry, "call_tool", side_effect=fake_call):
        old = os.environ.pop("COPPER_CALL_BUDGET_S", None)
        try:
            rc, _, _ = run("project_summary")
            assert rc == 0 and seen[-1] == "100", seen
            os.environ["COPPER_CALL_BUDGET_S"] = "25"
            rc, _, _ = run("project_summary")
            assert rc == 0 and seen[-1] == "25", seen
        finally:
            os.environ.pop("COPPER_CALL_BUDGET_S", None)
            if old is not None:
                os.environ["COPPER_CALL_BUDGET_S"] = old


def test_setup_demo_skips_freerouting():
    from types import SimpleNamespace
    from unittest import mock
    from copper_kicad.install import clients, demo, doctor, freerouting, linkcli
    from copper_kicad.kicad import env

    def run_setup(*argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            args = cli.build_parser().parse_args(["setup", *argv])
            rc = args.fn(args)
        return rc, out.getvalue()

    fake_k = SimpleNamespace(full_version="10.0.9", version="10.0.9", root=Path("/fake"))
    asked = []
    installed = []

    def fake_ask(self, prompt, default=True, assume=None):
        if "Freerouting" in prompt:
            asked.append(prompt)
        return False

    def fake_install(**kw):
        installed.append(True)
        raise RuntimeError("boom")

    with mock.patch.object(env, "kicad", return_value=fake_k), \
         mock.patch.object(linkcli, "choose_kicad"), \
         mock.patch.object(linkcli, "import_step"), \
         mock.patch.object(doctor, "run", return_value=[]), \
         mock.patch.object(clients, "CLIENTS", []), \
         mock.patch.object(freerouting, "find", return_value={"ok": False}), \
         mock.patch.object(freerouting, "install", side_effect=fake_install), \
         mock.patch.object(cli.UI, "ask", fake_ask), \
         mock.patch("copper_kicad.link.github.status", return_value={"linked": True, "detail": "ok"}), \
         mock.patch("copper_kicad.install.clients.entries", return_value=[]):
        with mock.patch.object(demo, "active", return_value=_TMP / "demo"):
            rc, out = run_setup("--tty", "--no-doctor")
            assert rc == 0 and "Freerouting skipped (demo mode)" in out and not asked and not installed, out
            rc, out = run_setup("--tty", "--freerouting", "--no-doctor")
            assert rc == 0 and "Freerouting skipped (demo mode)" in out and not installed, out
        with mock.patch.object(demo, "active", return_value=None):
            rc, out = run_setup("--tty", "--freerouting", "--no-doctor")
            assert rc == 0 and "download failed: boom" in out and installed, out


def test_uninstall_dry_run_previews_redundant_backups():
    from unittest import mock
    from copper_kicad.install import clients

    root = _TMP / "uninst"
    root.mkdir(parents=True, exist_ok=True)
    cfg_match = root / "match.json"
    cfg_edit = root / "edit.json"
    bak_match = Path(str(cfg_match) + clients.BACKUP_SUFFIX)
    bak_edit = Path(str(cfg_edit) + clients.BACKUP_SUFFIX)
    orig = '{"mcpServers": {"other": {"command": "x"}}}\n'
    with_kc = '{"mcpServers": {"other": {"command": "x"}, "kichow": {"command": "kichow"}}}\n'
    edited = '{"mcpServers": {"other": {"command": "y"}, "kichow": {"command": "kichow"}}}\n'
    cfg_match.write_text(with_kc, encoding="utf-8")
    bak_match.write_text(orig, encoding="utf-8")
    cfg_edit.write_text(edited, encoding="utf-8")
    bak_edit.write_text(orig, encoding="utf-8")

    fake_clients = [
        clients.Client("m", "Match", lambda: True, lambda: [clients.Target(cfg_match, "json", ["mcpServers"])], lambda s: s.entry()),
        clients.Client("e", "Edit", lambda: True, lambda: [clients.Target(cfg_edit, "json", ["mcpServers"])], lambda s: s.entry()),
    ]

    def run_uninst(*argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            args = cli.build_parser().parse_args(["uninstall", *argv])
            rc = args.fn(args)
        return rc, out.getvalue()

    with mock.patch.object(clients, "CLIENTS", fake_clients), \
         mock.patch.object(clients, "copper_home", return_value=root / "home"), \
         mock.patch.object(clients, "_which", return_value=None):
        rc, dry = run_uninst("--dry-run")
        assert rc == 0
        assert f"Would remove redundant backup: {bak_match}." in dry, dry
        assert str(bak_edit) in dry and f"Would remove redundant backup: {bak_edit}." not in dry, dry
        assert bak_match.exists() and bak_edit.exists()
        assert cfg_match.read_text(encoding="utf-8") == with_kc
        rc, real = run_uninst()
        assert rc == 0
        assert not bak_match.exists() and bak_edit.exists(), (real, bak_match.exists(), bak_edit.exists())


if __name__ == "__main__":
    for _n, _f in list(globals().items()):
        if _n.startswith("test_") and callable(_f):
            _f()
            print("PASS", _n)
