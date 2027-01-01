"""Design intent (field Serves): parsing, inference guards, layout / placement anchors, board distances."""
from __future__ import annotations

import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
os.environ.setdefault("COPPER_HOME", tempfile.mkdtemp(prefix="copper-test-home-"))
os.environ.setdefault("KICAD_CONFIG_HOME", tempfile.mkdtemp(prefix="copper-kicfg-"))
from copper_kicad import intent as I  # noqa: E402
from copper_kicad.pcb import place  # noqa: E402


def _nl(**fields):
    n = lambda r, p, nm="", t="passive": {"ref": r, "pin": p, "pin_name": nm, "pin_type": t}            # noqa: E731
    return {"components": {r: {"value": v, "fields": {I.FIELD: fields[r]} if r in fields else {}}
                           for r, v in {"U1": "buck", "U2": "drv", "C1": "100nF", "C2": "100nF"}.items()},
            "nets": {"+5V": [n("U1", "1", "VIN", "power_in"), n("U2", "8", "VDD", "power_in"), n("C1", "1"), n("C2", "1")],
                     "GND": [n("U1", "2", "GND", "power_in"), n("U2", "4", "GND", "power_in"), n("C1", "2"), n("C2", "2")]}}


def _fp(ref, x, y, pads, rot=0, **kw):
    # as in a real snapshot: pad x / y repeat the local offset
    pl = [{"num": n, "net": net, "fn": fn, "lx": lx, "ly": ly, "x": lx, "y": ly, "w": 0.6, "h": 0.6} for n, net, fn, lx, ly in pads]
    return {"ref": ref, "x": x, "y": y, "rot": rot, "side": "top", "pad_list": pl, "lbbox": [-2, -2, 2, 2],
            "footprint": "Package_SO:SOIC-8" if ref[0] == "U" else "Capacitor_SMD:C_0603", **kw}


def _board(c1x):
    ic = lambda r, x, p, fn: _fp(r, x, 0, [(p, "+5V", fn, -1, 0), ("9", "GND", "GND", 1, 0), ("7", "/S", "S", 0, 1)])   # noqa: E731
    cap = lambda r, x, **k: _fp(r, x, 0, [("1", "+5V", "", 0.8, 0), ("2", "GND", "", -0.8, 0)], **k)                  # noqa: E731
    return {"footprints": [ic("U1", 50, "1", "VIN"), ic("U2", 100, "8", "VDD"),
                           cap("C1", c1x, fields={I.FIELD: "U2.VDD"}), cap("C2", 47, fields={I.FIELD: "U1.VIN"})]}


def test_parse():
    assert I.parse("U1.VIN") == ("U1", "VIN", None)
    assert I.parse("U1.VIN <=3mm") == ("U1", "VIN", 3.0)
    assert I.parse("U1.3.3V") == ("U1", "3.3V", None)
    assert I.parse("U1") is None and I.parse("") is None
    assert I.rename("ldo.VI <=2mm", {"ldo": "U4"}) == "U4.VI <=2mm"


def test_distance_is_on_the_board_not_in_the_footprint():
    nl = _nl(C1="U2.VDD", C2="U1.VIN")
    r = I.check(nl, _board(96))
    mm = {s["ref"]: s["mm"] for s in r["stated"]}
    assert mm == {"C1": 1.6, "C2": 0.6}, mm                    # 99 - 96.8 - 0.6, 49 - 47.8 - 0.6
    assert not r["findings"]
    far = I.check(nl, _board(60))
    assert [f["type"] for f in far["findings"]] == ["intent_far"] and far["findings"][0]["items"] == ["C1", "U2"]


def test_rotated_pad_position():
    b = _board(96)
    b["footprints"][2].update(rot=180)                         # pad 1 now on the far side: 99 - 95.2 - 0.6
    assert {s["ref"]: s["mm"] for s in I.check(_nl(C1="U2.VDD"), b)["stated"]} == {"C1": 3.2}


