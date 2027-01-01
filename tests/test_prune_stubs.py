"""Dead track ends, an empty route and a narrow pour island, on boards written by this test (needs KiCad's pcbnew)."""
from __future__ import annotations

import os
import re
import sys
import tempfile
import uuid
from pathlib import Path

os.environ.setdefault("COPPER_HOME", tempfile.mkdtemp(prefix="copper-test-home-"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from copper_kicad.mcp.registry import ToolError  # noqa: E402
from copper_kicad.pcb import worker  # noqa: E402

NETS = ["", "A", "B", "C", "GND"]


def _pad(ref, net, x, y, size=1):
    return (f'(footprint "t:P" (layer "F.Cu") (uuid "{uuid.uuid4()}") (at {x} {y}) '
            f'(property "Reference" "{ref}" (at 0 0 0) (layer "F.SilkS") (uuid "{uuid.uuid4()}")) '
            f'(pad "1" smd rect (at 0 0) (size {size} {size}) (layers "F.Cu") (net {NETS.index(net)} "{net}") (uuid "{uuid.uuid4()}")))')


def _seg(net, x0, y0, x1, y1):
    return (f'(segment (start {x0} {y0}) (end {x1} {y1}) (width 0.3) (layer "F.Cu") (net {NETS.index(net)}) '
            f'(uuid "{uuid.uuid4()}"))')


def _board(items=None, edge="") -> Path:
    items = items or [
        # A: the long track runs 2 mm past the place where the next track joins it, and P2 has a dead branch
        _pad("P1", "A", 100, 100), _pad("P2", "A", 108, 105),
        _seg("A", 100, 100, 110, 100), _seg("A", 108, 100, 108, 105), _seg("A", 108, 105, 115, 105), _seg("A", 115, 105, 115, 110),
        # B: a dead track that only crosses the live one: there is no safe place to cut it
        _pad("P3", "B", 130, 100), _pad("P4", "B", 140, 100), _seg("B", 130, 100, 140, 100), _seg("B", 135, 95, 135, 105),
        # C: clean
        _pad("P5", "C", 100, 120), _pad("P6", "C", 110, 120), _seg("C", 100, 120, 110, 120)]
    nets = " ".join(f'(net {i} "{n}")' for i, n in enumerate(NETS))
    f = Path(tempfile.mkdtemp(prefix="stubs-")) / "b.kicad_pcb"
    f.write_text('(kicad_pcb (version 20241229) (generator "test") (general (thickness 1.6)) (paper "A4") '
                 '(layers (0 "F.Cu" signal) (2 "B.Cu" signal) (5 "F.SilkS" user) (25 "Edge.Cuts" user)) '
                 + nets + "\n" + edge + "\n".join(items) + "\n)\n", encoding="utf-8")
    return f


def _run(f: Path, **a) -> dict:
    return worker.run("board", {"pcb": str(f), "ops": [{"op": "prune_stubs", **a}], "save": True, "by_net": True})


def _count(f: Path) -> int:
    return len(re.findall(r"\(segment\b", f.read_text(encoding="utf-8")))


def test_overhang_is_cut_back_and_dead_branch_deleted():
    f = _board()
    before = worker.run("board", {"pcb": str(f), "ops": [{"op": "track_keys"}], "by_net": True})["after"]
    r = _run(f)
    got = r["results"][0]
    assert got["trimmed"] == [["A", 110.0, 100.0, 108.0, 100.0]], got
    assert got["pruned"] == 2 and got["deleted"] == {"A": {"tracks": 2, "vias": 0}}, got
    assert _count(f) == 5
    assert before["unconnected"] == r["after"]["unconnected"] == 0, (before, r["after"])
    again = _run(f)["results"][0]
    assert not again["pruned"] and not again["trimmed"], again


def test_copper_from_before_the_call_and_skipped_nets_stay():
    f = _board()
    keys = worker.run("board", {"pcb": str(f), "ops": [{"op": "track_keys"}]})["results"][0]["keys"]
    for a in ({"keep": keys}, {"skip": ["A"]}):
        got = _run(f, **a)["results"][0]
        assert not got["pruned"] and not got["trimmed"] and _count(f) == 7, (a, got)


def _edge(x0, y0, x1, y1):
    return (f'(gr_rect (start {x0} {y0}) (end {x1} {y1}) (stroke (width 0.05) (type default)) (fill no) '
            f'(layer "Edge.Cuts") (uuid "{uuid.uuid4()}"))\n')


def test_narrow_pour_island_gets_its_via():
    # a ring of net A leaves a strip of ground 0.8 mm high: the only free places lie between the points of a 0.25 mm grid
    ring = [(108, 109.2), (114, 109.2), (114, 110.8), (108, 110.8), (108, 109.2)]
    f = _board([_pad("P1", "GND", 108.9, 110, 0.5), _pad("P2", "GND", 120, 120), _pad("P3", "A", 114, 109.2, 0.2)]
               + [_seg("A", *a, *b).replace("(width 0.3)", "(width 0.2)") for a, b in zip(ring, ring[1:])], _edge(100, 100, 130, 130))
    r = worker.run("board", {"pcb": str(f), "ops": [
        {"op": "zone", "net": "GND", "layers": ["F.Cu", "B.Cu"], "clearance": 0.3, "pad_connection": "solid"},
        {"op": "pour_repair", "net": "GND", "fix_thermals": False}, {"op": "fill"}], "save": True, "by_net": True})
    got = r["results"][1]
    joined = [v for v in got["island_vias"] if "P1.1" in v["pads"]]
    assert len(joined) == 1 and not got["unfixed_islands"], got
    x, y = joined[0]["at"][:2]
    assert abs(y - 110) <= 0.15 and x - 0.15 > 109.15, joined         # clear of the ring, and the drill is not in the pad
    assert not (r["after"].get("unconnected_by_net") or {}).get("GND"), r["after"]


def test_route_with_only_ignored_nets_open_does_not_start_the_router():
    from copper_kicad import project
    from copper_kicad.pcb import freerouting, route
    f = _board([_pad("P1", "A", 105, 105), _pad("P2", "A", 110, 105), _seg("A", 105, 105, 110, 105),
                _pad("P3", "GND", 105, 110), _pad("P4", "GND", 110, 110)], _edge(100, 100, 130, 130))
    f.with_suffix(".kicad_pro").write_text("{}", encoding="utf-8")
    orig, before = freerouting.run, f.read_bytes()

    def no_router(*_a, **_k):
        raise AssertionError("Freerouting was started")
    freerouting.run = no_router
    try:
        r = route.autoroute(project.resolve(str(f.parent)), ignore_nets=["GND"])
    finally:
        freerouting.run = orig
    assert r["nothing_to_route"] and r["nets_left_open"] == ["GND"] and r["unrouted_after"] == 1, r
    assert f.read_bytes() == before


if __name__ == "__main__":
    fails = 0
    try:
        worker.run("board", {"pcb": str(_board()), "ops": [{"op": "track_keys"}]})
    except ToolError as e:
        if e.code not in ("KICAD_NOT_FOUND", "NO_KICAD_PYTHON"):
            raise
        print(f"SKIP all: {e}")
        sys.exit(0)
    for name, fn in [(k, v) for k, v in list(globals().items()) if k.startswith("test_") and callable(v)]:
        try:
            fn()
            print(f"PASS {name}")
        except Exception as e:  # noqa: BLE001
            fails += 1
            import traceback
            traceback.print_exc()
            print(f"FAIL {name}: {type(e).__name__}: {str(e)[:400]}")
    sys.exit(1 if fails else 0)
