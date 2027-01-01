"""Copper-to-hole gaps inside one footprint, read from the .kicad_mod text (no pcbnew needed).

Supplier footprints can put a pad closer to a locating hole than the project's rule allows. Every board with that
part then fails DRC (hole_clearance), whatever the layout. parts_import says so before the part is placed."""
from __future__ import annotations

import json
import math
from pathlib import Path

from .. import sexpr
from ..kicad import env
from ..mcp.registry import ToolError
from ..pcb.guided.geom import seg_seg_dist

KICAD_DEFAULT = 0.25      # KiCad's own min_hole_clearance when the project file does not name one
_COPPER = ("F.Cu", "B.Cu", "*.Cu", "F&B.Cu")


def footprint_file(fp_id: str, project_dir: Path | None = None) -> Path | None:
    lib, _, name = (fp_id or "").partition(":")
    if not name:
        return None
    try:
        f = Path(env.find_lib("fp", lib, project_dir).path) / f"{name}.kicad_mod"
    except ToolError:
        return None
    return f if f.exists() else None


def _num(v, default=0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _pads(tree) -> list[dict]:
    out = []
    for p in sexpr.find_all(tree, "pad"):
        if len(p) < 4:
            continue
        at = sexpr.find(p, "at") or [None, 0, 0]
        size = sexpr.find(p, "size") or [None, 0, 0]
        a = math.radians(_num(at[3]) if len(at) > 3 else 0.0)
        pad = {"num": str(p[1]), "type": str(p[2]), "shape": str(p[3]), "x": _num(at[1]), "y": _num(at[2]),
               "cos": math.cos(a), "sin": math.sin(a), "hw": _num(size[1]) / 2, "hh": _num(size[2]) / 2,
               "off": (0.0, 0.0), "hole": None, "polys": []}
        layers = [str(x) for x in (sexpr.find(p, "layers") or [None])[1:]]
        pad["copper"] = pad["type"] != "np_thru_hole" and any(x in _COPPER for x in layers)
        small = min(pad["hw"], pad["hh"])
        pad["r"] = {"circle": small, "oval": small}.get(pad["shape"], 0.0)
        if pad["shape"] == "roundrect":
            pad["r"] = min(small, 2 * small * _num((sexpr.find(p, "roundrect_rratio") or [None, 0.25])[1], 0.25))
        drill = sexpr.find(p, "drill")
        if drill:
            off = sexpr.find(drill, "offset")
            if off:
                pad["off"] = (_num(off[1]), _num(off[2]))
            dims = [_num(x, None) for x in drill[1:] if not isinstance(x, list) and str(x) != "oval"]
            dims = [d for d in dims if d]
            if dims:
                w, h = dims[0], dims[-1]
                r = min(w, h) / 2
                pad["hole"] = (w / 2 - r, h / 2 - r, r)        # half length along local x / y, radius
        if pad["shape"] == "custom":
            opts = sexpr.find(p, "options") or []
            if str((sexpr.find(opts, "anchor") or [None, "circle"])[1]) == "circle":
                pad["r"] = small
            for g in sexpr.find_all(sexpr.find(p, "primitives") or [], "gr_poly"):
                pts = [(_num(q[1]), _num(q[2])) for q in sexpr.find_all(sexpr.find(g, "pts") or [], "xy")]
                if len(pts) > 2:
                    pad["polys"].append((pts, _num((sexpr.find(g, "width") or [None, 0])[1]) / 2))
        out.append(pad)
    return out


def _inside(x, y, poly) -> bool:
    hit = False
    for (x1, y1), (x2, y2) in zip(poly, poly[1:] + poly[:1]):
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            hit = not hit
    return hit


def _dist(seg, poly) -> float:
    """Distance of a segment to a filled polygon."""
    if _inside(seg[0], seg[1], poly) or _inside(seg[2], seg[3], poly):
        return 0.0
    return min(seg_seg_dist(*seg, *a, *b) for a, b in zip(poly, poly[1:] + poly[:1]))


def _gap(hole_pad: dict, pad: dict) -> float:
    """Edge of the hole of hole_pad to the copper of pad, in the local frame of pad."""
    hx, hy, r = hole_pad["hole"]
    ends = []
    for s in (-1, 1):
        lx, ly = s * hx, s * hy
        # KiCad's y axis points down, its angles are counter-clockwise
        gx = hole_pad["x"] + lx * hole_pad["cos"] + ly * hole_pad["sin"] - pad["x"]
        gy = hole_pad["y"] - lx * hole_pad["sin"] + ly * hole_pad["cos"] - pad["y"]
        ends += [gx * pad["cos"] - gy * pad["sin"], gx * pad["sin"] + gy * pad["cos"]]
    ox, oy = pad["off"]
    w, h = pad["hw"] - pad["r"], pad["hh"] - pad["r"]
    box = [(ox - w, oy - h), (ox + w, oy - h), (ox + w, oy + h), (ox - w, oy + h)]
    d = _dist(ends, box) - pad["r"]
    for pts, grow in pad["polys"]:
        d = min(d, _dist(ends, [(x + ox, y + oy) for x, y in pts]) - grow)
    return d - r


def gaps(text: str) -> list[dict]:
    """[{hole, pad, gap_mm}] of every hole against the copper of every pad of another number, smallest first."""
    pads = _pads(sexpr.loads(text))
    out = []
    for h in pads:
        if not h["hole"]:
            continue
        for p in pads:
            if p is h or not p["copper"] or (p["num"] and p["num"] == h["num"]):
                continue
            name = h["num"] or ("unplated hole" if h["type"] == "np_thru_hole" else "hole")
            out.append({"hole": f"{name} at {h['x']:g},{h['y']:g}", "pad": p["num"] or f"at {p['x']:g},{p['y']:g}",
                        "gap_mm": round(max(0.0, _gap(h, p)), 4)})
    return sorted(out, key=lambda g: g["gap_mm"])


def limit(pr) -> float:
    """The project's copper-to-hole minimum: the larger of the board setup and the custom rules."""
    from ..pcb.guided.model import dru_minimums
    try:
        rules = json.loads(pr.pro.read_text(encoding="utf-8"))["board"]["design_settings"]["rules"]
        v = _num(rules.get("min_hole_clearance"), KICAD_DEFAULT)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        v = KICAD_DEFAULT
    return max(v, dru_minimums(pr.pro.with_suffix(".kicad_dru")).get("hole_clearance", 0.0))


def check(pr, fp_id: str) -> dict | None:
    """None when the footprint meets the rule (or cannot be read), else {limit_mm, min_gap_mm, count, worst}."""
    f = footprint_file(fp_id, pr.dir)
    need = limit(pr)
    if f is None or need <= 0:
        return None
    bad = [g for g in gaps(f.read_text(encoding="utf-8", errors="replace")) if g["gap_mm"] < need - 1e-4]
    if not bad:
        return None
    return {"limit_mm": round(need, 4), "min_gap_mm": bad[0]["gap_mm"], "count": len(bad), "worst": bad[:4]}


def note(fp_id: str, c: dict) -> str:
    w = c["worst"][0]
    return (f"footprint {fp_id}: {c['count']} pad(s) are closer to a hole than this project's {c['limit_mm']:g} mm rule "
            f"(pad {w['pad']} to {w['hole']}: {w['gap_mm']:g} mm), so every board with it fails DRC hole_clearance. "
            "Choose another part or footprint (parts_search for the same function, a KiCad stock footprint if one fits)")
