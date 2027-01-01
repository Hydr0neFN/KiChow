"""Regression tests for user test batch k6."""
from __future__ import annotations

import io
import json
import os
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
os.environ["COPPER_HOME"] = tempfile.mkdtemp(prefix="copper-test-k6-home-")

from copper_kicad import project as P
from copper_kicad.mcp import ledger, registry, server as mcp_server
from copper_kicad.mcp.registry import ToolError
from copper_kicad.review import design_review, project_info
from copper_kicad.sch import model, ops as O
from copper_kicad.tools import flow_tools, project_tools, sch_tools


def _fresh_project(prefix: str = "k6-") -> P.Project:
    d = Path(tempfile.mkdtemp(prefix=prefix))
    name = "proj"
    model.ensure_project_file(d / f"{name}.kicad_pro")
    sch = model.Schematic.new()
    sch.save(d / f"{name}.kicad_sch", canonicalize=True)
    return P.resolve(str(d), activate=False)


def _cleanup(pr: P.Project | Path):
    d = pr.dir if isinstance(pr, P.Project) else Path(pr)
    shutil.rmtree(d, ignore_errors=True)


def _expect_error(fn, code: str, contains: str = ""):
    try:
        fn()
    except ToolError as e:
        assert e.code == code, f"expected {code}, got {e.code}: {e.message}"
        if contains:
            assert contains in e.message, f"expected {contains!r} in {e.message!r}"
        return e
    raise AssertionError(f"expected ToolError({code})")


# ── chowdocs P4 ───────────────────────────────────────────────────────────
def test_chowdocs_p4_broken_cli_next_step():
    fix = "Unset COPPER_KICAD_CLI or point it at a working kicad-cli."
    d_broken = {
        "capabilities": {"kicad_cli": False},
        "kicad": {"problem": {"code": "KICAD_CLI_BROKEN", "fix": fix}},
        "active_project": None,
    }
    assert project_info.next_step(d_broken) == fix

    d_missing = {
        "capabilities": {"kicad_cli": False},
        "kicad": {"problem": {"code": "KICAD_NOT_FOUND", "fix": "wrong"}},
        "active_project": None,
    }
    assert "Install KiCad 10" in project_info.next_step(d_missing)

    d_no_fix = {
        "capabilities": {"kicad_cli": False},
        "kicad": {"problem": {"code": "KICAD_CLI_BROKEN"}},
        "active_project": None,
    }
    assert "Install KiCad 10" in project_info.next_step(d_no_fix)


# ── badinput P11 ──────────────────────────────────────────────────────────
def test_badinput_p11_project_create_and_rail_volts():
    tmp = Path(tempfile.mkdtemp(prefix="k6-p11-"))
    try:
        blocker = tmp / "not-a-dir"
        blocker.write_text("file", encoding="utf-8")
        err = _expect_error(
            lambda: project_info.create_project("demo", directory=str(blocker)),
            "BAD_PATH",
            "Cannot create project folder",
        )
        assert str(blocker) in err.message

        pr = _fresh_project("k6-p11-rv-")
        try:
            # Seed a valid saved rail voltage first
            saved = design_review.rail_volts_for(pr, {"+5V": 5.0})
            assert saved == {"+5V": 5.0}
            nl = {"components": {}, "nets": {"+3V3": [], "+5V": []}}
            err2 = _expect_error(
                lambda: design_review.review(pr, netlist=nl, rail_volts={"+3V3": "banana"}),
                "BAD_ARGUMENT",
                "+3V3",
            )
            assert "24" in err2.message or "3V3" in err2.message
            # Saved rails must remain untouched after invalid input
            assert design_review.rail_volts_for(pr) == {"+5V": 5.0}
        finally:
            _cleanup(pr)
    finally:
        _cleanup(tmp)


