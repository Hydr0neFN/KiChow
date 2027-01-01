"""Tests for the measured fab capability check (review/fab_check.py + worker op fab_measure).

Unit tests run without KiCad. The real-board test builds small boards in a temp
folder using KiCad's pcbnew worker (independent of the KiCad demo projects) and
skips cleanly when KiCad is not installed.

    python tests/test_fab_check.py
    python -m pytest tests/test_fab_check.py -q
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

_TMP = Path(tempfile.mkdtemp(prefix="copper-test-fabcheck-"))
os.environ.setdefault("COPPER_HOME", str(_TMP / "home"))
os.environ.setdefault("KICAD_CONFIG_HOME", str(_TMP / "kicad"))
Path(os.environ["COPPER_HOME"]).mkdir(parents=True, exist_ok=True)
Path(os.environ["KICAD_CONFIG_HOME"]).mkdir(parents=True, exist_ok=True)

from copper_kicad import project as P  # noqa: E402
from copper_kicad.mcp.registry import ToolError  # noqa: E402
from copper_kicad.review import fab as FAB  # noqa: E402
from copper_kicad.review import fab_check as FC  # noqa: E402
from copper_kicad.review import fab_profiles as FP  # noqa: E402


def _row(res: dict, rule: str) -> dict:
    for r in res["rows"]:
        if r["rule"] == rule:
            return r
    raise AssertionError(f"missing row {rule!r}; got {[r['rule'] for r in res['rows']]}")


def _stat(worst: float, at: str = "X1", x: float = 1.0, y: float = 2.0, layer: str = "F.Cu") -> dict:
    return {"worst": worst, "items": [{"v": worst, "at": at, "x": x, "y": y, "layer": layer}]}


def _passing_measured(layers: int = 2) -> dict:
    return {
        "board": {"width_mm": 50.0, "height_mm": 40.0, "copper_layers": layers},
        "track_width": _stat(0.25, "SIG"),
        "track_spacing": _stat(0.25, "A - B"),
        "pth_annular_ring": _stat(0.30, "J1.1"),
        "via_hole": _stat(0.30, "GND"),
        "via_diameter": _stat(0.48, "GND"),
        "via_diameter_minus_hole": _stat(0.18, "GND"),
        "via_hole_to_hole": _stat(0.50, "GND - VCC"),
        "pad_hole_to_hole": _stat(1.00, "J1.1 - J1.2"),
        "drill_max": [{"v": 1.2, "at": "J1.1", "x": 10.0, "y": 10.0, "layer": "F.Cu"}],
        "npth_min": _stat(1.00, "H1.1"),
        "plated_slot_width": _stat(0.60, "J2.1"),
        "plated_slot_length_ratio": [{"v": 2.5, "at": "J2.1", "x": 5.0, "y": 5.0, "layer": "F.Cu"}],
        "npth_slot_width": _stat(1.20, "H2.1"),
        "via_hole_to_track": _stat(0.30, "GND - SIG"),
        "pth_to_track": _stat(0.40, "J1.1 - SIG"),
        "npth_to_track": _stat(0.35, "H1.1 - SIG"),
        "pad_to_track": _stat(0.25, "R1.1 - SIG"),
        "copper_to_edge": _stat(0.35, "GND - edge"),
        "smd_pad_gap": _stat(0.25, "R1.1 - R1.2"),
        "smd_pad_min": _stat(0.50, "R1.1"),
        "mask_bridge": _stat(0.25, "R1.1 - R1.2"),
        "silk_line_width": _stat(0.15, "R1", layer="F.SilkS"),
        "silk_text_height": _stat(1.00, "R1", layer="F.SilkS"),
        "silk_to_pad": _stat(0.20, "R1 - R1.1", layer="F.SilkS"),
        "plugged_vias": [{"v": 0.45, "at": "GND", "x": 2.0, "y": 3.0, "layer": "F.Cu"}],
        "same_net_track_space": {"worst": None, "items": []},
        "via_in_pad": [],
    }


def _jlc() -> dict:
    return FP.load("jlcpcb")


def test_profile_without_capabilities_gives_note_and_no_rows():
    prof = FP.load("generic")
    assert "capabilities" not in prof
    res = FC.judge(_passing_measured(), prof)
    assert res["rows"] == []
    assert "capabilities" in res["note"]
    assert res["counts"] == {"fail": 0, "advice": 0, "pass": 0, "skip": 0}
    comp = FC.compact_report(res)
    assert comp["issues"] == [] and comp["passed"] == [] and "note" in comp


def test_all_rules_pass_on_clean_board():
    res = FC.judge(_passing_measured(layers=2), _jlc())
    assert res["counts"]["fail"] == 0, [r for r in res["rows"] if r["status"] == "fail"]
    assert res["counts"]["advice"] == 0, [r for r in res["rows"] if r["status"] == "advice"]
    comp = FC.compact_report(res)
    assert comp["issues"] == []
    assert "pth_annular_ring: 0.3 (0.18)" in comp["passed"]
    assert "track_width: 0.25 (0.1)" in comp["passed"]
    assert "copper_weight: 1 oz (default) (1 oz / 2 oz)" in comp["passed"]


def test_every_rule_fail_and_advice():
    m = _passing_measured(layers=2)
    m["board"]["width_mm"] = 2.0
    m["board"]["height_mm"] = 2.0
    m["track_width"] = _stat(0.08)
    m["track_spacing"] = _stat(0.08)
    m["pth_annular_ring"] = _stat(0.15)
    m["via_hole"] = _stat(0.12)
    m["via_diameter"] = _stat(0.20)
    m["via_diameter_minus_hole"] = _stat(0.08)
    m["via_hole_to_hole"] = _stat(0.15)
    m["pad_hole_to_hole"] = _stat(0.40)
    m["drill_max"] = [{"v": 6.5, "at": "H1", "x": 1.0, "y": 1.0, "layer": "F.Cu"}]
    m["npth_min"] = _stat(0.40)
    m["plated_slot_width"] = _stat(0.40)
    m["plated_slot_length_ratio"] = [{"v": 1.5, "at": "J2.1", "x": 1.0, "y": 1.0, "layer": "F.Cu"}]
    m["npth_slot_width"] = _stat(0.80)
    m["via_hole_to_track"] = _stat(0.15)
    m["pth_to_track"] = _stat(0.20)
    m["npth_to_track"] = _stat(0.15)
    m["pad_to_track"] = _stat(0.08)
    m["copper_to_edge"] = _stat(0.15)
    m["smd_pad_gap"] = _stat(0.10)
    m["smd_pad_min"] = _stat(0.20)
    m["mask_bridge"] = _stat(0.08)
    m["silk_line_width"] = _stat(0.12, layer="F.SilkS")
    m["silk_text_height"] = _stat(0.80, layer="F.SilkS")
    m["silk_to_pad"] = _stat(0.10, layer="F.SilkS")
    m["plugged_vias"] = [{"v": 0.60, "at": "GND", "x": 2.0, "y": 2.0, "layer": "F.Cu"}]
    m["same_net_track_space"] = _stat(0.15, "VCC")
    m["via_in_pad"] = [{"at": "U1.1", "x": 3.0, "y": 4.0, "layer": "F.Cu"}]

    res = FC.judge(m, _jlc())
    expected_fails = [
        "board_size_min", "track_width", "track_spacing", "pth_annular_ring",
        "via_hole", "via_diameter", "via_diameter_minus_hole", "via_hole_to_hole",
        "pad_hole_to_hole", "pad_to_track", "npth_min", "plated_slot_width",
        "plated_slot_length_ratio", "npth_slot_width", "via_hole_to_track",
        "pth_to_track", "npth_to_track", "copper_to_edge", "smd_pad_gap",
        "smd_pad_min", "mask_bridge", "silk_text_height",
        "silk_to_pad",
    ]
    for rule in expected_fails:
        r = _row(res, rule)
        assert r["status"] == "fail", (rule, r)
        assert r.get("fix"), rule
    for rule in ("plugged_vias", "same_net_track_space", "via_in_pad", "copper_weight",
                 "drill_max", "silk_line_width"):  # routed holes and thin silk lines: advice only
        r = _row(res, rule)
        assert r["status"] == "advice", (rule, r)
    assert "tented" in _row(res, "plugged_vias")["fix"].lower()
    assert "filled" in _row(res, "via_in_pad")["fix"].lower()

    # Check recommended-only advice rows (above min, below recommended)
    m2 = _passing_measured(layers=2)
    m2["board"]["width_mm"] = 700.0
    m2["pth_annular_ring"] = _stat(0.20)   # >= 0.18 min, < 0.25 rec
    m2["via_hole"] = _stat(0.17)           # >= 0.15 min, < 0.20 rec
    m2["pth_to_track"] = _stat(0.30)       # >= 0.28 min, < 0.35 rec
    res2 = FC.judge(m2, _jlc())
    assert _row(res2, "board_size_max")["status"] == "fail"
    assert _row(res2, "pth_annular_ring")["status"] == "advice"
    assert _row(res2, "via_hole")["status"] == "advice"
    assert _row(res2, "pth_to_track")["status"] == "advice"


def test_1oz_vs_2oz_and_mask_color():
    m = _passing_measured(layers=2)
    m["track_width"] = _stat(0.12)       # pass 1 oz (0.10), fail 2 oz (0.16)
    m["pth_annular_ring"] = _stat(0.20)  # advice 1 oz (0.18/0.25), fail 2 oz (0.254)
    m["mask_bridge"] = _stat(0.12)       # pass green 1 oz (0.10), fail black/white 1 oz (0.13), fail 2 oz (0.20)

    r1 = FC.judge(m, _jlc(), copper_oz=1.0, copper_oz_source="default", mask_color="green")
    assert _row(r1, "track_width")["status"] == "pass"
    assert _row(r1, "pth_annular_ring")["status"] == "advice"
    assert _row(r1, "mask_bridge")["status"] == "pass"
    cw = _row(r1, "copper_weight")
    assert cw["status"] == "advice"
    assert "track_width" in cw["fix"] and "pth_annular_ring" in cw["fix"] and "mask_bridge" in cw["fix"]

    r1b = FC.judge(m, _jlc(), copper_oz=1.0, copper_oz_source="stackup", mask_color="black")
    assert _row(r1b, "mask_bridge")["status"] == "fail"
    assert _row(r1b, "mask_bridge")["limit"] == 0.13

    r2 = FC.judge(m, _jlc(), copper_oz=2.0, copper_oz_source="stackup", mask_color="green")
    assert _row(r2, "track_width")["status"] == "fail"
    assert _row(r2, "track_width")["limit"] == 0.16
    assert _row(r2, "pth_annular_ring")["status"] == "fail"
    assert _row(r2, "pth_annular_ring")["limit"] == 0.254
    assert _row(r2, "mask_bridge")["status"] == "fail"
    assert _row(r2, "mask_bridge")["limit"] == 0.2
    assert _row(r2, "copper_weight")["status"] == "pass"


def test_2layer_vs_multilayer():
    m = _passing_measured(layers=2)
    m["board"]["width_mm"] = 668.0
    m["board"]["height_mm"] = 598.0
    m["track_width"] = _stat(0.095)
    m["pth_annular_ring"] = _stat(0.16)
    m["plated_slot_width"] = _stat(0.40)

    r2 = FC.judge(m, _jlc())
    assert _row(r2, "board_size_max")["status"] == "pass"
    assert _row(r2, "track_width")["status"] == "fail"
    assert _row(r2, "pth_annular_ring")["status"] == "fail"
    assert _row(r2, "plated_slot_width")["status"] == "fail"

    m4 = dict(m, board={"width_mm": 668.0, "height_mm": 598.0, "copper_layers": 4})
    r4 = FC.judge(m4, _jlc())
    assert _row(r4, "board_size_max")["status"] == "fail"
    assert _row(r4, "board_size_max")["limit"] == "663x593"
    assert _row(r4, "track_width")["status"] == "pass"
    assert _row(r4, "track_width")["limit"] == 0.09
    assert _row(r4, "pth_annular_ring")["status"] == "advice"
    assert _row(r4, "pth_annular_ring")["limit"] == 0.15
    assert _row(r4, "pth_annular_ring")["recommended"] == 0.2
    assert _row(r4, "plated_slot_width")["status"] == "pass"
    assert _row(r4, "plated_slot_width")["limit"] == 0.35


def test_read_stackup_parses_oz_mask_and_layers():
    p = _TMP / "stack.kicad_pcb"
    p.write_text(
        '(kicad_pcb (version 20240108)\n'
        '  (layers (0 "F.Cu" signal) (1 "In1.Cu" signal) (2 "In2.Cu" signal) (31 "B.Cu" signal))\n'
        '  (setup (stackup\n'
        '    (layer "F.Mask" (type "Top Solder Mask") (color "Black") (thickness 0.01))\n'
        '    (layer "F.Cu" (type "copper") (thickness 0.07))\n'
        '    (layer "B.Cu" (type "copper") (thickness 0.035))\n'
        '  ))\n'
        ')\n',
        encoding="utf-8",
    )
    st = FC.read_stackup(p)
    assert st["copper_layers"] == 4
    assert st["copper_oz"] == 2.0
    assert st["copper_oz_source"] == "stackup"
    assert st["mask_color"] == "black"

    p2 = _TMP / "nostack.kicad_pcb"
    p2.write_text('(kicad_pcb (version 20240108) (layers (0 "F.Cu" signal) (31 "B.Cu" signal)))\n', encoding="utf-8")
    st2 = FC.read_stackup(p2)
    assert st2["copper_layers"] == 2
    assert st2["copper_oz"] == 1.0
    assert st2["copper_oz_source"] == "default"
    assert st2["mask_color"] is None


def test_verify_default_does_not_include_fab():
    from copper_kicad.tools import verify_tools as VT
    from copper_kicad.mcp import registry
    tool = registry.TOOLS["verify"]
    assert "fab" in tool.schema["properties"]["what"]["items"]["enum"]
    assert "fab" in tool.description.lower()
    src = Path(VT.__file__).read_text(encoding="utf-8")
    assert 'what = ["erc"] + (["drc"] if pr.pcb.exists() else [])' in src


def _have_kicad() -> bool:
    try:
        from copper_kicad.kicad import env
        env.kicad()
        return True
    except Exception:  # noqa: BLE001
        return False


def _build_board(pcb_path: Path, bad: bool) -> None:
    """Create a tiny 2-layer test board directly with KiCad's Python."""
    from copper_kicad.kicad import env
    kpy = str(env.kicad().python)
    script = """
import sys, pcbnew as P
path = sys.argv[1]
bad = sys.argv[2] == "bad"
b = P.CreateEmptyBoard()
b.SetCopperLayerCount(2)
mm = lambda v: int(round(v * 1e6))

# 30 x 20 mm outline on Edge.Cuts
r = P.PCB_SHAPE(b)
r.SetShape(P.SHAPE_T_RECT)
r.SetLayer(P.Edge_Cuts)
r.SetStart(P.VECTOR2I(mm(0), mm(0)))
r.SetEnd(P.VECTOR2I(mm(30), mm(20)))
r.SetWidth(mm(0.1))
b.Add(r)

net_a = P.NETINFO_ITEM(b, "NET_A")
net_b = P.NETINFO_ITEM(b, "NET_B")
b.Add(net_a); b.Add(net_b)

# PTH pad: bad ring = (0.9 - 0.6)/2 = 0.15 mm; good ring = (1.2 - 0.6)/2 = 0.30 mm
fp1 = P.FOOTPRINT(b)
fp1.SetReference("J1")
fp1.SetPosition(P.VECTOR2I(mm(6), mm(10)))
fp1.Reference().SetVisible(True)
fp1.Reference().SetLayer(P.F_SilkS)
fp1.Reference().SetPosition(P.VECTOR2I(mm(6), mm(5)))
fp1.Reference().SetTextHeight(mm(0.8 if bad else 1.0))
fp1.Reference().SetTextWidth(mm(0.8 if bad else 1.0))
fp1.Reference().SetTextThickness(mm(0.12 if bad else 0.15))

pad_p = P.PAD(fp1)
pad_p.SetNumber("1")
pad_p.SetAttribute(P.PAD_ATTRIB_PTH)
pad_p.SetShape(P.PAD_SHAPE_CIRCLE)
pad_p.SetLayerSet(pad_p.PTHMask())
pad_p.SetSize(P.VECTOR2I(mm(0.9 if bad else 1.2), mm(0.9 if bad else 1.2)))
pad_p.SetDrillSize(P.VECTOR2I(mm(0.6), mm(0.6)))
pad_p.SetPosition(P.VECTOR2I(mm(6), mm(10)))
pad_p.SetNet(net_a)
fp1.Add(pad_p)

# Plated slot pad: bad 0.4 x 0.6 (ratio 1.5); good 0.6 x 1.5 (ratio 2.5)
pad_s = P.PAD(fp1)
pad_s.SetNumber("2")
pad_s.SetAttribute(P.PAD_ATTRIB_PTH)
pad_s.SetShape(P.PAD_SHAPE_OVAL)
pad_s.SetLayerSet(pad_s.PTHMask())
pad_s.SetDrillShape(P.PAD_DRILL_SHAPE_OBLONG)
if bad:
    pad_s.SetSize(P.VECTOR2I(mm(1.0), mm(1.2)))
    pad_s.SetDrillSize(P.VECTOR2I(mm(0.4), mm(0.6)))
else:
    pad_s.SetSize(P.VECTOR2I(mm(1.4), mm(2.3)))
    pad_s.SetDrillSize(P.VECTOR2I(mm(0.6), mm(1.5)))
pad_s.SetPosition(P.VECTOR2I(mm(12), mm(10)))
pad_s.SetNet(net_b)
fp1.Add(pad_s)

# Silk line inside board: bad width 0.12, good width 0.15
sl = P.PCB_SHAPE(fp1)
sl.SetShape(P.SHAPE_T_SEGMENT)
sl.SetLayer(P.F_SilkS)
sl.SetStart(P.VECTOR2I(mm(18), mm(4)))
sl.SetEnd(P.VECTOR2I(mm(24), mm(4)))
sl.SetWidth(mm(0.12 if bad else 0.15))
fp1.Add(sl)

# Hidden tiny silk text (Value field persists hide=yes in KiCad; must be ignored)
fp1.Value().SetText("HID")
fp1.Value().SetLayer(P.F_SilkS)
fp1.Value().SetPosition(P.VECTOR2I(mm(18), mm(6)))
fp1.Value().SetTextHeight(mm(0.5))
fp1.Value().SetTextThickness(mm(0.05))
fp1.Value().SetVisible(False)

b.Add(fp1)

# SMD pad with via-in-pad (bad) vs moved via (good)
fp2 = P.FOOTPRINT(b)
fp2.SetReference("U1")
fp2.SetPosition(P.VECTOR2I(mm(20), mm(10)))
fp2.Reference().SetVisible(False)
smd = P.PAD(fp2)
smd.SetNumber("1")
smd.SetAttribute(P.PAD_ATTRIB_SMD)
smd.SetShape(P.PAD_SHAPE_RECT)
smd.SetLayerSet(smd.SMDMask())
smd.SetSize(P.VECTOR2I(mm(2.0), mm(2.0)))
smd.SetPosition(P.VECTOR2I(mm(20), mm(10)))
smd.SetNet(net_a)
fp2.Add(smd)

# Rotated SMD pad near board edge; put silk outside the board next to it (must NOT trigger silk_to_pad)
smd2 = P.PAD(fp2)
smd2.SetNumber("2")
smd2.SetAttribute(P.PAD_ATTRIB_SMD)
smd2.SetShape(P.PAD_SHAPE_RECT)
smd2.SetLayerSet(smd2.SMDMask())
smd2.SetSize(P.VECTOR2I(mm(1.0), mm(1.0)))
smd2.SetOrientationDegrees(45)
smd2.SetPosition(P.VECTOR2I(mm(28.5), mm(10)))
smd2.SetNet(net_b)
fp2.Add(smd2)
b.Add(fp2)

out_silk = P.PCB_SHAPE(b)
out_silk.SetShape(P.SHAPE_T_SEGMENT)
out_silk.SetLayer(P.F_SilkS)
out_silk.SetStart(P.VECTOR2I(mm(31), mm(9)))
out_silk.SetEnd(P.VECTOR2I(mm(31), mm(11)))
out_silk.SetWidth(mm(0.2))
b.Add(out_silk)

v = P.PCB_VIA(b)
v.SetPosition(P.VECTOR2I(mm(20 if bad else 23), mm(10)))
v.SetWidth(mm(0.45))
v.SetDrill(mm(0.2))
v.SetNet(net_a)
b.Add(v)

# Same-net tracks: a 90-degree bend (no false hit) + parallel non-touching run at gap 0.15 mm (bad) or 0.35 mm (good)
def add_t(x0, y0, x1, y1, w=0.2, net=net_a):
    t = P.PCB_TRACK(b)
    t.SetStart(P.VECTOR2I(mm(x0), mm(y0)))
    t.SetEnd(P.VECTOR2I(mm(x1), mm(y1)))
    t.SetWidth(mm(w))
    t.SetLayer(P.F_Cu)
    t.SetNet(net)
    b.Add(t)

add_t(5, 16, 12, 16)
add_t(12, 16, 12, 18)          # bend at (12, 16) — must NOT trigger same-net spacing
# Parallel track to (5,16)-(12,16) with centerline diff 0.35 -> gap 0.15 (bad); 0.55 -> gap 0.35 (good)
add_t(5, 16.35 if bad else 16.55, 10, 16.35 if bad else 16.55)

P.SaveBoard(path, b)
"""
    p = subprocess.run([kpy, "-c", script, str(pcb_path), "bad" if bad else "good"],
                       capture_output=True, text=True)
    assert p.returncode == 0, f"failed to build test board:\n{p.stdout}\n{p.stderr}"


