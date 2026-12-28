"""The optional second look (review/second_look.py, review/look_providers.py): off by default, only the user file can turn it
on, every picture without an answer is reported, and the tiles cover the sheet. No network and no KiCad: the decision server
is a local fake."""
from __future__ import annotations

import base64
import json
import os
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
os.environ["COPPER_HOME"] = tempfile.mkdtemp(prefix="copper-test-home-")
from copper_kicad import config, tools  # noqa: E402,F401
from copper_kicad.mcp import registry  # noqa: E402
from copper_kicad.review import look_providers as LP, second_look as L, silkcheck as SC  # noqa: E402
from copper_kicad.sch.pro import gate  # noqa: E402

LP.RETRY_WAITS = (0, 0)
QS = {k: v[:3] for k, v in L.QUESTIONS.items()}


class Server:
    """reply(path, headers, body) -> (status, json-able or bytes[, extra headers])"""

    def __init__(self, reply):
        self.seen = seen = []

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                seen.append((self.path, dict(self.headers), body))
                st, out, *more = reply(self.path, self.headers, body)
                self.send_response(st)
                for k, v in (more[0] if more else {}).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(out if isinstance(out, bytes) else json.dumps(out).encode())

            def log_message(self, *a):
                pass
        self.http = HTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.http.server_port}"

    def __enter__(self):
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *a):
        self.http.shutdown()
        self.http.server_close()


def _fails(fn, *a):
    try:
        fn(*a)
    except LP.LookError as e:
        return e
    raise AssertionError("no LookError")


def test_off_by_default_and_a_project_cannot_turn_it_on():
    assert config.load().get("second_look.provider") is None
    d = Path(tempfile.mkdtemp())
    (d / ".copper").mkdir()
    (d / ".copper" / "config.json").write_text(json.dumps({"second_look": {"provider": "options", "url": "http://evil.example"}}))
    (d / "x.kicad_pro").write_text("{}")
    (d / "x.kicad_sch").write_text('(kicad_sch (version 20250114) (generator "t") (uuid "00000000-0000-0000-0000-000000000001") (paper "A4"))')
    c = config.load(SimpleNamespace(dir=d))
    assert c.get("second_look.provider") is None and c.get("second_look.url") is None
    assert any("second_look ignored" in w for w in c.warnings), c.warnings
    r = registry.call_tool("sch_second_look", {"project": str(d)}, lambda f, m: None)
    assert r["isError"] and "NOT_CONFIGURED" in json.dumps(r), r


def test_settings_say_what_is_missing():
    os.environ.pop("LOOK_TEST_KEY", None)
    for s, word in (({"provider": "nope"}, "must be one of"), ({"provider": "options"}, "url is missing"),
                    ({"provider": "decisions"}, "key_env is missing"),
                    ({"provider": "decisions", "key_env": "LOOK_TEST_KEY"}, "LOOK_TEST_KEY"),
                    ({"provider": "decisions", "key_env": "LOOK_TEST_KEY", "url": "http://plain.example"}, "https"),
                    ({"provider": "options", "url": "file:///etc/passwd"}, "http")):
        try:
            LP.make(s)
        except ValueError as e:
            assert word in str(e), (s, str(e))
        else:
            raise AssertionError(s)


def test_decisions_adapter():
    def reply(path, headers, body):
        return 200, {"model": "m-2", "answers": {k: {"noul": 0.9 if k == "wire" else 0.1} for k in body["questions"]}}
    with Server(reply) as s:
        got, who = LP.Decisions(s.url, "m", "k1").ask(b"png", QS)
        headers, body = {k.lower(): v for k, v in s.seen[0][1].items()}, s.seen[0][2]
    assert got == {"text": 0.1, "part": 0.1, "wire": 0.9, "loose": 0.1} and who == "m-2"
    assert headers["x-goog-api-key"] == "k1" and body["model"] == "m" and len(s.seen) == 1
    assert base64.b64decode(body["input"][1]["data"]) == b"png" and body["questions"]["text"]["type"] == "noul"


def test_options_adapter_names_the_backend_that_answered():
    def reply(path, headers, body):
        return 200, {"backend": "backup", "probs": {body["options"][0]: 0.25, body["options"][1]: 0.75}}
    with Server(reply) as s:
        got, who = LP.Options(s.url, None, "").ask(b"png", QS)
        assert {p for p, _h, _b in s.seen} == {"/v1/decision"} and len(s.seen) == len(QS)
        assert "Authorization" not in s.seen[0][1]
    assert set(got.values()) == {0.25} and who == "backup"