# ── takeover P3 ───────────────────────────────────────────────────────────
def test_takeover_p3_project_open_blank_path():
    home = Path(tempfile.mkdtemp(prefix="k6-home-"))
    pr = _fresh_project("k6-p3-")
    old_home = os.environ.get("COPPER_HOME")
    os.environ["COPPER_HOME"] = str(home)
    try:
        P.activate(pr)
        active_before = P._state().get("active")
        assert active_before is not None
        for bad in ("", "   ", "\t\n"):
            _expect_error(
                lambda b=bad: project_tools.project_open(b),
                "BAD_ARGUMENT",
                "project_open needs a non-empty path to a KiCad project.",
            )
        assert P._state().get("active") == active_before
    finally:
        if old_home is None:
            os.environ.pop("COPPER_HOME", None)
        else:
            os.environ["COPPER_HOME"] = old_home
        _cleanup(pr)
        _cleanup(home)


# ── kioldver P1 & P4 ──────────────────────────────────────────────────────
def _k7_board_text(extra: str = "") -> str:
    return (
        '(kicad_pcb (version 20221018) (generator pcbnew)\n'
        '  (layers\n'
        '    (0 "F.Cu" signal)\n'
        '    (31 "B.Cu" signal)\n'
        '  )\n'
        '  (net 0 "")\n'
        '  (net 1 "GND")\n'
        '  (footprint "Capacitor_SMD:C_0603" (layer "F.Cu") (tedit 0) (tstamp 1)\n'
        '    (at 10 10)\n'
        '    (fp_text reference "C1" (at 0 -1.5) (layer "F.SilkS") (effects (font (size 1 1))))\n'
        '    (fp_text value "100nF" (at 0 1.5) (layer "F.Fab") (effects (font (size 1 1))))\n'
        '  )\n'
        '  (footprint "Resistor_SMD:R_0603" (layer "F.Cu") (tedit 0) (tstamp 2)\n'
        '    (at 20 10)\n'
        '    (fp_text reference "R1" (at 0 -1.5) (layer "F.SilkS") (effects (font (size 1 1))))\n'
        '    (fp_text value "10k" (at 0 1.5) (layer "F.Fab") (effects (font (size 1 1))))\n'
        '  )\n'
        '  (segment (start 10 10) (end 15 10) (width 0.25) (layer "F.Cu") (net 1) (tstamp 3))\n'
        '  (segment (start 15 10) (end 20 10) (width 0.25) (layer "F.Cu") (net 1) (tstamp 4))\n'
        '  (via (at 15 10) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net 1) (tstamp 5))\n'
        '  (zone (net 1) (net_name "GND") (layer "B.Cu") (tstamp 6)\n'
        '    (polygon (pts (xy 0 0) (xy 30 0) (xy 30 20) (xy 0 20)))\n'
        '  )\n'
        f'{extra}'
        ')\n'
    )