def test_kicad_real_board_violations_and_corrected():
    if not _have_kicad():
        print("SKIP test_kicad_real_board_violations_and_corrected (no KiCad)")
        return
    pdir = _TMP / "proj_bad"
    pdir.mkdir(parents=True, exist_ok=True)
    pcb = pdir / "proj_bad.kicad_pcb"
    (pdir / "proj_bad.kicad_pro").write_text("{}", encoding="utf-8")
    _build_board(pcb, bad=True)
    pr = P.Project(dir=pdir, name="proj_bad")
    res = FC.check_board(pr, profile=_jlc())

    ar = _row(res, "pth_annular_ring")
    assert ar["status"] == "fail" and abs(ar["value"] - 0.15) < 0.006, ar
    th = _row(res, "silk_text_height")
    assert th["status"] == "fail" and abs(th["value"] - 0.8) < 0.005, th  # hidden 0.5 ignored
    lw = _row(res, "silk_line_width")
    assert lw["status"] == "advice" and abs(lw["value"] - 0.12) < 0.005, lw  # hidden 0.05 ignored
    vip = _row(res, "via_in_pad")
    assert vip["status"] == "advice" and vip["count"] == 1 and vip["places"][0]["at"] == "U1.1", vip
    sw = _row(res, "plated_slot_width")
    assert sw["status"] == "fail" and abs(sw["value"] - 0.4) < 0.005, sw
    sr = _row(res, "plated_slot_length_ratio")
    assert sr["status"] == "fail" and abs(sr["value"] - 1.5) < 0.01, sr
    sn = _row(res, "same_net_track_space")
    assert sn["status"] == "advice" and abs(sn["value"] - 0.15) < 0.005 and sn["count"] == 1, sn
    # Silk outside board must not be flagged against pad U1.2
    sp = _row(res, "silk_to_pad")
    assert sp["status"] != "fail", sp

    # Now the corrected board: zero fails, zero via-in-pad, zero same-net tight parallel gap.
    gdir = _TMP / "proj_good"
    gdir.mkdir(parents=True, exist_ok=True)
    gpcb = gdir / "proj_good.kicad_pcb"
    (gdir / "proj_good.kicad_pro").write_text("{}", encoding="utf-8")
    _build_board(gpcb, bad=False)
    gpr = P.Project(dir=gdir, name="proj_good")
    gres = FC.check_board(gpr, profile=_jlc())
    assert gres["counts"]["fail"] == 0, [r for r in gres["rows"] if r["status"] == "fail"]
    assert _row(gres, "via_in_pad")["status"] == "pass"
    assert _row(gres, "same_net_track_space")["status"] in ("skip", "pass")
    assert _row(gres, "pth_annular_ring")["status"] == "pass"
    assert _row(gres, "plated_slot_width")["status"] == "pass"
    assert _row(gres, "plated_slot_length_ratio")["status"] == "pass"