def test_pad_function_with_number_suffix():
    b = _board(60)
    b["footprints"][1]["pad_list"][0]["fn"] = "VDD_8"          # what KiCad 10 writes on the pad
    parts = [place.Part(d) for d in b["footprints"]]
    place.classify(parts)
    assert {p.ref: p.anchor[0].ref for p in parts if p.ref[0] == "C"}["C1"] == "U2"
    assert I.pin_matches("VDD", "8", "VDD_8") and not I.pin_matches("VDD", "8", "VDD_9")


def test_broken_and_missing_statements():
    f = I.check(_nl(C1="U9.VDD"))["findings"]
    assert {(x["type"], x["items"][0]) for x in f} == {("intent_broken", "C1"), ("intent_missing", "C2")}
    assert I.check(_nl(C1="U1.NOPE", C2="U1.VIN"))["findings"][0]["type"] == "intent_broken"


def test_ambiguous_rail_is_never_guessed():
    got = I.infer(_nl(), [])
    assert [(p["ref"], p["confidence"], p["serves"]) for p in got] == [("C1", "low", None), ("C2", "low", None)]


def test_placement_anchor_follows_the_statement():
    parts = [place.Part(d) for d in _board(60)["footprints"]]
    place.classify(parts)
    a = {p.ref: (p.role, p.anchor[0].ref, p.anchor[1]["num"]) for p in parts if p.ref[0] == "C"}
    assert a == {"C1": ("decap", "U2", "8"), "C2": ("decap", "U1", "1")}
    swapped = _board(60)
    swapped["footprints"][2]["fields"][I.FIELD], swapped["footprints"][3]["fields"][I.FIELD] = "U1.VIN", "U2.VDD"
    parts = [place.Part(d) for d in swapped["footprints"]]
    place.classify(parts)
    assert {p.ref: p.anchor[0].ref for p in parts if p.ref[0] == "C"} == {"C1": "U1", "C2": "U2"}


def test_load_connector_is_an_output_and_holes_stand_in_a_column():
    """A connector that a transistor switches is titled OUTPUT although it carries the supply; mounting holes share one frame."""
    from copper_kicad.kicad import env
    from copper_kicad.project import Project
    from copper_kicad.sch import ops as O
    from copper_kicad.sch.pro import engine
    try:
        env.run(["version"])
    except Exception as e:                                                                              # noqa: BLE001
        raise unittest.SkipTest(f"needs KiCad: {e}")
    d = Path(tempfile.mkdtemp(prefix="copper-intent-")) / "load"
    d.mkdir()
    pr = Project(d, "load")
    parts = [("Connector_Generic:Conn_01x02", "J1", "VIN"), ("Connector_Generic:Conn_01x02", "J2", "LAMP"),
             ("Timer:NE555D", "U1", "NE555D"), ("Transistor_FET:2N7002", "Q1", "2N7002"), ("Device:R", "R1", "100"),
             *(("Mechanical:MountingHole", f"H{i}", "MountingHole") for i in (1, 2, 3))]
    nets = {"+12V": ["J1.1", "J2.1", "U1.VCC"], "GND": ["J1.2", "Q1.S", "U1.GND"], "LAMP_N": ["J2.2", "Q1.D"],
            "GATE": ["Q1.G", "R1.1"], "DRV": ["R1.2", "U1.3"]}
    O.apply_ops(pr, [{"op": "place", "lib_id": lib, "ref": r, "value": v} for lib, r, v in parts]
                + [{"op": "connect", "pin": p, "net": n} for n, ps in nets.items() for p in ps])
    engine.relayout(pr, force=True, style="pro2")
    text = pr.sch.read_text(encoding="utf-8")
    titles = re.findall(r'\(text(?:_box)? "([^"]*)"', text)
    assert "OUTPUT  LAMP" in titles and "POWER INPUT  VIN" in titles and titles.count("MOUNTING HOLES") == 1, titles
    holes = re.findall(r'\(symbol\s+\(lib_id "[^"]*:MountingHole"\)\s+\(at ([\d.]+) ([\d.]+)', text)
    assert len(holes) == 3 and len({x for x, _ in holes}) == 1 and len({y for _, y in holes}) == 3, holes


