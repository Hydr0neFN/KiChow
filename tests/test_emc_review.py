"""Tests for the EMC layout and connector advice (review/emc.py + worker op emc_measure).

The connector tests need no KiCad. The board tests build small boards in a temp folder with KiCad's
pcbnew worker and skip cleanly when KiCad is not installed.

    python tests/test_emc_review.py [test_name ...]
    python -m pytest tests/test_emc_review.py -q
"""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
_TMP = Path(tempfile.mkdtemp(prefix="copper-test-emc-"))
os.environ.setdefault("COPPER_HOME", str(_TMP / "home"))

from copper_kicad import project as P  # noqa: E402
from copper_kicad.review import design_review as DR  # noqa: E402
from copper_kicad.review import emc  # noqa: E402


class NL:
    """Tiny netlist builder (the shape load_netlist returns)."""

    def __init__(self):
        self.comps, self.nets = {}, {}

    def part(self, ref, value, lib="Device:C", footprint=""):
        self.comps[ref] = {"value": value, "lib_id": lib, "footprint": footprint, "fields": {}, "description": "",
                           "sheet": "/"}
        return self

    def pin(self, net, ref, pin, name="", ptype="passive"):
        self.nets.setdefault(net, []).append({"ref": ref, "pin": str(pin), "pin_name": name, "pin_type": ptype})
        return self

    def dict(self):
        return {"components": self.comps, "nets": self.nets}


def _connector_netlist() -> NL:
    n = NL().part("J1", "Conn_01x06", "Connector:Conn_01x06").part("U1", "MCU", "MCU:X")
    n.part("D1", "PESD5V0S1BA", "Device:D_TVS").part("R1", "330", "Device:R")
    n.pin("OPEN", "J1", 1).pin("OPEN", "U1", 3, "PA0", "bidirectional")
    n.pin("CLAMPED", "J1", 2).pin("CLAMPED", "U1", 4, "PA1").pin("CLAMPED", "D1", 1)
    n.pin("OUTSIDE", "J1", 3).pin("OUTSIDE", "R1", 1).pin("BEHIND_R", "R1", 2).pin("BEHIND_R", "U1", 5, "PA2")
    n.pin("+3V3", "J1", 4).pin("+3V3", "U1", 1, "VDD", "power_in")
    n.pin("GND", "J1", 5).pin("GND", "U1", 2, "GND", "power_in").pin("GND", "D1", 2)
    n.pin("LOOSE", "J1", 6)
    return n


def _by(findings) -> dict:
    out: dict = {}
    for f in findings:
        out.setdefault(f["type"], []).append(f)
    return out


def _review(n: NL, pr=None, checks=("emc",)):
    return DR.review(pr, checks=list(checks) if checks else None, include_erc=False, netlist=n.dict())


# ── schematic part ────────────────────────────────────────────────────────
def test_connector_line_to_a_chip_without_esd_is_one_note_per_connector():
    r = _review(_connector_netlist())
    assert not r["findings"] and r["counts"] == {"error": 0, "warning": 0, "info": 0}, r
    assert r["checks_run"] == ["emc"], r
    by = _by(r["emc"])
    assert len(by["connector_no_esd"]) == 1, by
    f = by["connector_no_esd"][0]
    assert f["severity"] == "info" and f["nets"] == ["OPEN"] and f["items"] == ["J1.1"], f
    assert f["message"].startswith("advice: J1 ") and "OPEN (to U1.3)" in f["message"], f
    assert "TVS" in f["fix"] and "series resistor" in f["fix"] and "inside the case" in f["fix"], f


def test_connector_is_clean_with_a_tvs_and_usb_data_is_left_to_usb_esd():
    n = _connector_netlist()
    n.pin("OPEN", "D2", 1).pin("GND", "D2", 2).part("D2", "ESD9X5", "Device:D_TVS")
    assert "connector_no_esd" not in _by(_review(n)["emc"])
    u = NL().part("J2", "USB_C", "Connector:USB_C").part("U2", "CH340C", "Interface_USB:CH340C")
    u.pin("USB_DP", "J2", "A6", "D+").pin("USB_DP", "U2", 5).pin("USB_DM", "J2", "A7", "D-").pin("USB_DM", "U2", 6)
    r = _review(u, checks=("usb_esd", "emc"))
    assert [f["type"] for f in r["findings"]] == ["usb_no_esd"], r
    assert "connector_no_esd" not in _by(r["emc"]), r