def test_heavy_copper_uses_its_own_limits_or_skips():
    m = _passing_measured(layers=2)
    for oz, lim in ((2.5, 0.2), (3.5, 0.25), (4.5, 0.3)):
        res = FC.judge(m, _jlc(), copper_oz=oz, copper_oz_source="stackup")
        for rule in ("track_width", "track_spacing"):
            assert _row(res, rule)["limit"] == lim, (oz, rule, _row(res, rule))
    for oz, layers in ((3.0, 2), (2.5, 4)):  # no published value: never the thinner copper's limit
        res = FC.judge(_passing_measured(layers), _jlc(), copper_oz=oz, copper_oz_source="stackup")
        assert _row(res, "track_width")["status"] == "skip" and _row(res, "track_width")["limit"] is None
        assert any("not checked" in n for n in res["notes"]), res["notes"]


def test_copper_weight_row_for_1_2_3_and_35_oz():
    m = _passing_measured(layers=2)
    m["track_width"] = _stat(0.10)
    r1 = FC.judge(m, _jlc(), copper_oz=1.0, copper_oz_source="stackup")
    assert _row(r1, "copper_weight")["limit"] == "1 oz / 2 oz"
    assert _row(r1, "track_width")["status"] == "pass" and _row(r1, "track_width")["limit"] == 0.1

    r2 = FC.judge(m, _jlc(), copper_oz=2.0, copper_oz_source="stackup")
    assert _row(r2, "copper_weight")["status"] == "pass" and _row(r2, "copper_weight")["limit"] == "2 oz"
    assert _row(r2, "track_width")["status"] == "fail" and _row(r2, "track_width")["limit"] == 0.16

    r3 = FC.judge(m, _jlc(), copper_oz=3.0, copper_oz_source="stackup")
    cw3 = _row(r3, "copper_weight")
    assert cw3["status"] == "skip" and cw3["limit"] is None, cw3
    assert "No published limits for 3 oz on 2 layers." in cw3.get("note", ""), cw3
    assert not any(s.startswith("copper_weight:") for s in FC.compact_report(r3)["passed"])
    assert _row(r3, "npth_min")["status"] == "pass"
    assert _row(r3, "track_width")["status"] == "skip" and _row(r3, "track_width")["limit"] is None

    r35 = FC.judge(m, _jlc(), copper_oz=3.5, copper_oz_source="stackup")
    assert not [r for r in r35["rows"] if r["rule"] == "copper_weight"], r35["rows"]
    assert _row(r35, "track_width")["status"] == "fail" and _row(r35, "track_width")["limit"] == 0.25


def test_bad_capability_values_fail_at_profile_load():
    from copper_kicad.mcp.registry import ToolError
    fabs = Path(os.environ["COPPER_HOME"]) / "fabs"
    fabs.mkdir(parents=True, exist_ok=True)
    bad = {
        "bad-oz": {"layers": {"2": {"copper": {"1oz": {"track_width_min_mm": 0.1}}}}},
        "bad-key": {"layers": {"2": {"copper": {"1.0": {"track_width_min_mm": 0.3}}}}},
        "bad-str": {"layers": {"2": {"copper": {"1": {"track_width_min_mm": "0.1"}}}}},
        "bad-size": {"layers": {"2": {"board_max_mm": 100}}},
    }
    for name, cap in bad.items():
        f = fabs / f"{name}.json"
        f.write_text(json.dumps({"extends": "jlcpcb", "capabilities": cap}), encoding="utf-8")
        try:
            FP.load(name)
        except ToolError as e:
            assert "capabilities" in str(e), (name, str(e))
        else:
            raise AssertionError(f"{name}: bad capability value was accepted")