def test_routed_target_warns_before_moving():
    nl = _nl(C1="U2.VDD", C2="U1.VIN")
    b = _board(60)
    # unrouted control keeps the auto-place hint
    unrouted = I.check(nl, b)
    f0 = [f for f in unrouted["findings"] if f["type"] == "intent_far"][0]
    assert "pcb_place(auto=true, refs=['C1'])" in f0["fix"], f0
    # routed target warns to checkpoint and reroute affected nets
    b_routed = dict(b, track_segs=[[60.8, 0.0, 65.0, 0.0, 0.125, "F.Cu"]])
    routed = I.check(nl, b_routed)
    f1 = [f for f in routed["findings"] if f["type"] == "intent_far"][0]
    assert f1["fix"] == "Checkpoint first; moving C1 can disconnect its traces. Move it, check DRC and reroute affected nets until none are open.", f1


def test_distance_metric_label_and_via_does_not_change_ground_mm():
    from copper_kicad.tools import intent_tools
    # vertical pad pair: centers 5.0 mm apart, pad heights 1.39 + 1.50 -> box gap 3.555 mm
    nl = _nl(C1="U2.VDD <=3mm")
    b = {"footprints": [
        {"ref": "U2", "x": 112.1475, "y": 103.5, "rot": 0, "side": "top", "lbbox": [-2, -2, 2, 2],
         "footprint": "Package_SO:SOIC-8",
         "pad_list": [{"num": "8", "net": "+5V", "fn": "VDD", "lx": 0, "ly": 0, "x": 0, "y": 0, "w": 1.0, "h": 1.39},
                      {"num": "4", "net": "GND", "fn": "GND", "lx": 3, "ly": 0, "x": 3, "y": 0, "w": 1.0, "h": 1.39}]},
        {"ref": "C1", "x": 112.35, "y": 108.5, "rot": 0, "side": "top", "lbbox": [-1, -1, 1, 1],
         "footprint": "Capacitor_SMD:C_0603", "fields": {I.FIELD: "U2.VDD <=3mm"},
         "pad_list": [{"num": "1", "net": "+5V", "fn": "", "lx": 0, "ly": 0, "x": 0, "y": 0, "w": 1.0, "h": 1.50},
                      {"num": "2", "net": "GND", "fn": "", "lx": 0, "ly": 2, "x": 0, "y": 2, "w": 1.0, "h": 1.50}]},
    ]}
    r = I.check(nl, b)
    s = r["stated"][0]
    assert s["distance_metric"] == "edge-to-edge between pad bounding boxes", s
    assert s["mm"] == round(5.0 - (1.39 + 1.50) / 2, 2), s
    f = [x for x in r["findings"] if x["type"] == "intent_far"][0]
    assert "edge-to-edge between pad bounding boxes" in f["message"], f
    # adding a closer GND via must not change ground_mm
    b_via = dict(b, track_segs=[[112.35, 110.6, 112.35, 110.6, 0.3, "*"]])
    r_via = I.check(nl, b_via)
    assert r_via["stated"][0]["ground_mm"] == s["ground_mm"], (r_via["stated"][0], s)
    from copper_kicad.mcp import registry
    doc = registry.TOOLS["intent"].description
    assert "pad edges (pad boxes)" in doc and "not routed length or distance to a via" in doc, doc


if __name__ == "__main__":
    import traceback
    fails = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"PASS {name}")
            except unittest.SkipTest as e:
                print(f"SKIP {name}: {e}")
            except Exception:                                                                           # noqa: BLE001
                fails += 1
                traceback.print_exc()
                print(f"FAIL {name}")
    sys.exit(1 if fails else 0)
