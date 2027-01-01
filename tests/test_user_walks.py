"""Regression tests for faults that user walks through the tools found."""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import urllib.request
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
os.environ.setdefault("COPPER_HOME", tempfile.mkdtemp(prefix="copper-test-home-"))

from copper_kicad import localweb, project as P, sexpr
from copper_kicad.focus import canvas as canvas_mod
from copper_kicad.kicad import env
from copper_kicad.mcp.registry import ToolError
from copper_kicad.parts import basic
from copper_kicad.review import common as rev_common, electrical
from copper_kicad.sch import layout as LAY, model, netlist as sch_netlist, ops as O
from copper_kicad.tools import pcb_tools


def _fresh_project(prefix: str = "k4-") -> P.Project:
    d = Path(tempfile.mkdtemp(prefix=prefix))
    name = "proj"
    model.ensure_project_file(d / f"{name}.kicad_pro")
    sch = model.Schematic.new()
    sch.save(d / f"{name}.kicad_sch", canonicalize=True)
    return P.resolve(str(d), activate=False)


def _fresh_board(prefix: str = "k4-pcb-") -> P.Project:
    pr = _fresh_project(prefix)
    # Create minimal empty valid KiCad 10 PCB
    (pr.dir / f"{pr.name}.kicad_pcb").write_text(
        '(kicad_pcb (version 20241229) (generator "pcbnew") (general (thickness 1.6)) '
        '(paper "A4") (layers (0 "F.Cu" signal) (31 "B.Cu" signal) (36 "B.SilkS" user) '
        '(37 "F.SilkS" user) (38 "B.Mask" user) (39 "F.Mask" user) (44 "Edge.Cuts" user)) '
        '(setup (pad_to_mask_clearance 0)) (net 0 ""))\n',
        encoding="utf-8",
    )
    (pr.dir / f"{pr.name}.kicad_dru").write_text("(version 1)\n", encoding="utf-8")
    return P.resolve(str(pr.dir), activate=False)


def _cleanup(pr: P.Project):
    shutil.rmtree(pr.dir, ignore_errors=True)


def _expect_error(fn, code: str, contains: str = ""):
    try:
        fn()
    except ToolError as e:
        assert e.code == code, f"expected {code}, got {e.code}: {e.message}"
        if contains:
            assert contains in e.message, f"expected {contains!r} in {e.message!r}"
        return e
    raise AssertionError(f"expected ToolError({code}) was not raised")


def test_badinput_p1_set_field_and_staged_save():
    pr = _fresh_project("k4-p1-")
    try:
        O.apply_ops(pr, [{"op": "place", "lib_id": "Device:R", "ref": "R1", "value": "10k"}])
        for bad_op in (
            {"op": "set_field", "ref": "R1", "field": 123, "value": "x"},
            {"op": "set_field", "ref": "R1", "field": "", "value": "x"},
            {"op": "set_field", "ref": "R1", "field": "   ", "value": "x"},
            {"op": "set_field", "ref": "R1", "fields": {"": "x"}},
            {"op": "set_field", "ref": "R1", "fields": {123: "x"}},
        ):
            _expect_error(lambda op=bad_op: O.apply_ops(pr, [op]), "BAD_OP", "set_field needs a non-empty string field name")

        orig_bytes = pr.sch.read_bytes()
        fake = subprocess.CompletedProcess(["kicad-cli"], 3, stdout="", stderr="forced reject")
        with mock.patch.object(env, "run", return_value=fake):
            _expect_error(
                lambda: O.apply_ops(pr, [{"op": "set_field", "ref": "R1", "field": "Value", "value": "4k7"}]),
                "KICAD_REJECTED",
            )
        assert pr.sch.read_bytes() == orig_bytes, "schematic bytes changed after KICAD_REJECTED"
        loaded = model.Schematic.load(pr.sch)
        assert loaded.find_ref("R1")[0].value == "10k"
    finally:
        _cleanup(pr)