def test_kioldver_p1_and_p4_kicad7_counts_and_diff():
    pr = _fresh_project("k6-k7-")
    try:
        pcb = pr.dir / f"{pr.name}.kicad_pcb"
        pcb.write_text(_k7_board_text(), encoding="utf-8")
        c = project_info.board_counts(pcb.read_text(encoding="utf-8"))
        assert c["footprints_on_board"] == 2, c
        assert c["tracks"] == 2, c
        assert c["vias"] == 1, c
        assert c["zones"] == 1, c

        # Summary next must NOT suggest restarting the board when footprints_on_board > 0
        nxt = project_info._summary_next({
            "project": {"pcb": str(pcb)},
            "components": 2,
            "footprints_on_board": c["footprints_on_board"],
            "last_verify": {},
        })
        assert not any("start the board" in s for s in nxt), nxt

        # P4: checkpoint diff when KiCad 10 writes to a k7 board (tab indent + property "Reference")
        cid = P.checkpoint(pr, "k7-before")
        pcb.write_text(
            '(kicad_pcb (version 20241229) (generator "pcbnew")\n'
            '\t(layers\n'
            '\t\t(0 "F.Cu" signal)\n'
            '\t\t(31 "B.Cu" signal)\n'
            '\t)\n'
            '\t(net 0 "")\n'
            '\t(net 1 "GND")\n'
            '\t(footprint "Capacitor_SMD:C_0603" (layer "F.Cu") (uuid "1")\n'
            '\t\t(at 10 10)\n'
            '\t\t(property "Reference" "C1" (at 0 -1.5) (layer "F.SilkS") (effects (font (size 1 1))))\n'
            '\t\t(property "Value" "100nF" (at 0 1.5) (layer "F.Fab") (effects (font (size 1 1))))\n'
            '\t)\n'
            '\t(footprint "Resistor_SMD:R_0603" (layer "F.Cu") (uuid "2")\n'
            '\t\t(at 20 10)\n'
            '\t\t(property "Reference" "R1" (at 0 -1.5) (layer "F.SilkS") (effects (font (size 1 1))))\n'
            '\t\t(property "Value" "10k" (at 0 1.5) (layer "F.Fab") (effects (font (size 1 1))))\n'
            '\t)\n'
            '\t(segment (start 10 10) (end 15 10) (width 0.25) (layer "F.Cu") (net 1) (uuid "3"))\n'
            '\t(segment (start 15 10) (end 20 10) (width 0.25) (layer "F.Cu") (net 1) (uuid "4"))\n'
            '\t(via (at 15 10) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net 1) (uuid "5"))\n'
            '\t(zone (net 1) (net_name "GND") (layer "B.Cu") (uuid "6")\n'
            '\t\t(polygon (pts (xy 0 0) (xy 30 0) (xy 30 20) (xy 0 20)))\n'
            '\t)\n'
            '\t(gr_text "NOTE" (at 5 5) (layer "F.SilkS") (effects (font (size 1 1))) (uuid "7"))\n'
            ')\n',
            encoding="utf-8",
        )
        diff = project_info.diff_checkpoint(pr, cid)
        mod = [f for f in diff["changed_files"] if f["file"] == pcb.name]
        assert len(mod) == 1, diff
        assert not mod[0].get("footprints_added"), mod[0]
        assert not mod[0].get("footprints_removed"), mod[0]
        assert not mod[0].get("items_delta"), mod[0]
    finally:
        _cleanup(pr)


# ── takeover P5 ───────────────────────────────────────────────────────────
def test_takeover_p5_sourcing_eligible_and_with_part_number():
    pr = _fresh_project("k6-p5-")
    try:
        fake_nl = {
            "components": {
                "R1": {"value": "10k", "footprint": "R_0603", "fields": {"LCSC": "C11111"}, "dnp": False, "exclude_from_bom": False},
                "R2": {"value": "10k", "footprint": "R_0603", "fields": {}, "dnp": False, "exclude_from_bom": False},
                "JP1": {"value": "SolderJumper", "footprint": "SJ", "fields": {"LCSC": "C99999"}, "dnp": False, "exclude_from_bom": True},
                "TP1": {"value": "TestPoint", "footprint": "TP", "fields": {"LCSC": "C88888"}, "dnp": True, "exclude_from_bom": True},
            },
            "nets": {"GND": [{"ref": "R1", "pin": "1"}, {"ref": "R2", "pin": "1"}]},
        }
        with mock.patch.object(project_info, "load_netlist", return_value=fake_nl), \
             mock.patch("copper_kicad.review.design_review._sourcing_context",
                        return_value={"field": "LCSC", "required": True}):
            s = project_info.summary(pr)
        assert s["components"] == 4, s
        assert s["sourcing_eligible_components"] == 2, s
        assert s["sourced_pct"] == 50.0, s
        assert s["missing_part_number"] == ["R2"], s

        with mock.patch.object(sch_tools, "_netlist_safe", return_value=fake_nl):
            res = sch_tools.sch_read(project=str(pr.dir))
        assert "includes DNP and BOM-excluded" in res.data["with_part_number"], res.data
    finally:
        _cleanup(pr)