def _diodes(n: NL, *ends) -> NL:
    """One plain (not ESD named) diode from OPEN to each net of ``ends``."""
    for i, end in enumerate(ends):
        ref = f"D{i + 5}"
        n.part(ref, "1N4148", "Device:D").pin("OPEN", ref, 1).pin(end, ref, 2)
    return n


def test_connector_line_clamped_by_diodes_to_ground_and_a_supply_is_left_out():
    by = _by(_review(_diodes(_connector_netlist(), "GND", "+3V3"))["emc"])
    assert "connector_no_esd" not in by, by


def test_connector_line_with_a_diode_to_one_side_only_is_still_reported():
    for end in ("GND", "+3V3"):
        by = _by(_review(_diodes(_connector_netlist(), end))["emc"])
        assert [f["nets"] for f in by["connector_no_esd"]] == [["OPEN"]], (end, by)


def test_connector_line_on_a_three_pin_rail_clamp_is_left_out():
    for low, high, reported in (("GND", "+3V3", False), ("GND", "OTHER_SIG", True)):
        n = _connector_netlist().part("D5", "BAT54S", "Device:D_Schottky_Dual_Series_AKC")
        n.pin(low, "D5", 1).pin(high, "D5", 2).pin("OPEN", "D5", 3)
        by = _by(_review(n)["emc"])
        assert ("connector_no_esd" in by) is reported, (low, high, by)


def test_a_power_input_from_a_connector_is_not_a_signal_line():
    for name, ptype, reported in (("VI", "power_in", False), ("PA0", "bidirectional", True)):
        n = NL().part("J3", "Barrel_Jack", "Connector:Barrel_Jack").part("U3", "AMS1117-3.3", "Regulator_Linear:X")
        n.pin("Net-(J3-Pin_1)", "J3", 1).pin("Net-(J3-Pin_1)", "U3", 3, name, ptype)
        n.pin("GND", "U3", 1, "GND", "power_in").pin("GND", "J3", 2)      # without a ground pin U3 is a load
        by = _by(_review(n)["emc"])
        assert ("connector_no_esd" in by) is reported, (name, by)


def test_the_board_worker_gets_600_seconds():
    from types import SimpleNamespace
    from copper_kicad.pcb import worker
    seen, real = {}, worker.run

    def fake(_script, _request, **kw):
        seen.update(kw)
        return {"results": [{}]}

    worker.run = fake
    try:
        emc._measure(SimpleNamespace(pcb=_TMP / "x.kicad_pcb"), {})
    finally:
        worker.run = real
    assert seen == {"timeout": 600}, seen


def test_no_board_runs_the_connector_part_and_says_so():
    by = _by(_review(_connector_netlist())["emc"])
    assert set(by) == {"emc_skipped", "connector_no_esd"}, by
    assert len(by["emc_skipped"]) == 1 and "no board file" in by["emc_skipped"][0]["message"], by


def test_default_review_has_no_emc_key():
    r = _review(_connector_netlist(), checks=None)
    assert "emc" not in r and "emc" not in r["checks_run"], r
    assert "emc" in DR.CHECKS and "emc" not in DR.DEFAULT_CHECKS


def test_every_threshold_names_its_source_and_help_marks_rules_of_thumb():
    text = emc.help_text()
    for name, t in emc.THRESHOLDS.items():
        assert t["source"] and f"- {name} = " in text, name
        assert t["source"] in text, name
    assert "rule of thumb, not from a source" in text and "does not say that a board passes or fails" in text