def test_badinput_p8_ref_validation():
    pr = _fresh_project("k4-p8-")
    try:
        O.apply_ops(pr, [{"op": "place", "lib_id": "Device:R", "ref": "R1", "value": "10k"}])
        for bad_ref in ("", "   ", "R1 R1", "R9)\n(x", 'R"1'):
            _expect_error(
                lambda r=bad_ref: O.apply_ops(pr, [{"op": "set_field", "ref": "R1", "field": "Reference", "value": r}]),
                "BAD_OP", "Use a reference such as R12",
            )
        for bad_ref in ("   ", "R1 R1", "R9)\n(x", 'R"1', 123):
            _expect_error(
                lambda r=bad_ref: O.apply_ops(pr, [{"op": "place", "lib_id": "Device:R", "ref": r, "value": "10k"}]),
                "BAD_OP", "Use a reference such as R12",
            )
        # Preserve auto-ref (omitted, "", R?) and power refs
        res = O.apply_ops(pr, [
            {"op": "place", "lib_id": "Device:R", "id": "a", "value": "1k"},
            {"op": "place", "lib_id": "Device:R", "ref": "", "id": "b", "value": "2k"},
            {"op": "place", "lib_id": "Device:R", "ref": "R?", "id": "c", "value": "3k"},
            {"op": "place", "lib_id": "power:GND", "ref": "#PWR01", "id": "g"},
        ])
        assert res["refs"]["a"] == "R2"
        assert res["refs"]["b"] == "R3"
        assert res["refs"]["c"] == "R4"
        assert res["refs"]["g"] == "#PWR01"
        O.apply_ops(pr, [{"op": "set_field", "ref": "R1", "field": "Reference", "value": "R12"}])
        assert model.Schematic.load(pr.sch).find_ref("R12")
    finally:
        _cleanup(pr)


def test_badinput_n1_staged_rules_on_board_reject():
    pr = _fresh_board("k4-n1-")
    try:
        dru = pr.dir / f"{pr.name}.kicad_dru"
        pro_before = pr.pro.read_bytes()
        dru_before = dru.read_bytes()
        pcb_before = pr.pcb.read_bytes()
        with mock.patch.object(pcb_tools.board, "run_ops", side_effect=ToolError("forced reject", code="WORKER_ERROR")):
            _expect_error(
                lambda: pcb_tools.pcb_setup(project=str(pr.dir), width=40, height=30,
                                            rules="jlc", default_track=0.33, render=False),
                "WORKER_ERROR",
            )
        assert pr.pro.read_bytes() == pro_before, ".kicad_pro changed on failed board op"
        assert dru.read_bytes() == dru_before, ".kicad_dru changed on failed board op"
        assert pr.pcb.read_bytes() == pcb_before, ".kicad_pcb changed on failed board op"

        pcb_tools.pcb_setup(project=str(pr.dir), width=40, height=30, rules="jlc", default_track=0.33, render=False)
        pro_data = json.loads(pr.pro.read_text(encoding="utf-8"))
        dcl = next(c for c in pro_data["net_settings"]["classes"] if c["name"] == "Default")
        assert abs(dcl["track_width"] - 0.33) < 1e-9
    finally:
        _cleanup(pr)


def test_badinput_p10_outline_bounds():
    pr = _fresh_board("k4-p10-")
    try:
        _expect_error(
            lambda: pcb_tools.pcb_setup(project=str(pr.dir), width=1500, height=1500, render=False),
            "BAD_ARGUMENT", "5 and 1000 mm",
        )
        _expect_error(
            lambda: pcb_tools.pcb_setup(project=str(pr.dir), width=1e6, height=1e6, render=False),
            "BAD_ARGUMENT", "coordinate range",
        )
        _expect_error(
            lambda: pcb_tools.pcb_setup(project=str(pr.dir), polygon=[[0, 0], [1e6, 0], [1e6, 1e6]], render=False),
            "BAD_ARGUMENT", "coordinate range",
        )
        _expect_error(
            lambda: pcb_tools.pcb_setup(project=str(pr.dir), polygon=[[0, 0], [float("nan"), 0], [10, 10]], render=False),
            "BAD_ARGUMENT", "finite",
        )
        res = pcb_tools.pcb_setup(project=str(pr.dir), width=40, height=30, render=False)
        assert res.data["outline"]["width"] == 40
    finally:
        _cleanup(pr)