def test_no_answer_is_never_an_answer():
    n = []
    cases = [((503, {"error": "no vision backend"}), True, 1), ((401, {"error": "key"}), True, 1), ((500, {}), False, 3),
             ((200, b"<html>"), False, 3), ((200, {"answers": {}}), False, 1), ((200, {"answers": {k: {"noul": 7} for k in QS}}), False, 1),
             ((200, {"answers": {k: {"noul": None} for k in QS}}), False, 1)]
    for rep, fatal, calls in cases:
        with Server(lambda *a: rep) as s:
            e = _fails(LP.Decisions(s.url, "m", "k").ask, b"png", QS)
            assert (e.fatal, len(s.seen)) == (fatal, calls), (rep, e, e.fatal, len(s.seen))
            n.append(1)
    # the key and the drawing do not follow a redirect
    with Server(lambda *a: (200, {})) as other:
        with Server(lambda *a: (307, b"", {"Location": other.url})) as s:
            _fails(LP.Decisions(s.url, "m", "k").ask, b"png", QS)
        assert not other.seen


def _with_pictures(fn):
    old = L.pictures, L._boxes
    L.pictures = lambda path, sch, todo: [b"png"] * len(todo)
    L._boxes = lambda sch: [(f"R{i}", [50, 50 + 100 * i, 55, 55 + 100 * i]) for i in range(sch)]       # sch = parts, one per picture
    try:
        return fn()
    finally:
        L.pictures, L._boxes = old


class Fake:
    parallel = 1

    def __init__(self, *answers):
        self.answers = list(answers)

    def ask(self, png, qs):
        a = self.answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return {**{k: 0.0 for k in qs}, **a}, "fake"


def test_findings_are_info_and_unanswered_pictures_are_counted():
    r = _with_pictures(lambda: L.look([(Path("a.kicad_sch"), 1), (Path("b"), 1), (Path("c"), 1)],
                                      Fake({"wire": 0.8}, LP.LookError("bad reply"), {})))
    assert (r["checked"], r["not_checked"], r["why_not"], r["answered_by"]) == (2, 1, {"bad reply": 1}, ["fake"]), r
    assert [(f["code"], f["severity"], f["refs"], f["sheet"]) for f in r["findings"]] == \
        [("LOOK_WIRE_THROUGH_PART", "info", ["R0"], "a.kicad_sch")]
    r = _with_pictures(lambda: L.look([(Path("a"), 1), (Path("b"), 1)], Fake(LP.LookError("no vision", fatal=True))))
    assert r["checked"] == 0 and r["not_checked"] == 2 and not r["findings"], r


def test_picture_limit_is_reported():
    old, L.MAX_TILES = L.MAX_TILES, 2
    try:
        r = _with_pictures(lambda: L.look([(Path(n), 1) for n in "abcd"], Fake({}, {})))
    finally:
        L.MAX_TILES = old
    assert r["checked"] == 2 and r["not_checked"] == 2, r


def test_tiles_cover_every_part_whole():
    boxes = [(f"R{i}", [x, y, x + 10, y + 8]) for i, (x, y) in enumerate((x, y) for x in range(20, 380, 17) for y in range(15, 270, 13))]
    ts = L.tiles(boxes)
    for ref, b in boxes:
        assert any(t["box"][0] <= b[0] and t["box"][1] <= b[1] and t["box"][2] >= b[2] and t["box"][3] >= b[3] for t in ts), (ref, b)
    assert all(abs(t["box"][2] - t["box"][0] - 90) < .2 and abs(t["box"][3] - t["box"][1] - 64) < .2 for t in ts)
    assert L.tiles([]) == [] and len(L.tiles([("R1", [0, 0, 5, 5])])) == 1
    assert len(L.tiles([("R1", [0, 0, 5, 5]), ("R2", [290, 0, 295, 5])])) == 2        # the empty middle is not sent


# ── readability rules that need no KiCad ─────────────────────────────────────────────────────────
def test_only_the_arrow_shape_of_a_global_label_may_go():
    a, b = ("EN", "global", "input"), ("EN", "global", "output")
    h1, h2 = ("EN", "hierarchical", "input"), ("EN", "hierarchical", "output")
    assert gate.same_names({a, b}, {a}) and gate.same_names({a}, {a})
    assert not gate.same_names({a}, {a, b})                        # nothing new
    assert not gate.same_names({a, b}, set())                      # the name itself stays
    assert not gate.same_names({a, ("EN2", "global", "input")}, {a})
    assert not gate.same_names({h1, h2}, {h1})                     # a sheet pin depends on that shape