# ── netlist P1 & kioldver P7 ──────────────────────────────────────────────
def test_netlist_p1_and_kioldver_p7_sch_read():
    pr = _fresh_project("k6-nl-")
    try:
        O.apply_ops(pr, [
            {"op": "place", "lib_id": "Device:R", "value": "10k", "ref": "R1"},
            {"op": "place", "lib_id": "Device:R", "value": "10k", "ref": "R2"},
            {"op": "connect", "pin": "R2.2", "net": "+3V3"},
            {"op": "no_connect", "pin": "R1.1"},
        ])
        # R1.1 is no_connect, R1.2 is unconnected (no net), R2.1 is unconnected, R2.2 is alone on +3V3
        r_nets = sch_tools.sch_read(query="nets", project=str(pr.dir))
        excl = " ".join(r_nets.data.get("excluded") or [])
        assert "on no net or marked no-connect" in excl, excl
        assert "lists only pins without a no-connect flag" in excl, excl

        r_unc = sch_tools.sch_read(query="unconnected", project=str(pr.dir))
        unc_pins = [row["pin"] for row in r_unc.data["unconnected"]]
        alone = r_unc.data["single_pin_nets"]
        assert "R2.2" not in unc_pins, r_unc.data
        assert "R1.1" not in unc_pins, r_unc.data
        assert "R1.2" in unc_pins and "R2.1" in unc_pins, r_unc.data
        assert any(a["pin"] == "R2.2" and a["net"] == "+3V3" and "fix" not in a for a in alone), alone
        assert r_unc.summary == "2 unconnected pin(s), 1 alone on a named net", r_unc.summary
    finally:
        _cleanup(pr)


# ── takeover P8 ───────────────────────────────────────────────────────────
def test_takeover_p8_lock_wording_and_notices():
    pr = _fresh_project("k6-p8-")
    try:
        leaf = pr.dir / "leaf.kicad_sch"
        sub = model.Schematic.new(leaf, pr.name)
        sub.save(leaf, canonicalize=True)
        root_txt = pr.sch.read_text(encoding="utf-8")
        sheet_node = (
            '\t(sheet\n'
            '\t\t(at 50 50)\n'
            '\t\t(size 25.4 15.24)\n'
            '\t\t(fields_autoplaced yes)\n'
            '\t\t(stroke (width 0.1524) (type solid))\n'
            '\t\t(fill (color 0 0 0 0.0))\n'
            '\t\t(uuid "11111111-1111-1111-1111-111111111111")\n'
            '\t\t(property "Sheetname" "leaf" (at 50 49.2 0) (effects (font (size 1.27 1.27)) (justify left bottom)))\n'
            '\t\t(property "Sheetfile" "leaf.kicad_sch" (at 50 65.8 0) (effects (font (size 1.27 1.27)) (justify left top)))\n'
            '\t\t(instances (project "proj" (path "/00000000-0000-0000-0000-000000000000" (page "2"))))\n'
            '\t)\n'
        )
        i = root_txt.rfind(")")
        pr.sch.write_text(root_txt[:i] + sheet_node + root_txt[i:], encoding="utf-8")
        O.apply_ops(pr, [{"op": "place", "lib_id": "Device:R", "value": "10k", "ref": "R1"}], sheet="leaf.kicad_sch")

        # Fresh root lock next to leaf
        lk = pr.dir / f"~{pr.name}.kicad_sch.lck"
        lk.write_text('{"username":"alice","hostname":"WS"}', encoding="utf-8")

        # Refusal names root sheet and leaf
        err = _expect_error(
            lambda: O.apply_ops(pr, [{"op": "set_field", "ref": "R1", "field": "Value", "value": "20k"}],
                                sheet="leaf.kicad_sch", while_open="refuse"),
            "FILE_OPEN_IN_KICAD",
            f"Root sheet {pr.name}.kicad_sch is open in KiCad; it contains leaf.kicad_sch",
        )
        assert "before saving" in err.fix

        # Bypass fresh lock with while_open='revert' produces notice
        r_rev = O.apply_ops(pr, [{"op": "set_field", "ref": "R1", "field": "Value", "value": "20k"}],
                            sheet="leaf.kicad_sch", while_open="revert")
        assert any("Use File ▸ Revert in KiCad before saving" in w for w in r_rev["warnings"]), r_rev["warnings"]

        # Dry run produces NO lock notice
        r_dry = O.apply_ops(pr, [{"op": "set_field", "ref": "R1", "field": "Value", "value": "30k"}],
                            sheet="leaf.kicad_sch", while_open="revert", dry_run=True)
        assert not any("Revert" in w or "Ignored lock" in w for w in r_dry["warnings"]), r_dry["warnings"]

        # Stale lock (> 3 days old) produces ignored-lock notice
        old = time.time() - 4 * 86400
        os.utime(lk, (old, old))
        r_old = O.apply_ops(pr, [{"op": "set_field", "ref": "R1", "field": "Value", "value": "47k"}],
                            sheet="leaf.kicad_sch", while_open="refuse")
        assert any(f"Ignored lock {lk.name} (older than 3 days)." in w for w in r_old["warnings"]), r_old["warnings"]

        # Dry run with stale lock produces NO lock notice
        r_old_dry = O.apply_ops(pr, [{"op": "set_field", "ref": "R1", "field": "Value", "value": "100k"}],
                                sheet="leaf.kicad_sch", while_open="refuse", dry_run=True)
        assert not any("Ignored lock" in w for w in r_old_dry["warnings"]), r_old_dry["warnings"]

        # Leaf tidy with stale lock surfaces notice (via ops.tidy / pro.tool)
        from copper_kicad.sch.pro import tool as SP
        r_tidy_old = SP.tidy(pr, sheet="leaf.kicad_sch", while_open="refuse", force=True)
        assert any(f"Ignored lock {lk.name} (older than 3 days)." in w for w in (r_tidy_old.get("warnings") or [])), r_tidy_old
        r_tidy_dry = SP.tidy(pr, sheet="leaf.kicad_sch", while_open="refuse", dry_run=True, force=True)
        assert not any("Ignored lock" in w for w in (r_tidy_dry.get("warnings") or [])), r_tidy_dry
    finally:
        _cleanup(pr)