# ── board part ────────────────────────────────────────────────────────────
_CASES = r"""
import sys, pcbnew as P
from pathlib import Path
root = Path(sys.argv[1])
V = lambda x, y: P.VECTOR2I(P.FromMM(x), P.FromMM(y))

def new(layers=2):
    b = P.CreateEmptyBoard()
    b.SetCopperLayerCount(layers)
    r = P.PCB_SHAPE(b, P.SHAPE_T_RECT); r.SetLayer(P.Edge_Cuts)
    r.SetStart(V(0, 0)); r.SetEnd(V(60, 40)); r.SetWidth(P.FromMM(0.05)); b.Add(r)
    return b

def net(b, n):
    ni = b.FindNet(n)
    if ni is None or ni.GetNetname() != n:
        ni = P.NETINFO_ITEM(b, n); b.Add(ni)
    return ni

def track(b, a, c, n, layer=P.F_Cu, w=0.25):
    t = P.PCB_TRACK(b); t.SetStart(V(*a)); t.SetEnd(V(*c)); t.SetWidth(P.FromMM(w))
    t.SetLayer(layer); t.SetNet(net(b, n)); b.Add(t)

def via(b, at, n):
    v = P.PCB_VIA(b); v.SetPosition(V(*at)); v.SetWidth(P.FromMM(0.6)); v.SetDrill(P.FromMM(0.3))
    v.SetNet(net(b, n)); b.Add(v)

def part(b, ref, pads, kind="smd"):
    f = P.FOOTPRINT(b); f.SetReference(ref); f.SetPosition(V(*pads[0][1]))
    f.Reference().SetVisible(False); f.Value().SetVisible(False); b.Add(f)
    for num, at, n in pads:
        p = P.PAD(f); p.SetNumber(num); p.SetSize(V(0.8, 0.8))
        if kind == "smd":
            p.SetAttribute(P.PAD_ATTRIB_SMD); p.SetLayerSet(p.SMDMask()); p.SetShape(P.PAD_SHAPE_RECT)
        else:
            p.SetAttribute(P.PAD_ATTRIB_PTH); p.SetLayerSet(p.PTHMask()); p.SetShape(P.PAD_SHAPE_CIRCLE)
            p.SetSize(V(1.6, 1.6)); p.SetDrillSize(V(0.8, 0.8))
        p.SetPosition(V(*at)); p.SetNet(net(b, n)); f.Add(p)

def pour(b, layer, x1=1, x2=59, net_name="GND"):
    z = P.ZONE(b); z.SetLayer(layer); z.SetNet(net(b, net_name))
    o = z.Outline(); o.NewOutline()
    for q in ((x1, 1), (x2, 1), (x2, 39), (x1, 39)):
        o.Append(V(*q))
    z.SetLocalClearance(P.FromMM(0.2)); z.SetMinThickness(P.FromMM(0.2)); b.Add(z)

def anchor(b):
    part(b, "H1", [("1", (4, 36), "GND")], kind="pth")

def save(b, name):
    d = root / name; d.mkdir(parents=True)
    (d / (name + ".kicad_pro")).write_text("{}")
    P.SaveBoard(str(d / (name + ".kicad_pcb")), b)

for name, right in (("gap", 20), ("covered", 59)):
    b = new(); anchor(b); pour(b, P.B_Cu, 1, right)
    track(b, (5, 10), (45, 10), "SIG"); track(b, (13, 20), (27, 20), "SHORT"); save(b, name)
b = new(4); anchor(b); pour(b, P.In1_Cu)
for n, y, layer in (("TOP", 10, P.F_Cu), ("INNER", 20, P.In2_Cu), ("BOTTOM", 30, P.B_Cu)):
    track(b, (5, y), (45, y), n, layer)
save(b, "four")
for name, stitched in (("dead", False), ("stitched", True)):
    b = new(); anchor(b); pour(b, P.F_Cu); pour(b, P.B_Cu)
    ring = [(20, 10), (32, 10), (32, 22), (20, 22), (20, 10)]
    for a, c in zip(ring, ring[1:]):
        track(b, a, c, "RING")
    if stitched:
        via(b, (26, 16), "GND")
    save(b, name)
b = new(); anchor(b); pour(b, P.B_Cu)
via(b, (30, 20), "LONE"); via(b, (30, 28), "GND")
via(b, (45, 10), "NEAR"); via(b, (46.5, 10), "GND")
via(b, (7, 36), "BYPAD"); via(b, (50, 30), "+3V3")
track(b, (30, 20), (32, 20), "LONE"); save(b, "vias")
b = new(); anchor(b); pour(b, P.B_Cu)
via(b, (30, 20), "LONE"); via(b, (32, 20), "GND"); track(b, (30, 20), (28, 20), "LONE"); save(b, "vias_near")
b = new(); anchor(b); pour(b, P.B_Cu)
track(b, (5, 5), (45, 5), "AAA"); track(b, (5, 5.5), (20, 5.5), "BBB"); track(b, (20, 5.5), (35, 5.5), "BBB")
track(b, (5, 10), (45, 10), "FAR1"); track(b, (5, 11.5), (45, 11.5), "FAR2")
track(b, (5, 15), (45, 15), "BRIEF1"); track(b, (5, 15.5), (20, 15.5), "BRIEF2")
track(b, (5, 20), (35, 20), "USB_P"); track(b, (5, 20.5), (35, 20.5), "USB_N")
track(b, (5, 25), (35, 25), "+3V3"); track(b, (5, 25.5), (35, 25.5), "BESIDE_RAIL")
save(b, "parallel")
b = new(); anchor(b); pour(b, P.B_Cu)
part(b, "U1", [("1", (10, 10), "+3V3"), ("2", (10, 14), "GND"), ("3", (14, 10), "OPEN")])
part(b, "C1", [("1", (18, 10), "+3V3"), ("2", (19.5, 10), "GND")])
part(b, "C3", [("1", (10, 8.5), "+3V3"), ("2", (11.5, 8.5), "GND")])
part(b, "U2", [("1", (40, 10), "+3V3"), ("2", (40, 14), "GND"), ("3", (44, 10), "OTHER")])
part(b, "C2", [("1", (42, 10), "+3V3"), ("2", (43, 12), "GND")])
part(b, "J1", [("1", (50, 30), "OPEN")])
track(b, (14, 10), (50, 30), "OPEN"); save(b, "decoupling")
b = new(); anchor(b); pour(b, P.B_Cu); save(b, "unrouted")
b = new(); anchor(b); pour(b, P.F_Cu, net_name="AGND"); pour(b, P.B_Cu)
part(b, "H2", [("1", (4, 4), "AGND")], kind="pth")
for a, c in zip(ring, ring[1:]):
    track(b, a, c, "RING")
save(b, "split")
b = new(4); anchor(b); pour(b, P.F_Cu); pour(b, P.B_Cu)
for a, c in zip(ring, ring[1:]):
    track(b, a, c, "RING")
track(b, (18, 16), (34, 16), "UNDER", P.In1_Cu); save(b, "blocked")
b = new(); anchor(b); pour(b, P.B_Cu, 1, 20); track(b, (5, 30), (45, 30), "SW"); save(b, "switch")
b = new(); anchor(b); pour(b, P.B_Cu)
# 4 degrees apart, inside the distance limit on average, not touching (a short would rename a net on load)
track(b, (5, 32), (35, 32), "LEVEL", w=1.0); track(b, (5, 33.15), (35, 35.25), "SLANT", w=1.0); save(b, "slant")
b = new(); anchor(b)
for i in range(1800):
    x, y = 1 + (i % 60) * 0.95, 1 + (i // 60) * 0.8
    track(b, (x, y), (x + 0.6, y), "NA" if i // 60 % 2 else "NB")
track(b, (12, 39), (55, 39), "WIDE", w=6.0); track(b, (10, 28), (40, 28), "BESIDE"); save(b, "wide")
"""