def test_drawsim_n1_dnp_mark_and_custom_field():
    nl_text = """
(export (version "E")
  (components
    (comp (ref "R1") (value "10k") (footprint "Resistor_SMD:R_0603_1608Metric")
      (libsource (lib "Device") (part "R"))
      (property (name "dnp")))
    (comp (ref "R2") (value "10k") (footprint "Resistor_SMD:R_0603_1608Metric")
      (libsource (lib "Device") (part "R"))
      (property (name "dnp") (value "false")))
    (comp (ref "U1") (value "AMS1117-3.3") (footprint "Package_TO_SOT_SMD:SOT-223-3_TabPin2")
      (libsource (lib "Regulator_Linear") (part "AMS1117-3.3"))
      (property (name "dnp") (value "false")))
  )
  (nets
    (net (code "1") (name "VOUT") (node (ref "U1") (pin "2") (pinfunction "VO") (pintype "power_out")))
  )
)
"""
    nl1 = sch_netlist.parse_netlist(sexpr.loads(nl_text))
    assert nl1["components"]["R1"].get("dnp") is True
    assert not nl1["components"]["R2"].get("dnp")
    assert nl1["components"]["R2"]["fields"]["dnp"] == "false"
    assert not nl1["components"]["U1"].get("dnp")

    nl2 = rev_common.parse_netlist_text(nl_text)
    assert nl2["components"]["R1"]["dnp"] is True
    assert nl2["components"]["R2"]["dnp"] is False
    assert nl2["components"]["U1"]["dnp"] is False

    # Review must not skip fitted U1 with custom dnp="false"
    from copper_kicad.review.design_review import _Model
    m = _Model(nl2)
    rails = electrical.rails(m)
    assert "VOUT" in rails, f"fitted regulator with custom dnp='false' was skipped: {rails}"

    pr = _fresh_project("k4-dnp-")
    try:
        O.apply_ops(pr, [{"op": "place", "lib_id": "Device:R", "ref": "R1", "value": "10k"}])
        O.apply_ops(pr, [{"op": "set_field", "ref": "R1", "field": "dnp", "value": "yes"}])
        si = model.Schematic.load(pr.sch).find_ref("R1")[0]
        assert si.dnp is True
        assert si.field_node("dnp") is None
        O.apply_ops(pr, [{"op": "set_field", "ref": "R1", "field": "dnp", "value": "no"}])
        si = model.Schematic.load(pr.sch).find_ref("R1")[0]
        assert si.dnp is False
        assert si.field_node("dnp") is None
        _expect_error(
            lambda: O.apply_ops(pr, [{"op": "set_field", "ref": "R1", "field": "dnp", "value": "maybe"}]),
            "BAD_OP", "yes or no",
        )
    finally:
        _cleanup(pr)


def test_netlist_p2_swap_pin_name_warning():
    pr = _fresh_project("k4-p2-")
    try:
        O.apply_ops(pr, [
            {"op": "place", "lib_id": "Transistor_BJT:BC547", "ref": "Q1"},
            {"op": "connect", "pin": "Q1.1", "net": "NC_C"},
            {"op": "connect", "pin": "Q1.2", "net": "NC_B"},
            {"op": "connect", "pin": "Q1.3", "net": "NC_E"},
        ])
        r = O.apply_ops(pr, [{"op": "swap", "ref": "Q1", "lib_id": "Transistor_BJT:2N3904"}])
        ws = [w for w in r["warnings"] if "stays on the same net" in w]
        assert any(w.startswith("Q1.1 was 'C', is now 'E'") for w in ws), ws
        assert any(w.startswith("Q1.3 was 'E', is now 'C'") for w in ws), ws
        assert not any(w.startswith("Q1.2 ") for w in ws), ws

        O.apply_ops(pr, [
            {"op": "place", "lib_id": "Device:R", "ref": "R1", "value": "10k"},
            {"op": "connect", "pin": "R1.1", "net": "A"},
            {"op": "connect", "pin": "R1.2", "net": "B"},
        ])
        r2 = O.apply_ops(pr, [{"op": "swap", "ref": "R1", "lib_id": "Device:R_Small"}])
        assert not [w for w in r2["warnings"] if "stays on the same net" in w], r2["warnings"]
    finally:
        _cleanup(pr)