def test_pcbway_and_oshpark_limits_follow_layers_and_copper():
    way, osh = FP.load("pcbway"), FP.load("oshpark")
    for prof in (way, osh):
        cap = prof["capabilities"]
        assert cap["source"].startswith("https://") and cap["checked"], prof["name"]
        # the profile's own design rules must pass its published limits
        for n in (2, 4):
            lim, _, _ = FC._resolve_limits(cap, n, 1.0, None)
            r = FP.rules(prof, layers=n)
            assert r["min_track"] >= lim["track_width_min_mm"] and r["min_clearance"] >= lim["track_space_min_mm"], (prof["name"], n)
            assert r["pth_annular"] >= lim["pth_annular_min_mm"] and r["edge_clearance"] >= lim["copper_to_edge_mm"], (prof["name"], n)
    m = _passing_measured(layers=2)
    m["track_spacing"] = {"worst": 0.13, "fail_count": 1, "advice_count": 0, "items": [{"v": 0.13, "at": "A - B", "x": 1, "y": 2}]}
    assert _row(FC.judge(m, osh), "track_spacing")["status"] == "fail"
    assert _row(FC.judge(m, way), "track_spacing")["status"] == "pass"
    assert _row(FC.judge(m, way, copper_oz=2.0), "track_spacing")["status"] == "fail"
    m["board"]["copper_layers"] = 4
    res = FC.judge(m, osh)
    assert res["layer_class"] == "4" and _row(res, "track_spacing")["status"] == "pass"
    # a rule the fab publishes no limit for gives no row; a layer count without data is said, never guessed
    assert not [r for r in res["rows"] if r["rule"] in ("smd_pad_gap", "silk_to_pad")]
    m["board"]["copper_layers"] = 8
    res = FC.judge(m, osh)
    assert not [r for r in res["rows"] if r["rule"] == "track_spacing"] and any("8 layers" in n for n in res["notes"])


def test_erc_and_drc_run_with_an_english_copy_of_the_kicad_settings():
    from copper_kicad.kicad import env as KE
    root = Path(tempfile.mkdtemp())
    old = os.environ.get("KICAD_CONFIG_HOME")
    os.environ["KICAD_CONFIG_HOME"] = str(root)
    KE._config_memo.clear()
    try:
        src = KE.config_dir()
        src.mkdir(parents=True)
        user = '{"system": {"language": "Deutsch", "editor_name": "x"}}'
        (src / "kicad_common.json").write_text(user, encoding="utf-8")
        (src / "sym-lib-table").write_text("(sym_lib_table)", encoding="utf-8")
        tmp = Path(KE._english_config())
        got = json.loads((tmp / src.name / "kicad_common.json").read_text(encoding="utf-8"))
        assert got["system"] == {"language": "English", "editor_name": "x"}
        assert (tmp / src.name / "sym-lib-table").read_text(encoding="utf-8") == "(sym_lib_table)"
        assert (src / "kicad_common.json").read_text(encoding="utf-8") == user      # the user's file is only read
        shutil.rmtree(tmp)
        (src / "kicad_common.json").write_text('{"system": {"language": "English"}}', encoding="utf-8")
        assert KE._english_config() is None
    finally:
        os.environ.pop("KICAD_CONFIG_HOME", None) if old is None else os.environ.__setitem__("KICAD_CONFIG_HOME", old)
        KE._config_memo.clear()


def test_verify_keeps_erc_drc_on_fab_error_and_next_names_fab_fails():
    from copper_kicad.tools import verify_tools as VT
    pdir = _TMP / "proj_verify"
    pdir.mkdir(parents=True, exist_ok=True)
    (pdir / "proj_verify.kicad_pcb").write_text("(kicad_pcb)", encoding="utf-8")
    pr = P.Project(dir=pdir, name="proj_verify")
    run = {"errors": 0, "warnings": 0, "new": 0, "fixed": 0, "by_type": {}, "violations": [],
           "fixed_findings": [], "report": "r", "unconnected": 0, "parity": 0, "unrouted_nets": []}

    def boom(*a, **kw):
        raise ValueError("bad limit")

    saved = (VT.P.resolve, VT.V.run_erc, VT.V.run_drc, FC.check_board)
    try:
        VT.P.resolve = lambda *a, **kw: pr
        VT.V.run_erc = lambda *a, **kw: dict(run)
        VT.V.run_drc = lambda *a, **kw: dict(run)
        FC.check_board = boom
        out = VT.verify(what=["erc", "drc", "fab"])
    finally:
        VT.P.resolve, VT.V.run_erc, VT.V.run_drc, FC.check_board = saved
    data = getattr(out, "data", out)
    assert data["erc"]["errors"] == 0 and data["drc"]["errors"] == 0, data
    assert "bad limit" in data["fab"]["error"] and "fab.error" in data["next"], data
    nxt = VT._next({"drc": {"errors": 0, "unconnected": 0, "parity": 0},
                    "fab": {"issues": [{"rule": "pth_annular_ring", "status": "fail"}]}})
    assert "pth_annular_ring" in nxt and "clean" not in nxt, nxt


