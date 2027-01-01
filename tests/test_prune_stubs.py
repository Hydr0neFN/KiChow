"""The clean-up of dead track ends after pcb_route, on a board written by this test (needs KiCad's pcbnew)."""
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

NETS = ["", "A", "B", "C"]


def _pad(ref, net, x, y):
    return (f'(footprint "t:P" (layer "F.Cu") (uuid "{uuid.uuid4()}") (at {x} {y}) '
            f'(property "Reference" "{ref}" (at 0 0 0) (layer "F.SilkS") (uuid "{uuid.uuid4()}")) '
            f'(pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu") (net {NETS.index(net)} "{net}") (uuid "{uuid.uuid4()}")))')


def _seg(net, x0, y0, x1, y1):
    return (f'(segment (start {x0} {y0}) (end {x1} {y1}) (width 0.3) (layer "F.Cu") (net {NETS.index(net)}) '
            f'(uuid "{uuid.uuid4()}"))')


def _board() -> Path:
    items = [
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
                 + nets + "\n" + "\n".join(items) + "\n)\n", encoding="utf-8")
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