_built: dict = {}


def _have_kicad() -> bool:
    try:
        from copper_kicad.kicad import env
        env.kicad()
        return True
    except Exception:  # noqa: BLE001
        return False


def _project(name: str):
    if not _built:
        from copper_kicad.kicad import env
        root = _TMP / "cases"
        p = subprocess.run([str(env.kicad().python), "-c", _CASES, str(root)], capture_output=True, text=True)
        assert p.returncode == 0, f"failed to build test boards:\n{p.stdout}\n{p.stderr}"
        _built["root"] = root
    return P.Project(dir=_built["root"] / name, name=name)


def _board_netlist(c3: str = "47uF") -> NL:
    n = NL()
    for ref, value in (("C1", "100nF"), ("C2", "100nF"), ("C3", c3)):
        n.part(ref, value).pin("+3V3", ref, 1).pin("GND", ref, 2)
    for ref in ("U1", "U2"):
        n.part(ref, "MCU", "MCU:X").pin("+3V3", ref, 1, "VDD", "power_in").pin("GND", ref, 2, "GND", "power_in")
    n.part("J1", "Conn_01x01", "Connector:Conn_01x01")
    n.pin("OPEN", "J1", 1).pin("OPEN", "U1", 3, "PA0").pin("OTHER", "U2", 3, "PA0")
    return n


def _measure(name: str, n: NL | None = None) -> dict:
    """The emc findings of one of the _CASES boards, by type."""
    r = _review(n or _board_netlist(), pr=_project(name))
    by = _by(r["emc"])
    assert "review_check_failed" not in by, by
    assert all(f["severity"] == "info" and f["message"].startswith(("advice:", "the board")) for f in r["emc"]), r
    return by