def test_netlist_p3_n1_expect_already_on_and_rename():
    pr = _fresh_project("k4-p3n1-")
    try:
        O.apply_ops(pr, [
            {"op": "place", "lib_id": "Device:R", "ref": "R1", "value": "10k"},
            {"op": "connect", "pin": "R1.1", "net": "SIG"},
        ])
        r = O.apply_ops(pr, [{"op": "connect", "pin": "R1.1", "net": "SIG"}])
        assert r["expect"] and r["expect"][0]["net"] == "SIG" and ("R1", "1") in r["expect"][0]["pins"], r["expect"]

        O.apply_ops(pr, [{"op": "place", "lib_id": "Device:R", "ref": "R2", "value": "10k"}])
        r2 = O.apply_ops(pr, [
            {"op": "connect", "pins": ["R1.2", "R2.1"], "net": "AAA"},
            {"op": "rename_net", "from": "AAA", "to": "BBB"},
        ])
        assert r2["expect"] and all(e["net"] == "BBB" for e in r2["expect"]), r2["expect"]
        nl = sch_netlist.export_netlist(pr)
        pn = sch_netlist.pin_nets(nl)
        assert pn.get(("R1", "2")) == "/BBB" and pn.get(("R2", "1")) == "/BBB", pn
    finally:
        _cleanup(pr)


def test_netlist_p4_n2_case_rename_and_fp_filters():
    pr = _fresh_project("k4-p4n2-")
    try:
        O.apply_ops(pr, [
            {"op": "place", "lib_id": "Device:R", "ref": "R1", "value": "10k"},
            {"op": "connect", "pin": "R1.1", "net": "DRV_IN"},
            {"op": "connect", "pin": "R1.2", "net": "A0"},
            {"op": "place", "lib_id": "Device:R", "ref": "R2", "value": "10k"},
            {"op": "connect", "pin": "R2.1", "net": "B0"},
        ])
        O.apply_ops(pr, [{"op": "rename_net", "from": "DRV_IN", "to": "drv_in"}])
        pn = sch_netlist.pin_nets(sch_netlist.export_netlist(pr))
        assert pn[("R1", "1")] == "/drv_in", pn
        _expect_error(
            lambda: O.apply_ops(pr, [{"op": "rename_net", "from": "B0", "to": "a0"}]),
            "NET_NAME_CASE",
        )

        # N2: 2N3904 (TO-92) with SOT-23 warns on place, set_field, swap
        r_pl = O.apply_ops(pr, [
            {"op": "place", "lib_id": "Transistor_BJT:2N3904", "ref": "Q1", "footprint": "Package_TO_SOT_SMD:SOT-23"},
        ])
        assert any("fp_filters" in w for w in r_pl["warnings"]), r_pl["warnings"]
        r_sf = O.apply_ops(pr, [
            {"op": "set_field", "ref": "Q1", "field": "Footprint", "value": "Package_TO_SOT_SMD:SOT-23"},
        ])
        assert any("fp_filters" in w for w in r_sf["warnings"]), r_sf["warnings"]
        r_sw = O.apply_ops(pr, [
            {"op": "swap", "ref": "Q1", "footprint": "Package_TO_SOT_SMD:SOT-23"},
        ])
        assert any("fp_filters" in w for w in r_sw["warnings"]), r_sw["warnings"]
    finally:
        _cleanup(pr)


def test_netlist_p5_shared_sheet_warning():
    pr = _fresh_project("k4-p5-")
    try:
        child = model.Schematic.new()
        child.save(pr.dir / "child.kicad_sch", canonicalize=False)
        child_pr_sch = pr.dir / "child.kicad_sch"
        # Build a root schematic referencing child.kicad_sch twice
        root = model.Schematic.load(pr.sch)
        root_uuid = root.uuid
        s1_uuid = "11111111-1111-4111-8111-111111111111"
        s2_uuid = "22222222-2222-4222-8222-222222222222"
        for name, uid, x in (("CH1", s1_uuid, 40), ("CH2", s2_uuid, 90)):
            root.tree.append(sexpr.loads(f'''
(sheet (at {x} 40) (size 30 20)
  (fields_autoplaced yes)
  (stroke (width 0.1524) (type solid))
  (fill (color 0 0 0 0.0))
  (uuid "{uid}")
  (property "Sheetname" "{name}" (at {x} 39 0) (effects (font (size 1.27 1.27)) (justify left bottom)))
  (property "Sheetfile" "child.kicad_sch" (at {x} 62 0) (effects (font (size 1.27 1.27)) (justify left top)))
  (instances (project "{pr.name}" (path "/{root_uuid}" (page "2"))))
)'''))
        root.save(pr.sch, canonicalize=False)
        O.apply_ops(pr, [{"op": "place", "lib_id": "Device:R", "ref": "R1", "value": "10k"}], sheet="child.kicad_sch")
        r = O.apply_ops(pr, [{"op": "set_field", "ref": "R1", "field": "Value", "value": "22k"}], sheet="child.kicad_sch")
        assert any("2 sheet instances" in w and "applies to all of them" in w for w in r["warnings"]), r["warnings"]
        assert not any("editing sheet instance" in c for c in r["changed"]), r["changed"]
        assert child_pr_sch.exists()
    finally:
        _cleanup(pr)