# Small boards for the measured cases; all built by one KiCad-Python run.
_CASES = r"""
import sys, pcbnew as P
from pathlib import Path
root = Path(sys.argv[1])
V = lambda x, y: P.VECTOR2I(P.FromMM(x), P.FromMM(y))

def new(layers=2):
    b = P.CreateEmptyBoard()
    b.SetCopperLayerCount(layers)
    r = P.PCB_SHAPE(b, P.SHAPE_T_RECT); r.SetLayer(P.Edge_Cuts)
    r.SetStart(V(0, 0)); r.SetEnd(V(40, 30)); r.SetWidth(P.FromMM(0.05)); b.Add(r)
    return b

def net(b, n):
    ni = b.FindNet(n)
    if ni is None or ni.GetNetname() != n:
        ni = P.NETINFO_ITEM(b, n); b.Add(ni)
    return ni

def track(b, a, c, n, w=0.25, layer=P.F_Cu):
    t = P.PCB_TRACK(b); t.SetStart(V(*a)); t.SetEnd(V(*c)); t.SetWidth(P.FromMM(w))
    t.SetLayer(layer); t.SetNet(net(b, n)); b.Add(t)

def via(b, at, n, d=0.6, drill=0.3):
    v = P.PCB_VIA(b); v.SetPosition(V(*at)); v.SetWidth(P.FromMM(d)); v.SetDrill(P.FromMM(drill))
    v.SetNet(net(b, n)); b.Add(v)

def fp(b, ref):
    f = P.FOOTPRINT(b); f.SetReference(ref); f.SetPosition(V(10, 10))
    f.Reference().SetVisible(False); f.Value().SetVisible(False); b.Add(f)
    return f

def pad(b, f, num, at, size, n=None, kind="smd", drill=None):
    p = P.PAD(f); p.SetNumber(num)
    if kind == "smd":
        p.SetAttribute(P.PAD_ATTRIB_SMD); p.SetLayerSet(p.SMDMask()); p.SetShape(P.PAD_SHAPE_RECT)
    else:
        p.SetAttribute(P.PAD_ATTRIB_PTH if kind == "pth" else P.PAD_ATTRIB_NPTH)
        p.SetLayerSet(p.PTHMask() if kind == "pth" else p.UnplatedHoleMask()); p.SetShape(P.PAD_SHAPE_CIRCLE)
    p.SetSize(V(*size))
    if isinstance(drill, tuple):
        p.SetShape(P.PAD_SHAPE_OVAL); p.SetDrillShape(P.PAD_DRILL_SHAPE_OBLONG); p.SetDrillSize(V(*drill))
    elif drill:
        p.SetDrillSize(V(drill, drill))
    p.SetPosition(V(*at))
    if n:
        p.SetNet(net(b, n))
    f.Add(p)
    return p

def zone(b):
    z = P.ZONE(b); z.SetLayer(P.F_Cu); z.SetNet(net(b, "GND"))
    o = z.Outline(); o.NewOutline()
    for q in ((1, 1), (20, 1), (20, 20), (1, 20)):
        o.Append(V(*q))
    z.SetLocalClearance(P.FromMM(0.2)); z.SetMinThickness(P.FromMM(0.2)); b.Add(z)

def save(b, name):
    d = root / name; d.mkdir(parents=True)
    (d / (name + ".kicad_pro")).write_text("{}")
    P.SaveBoard(str(d / (name + ".kicad_pcb")), b)

# pad edge at y=10.5, track half width 0.125
for name, y in (("pad_track", 10.655), ("pad_track_limit", 10.725)):
    b = new(); pad(b, fp(b, "R1"), "1", (10, 10), (1, 1), "A"); track(b, (8, y), (12, y), "B"); save(b, name)
b = new(); pad(b, fp(b, "R1"), "1", (10, 10), (1, 1), "A"); via(b, (10.83, 10), "B"); save(b, "pad_via")
for name, x in (("via_via", 10.63), ("via_via_limit", 10.7)):
    b = new(); via(b, (10, 10), "A"); via(b, (x, 10), "B"); save(b, name)
b = new(); zone(b); via(b, (10, 10), "A"); save(b, "zone_unfilled")
b = new(); zone(b); P.ZONE_FILLER(b).Fill(b.Zones()); track(b, (5, 10), (15, 10), "A"); save(b, "zone_stale")
b = new()
s = P.PCB_SHAPE(b, P.SHAPE_T_SEGMENT); s.SetLayer(P.F_Cu); s.SetStart(V(0.05, 5)); s.SetEnd(V(0.05, 15))
s.SetWidth(P.FromMM(0.05)); b.Add(s); save(b, "graphic")
b = new(4); via(b, (10, 10), "A"); track(b, (8, 10.455), (12, 10.455), "B", layer=P.In1_Cu); save(b, "inner_via")
for name, size, drill in (("ring_136", (1.36, 1.36), 1.0), ("ring_096", (0.96, 0.96), 0.6),
                          ("ring_116", (1.16, 1.16), 0.8), ("ring_rec", (1.5, 1.5), 1.0),
                          ("ring_slot", (1.36, 2.36), (1.0, 2.0))):
    b = new(); pad(b, fp(b, "J1"), "1", (10, 10), size, "A", "pth", drill); save(b, name)
b = new(); pad(b, fp(b, "J1"), "1", (10, 10), (1.6, 1.6), "A", "pth", 1.0).SetOffset(V(0.2, 0)); save(b, "ring_offset")
b = new(); pad(b, fp(b, "H1"), "", (10, 10), (6.4, 6.4), None, "npth", 6.4); save(b, "hole_64")
b = new(); pad(b, fp(b, "J1"), "1", (10, 10), (2, 8), "A", "pth", (1.0, 7.0)); save(b, "slot_long")
b = new(); pad(b, fp(b, "J1"), "1", (10, 10), (1.6, 1.6), "A", "pth", 1.0); via(b, (10.7, 10), "A"); save(b, "via_padhole")
b = new(); f = fp(b, "U1"); pad(b, f, "9", (10, 10), (2, 2)); pad(b, f, "9", (10.5, 10), (2, 2)); save(b, "same_number")
b = new(); f = fp(b, "NT1"); pad(b, f, "1", (10, 10), (1, 1), "A"); pad(b, f, "2", (11.5, 10), (1, 1), "B")
s = P.PCB_SHAPE(f, P.SHAPE_T_RECT); s.SetLayer(P.F_Cu); s.SetStart(V(10.4, 9.8)); s.SetEnd(V(11.1, 10.2))
s.SetWidth(P.FromMM(0.2)); s.SetFilled(True); f.Add(s); f.AddNetTiePadGroup("1,2"); save(b, "net_tie")

# An arc 0.2 mm from the wall of a 1.0 mm PTH hole, from four sides.
import math
for deg in (0, 90, 180, 270):
    b = new(); pad(b, fp(b, "J1"), "1", (10, 10), (1.1, 1.1), "A", "pth", 1.0)
    at = lambda r, a: V(10 + 3.825 * math.cos(math.radians(deg)) + r * math.cos(math.radians(deg + 180 + a)),
                        10 + 3.825 * math.sin(math.radians(deg)) + r * math.sin(math.radians(deg + 180 + a)))
    t = P.PCB_ARC(b); t.SetStart(at(3, -60)); t.SetMid(at(3, 0)); t.SetEnd(at(3, 60)); t.SetWidth(P.FromMM(0.25))
    t.SetLayer(P.F_Cu); t.SetNet(net(b, "B")); b.Add(t); save(b, "arc_%d" % deg)
# Rings that KiCad leaves out on an inner layer are not copper there.
b = new(4); via(b, (10, 10), "A", 0.8, 0.3); v = list(b.GetTracks())[0]
v.SetRemoveUnconnected(True); v.SetKeepStartEnd(True)
track(b, (8, 10), (10, 10), "A"); track(b, (8, 10.555), (12, 10.555), "B", layer=P.In1_Cu); save(b, "unflashed_via")
b = new(4); p = pad(b, fp(b, "J1"), "1", (10, 10), (2.0, 2.0), "A", "pth", 1.0); p.SetRemoveUnconnected(True)
p.SetKeepTopBottom(True)
track(b, (8, 11.15), (12, 11.15), "B", layer=P.In1_Cu); save(b, "unflashed_pad")
b = new(4)
for n, top, bot in (("A", P.F_Cu, P.In1_Cu), ("B", P.In2_Cu, P.B_Cu)):
    via(b, (10, 10), n)
    v = [x for x in b.GetTracks() if x.GetNetname() == n][0]
    v.SetViaType(P.VIATYPE_BLIND); v.SetLayerPair(top, bot)
save(b, "blind_stacked")
b = new(); p = pad(b, fp(b, "J1"), "1", (10, 10), (1.36, 1.36), "A", "pth", 1.0)
p.SetAnchorPadShape(P.F_Cu, P.PAD_SHAPE_CIRCLE); p.SetShape(P.PAD_SHAPE_CUSTOM); save(b, "ring_custom")
b = new(); f = fp(b, "U1")
for num, x, n in (("1", 10, "A"), ("2", 11.15, "B")):     # two round custom pads exactly 0.15 mm apart
    p = pad(b, f, num, (x, 10), (1.0, 1.0), n)
    p.SetAnchorPadShape(P.F_Cu, P.PAD_SHAPE_CIRCLE); p.SetShape(P.PAD_SHAPE_CUSTOM)
save(b, "custom_gap")
[q for q in b.GetPads() if q.GetNumber() == "2"][0].SetPosition(V(11.142, 10)); save(b, "custom_gap_under")
# Two tracks of one net that enter the same pad with a 0.02 mm slit between them, 2.5 mm and 0.4 mm long.
for name, x0 in (("slit_long", 7), ("slit_short", 9.1)):
    b = new(); pad(b, fp(b, "R1"), "1", (10, 10), (1.0, 1.4), "A")
    track(b, (x0, 10), (10, 10), "A", 0.25); track(b, (x0, 10.27), (9.9, 10.27), "A", 0.25); save(b, name)
# The same slit between a pad and a via that both tracks touch: 0.75 mm of it is open.
b = new(); pad(b, fp(b, "R1"), "1", (10, 10), (1.0, 1.4), "A"); via(b, (8.45, 10.27), "A", 0.6, 0.3)
track(b, (8.3, 10), (10, 10), "A", 0.25); track(b, (8.45, 10.27), (9.9, 10.27), "A", 0.25); save(b, "slit_via")
"""

_built: dict = {}


def _case(name: str) -> dict:
    """Measure one of the _CASES boards (built on first use)."""
    if not _built:
        from copper_kicad.kicad import env
        root = _TMP / "cases"
        p = subprocess.run([str(env.kicad().python), "-c", _CASES, str(root)], capture_output=True, text=True)
        assert p.returncode == 0, f"failed to build test boards:\n{p.stdout}\n{p.stderr}"
        _built["root"] = root
    return FC.check_board(P.Project(dir=_built["root"] / name, name=name), profile=_jlc())


def _fails(res: dict) -> dict:
    return {r["rule"]: r["value"] for r in res["rows"] if r["status"] == "fail"}


def _near(value, want) -> bool:
    return value is not None and abs(value - want) < 0.0015


def test_kicad_spacing_covers_pads_vias_zones_and_graphics():
    if not _have_kicad():
        print("SKIP test_kicad_spacing_covers_pads_vias_zones_and_graphics (no KiCad)")
        return
    for name, rule in (("pad_track", "pad_to_track"), ("pad_via", "track_spacing"),
                       ("via_via", "track_spacing"), ("inner_via", "track_spacing")):
        f = _fails(_case(name))
        assert _near(f.get(rule), 0.03), (name, f)
        # one violation, one spacing rule (via hole to track is its own published limit)
        assert set(f) - {"via_hole_to_track"} == {rule}, (name, f)
    for name, rule in (("pad_track_limit", "pad_to_track"), ("via_via_limit", "track_spacing")):
        res = _case(name)
        assert not _fails(res) and _near(_row(res, rule)["value"], 0.1), (name, res["rows"])
    for name in ("zone_unfilled", "zone_stale"):  # refilled in memory, then measured
        res = _case(name)
        sp = _row(res, "track_spacing")
        assert sp["status"] == "pass" and abs(sp["value"] - 0.2) < 0.02, (name, sp)
    f = _fails(_case("graphic"))
    assert _near(f.get("track_width"), 0.05) and _near(f.get("copper_to_edge"), 0.025), f


def test_kicad_annular_ring_is_exact_at_the_limit():
    if not _have_kicad():
        print("SKIP test_kicad_annular_ring_is_exact_at_the_limit (no KiCad)")
        return
    for name in ("ring_136", "ring_096", "ring_116", "ring_slot"):
        ar = _row(_case(name), "pth_annular_ring")
        assert ar["status"] != "fail" and _near(ar["value"], 0.18), (name, ar)
    ar = _row(_case("ring_rec"), "pth_annular_ring")
    assert ar["status"] == "pass" and _near(ar["value"], 0.25), ar
    ar = _row(_case("ring_offset"), "pth_annular_ring")
    assert ar["status"] == "fail" and _near(ar["value"], 0.1), ar


def test_kicad_holes_and_slots():
    if not _have_kicad():
        print("SKIP test_kicad_holes_and_slots (no KiCad)")
        return
    dm = _row(_case("hole_64"), "drill_max")
    assert dm["status"] == "advice" and _near(dm["value"], 6.4), dm
    dm = _row(_case("slot_long"), "drill_max")  # 1 x 7 slot: width counts, not length
    assert dm["status"] == "pass", dm
    f = _fails(_case("via_padhole"))
    assert _near(f.get("via_hole_to_hole"), 0.05), f