def test_kicad_return_gap_is_reported_only_when_long():
    if not _have_kicad():
        print("SKIP (no KiCad)")
        return
    gaps = _measure("gap")["return_gap"]
    assert [f["net"] for f in gaps] == ["SIG"], gaps
    f = gaps[0]
    assert "runs 2" in f["message"] and "mm on F.Cu" in f["message"] and ", F.Cu)" in f["message"] and f["fix"], f
    assert 19 < f["at"][0] < 46 and abs(f["at"][1] - 10) < 0.01, f
    assert "return_gap" not in _measure("covered")


def test_kicad_return_gap_uses_the_neighbouring_layers_of_a_4_layer_board():
    if not _have_kicad():
        print("SKIP (no KiCad)")
        return
    # ground on In1: F.Cu and In2.Cu touch it, B.Cu only touches the empty In2.Cu
    gaps = _measure("four")["return_gap"]
    assert [(f["net"], "on B.Cu" in f["message"]) for f in gaps] == [("BOTTOM", True)], gaps


def test_kicad_dead_ground_area_gives_a_via_place_and_leaves_the_board_alone():
    if not _have_kicad():
        print("SKIP (no KiCad)")
        return
    board = _project("dead").pcb
    before = hashlib.sha256(board.read_bytes()).hexdigest()
    dead = _measure("dead")["dead_ground_area"]
    assert hashlib.sha256(board.read_bytes()).hexdigest() == before
    assert len(dead) == 1, dead
    f = dead[0]
    assert "GND pour on F.Cu" in f["message"] and "add one ground via at (" in f["fix"], f
    assert 20 < f["at"][0] < 32 and 10 < f["at"][1] < 22, f
    assert "dead_ground_area" not in _measure("stitched")


def test_kicad_split_grounds_name_one_net_and_do_not_bridge_to_another():
    if not _have_kicad():
        print("SKIP (no KiCad)")
        return
    n = _board_netlist()
    n.part("C9", "100nF").pin("AGND", "C9", 1).pin("GND", "C9", 2)
    dead = _measure("split", n)["dead_ground_area"]
    assert len(dead) == 1, dead
    f = dead[0]
    assert "of the AGND pour on F.Cu" in f["message"], f
    assert "no free spot for a via reaches AGND copper" in f["fix"] and "via at (" not in f["fix"], f


def test_kicad_dead_area_via_keeps_clear_of_a_track_on_a_layer_without_pour():
    if not _have_kicad():
        print("SKIP (no KiCad)")
        return
    dead = _measure("blocked")["dead_ground_area"]
    assert len(dead) == 1 and "add one ground via at (" in dead[0]["fix"], dead
    assert abs(dead[0]["at"][1] - 16) > 0.6, dead          # the In1 track runs at y = 16 under the area


def test_kicad_slow_zone_fill_skips_the_island_pass_with_one_note():
    if not _have_kicad():
        print("SKIP (no KiCad)")
        return
    real = emc.SLOW_FILL_S
    emc.SLOW_FILL_S = 0
    try:
        by = _measure("dead")
    finally:
        emc.SLOW_FILL_S = real
    assert "dead_ground_area" not in by, by
    assert [f for f in by["emc_skipped"] if "dead ground areas not measured" in f["message"]] == by["emc_skipped"]
    assert len(by["emc_skipped"]) == 1, by


def test_kicad_switch_node_is_left_out_of_the_return_path():
    if not _have_kicad():
        print("SKIP (no KiCad)")
        return
    assert [f["net"] for f in _measure("switch")["return_gap"]] == ["SW"]
    n = _board_netlist()
    n.part("L1", "10uH", "Device:L").pin("SW", "L1", 1).pin("+3V3", "L1", 2)
    assert "return_gap" not in _measure("switch", n)


def test_kicad_tracks_at_an_angle_are_not_a_parallel_run():
    if not _have_kicad():
        print("SKIP (no KiCad)")
        return
    assert "parallel_tracks" not in _measure("slant")