def test_parts_p3_no_fake_resistor_or_valueless_pick():
    assert O._generic_from_spec("AMS1117-3.3 0402") is None
    assert O._generic_from_spec("resistor 0603") is None
    fb_r = O._generic_from_spec("10k 0603")
    assert fb_r and fb_r["lib_id"] == "Device:R" and fb_r["value"] == "10k", fb_r
    fb_r2 = O._generic_from_spec("470R 0402")
    assert fb_r2 and fb_r2["lib_id"] == "Device:R" and fb_r2["value"] == "470R", fb_r2
    assert basic.pick("resistor 0603", live=False) is None
    p = basic.pick("10k 0603", live=False)
    assert p and p["lcsc"] == "C25804", p


def test_kichow_m1_no_getfqdn():
    class Handler(localweb.GatedHandler):
        def route_get(self, path, qs):
            self.send_body(200, b"ok", "text/plain")

    pr = _fresh_project("k4-m1-")
    try:
        with mock.patch.object(socket, "getfqdn", side_effect=RuntimeError("DNS blocked")):
            httpd, tok = localweb.make_server(Handler, port=0)
            t = threading.Thread(target=httpd.serve_forever, daemon=True)
            t.start()
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{httpd.server_address[1]}/?t={tok}", timeout=5) as resp:
                    assert resp.read() == b"ok"
            finally:
                httpd.shutdown()
                httpd.server_close()

            c = canvas_mod.Canvas(pr, port=0)
            c.thread = threading.Thread(target=c.httpd.serve_forever, daemon=True)
            c.thread.start()
            try:
                with urllib.request.urlopen(c.url, timeout=5) as resp:
                    assert resp.status == 200 and b"<html" in resp.read().lower()
            finally:
                c.httpd.shutdown()
                c.httpd.server_close()
    finally:
        _cleanup(pr)


def test_takeover_p6_paper_message_and_inline_once():
    pr = _fresh_project("k4-tk6-")
    try:
        real_arrange = LAY.arrange

        def fake_arrange(sch, items, power_names, existing_net_pins=None, reserved=None):
            res = real_arrange(sch, items, power_names, existing_net_pins, reserved)
            res["__paper__"] = "A3"
            return res

        with mock.patch.object(LAY, "arrange", side_effect=fake_arrange):
            r = O.apply_ops(pr, [
                {"op": "place", "lib_id": "Device:R", "id": "r", "value": "330R"},
                {"op": "place", "lib_id": "Device:LED", "id": "d", "value": "LED"},
                {"op": "connect", "pins": ["r.2", "d.A"], "net": "LED_A"},
            ])
        assert any("Page A4 → A3: automatic placement did not fit within the A4 margins." in c for c in r["changed"]), r["changed"]
        assert not any("already wired" in c for c in r["changed"]), r["changed"]
        wired = [c for c in r["changed"] if "wired" in c]
        assert len(wired) <= 1, r["changed"]
        nl = sch_netlist.export_netlist(pr)
        pn = sch_netlist.pin_nets(nl)
        r_ref, d_ref = r["refs"]["r"], r["refs"]["d"]
        assert pn.get((r_ref, "2")) == pn.get((d_ref, "2")), pn
    finally:
        _cleanup(pr)


if __name__ == "__main__":
    passed = failed = 0
    for name, fn in sorted((k, v) for k, v in dict(globals()).items() if k.startswith("test_") and callable(v)):
        try:
            fn()
            passed += 1
            print(f"PASS {name}")
        except Exception as e:  # noqa: BLE001
            failed += 1
            import traceback
            print(f"FAIL {name}: {type(e).__name__}: {e}")
            traceback.print_exc(limit=4)
    print(f"\n{passed} passed, {failed} failed")
    sys.exit(1 if failed else 0)