def test_worst_value_of_a_pair_is_its_smallest_gap():
    if not _have_kicad():
        print("SKIP test_worst_value_of_a_pair_is_its_smallest_gap (no KiCad)")
        return
    for deg in (0, 90, 180, 270):
        row = _row(_case(f"arc_{deg}"), "pth_to_track")
        assert row["status"] == "fail" and _near(row["value"], 0.2) and row["count"] == 1, (deg, row)


def test_kicad_unflashed_rings_and_blind_vias():
    if not _have_kicad():
        print("SKIP test_kicad_unflashed_rings_and_blind_vias (no KiCad)")
        return
    for name in ("unflashed_via", "unflashed_pad"):
        f = _fails(_case(name))
        assert not {"track_spacing", "pad_to_track"} & set(f), (name, f)
    f = _fails(_case("blind_stacked"))
    assert "via_hole_to_hole" not in f, f
    ar = _row(_case("ring_custom"), "pth_annular_ring")
    assert ar["status"] != "fail" and _near(ar["value"], 0.18), ar


def test_kicad_no_false_fail_for_joined_pads():
    if not _have_kicad():
        print("SKIP test_kicad_no_false_fail_for_joined_pads (no KiCad)")
        return
    for name in ("same_number", "net_tie"):
        f = _fails(_case(name))
        assert not {"smd_pad_gap", "mask_bridge", "track_spacing", "pad_to_track"} & set(f), (name, f)


def test_fab_export_does_not_break_when_fab_check_fails():
    src = Path(FAB.__file__).read_text(encoding="utf-8")
    assert 'code": "fab_limits"' in src
    assert "fab limits were not checked" in src
    # Simulate check_board raising and confirm fab_export warns/notes instead of crashing.
    orig = FC.check_board
    try:
        def boom(*a, **kw):
            raise RuntimeError("worker crashed")
        FC.check_board = boom
        if not _have_kicad():
            print("SKIP test_fab_export_does_not_break_when_fab_check_fails (no KiCad)")
            return
        pdir = _TMP / "proj_exp"
        pdir.mkdir(parents=True, exist_ok=True)
        pcb = pdir / "proj_exp.kicad_pcb"
        (pdir / "proj_exp.kicad_pro").write_text("{}", encoding="utf-8")
        _build_board(pcb, bad=True)
        pr = P.Project(dir=pdir, name="proj_exp")
        res = FAB.fab_export(pr, profile="jlcpcb", waive=["all"], assembly=False, run_checks=False, check_stock=False)
        notes = res["summary"]["order_notes"]
        assert any("fab limits were not checked" in n for n in notes), notes
    finally:
        FC.check_board = orig


# Boards for silk_fix and the antenna row; each is built and dumped by KiCad's Python.
_SILK = r"""
import sys, math, pcbnew as P
from pathlib import Path
root = Path(sys.argv[1])
mm = P.FromMM
V = lambda x, y: P.VECTOR2I(mm(x), mm(y))

def new():
    b = P.CreateEmptyBoard()
    b.SetCopperLayerCount(2)
    r = P.PCB_SHAPE(b, P.SHAPE_T_RECT); r.SetLayer(P.Edge_Cuts)
    r.SetStart(V(0, 0)); r.SetEnd(V(40, 30)); r.SetWidth(mm(0.05)); b.Add(r)
    return b

def net(b, n):
    ni = b.FindNet(n)
    if ni is None or ni.GetNetname() != n:
        ni = P.NETINFO_ITEM(b, n); b.Add(ni)
    return ni

def shape(owner, kind, a, c, w, layer):
    s = P.PCB_SHAPE(owner, kind); s.SetLayer(layer); s.SetStart(V(*a)); s.SetEnd(V(*c)); s.SetWidth(mm(w))
    owner.Add(s); return s

def line(owner, a, c, w=0.15, layer=P.F_SilkS):
    return shape(owner, P.SHAPE_T_SEGMENT, a, c, w, layer)

def text(t, at, h, pen, layer=P.F_SilkS):
    t.SetLayer(layer); t.SetVisible(True); t.SetPosition(V(*at))
    t.SetTextSize(P.VECTOR2I(mm(h), mm(h))); t.SetTextThickness(mm(pen))

def fp(b, ref, at):
    f = P.FOOTPRINT(b); f.SetReference(ref); f.SetPosition(V(*at))
    f.Reference().SetVisible(False); f.Value().SetVisible(False); b.Add(f)
    return f

def pad(b, f, num, at, size, n=None, layer=P.F_Cu):
    p = P.PAD(f); p.SetNumber(num); p.SetAttribute(P.PAD_ATTRIB_SMD)
    ls = P.LSET(); ls.AddLayer(layer); ls.AddLayer(P.F_Mask if layer == P.F_Cu else P.B_Mask); p.SetLayerSet(ls)
    p.SetShape(P.PAD_SHAPE_RECT); p.SetSize(P.VECTOR2I(mm(size[0]), mm(size[1]))); p.SetPosition(V(*at))
    if n:
        p.SetNet(net(b, n))
    f.Add(p); return p

def track(b, a, c, n, layer=P.F_Cu):
    t = P.PCB_TRACK(b); t.SetStart(V(*a)); t.SetEnd(V(*c)); t.SetWidth(mm(0.25))
    t.SetLayer(layer); t.SetNet(net(b, n)); b.Add(t); return t

def via(b, at, n):
    v = P.PCB_VIA(b); v.SetPosition(V(*at)); v.SetWidth(mm(0.6)); v.SetDrill(mm(0.3)); v.SetNet(net(b, n)); b.Add(v)

def zone(b, x0, y0, x1, y1, n="GND", layer=P.F_Cu):
    z = P.ZONE(b); z.SetLayer(layer); z.SetNet(net(b, n))
    ol = z.Outline(); ol.NewOutline()
    for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1)):
        ol.Append(mm(x), mm(y))
    b.Add(z); return z

def save(b, name):
    d = root / name; d.mkdir(parents=True, exist_ok=True)
    P.SaveBoard(str(d / (name + ".kicad_pcb")), b)
    (d / (name + ".kicad_pro")).write_text("{}")

# every silk rule broken, on both sides, footprint items and board items
b = new()
f = fp(b, "R1", (10, 10))
pad(b, f, "1", (9, 10), (1, 1), "A"); pad(b, f, "2", (11, 10), (1, 1), "B")
text(f.Reference(), (10, 10), 0.6, 0.08)                          # small, thin pen, on the pads
line(f, (8, 7), (12, 7), 0.1)                                     # thin line
line(f, (6, 10), (14, 10))                                        # crosses both pads
line(f, (8.9, 10), (9.1, 10))                                     # wholly on a pad
shape(f, P.SHAPE_T_RECT, (8.3, 9.4), (11.7, 10.6), 0.1, P.F_SilkS)     # rectangle too close
g = fp(b, "R2", (25, 20)); g.Flip(g.GetPosition(), P.FLIP_DIRECTION_TOP_BOTTOM)
pad(b, g, "1", (25, 20), (2, 2), "A", P.B_Cu)
line(b, (20, 20), (30, 20), 0.1, P.B_SilkS)                       # board line over a bottom pad
t = P.PCB_TEXT(b); t.SetText("rev 1"); b.Add(t); text(t, (30, 5), 0.5, 0.1)
line(b, (6, 10), (14, 10), 0.05, P.F_Fab)                         # not silk: never touched
track(b, (15, 15), (20, 15), "A"); via(b, (20, 15), "A"); zone(b, 1, 24, 10, 28)
P.ZONE_FILLER(b).Fill(b.Zones())
save(b, "silk")

# what silk_fix must leave: a locked part, a locked board line, a circle on a pad
b = new()
f = fp(b, "R1", (10, 10)); pad(b, f, "1", (10, 10), (1, 1), "A")
text(f.Reference(), (10, 10), 0.6, 0.08); line(f, (7, 10), (13, 10), 0.1); f.SetLocked(True)
g = fp(b, "R2", (20, 10)); pad(b, g, "1", (20, 10), (1, 1), "B")
shape(g, P.SHAPE_T_CIRCLE, (20, 10), (20.6, 10), 0.15, P.F_SilkS)
line(b, (5, 20), (15, 20), 0.1).SetLocked(True)
save(b, "silk_locked")

# antenna module at (20, 15): the area above its pads (module frame) must be bare
def module(b, rot=0, flip=False):
    f = fp(b, "U1", (20, 15)); f.SetValue("ESP32-WROOM-32")
    shape(f, P.SHAPE_T_RECT, (11, 3), (29, 23), 0.05, P.F_CrtYd)
    for i, y in enumerate((11, 13, 15, 17, 19, 21)):
        pad(b, f, str(2 * i + 1), (12, y), (1.5, 0.9), "M%d" % i)
        pad(b, f, str(2 * i + 2), (28, y), (1.5, 0.9), "N%d" % i)
    if flip:
        f.Flip(f.GetPosition(), P.FLIP_DIRECTION_TOP_BOTTOM)
    f.SetOrientationDegrees(rot)
    return f

# (name, rotation, flipped, a box inside the antenna area in board mm, worked out by hand)
for name, rot, flip, (x0, y0, x1, y1) in (("ant_0", 0, False, (12, 4, 28, 9)),
                                          ("ant_90", 90, False, (9, 7, 14, 23)),
                                          ("ant_bottom", 0, True, (12, 21, 28, 26)),
                                          ("ant_bottom_90", 90, True, (26, 7, 31, 23))):
    b = new(); module(b, rot, flip)
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    track(b, (x0, y0), (x0 + 1, y0 + 1), "T")
    via(b, (cx, cy), "VIA")
    zone(b, x1 - 3, y1 - 3, x1 - 0.5, y1 - 0.5, "POUR", P.B_Cu)
    line(b, (x1 - 1, y0 + 0.2), (x1 - 1, y0 + 1.2), 0.2, P.F_Cu)      # drawn copper
    h = fp(b, "C1", (x0 + 1, y1 - 1)); pad(b, h, "1", (x0 + 1, y1 - 1), (0.8, 0.8), "C")
    if name != "ant_0":
        via(b, (20, 7) if rot or flip else (20, 27), "OUT")    # where the area of an unturned top part would be
    save(b, name)

b = new(); module(b); track(b, (12, 25), (28, 25), "T")
zone(b, 1, 1, 39, 29)                                            # pour stops at a keepout drawn on the area
k = zone(b, 10.955, 2.955, 29.045, 10.25)                       # courtyard edge to 0.3 past the pads
k.SetIsRuleArea(True); k.SetNet(net(b, "")); k.SetDoNotAllowZoneFills(True)
save(b, "ant_clean")

b = new(); f = fp(b, "R1", (10, 10)); pad(b, f, "1", (10, 10), (1, 1), "A"); track(b, (10, 10), (20, 10), "A")
save(b, "ant_none")

# tracks that connect nothing: a thin second path and a dead end with a via on A, the same on B but locked, a
# needed track on C, a second path on D that is not asked for
b = new()
for n, y in (("A", 5), ("B", 10), ("C", 15), ("D", 20)):
    f, g = fp(b, "R" + n, (10, y)), fp(b, "Q" + n, (20, y))
    pad(b, f, "1", (10, y), (1, 1), n); pad(b, g, "1", (20, y), (1, 1), n)
    track(b, (10, y), (20, y), n).SetWidth(mm(0.5))
    if n != "C":
        more = [track(b, (10, y), (10, y + 2), n), track(b, (10, y + 2), (20, y + 2), n), track(b, (20, y + 2), (20, y), n)]
        for t in more:
            t.SetLocked(n == "B")
track(b, (15, 5), (15, 3), "A"); via(b, (15, 3), "A")
save(b, "prune")
"""