# ── ldoagent P7 ───────────────────────────────────────────────────────────
def test_ldoagent_p7_instructions_and_board_build_image():
    stdin = io.StringIO(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}) + "\n")
    stdout = io.StringIO()
    mcp_server.Server(stdin=stdin, stdout=stdout).serve()
    msg = json.loads(stdout.getvalue().splitlines()[0])
    ins = msg["result"]["instructions"]
    assert "A completed board_build attaches a top view by default; pass image='none' to omit it." in ins, ins
    assert "Other previews are on request." in ins, ins

    # Verify board_build respects default image vs image='none'
    pr = _fresh_project("k6-ldo-")
    try:
        O.apply_ops(pr, [{"op": "place", "lib_id": "Device:R", "value": "10k", "ref": "R1", "footprint": "Resistor_SMD:R_0603_1608Metric"}])
        r_def = flow_tools.board_build(project=str(pr.dir), width=30, height=20, steps=["sync", "setup", "place"])
        r_none = flow_tools.board_build(project=str(pr.dir), width=30, height=20, steps=["sync", "setup", "place"], image="none")
        assert len(r_def.images) == 1, r_def
        assert len(r_none.images) == 0, r_none
    finally:
        _cleanup(pr)


# ── badinput P12 ──────────────────────────────────────────────────────────
def test_badinput_p12_broken_stdout_and_stdin_eof():
    tmp = Path(tempfile.mkdtemp(prefix="k6-p12-"))
    try:
        m1, m2 = tmp / "m1", tmp / "m2"
        started = threading.Event()

        def slow_tool(marker, delay):
            started.set()
            time.sleep(delay)
            Path(marker).write_text("done", encoding="utf-8")
            return registry.Result({"ok": True}, summary="ok")

        # Register temporary test tool
        old_tool = registry.TOOLS.get("_k6_slow")
        registry.tool("_k6_slow", "test helper", {"marker": {"type": "string"}, "delay": {"type": "number"}})(slow_tool)
        try:
            # 1. Broken stdout: force flush failure on first send, verify queued call skipped, running finishes, no ledger flush
            class BrokenOut:
                def write(self, s):
                    return len(s)

                def flush(self):
                    raise BrokenPipeError("broken pipe")

            req_in = "\n".join([
                json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}),
                json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                            "params": {"name": "_k6_slow", "arguments": {"marker": str(m1), "delay": 0.15}}}),
                json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                            "params": {"name": "_k6_slow", "arguments": {"marker": str(m2), "delay": 0.05}}}),
            ]) + "\n"
            fake_led = mock.Mock()
            with mock.patch.object(ledger, "current", return_value=fake_led):
                srv = mcp_server.Server(stdin=io.StringIO(req_in), stdout=BrokenOut())
                srv.serve()
            assert not m1.exists() and not m2.exists(), "queued calls must not start once stdout broke"
            assert not fake_led.flush.called, "ledger flush must be suppressed on broken stdout"

            # 1b. Broken stdout mid-call while call #1 is already running: running finishes, queued skipped, no ledger flush
            out_calls = {"n": 0}
            first_sent = threading.Event()

            class BreakAfterFirst:
                def write(self, s):
                    return len(s)

                def flush(self):
                    out_calls["n"] += 1
                    first_sent.set()
                    raise BrokenPipeError("broken mid-call")

            srv2 = mcp_server.Server(stdin=io.StringIO(""), stdout=BreakAfterFirst())
            srv2.pool = __import__("concurrent.futures").futures.ThreadPoolExecutor(max_workers=1)
            f1 = srv2.pool.submit(srv2._call, 1, {"name": "_k6_slow", "arguments": {"marker": str(m1), "delay": 0.1}})
            assert started.wait(timeout=2)
            # Trigger broken stdout while f1 is running, then submit f2
            srv2.send({"jsonrpc": "2.0", "id": 99, "result": {}})
            assert first_sent.is_set() and srv2._closed.is_set()
            f2 = srv2.pool.submit(srv2._call, 2, {"name": "_k6_slow", "arguments": {"marker": str(m2), "delay": 0.05}})
            f1.result(timeout=5)
            f2.result(timeout=5)
            srv2.pool.shutdown(wait=True)
            assert m1.exists(), "already-running tool call must be allowed to finish"
            assert not m2.exists(), "queued tool call after broken stdout must be skipped"

            # 2. Stdin-only EOF: stdout stays open, all queued calls drain and ledger flushes
            m3, m4 = tmp / "m3", tmp / "m4"
            req_eof = "\n".join([
                json.dumps({"jsonrpc": "2.0", "id": 10, "method": "tools/call",
                            "params": {"name": "_k6_slow", "arguments": {"marker": str(m3), "delay": 0.05}}}),
                json.dumps({"jsonrpc": "2.0", "id": 11, "method": "tools/call",
                            "params": {"name": "_k6_slow", "arguments": {"marker": str(m4), "delay": 0.05}}}),
            ]) + "\n"
            buf = io.StringIO()
            fake_led2 = mock.Mock()
            with mock.patch.object(ledger, "current", return_value=fake_led2):
                mcp_server.Server(stdin=io.StringIO(req_eof), stdout=buf).serve()
            lines = [json.loads(x) for x in buf.getvalue().splitlines() if x.strip()]
            assert {x["id"] for x in lines} == {10, 11}, lines
            assert m3.exists() and m4.exists()
            assert fake_led2.flush.called, "ledger flush must run on normal stdin-only EOF"
        finally:
            if old_tool is None:
                registry.TOOLS.pop("_k6_slow", None)
            else:
                registry.TOOLS["_k6_slow"] = old_tool
    finally:
        _cleanup(tmp)