def test_kicad_one_wide_track_does_not_slow_the_parallel_pass():
    if not _have_kicad():
        print("SKIP (no KiCad)")
        return
    _project("wide")                      # building the boards is not part of the time
    start = time.monotonic()
    runs = _measure("wide")["parallel_tracks"]
    took = time.monotonic() - start
    assert ["BESIDE", "WIDE"] in [f["nets"] for f in runs], runs      # the wider track still sets the limit
    assert took < 30, took                # over 60 s when every track searched as far as the widest one


def test_kicad_signal_via_far_from_ground_return():
    if not _have_kicad():
        print("SKIP (no KiCad)")
        return
    found = _measure("vias")["via_no_return"]
    assert len(found) == 1, found
    msg = found[0]["message"]
    assert "1 signal via(s)" in msg and "LONE at (30.0, 20.0, F.Cu-B.Cu) 8.0 mm" in msg, msg
    assert not any(n in msg for n in ("NEAR", "BYPAD", "+3V3")), msg
    assert "via_no_return" not in _measure("vias_near")


def test_kicad_long_parallel_runs_but_not_pairs_or_rails():
    if not _have_kicad():
        print("SKIP (no KiCad)")
        return
    runs = _measure("parallel")["parallel_tracks"]
    assert [f["nets"] for f in runs] == [["AAA", "BBB"]], runs
    msg = runs[0]["message"]
    assert "for 30.0 mm on F.Cu" in msg and "0.50 mm centre to centre" in msg and ", F.Cu)" in msg, msg


def test_kicad_decoupling_distance_and_connector_distance():
    if not _have_kicad():
        print("SKIP (no KiCad)")
        return
    by = _measure("decoupling")
    far = by["decoupling_distance"]
    assert len(far) == 1 and far[0]["items"] == ["U1.1"], far      # U2 has its capacitor 2 mm away
    assert "is 8.0 mm from C1" in far[0]["message"] and "(10.0, 10.0, F.Cu)" in far[0]["message"], far
    conn = by["connector_no_esd"]
    assert len(conn) == 1, conn
    assert "41.2 mm from J1.1 at (50.0, 30.0, F.Cu)" in conn[0]["message"] and conn[0]["at"] == [50.0, 30.0], conn


def test_kicad_capacitor_up_to_22uf_counts_as_the_supply_pin_capacitor():
    if not _have_kicad():
        print("SKIP (no KiCad)")
        return
    for value in ("10uF", "22uF"):        # C3 sits 1.5 mm from U1.1; 47uF (the test above) does not count
        by = _measure("decoupling", _board_netlist(c3=value))
        assert "decoupling_distance" not in by, (value, by)


def test_kicad_unrouted_board_runs_the_connector_part_only():
    if not _have_kicad():
        print("SKIP (no KiCad)")
        return
    by = _by(_review(_board_netlist(), pr=_project("unrouted"))["emc"])
    assert set(by) == {"emc_skipped", "connector_no_esd"}, by
    assert "no tracks yet" in by["emc_skipped"][0]["message"], by


def test_kicad_worker_failure_is_one_note():
    if not _have_kicad():
        print("SKIP (no KiCad)")
        return
    real = emc._measure

    def boom(*_a):
        raise RuntimeError("worker died")

    emc._measure = boom
    try:
        by = _by(_review(_board_netlist(), pr=_project("decoupling"))["emc"])
    finally:
        emc._measure = real
    assert set(by) == {"review_check_failed", "connector_no_esd"} and len(by["review_check_failed"]) == 1, by


def test_kicad_tool_returns_emc_apart():
    if not _have_kicad():
        print("SKIP (no KiCad)")
        return
    from copper_kicad.tools import verify_tools
    board = _project("decoupling").dir
    real = DR.load_netlist
    DR.load_netlist = lambda _pr: _board_netlist().dict()
    try:
        d = verify_tools.design_review(checks=["emc"], project=str(board), limit=1)
    finally:
        DR.load_netlist = real
    assert d.data["emc"]["count"] == 2 and len(d.data["emc"]["findings"]) == 1, d.data["emc"]
    assert not d.data["findings"] and "emc: 2 finding(s)" in d.summary, d.summary


TESTS = [v for k, v in list(globals().items()) if k.startswith("test_") and callable(v)]


def main() -> int:
    wanted = sys.argv[1:]
    try:
        ran = [t for t in TESTS if not wanted or t.__name__ in wanted]
        for t in ran:
            t()
            print(f"PASS {t.__name__}")
        print(f"\n{len(ran)} passed")
        return 0
    finally:
        shutil.rmtree(_TMP, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
