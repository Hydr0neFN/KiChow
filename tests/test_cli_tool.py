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


def test_stdin_and_manual():
    rc, out, _ = run("project_summary", "-", stdin=json.dumps({"project": str(_TMP / "nope")}))
    assert rc == 1 and json.loads(out)["error"], out
    rc, out, _ = run("intent", "--help-tool")
    assert rc == 0 and "Serves" in out


if __name__ == "__main__":
    for _n, _f in list(globals().items()):
        if _n.startswith("test_") and callable(_f):
            _f()
            print("PASS", _n)