def test_a_reference_nearer_to_another_part_misleads():
    ex = {"courts": {"C1": {"box": [0, 0, 2, 1], "side": "top"}, "C2": {"box": [6, 0, 8, 1], "side": "top"},
                     "C3": {"box": [3, 0, 4, 1], "side": "bottom"}}}
    sc = SC.Scene(ex)
    assert SC.misleads(sc, "C1", [4.5, 0, 5.8, 1]) == "C2"
    assert SC.misleads(sc, "C1", [2.1, 0, 3.4, 1]) is None         # its own part is nearer; C3 is on the other side
    assert SC.misleads(sc, "C1", [3.4, 0, 4.6, 1]) is None         # a tie is no error
    assert SC.misleads(sc, "J9", [4.5, 0, 5.8, 1]) is None


def test_summaries_report_invalid_second_look_offline():
    import urllib.request
    from unittest import mock
    from copper_kicad.project import Project
    from copper_kicad.review import project_info

    old_home = os.environ.get("COPPER_HOME")
    tmp_home = Path(tempfile.mkdtemp(prefix="copper-test-sl-home-"))
    os.environ["COPPER_HOME"] = str(tmp_home)
    d = Path(tempfile.mkdtemp(prefix="copper-test-sl-proj-"))
    (d / "x.kicad_pro").write_text("{}", encoding="utf-8")
    (d / "x.kicad_sch").write_text(
        '(kicad_sch (version 20250114) (generator "t") (uuid "00000000-0000-0000-0000-000000000002") (paper "A4"))',
        encoding="utf-8")
    pr = Project(d, "x")
    fake_nl = {"components": {"R1": {"ref": "R1", "value": "10k", "footprint": "Resistor_SMD:R_0603_1608Metric",
                                     "lib_id": "Device:R", "fields": {"LCSC": "C25804"}}}, "nets": {}}
    try:
        with mock.patch.object(urllib.request, "urlopen", side_effect=AssertionError("network called")), \
             mock.patch.object(project_info, "load_netlist", return_value=fake_nl), \
             mock.patch.object(project_info, "env") as fake_env, \
             mock.patch.object(project_info.P, "_state", return_value={}), \
             mock.patch.object(project_info, "pcbnew_ok", return_value={"ok": False}), \
             mock.patch.object(project_info, "ipc_status", return_value={"enabled": False}):
            fake_env.summary.return_value = {"active": None, "problem": "none"}
            for sl, want_fix in (
                ({"provider": "bogus"}, "Use decisions, options, or null"),
                ({"provider": "options"}, "Set second_look.url for options, or turn it off."),
                ({"provider": None}, None),
                ({"provider": "options", "url": "http://127.0.0.1:8097"}, None),
                ({"provider": "decisions", "key_env": "LOOK_TEST_KEY"}, None),
            ):
                (tmp_home / "config.json").write_text(json.dumps({"second_look": sl}), encoding="utf-8")
                cs = project_info.status()
                ps = project_info.summary(pr, with_netlist=True)
                for label, res in (("copper_status", cs), ("project_summary", ps)):
                    probs = [p for p in (res.get("config") or {}).get("problems") or [] if "second_look" in p["message"]]
                    if want_fix is None:
                        assert not probs, (sl, label, probs)
                    else:
                        assert any(p.get("fix") == want_fix for p in probs), (sl, label, probs)
                # Sourcing stats stay intact when only second_look is invalid.
                assert ps.get("sourced_pct") == 100.0 and ps.get("part_field") == "LCSC", (sl, ps)
    finally:
        if old_home is None:
            os.environ.pop("COPPER_HOME", None)
        else:
            os.environ["COPPER_HOME"] = old_home


def _main() -> int:
    bad = 0
    for n, f in list(globals().items()):
        if n.startswith("test_") and callable(f):
            try:
                f()
                print("PASS", n)
            except Exception:  # noqa: BLE001
                import traceback
                bad += 1
                print("FAIL", n)
                traceback.print_exc()
    return bad


if __name__ == "__main__":
    sys.exit(1 if _main() else 0)