# ── layers4 P1 ────────────────────────────────────────────────────────────
def test_layers4_p1_fanout_uses_netclass_and_reports_reduced():
    from copper_kicad.pcb import worker
    pr = _fresh_project("k6-l4-")
    try:
        # Build a minimal 4-layer board with a Power netclass (0.30 mm trace, 0.80/0.40 mm via)
        pro = json.loads(pr.pro.read_text(encoding="utf-8"))
        pro["net_settings"] = {
            "meta": {"version": 5},
            "classes": [
                {"name": "Default", "clearance": 0.2, "track_width": 0.2, "via_diameter": 0.6, "via_drill": 0.3,
                 "bus_width": 12, "diff_pair_gap": 0.25, "diff_pair_via_gap": 0.25, "diff_pair_width": 0.2,
                 "microvia_diameter": 0.3, "microvia_drill": 0.1, "pcb_color": "rgba(0,0,0,0)", "priority": 2147483647,
                 "schematic_color": "rgba(0,0,0,0)", "wire_width": 6},
                {"name": "Power", "clearance": 0.2, "track_width": 0.3, "via_diameter": 0.8, "via_drill": 0.4,
                 "bus_width": 12, "diff_pair_gap": 0.25, "diff_pair_via_gap": 0.25, "diff_pair_width": 0.2,
                 "microvia_diameter": 0.3, "microvia_drill": 0.1, "pcb_color": "rgba(0,0,0,0)", "priority": 0,
                 "schematic_color": "rgba(0,0,0,0)", "wire_width": 6},
            ],
            "netclass_patterns": [
                {"netclass": "Power", "pattern": "GND"},
                {"netclass": "Power", "pattern": "+3V3"},
            ],
        }
        pr.pro.write_text(json.dumps(pro, indent=2) + "\n", encoding="utf-8")

        pcb = pr.dir / f"{pr.name}.kicad_pcb"
        pcb.write_text(
            '(kicad_pcb (version 20241229) (generator "pcbnew")\n'
            '  (general (thickness 1.6))\n'
            '  (paper "A4")\n'
            '  (layers\n'
            '    (0 "F.Cu" signal)\n'
            '    (1 "In1.Cu" signal)\n'
            '    (2 "In2.Cu" signal)\n'
            '    (31 "B.Cu" signal)\n'
            '    (44 "Edge.Cuts" user)\n'
            '  )\n'
            '  (setup (pad_to_mask_clearance 0))\n'
            '  (net 0 "")\n'
            '  (net 1 "GND")\n'
            '  (net 2 "+3V3")\n'
            '  (gr_rect (start 0 0) (end 40 30) (layer "Edge.Cuts") (stroke (width 0.1) (type solid)) (uuid "e1"))\n'
            '  (footprint "Test:Roomy" (layer "F.Cu") (at 15 15) (uuid "f1")\n'
            '    (property "Reference" "C1" (at 0 -2) (layer "F.SilkS") (uuid "p1") (effects (font (size 1 1))))\n'
            '    (pad "1" smd rect (at 0 0) (size 1.0 1.0) (layers "F.Cu" "F.Paste" "F.Mask") (net 1 "GND") (uuid "a1"))\n'
            '  )\n'
            '  (footprint "Test:Narrow" (layer "F.Cu") (at 30 15) (uuid "f2")\n'
            '    (property "Reference" "U1" (at 0 -2) (layer "F.SilkS") (uuid "p2") (effects (font (size 1 1))))\n'
            '    (pad "1" smd rect (at 0 0) (size 0.25 0.9) (layers "F.Cu" "F.Paste" "F.Mask") (net 2 "+3V3") (uuid "a2"))\n'
            '  )\n'
            '  (zone (net 1) (net_name "GND") (layer "In1.Cu") (uuid "z1")\n'
            '    (polygon (pts (xy 1 1) (xy 39 1) (xy 39 29) (xy 1 29)))\n'
            '  )\n'
            '  (zone (net 2) (net_name "+3V3") (layer "In2.Cu") (uuid "z2")\n'
            '    (polygon (pts (xy 1 1) (xy 39 1) (xy 39 29) (xy 1 29)))\n'
            '  )\n'
            ')\n',
            encoding="utf-8",
        )
        r = worker.run("board", {"pcb": str(pcb), "ops": [{"op": "fanout", "planes": True}], "save": True})
        fo = r["results"][0]
        assert fo["fanout_vias"] == 2 and not fo["failed"], fo
        assert r["after"]["vias"] == 2, r
        # Read actual track & via dimensions from saved PCB text
        txt = pcb.read_text(encoding="utf-8")
        assert "(width 0.3)" in txt, txt
        assert "(size 0.8)" in txt and "(drill 0.4)" in txt, txt
        # U1.1 is narrow (0.25 mm < 0.30 mm Power width): must be reported in reduced_escapes
        red = fo.get("reduced_escapes") or []
        assert any(x["pad"] == "U1.1" and x["requested"]["width_mm"] == 0.3 and x["actual"]["width_mm"] == 0.25 for x in red), red
        assert not any(x["pad"] == "C1.1" for x in red), red

        # Explicit overrides win over netclass
        pcb2 = pr.dir / f"{pr.name}-ovr.kicad_pcb"
        pcb2.write_text(
            '(kicad_pcb (version 20241229) (generator "pcbnew")\n'
            '  (general (thickness 1.6))\n'
            '  (paper "A4")\n'
            '  (layers (0 "F.Cu" signal) (1 "In1.Cu" signal) (2 "In2.Cu" signal) (31 "B.Cu" signal) (44 "Edge.Cuts" user))\n'
            '  (setup (pad_to_mask_clearance 0))\n'
            '  (net 0 "") (net 1 "GND")\n'
            '  (gr_rect (start 0 0) (end 40 30) (layer "Edge.Cuts") (stroke (width 0.1) (type solid)) (uuid "e1"))\n'
            '  (footprint "Test:Roomy" (layer "F.Cu") (at 15 15) (uuid "f1")\n'
            '    (property "Reference" "C1" (at 0 -2) (layer "F.SilkS") (uuid "p1") (effects (font (size 1 1))))\n'
            '    (pad "1" smd rect (at 0 0) (size 1.0 1.0) (layers "F.Cu" "F.Paste" "F.Mask") (net 1 "GND") (uuid "a1"))\n'
            '  )\n'
            '  (zone (net 1) (net_name "GND") (layer "In1.Cu") (uuid "z1")\n'
            '    (polygon (pts (xy 1 1) (xy 39 1) (xy 39 29) (xy 1 29)))\n'
            '  )\n'
            ')\n',
            encoding="utf-8",
        )
        r2 = worker.run("board", {"pcb": str(pcb2), "ops": [{"op": "fanout", "planes": True, "width": 0.28, "via_size": 0.7, "via_drill": 0.35}], "save": True})
        assert r2["results"][0]["fanout_vias"] == 1 and not r2["results"][0].get("reduced_escapes"), r2
        txt2 = pcb2.read_text(encoding="utf-8")
        assert "(width 0.28)" in txt2 and "(size 0.7)" in txt2 and "(drill 0.35)" in txt2, txt2
    finally:
        _cleanup(pr)


def main():
    tests = [
        test_chowdocs_p4_broken_cli_next_step,
        test_badinput_p11_project_create_and_rail_volts,
        test_takeover_p3_project_open_blank_path,
        test_kioldver_p1_and_p4_kicad7_counts_and_diff,
        test_takeover_p5_sourcing_eligible_and_with_part_number,
        test_netlist_p1_and_kioldver_p7_sch_read,
        test_takeover_p8_lock_wording_and_notices,
        test_ldoagent_p7_instructions_and_board_build_image,
        test_badinput_p12_broken_stdout_and_stdin_eof,
        test_layers4_p1_fanout_uses_netclass_and_reports_reduced,
    ]
    for fn in tests:
        print(f"RUN {fn.__name__}")
        fn()
        print(f"PASS {fn.__name__}")
    print(f"OK ({len(tests)} tests)")


if __name__ == "__main__":
    main()