_DUMP = r"""
import sys, json, pcbnew as P
b = P.LoadBoard(sys.argv[1])
pt = lambda p: [p.x, p.y]
copper, silk, locked = [], [], []
for t in b.GetTracks():
    copper.append([t.m_Uuid.AsString(), t.GetClass(), pt(t.GetStart()), pt(t.GetEnd()), t.GetNetname(), t.GetLayer()])
for f in b.GetFootprints():
    for p in f.Pads():
        copper.append([p.m_Uuid.AsString(), "pad", pt(p.GetPosition()), pt(p.GetSize()), p.GetNetname(),
                       [int(x) for x in p.GetLayerSet().Seq()]])
for z in b.Zones():
    o = z.Outline().Outline(0)
    fill = [round(z.GetFilledPolysList(l).Area()) for l in z.GetLayerSet().Seq()]
    copper.append([z.m_Uuid.AsString(), "zone", [pt(o.CPoint(i)) for i in range(o.PointCount())], z.GetNetname(),
                   [int(x) for x in z.GetLayerSet().Seq()], fill])

def entry(g):
    e = [g.m_Uuid.AsString(), g.GetClass(), g.GetLayer(), pt(g.GetPosition())]
    if g.GetClass() == "PCB_SHAPE":
        e += [pt(g.GetStart()), pt(g.GetEnd()), g.GetWidth()]
    elif hasattr(g, "GetTextHeight"):
        e += [g.GetTextWidth(), g.GetTextHeight(), g.GetTextThickness(), bool(g.IsVisible())]
    return e

for f in b.GetFootprints():
    for g in [f.Reference(), f.Value()] + list(f.GraphicalItems()):
        (silk if g.GetLayer() in (P.F_SilkS, P.B_SilkS) else copper).append(entry(g))
        if f.IsLocked():
            locked.append(entry(g))
for g in b.GetDrawings():
    (silk if g.GetLayer() in (P.F_SilkS, P.B_SilkS) else copper).append(entry(g))
    if g.IsLocked():
        locked.append(entry(g))
print(json.dumps({"copper": sorted(copper), "silk": sorted(silk), "locked": sorted(locked)}))
"""

_silk_root: dict = {}


def _kipy(code: str, arg: Path) -> str:
    from copper_kicad.kicad import env
    p = subprocess.run([str(env.kicad().python), "-c", code, str(arg)], capture_output=True, text=True)
    assert p.returncode == 0, f"KiCad script failed:\n{p.stdout}\n{p.stderr}"
    return p.stdout


def _silk_project(name: str) -> P.Project:
    if not _silk_root:
        root = _TMP / "silk"
        _kipy(_SILK, root)
        _silk_root["root"] = root
    return P.Project(dir=_silk_root["root"] / name, name=name)


def _dump(pr) -> dict:
    return json.loads(_kipy(_DUMP, pr.pcb).splitlines()[-1])


def _silk_fix(pr) -> dict:
    """Run the op through the public tool."""
    from copper_kicad.tools import pcb_tools
    out = pcb_tools.pcb_edit(project=str(pr.dir), ops=[{"op": "silk_fix"}])
    return out.data["results"][0]


def _silk_fails(res: dict) -> dict:
    return {k: v for k, v in _fails(res).items() if k.startswith("silk_")}


def test_silk_limits_come_from_the_profile():
    saved = (FP.active, FC.read_stackup)
    try:
        FP.active = lambda pr, name=None: {"name": "bare"}
        try:
            FC.silk_limits(None)
        except ToolError as e:
            assert e.fix and "capabilities" in e.fix, e
        else:
            raise AssertionError("a profile without capabilities must be refused")
        FP.active = lambda pr, name=None: {"name": "x", "capabilities": {"common": {"silk_line_min_mm": 0.2}}}
        FC.read_stackup = lambda path: {"copper_layers": 2, "copper_oz": 1.0, "mask_color": None}
        assert FC.silk_limits(P.Project(dir=_TMP, name="x")) == {"silk_line_min_mm": 0.2}
    finally:
        FP.active, FC.read_stackup = saved
    rows = {r["rule"]: r for r in FC.judge(dict(_passing_measured(), silk_to_pad=_stat(0.1)), _jlc())["rows"]}
    assert 'pcb_edit(ops=[{"op":"silk_fix"}])' in rows["silk_to_pad"]["fix"], rows["silk_to_pad"]
    assert "antenna_copper" not in rows


def test_kicad_silk_fix_clears_every_silk_fail_and_keeps_the_copper():
    if not _have_kicad():
        print("SKIP test_kicad_silk_fix_clears_every_silk_fail_and_keeps_the_copper (no KiCad)")
        return
    pr = _silk_project("silk")
    before = FC.check_board(pr, profile=_jlc())
    assert set(_silk_fails(before)) == {"silk_text_height", "silk_to_pad"}, before["rows"]
    assert _row(before, "silk_line_width")["status"] == "advice", before["rows"]
    old = _dump(pr)
    r = _silk_fix(pr)
    assert r["text_resized"] == 2 and r["lines_widened"] == 3 and r["lines_cut"] >= 5, r
    assert r["refs_moved"] == ["R1"] and r["left_count"] == 0 and r["left"] == [], r
    after = FC.check_board(pr, profile=_jlc())
    assert not _silk_fails(after) and _row(after, "silk_line_width")["status"] == "pass", after["rows"]
    new = _dump(pr)
    assert new["copper"] == old["copper"], "silk_fix changed something that is not silk"
    text = [e for e in new["silk"] if e[1] != "PCB_SHAPE" and e[-1]]
    assert len(text) == 2, text                                   # nothing was hidden
    r2 = _silk_fix(pr)
    assert (r2["text_resized"], r2["lines_widened"], r2["lines_cut"], r2["refs_moved"]) == (0, 0, 0, []), r2
    assert _dump(pr) == new


def test_kicad_silk_fix_leaves_locked_items_and_reports_them():
    if not _have_kicad():
        print("SKIP test_kicad_silk_fix_leaves_locked_items_and_reports_them (no KiCad)")
        return
    pr = _silk_project("silk_locked")
    old = _dump(pr)
    r = _silk_fix(pr)
    new = _dump(pr)
    assert old["locked"] and new["locked"] == old["locked"] and new["silk"] == old["silk"], r
    assert (r["text_resized"], r["lines_widened"], r["lines_cut"], r["refs_moved"]) == (0, 0, 0, []), r
    got = {(e["at"], e["rule"], e.get("why")) for e in r["left"]}
    assert {("R1", "silk_text_height", "locked"), ("R1", "silk_line_width", "locked"), ("R1", "silk_to_pad", "locked"),
            ("board", "silk_line_width", "locked"), ("R2", "silk_to_pad", None)} <= got, r
    assert r["left_count"] == len(r["left"]) and all("x" in e and "y" in e for e in r["left"]), r


def test_kicad_antenna_area_copper_is_found_on_turned_and_bottom_modules():
    if not _have_kicad():
        print("SKIP test_kicad_antenna_area_copper_is_found_on_turned_and_bottom_modules (no KiCad)")
        return
    for name in ("ant_0", "ant_90", "ant_bottom", "ant_bottom_90"):
        res = FC.check_board(_silk_project(name), profile=_jlc())
        row = _row(res, "antenna_copper")
        assert row["status"] == "advice" and row["limit"] == "none" and row["value"] == 5, (name, row)
        assert len(row["places"]) == 3 and all("antenna" in p["at"] for p in row["places"]), (name, row)
    measured = []
    saved = FC.judge
    try:
        FC.judge = lambda m, *a, **kw: measured.append(m) or saved(m, *a, **kw)
        FC.check_board(_silk_project("ant_90"), profile=_jlc())
    finally:
        FC.judge = saved
    found = sorted(e["at"].split(" in ")[0] for e in measured[0]["antenna_copper"])
    assert len(found) == 5 and {"C1.1", "POUR pour", "T", "VIA"} < set(found), measured[0]["antenna_copper"]


def test_kicad_antenna_clean_board_passes_and_no_module_has_no_row():
    if not _have_kicad():
        print("SKIP test_kicad_antenna_clean_board_passes_and_no_module_has_no_row (no KiCad)")
        return
    row = _row(FC.check_board(_silk_project("ant_clean"), profile=_jlc()), "antenna_copper")
    assert row["status"] == "pass" and row["value"] == 0, row
    res = FC.check_board(_silk_project("ant_none"), profile=_jlc())
    assert not [r for r in res["rows"] if r["rule"] == "antenna_copper"], res["rows"]


def test_kicad_custom_pads_exactly_at_the_spacing_limit_pass():
    if not _have_kicad():
        print("SKIP test_kicad_custom_pads_exactly_at_the_spacing_limit_pass (no KiCad)")
        return
    row = _row(_case("custom_gap"), "smd_pad_gap")
    assert row["status"] == "pass" and _near(row["value"], 0.15), row
    row = _row(_case("custom_gap_under"), "smd_pad_gap")
    assert row["status"] == "fail" and _near(row["value"], 0.142), row


def test_kicad_same_net_slit_at_a_shared_pad_is_reported_when_it_is_long():
    if not _have_kicad():
        print("SKIP test_kicad_same_net_slit_at_a_shared_pad_is_reported_when_it_is_long (no KiCad)")
        return
    for name in ("slit_long", "slit_via"):
        row = _row(_case(name), "same_net_track_space")
        assert row["status"] == "advice" and _near(row["value"], 0.02), (name, row)
    assert _row(_case("slit_short"), "same_net_track_space")["count"] == 0


def test_kicad_prune_tracks_removes_only_what_no_pad_needs():
    if not _have_kicad():
        print("SKIP test_kicad_prune_tracks_removes_only_what_no_pad_needs (no KiCad)")
        return
    from copper_kicad.tools import pcb_tools
    pr = _silk_project("prune")
    try:
        pcb_tools.pcb_edit(project=str(pr.dir), ops=[{"op": "prune_tracks"}])
    except ToolError as e:
        assert "nets" in str(e), e
    else:
        raise AssertionError("prune_tracks without nets must be refused")
    old = _dump(pr)["copper"]
    ops = [{"op": "prune_tracks", "nets": ["A", "B", "C"]}]
    r = pcb_tools.pcb_edit(project=str(pr.dir), ops=ops).data["results"][0]
    new = _dump(pr)["copper"]
    gone = [e for e in old if e not in new]
    # A keeps its wide direct track; the wide track of B goes, because its locked second path stays
    assert (r["tracks"], r["vias"]) == (5, 1) and len(gone) == 6 and not [e for e in new if e not in old], r
    assert {(e["net"], e["width"]) for e in r["removed"]} == {("A", 0.25), ("B", 0.5)}, r
    again = pcb_tools.pcb_edit(project=str(pr.dir), ops=ops).data["results"][0]
    assert (again["tracks"], again["vias"]) == (0, 0) and _dump(pr)["copper"] == new, again


TESTS = [
    test_profile_without_capabilities_gives_note_and_no_rows,
    test_all_rules_pass_on_clean_board,
    test_every_rule_fail_and_advice,
    test_1oz_vs_2oz_and_mask_color,
    test_2layer_vs_multilayer,
    test_read_stackup_parses_oz_mask_and_layers,
    test_verify_default_does_not_include_fab,
    test_kicad_real_board_violations_and_corrected,
    test_fab_export_does_not_break_when_fab_check_fails,
    test_heavy_copper_uses_its_own_limits_or_skips,
    test_copper_weight_row_for_1_2_3_and_35_oz,
    test_bad_capability_values_fail_at_profile_load,
    test_pcbway_and_oshpark_limits_follow_layers_and_copper,
    test_erc_and_drc_run_with_an_english_copy_of_the_kicad_settings,
    test_verify_keeps_erc_drc_on_fab_error_and_next_names_fab_fails,
    test_kicad_spacing_covers_pads_vias_zones_and_graphics,
    test_kicad_annular_ring_is_exact_at_the_limit,
    test_kicad_holes_and_slots,
    test_worst_value_of_a_pair_is_its_smallest_gap,
    test_kicad_unflashed_rings_and_blind_vias,
    test_kicad_no_false_fail_for_joined_pads,
    test_silk_limits_come_from_the_profile,
    test_kicad_silk_fix_clears_every_silk_fail_and_keeps_the_copper,
    test_kicad_silk_fix_leaves_locked_items_and_reports_them,
    test_kicad_antenna_area_copper_is_found_on_turned_and_bottom_modules,
    test_kicad_antenna_clean_board_passes_and_no_module_has_no_row,
    test_kicad_custom_pads_exactly_at_the_spacing_limit_pass,
    test_kicad_same_net_slit_at_a_shared_pad_is_reported_when_it_is_long,
    test_kicad_prune_tracks_removes_only_what_no_pad_needs,
]


def test_plugged_vias_uses_drill_and_via_in_pad_counts_pads():
    # Unit: via_in_pad counts affected pads, not individual drills.
    m = _passing_measured(layers=2)
    m["via_in_pad"] = [
        {"at": "U2.2", "x": 1.0, "y": 1.0, "layer": "F.Cu"},
        {"at": "C2.1", "x": 2.0, "y": 1.0, "layer": "F.Cu"},
        {"at": "C5.1", "x": 3.0, "y": 1.0, "layer": "F.Cu"},
    ]
    vip = _row(FC.judge(m, _jlc()), "via_in_pad")
    assert vip["status"] == "advice" and vip["value"] == "3 SMD pads with via holes", vip

    if not _have_kicad():
        print("SKIP the board part of test_plugged_vias_uses_drill_and_via_in_pad_counts_pads (no KiCad)")
        return
    # Real KiCad board: plugged_vias checks drill (limit 0.50), not outer diameter.
    def _via_board(name, outer, drill, two_in_pad=False):
        pdir = _TMP / name
        pdir.mkdir(parents=True, exist_ok=True)
        pcb = pdir / f"{name}.kicad_pcb"
        (pdir / f"{name}.kicad_pro").write_text("{}", encoding="utf-8")
        extra_via = (
            f'  (via (at 10.6 10) (size {outer}) (drill {drill}) (layers "F.Cu" "B.Cu") (net 1))\n'
            if two_in_pad else ""
        )
        pcb.write_text(
            '(kicad_pcb (version 20241229) (generator "pcbnew")\n'
            '  (layers (0 "F.Cu" signal) (31 "B.Cu" signal) (37 "F.SilkS" user) (39 "F.Mask" user) (44 "Edge.Cuts" user))\n'
            '  (net 0 "") (net 1 "GND")\n'
            '  (gr_rect (start 0 0) (end 30 30) (stroke (width 0.1) (type solid)) (fill none) (layer "Edge.Cuts"))\n'
            '  (footprint "Test:Pad" (layer "F.Cu") (at 10 10)\n'
            '    (property "Reference" "U1" (at 0 -2 0) (layer "F.SilkS") (effects (font (size 1 1) (thickness 0.15))))\n'
            '    (pad "1" smd rect (at 0 0) (size 4 2) (layers "F.Cu" "F.Mask") (net 1 "GND"))\n'
            '  )\n'
            f'  (via (at 10 10) (size {outer}) (drill {drill}) (layers "F.Cu" "B.Cu") (net 1))\n'
            f'{extra_via}'
            ')\n',
            encoding="utf-8",
        )
        return FC.check_board(P.Project(dir=pdir, name=name), profile=_jlc())

    r1 = _via_board("pv_060_030", 0.60, 0.30, two_in_pad=True)
    assert _row(r1, "plugged_vias")["status"] == "pass", _row(r1, "plugged_vias")
    assert abs(_row(r1, "via_diameter")["value"] - 0.60) < 0.005, _row(r1, "via_diameter")
    vip1 = _row(r1, "via_in_pad")
    assert vip1["status"] == "advice" and vip1["count"] == 1 and vip1["value"] == "1 SMD pad with via holes", vip1

    r2 = _via_board("pv_080_050", 0.80, 0.50)
    assert _row(r2, "plugged_vias")["status"] == "pass", _row(r2, "plugged_vias")

    r3 = _via_board("pv_080_055", 0.80, 0.55)
    pv3 = _row(r3, "plugged_vias")
    assert pv3["status"] == "advice" and "hole" in pv3["fix"].lower(), pv3


TESTS.append(test_plugged_vias_uses_drill_and_via_in_pad_counts_pads)


def main() -> int:
    try:
        for t in TESTS:
            t()
            print(f"PASS {t.__name__}")
        print(f"\n{len(TESTS)} passed")
        return 0
    finally:
        shutil.rmtree(_TMP, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
