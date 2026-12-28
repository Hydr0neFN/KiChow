"""Measured fab-capability check against a profile's published limits.

Pure Python (no pcbnew import): measurements come from the pcbnew worker op
``fab_measure`` and stackup metadata from the board s-expression. Profiles
without a ``capabilities`` key produce a note and no rows.
"""
from __future__ import annotations

import math
from pathlib import Path

from .. import sexpr
from ..mcp.registry import ToolError
from . import fab_profiles as FP

MAX_PLACES = 3
EPS = 1e-6


def _r(v, digits: int = 4):
    if v is None:
        return None
    if isinstance(v, float):
        return round(v, digits)
    return v


def _fmt_num(v) -> str:
    if v is None:
        return "none"
    if isinstance(v, bool):
        return str(v).lower()
    if isinstance(v, float):
        return f"{v:.4g}"
    if isinstance(v, (list, tuple)):
        return "x".join(_fmt_num(x) for x in v)
    return str(v)


def _oz_from_mm(thickness_mm: float) -> float:
    """Standard PCB foil thickness in mm -> oz/ft^2 (1 oz = 0.035 mm)."""
    if thickness_mm <= 0:
        return 1.0
    for mm_val, oz in ((0.035, 1), (0.070, 2), (0.0875, 2.5), (0.1225, 3.5), (0.1575, 4.5)):
        if abs(thickness_mm - mm_val) <= 0.008:
            return float(oz)
    return round(thickness_mm / 0.035, 1)


def read_stackup(pcb_path: str | Path) -> dict:
    """Read outer copper weight and soldermask color from a .kicad_pcb file.

    Returns ``{"copper_oz": float, "copper_oz_source": "stackup"|"default",
    "mask_color": str|None}``.
    """
    out = {"copper_oz": 1.0, "copper_oz_source": "default", "mask_color": None, "copper_layers": 2}
    try:
        text = Path(pcb_path).read_text(encoding="utf-8", errors="replace")
        tree = sexpr.loads(text)
    except Exception:  # noqa: BLE001
        return out
    layers_node = sexpr.find(tree, "layers")
    if layers_node:
        cu = [n for n in layers_node[1:] if isinstance(n, list) and len(n) >= 3 and str(n[1]).endswith(".Cu")]
        if cu:
            out["copper_layers"] = len(cu)
    setup = sexpr.find(tree, "setup")
    stackup = sexpr.find(setup, "stackup") if setup else None
    if not stackup:
        return out
    copper_mm = []
    colors = []
    for node in sexpr.find_all(stackup, "layer"):
        if len(node) < 2:
            continue
        lname = str(node[1])
        typ = sexpr.find(node, "type")
        tname = str(typ[1]).lower() if typ and len(typ) > 1 else ""
        if lname in ("F.Cu", "B.Cu") and (tname == "copper" or not tname):
            th = sexpr.find(node, "thickness")
            if th and len(th) > 1:
                try:
                    val = float(th[1])
                    if val > 0:
                        copper_mm.append(val)
                except (TypeError, ValueError):
                    pass
        if lname in ("F.Mask", "B.Mask") or "solder mask" in tname:
            col = sexpr.find(node, "color")
            if col and len(col) > 1:
                colors.append(str(col[1]).strip().lower())
    if copper_mm:
        out["copper_oz"] = _oz_from_mm(max(copper_mm))
        out["copper_oz_source"] = "stackup"
    if colors:
        # If either side is black or white, apply the stricter mask color.
        if "black" in colors:
            out["mask_color"] = "black"
        elif "white" in colors:
            out["mask_color"] = "white"
        else:
            out["mask_color"] = colors[0]
    return out


def _layer_class(layer_count: int, layers_cfg: dict | None = None) -> str:
    """The ``layers`` key for this board: the exact layer count when the profile has it, else its class."""
    if str(layer_count) in (layers_cfg or {}):
        return str(layer_count)
    return "2" if layer_count <= 2 else "multilayer"


def _copper_key(copper_oz: float, copper_table: dict) -> str | None:
    """The table key for exactly this weight; None when the profile has no data for it."""
    if not copper_table:
        return "1"
    return next((k for k in copper_table if abs(float(k) - copper_oz) < EPS), None)


SILK_FIX = 'pcb_edit(ops=[{"op":"silk_fix"}])'


def _resolve_limits(cap: dict, layer_count: int, copper_oz: float, mask_color: str | None) -> tuple[dict, str, str]:
    """Merge common, layer-class, and copper-weight capability limits."""
    layers_cfg = cap.get("layers") or {}
    lcls = _layer_class(layer_count, layers_cfg)
    merged = dict(cap.get("common") or {})
    lcfg = layers_cfg.get(lcls) or {}       # no data for this layer count: never another count's limits
    for k, v in lcfg.items():
        if k not in ("copper", "board_max_by_layers"):
            merged[k] = v
    by_n = lcfg.get("board_max_by_layers") or {}
    if by_n:
        if str(layer_count) in by_n:
            merged["board_max_mm"] = by_n[str(layer_count)]
        else:
            # Largest defined layer count <= actual layer_count.
            avail = sorted((int(k), v) for k, v in by_n.items() if str(k).isdigit())
            chosen = None
            for n, v in avail:
                if layer_count >= n:
                    chosen = v
            if chosen is not None:
                merged["board_max_mm"] = chosen
    cu_table = lcfg.get("copper") or {}
    ck = _copper_key(copper_oz, cu_table)
    if ck in cu_table:
        merged.update(cu_table[ck])
    # Select mask bridge limit according to soldermask color.
    # A profile that names no pad-to-track limit for this weight uses the track spacing one.
    if "track_space_min_mm" in merged:
        merged.setdefault("pad_to_track_min_mm", merged["track_space_min_mm"])
    if mask_color in ("black", "white") and "mask_bridge_bw_min_mm" in merged:
        merged["mask_bridge_active_min_mm"] = merged["mask_bridge_bw_min_mm"]
    elif "mask_bridge_min_mm" in merged:
        merged["mask_bridge_active_min_mm"] = merged["mask_bridge_min_mm"]
    return merged, lcls, ck


def _places(items: list[dict] | None) -> list[dict]:
    out = []
    for p in (items or [])[:MAX_PLACES]:
        row = {"at": str(p.get("at") or ""), "x": _r(p.get("x")), "y": _r(p.get("y"))}
        if p.get("layer"):
            row["layer"] = p["layer"]
        out.append(row)
    return out


def _judge_min(rule: str, items: list[dict] | None, min_lim: float | None,
               rec_lim: float | None = None, fix: str = "", advice_only: bool = False,
               advice_fix: str = "", skip_empty: bool = True) -> dict | None:
    """Judge items where larger values are better (widths, clearances, rings)."""
    if min_lim is None and rec_lim is None:
        return None
    if not items:
        if skip_empty:
            return {"rule": rule, "limit": _r(min_lim if min_lim is not None else rec_lim),
                    "value": None, "status": "skip", "count": 0, "places": []}
        return None
    # Sort ascending by value (worst first).
    valid = sorted((it for it in items if it.get("v") is not None), key=lambda it: it["v"])
    if not valid:
        return {"rule": rule, "limit": _r(min_lim if min_lim is not None else rec_lim),
                "value": None, "status": "skip", "count": 0, "places": []}
    worst = valid[0]["v"]
    lim = min_lim if min_lim is not None else rec_lim
    if advice_only:
        hits = [it for it in valid if it["v"] < lim - EPS]
        row = {"rule": rule, "limit": _r(lim), "value": _r(worst),
               "status": "advice" if hits else "pass",
               "count": len(hits), "places": _places(hits) if hits else []}
        if hits:
            row["fix"] = advice_fix or fix
        return row
    fails = [it for it in valid if min_lim is not None and it["v"] < min_lim - EPS]
    if fails:
        row = {"rule": rule, "limit": _r(min_lim), "value": _r(worst),
               "status": "fail", "count": len(fails), "places": _places(fails), "fix": fix}
        if rec_lim is not None:
            row["recommended"] = _r(rec_lim)
        return row
    if rec_lim is not None:
        advs = [it for it in valid if it["v"] < rec_lim - EPS]
        if advs:
            return {"rule": rule, "limit": _r(min_lim), "recommended": _r(rec_lim),
                    "value": _r(worst), "status": "advice", "count": len(advs),
                    "places": _places(advs), "fix": advice_fix or fix}
    row = {"rule": rule, "limit": _r(min_lim), "value": _r(worst),
           "status": "pass", "count": 0, "places": []}
    if rec_lim is not None:
        row["recommended"] = _r(rec_lim)
    return row


def _judge_max(rule: str, items: list[dict] | None, max_lim: float | None,
               fix: str = "", advice_only: bool = False) -> dict | None:
    """Judge items where smaller values are better (max drill, plugged via hole diameter)."""
    if max_lim is None:
        return None
    valid = sorted((it for it in (items or []) if it.get("v") is not None), key=lambda it: -it["v"])
    if not valid:
        return {"rule": rule, "limit": _r(max_lim), "value": None, "status": "skip", "count": 0, "places": []}
    worst = valid[0]["v"]
    hits = [it for it in valid if it["v"] > max_lim + EPS]
    if hits:
        return {"rule": rule, "limit": _r(max_lim), "value": _r(worst),
                "status": "advice" if advice_only else "fail",
                "count": len(hits), "places": _places(hits), "fix": fix}
    return {"rule": rule, "limit": _r(max_lim), "value": _r(worst),
            "status": "pass", "count": 0, "places": []}


def _judge_min_from_stat(rule: str, stat: dict | None, min_lim: float | None,
                         rec_lim: float | None = None, fix: str = "", advice_only: bool = False,
                         advice_fix: str = "") -> dict | None:
    """Judge a pre-aggregated metric {worst, fail_count, advice_count, places, advice_places}."""
    if min_lim is None and rec_lim is None:
        return None
    if not stat or stat.get("worst") is None:
        return {"rule": rule, "limit": _r(min_lim if min_lim is not None else rec_lim),
                "value": None, "status": "skip", "count": 0, "places": []}
    worst = stat["worst"]
    if advice_only:
        lim = min_lim if min_lim is not None else rec_lim
        hits = stat.get("hits") or []
        cnt = int(stat.get("count", len(hits)))
        if cnt > 0:
            return {"rule": rule, "limit": _r(lim), "value": _r(worst),
                    "status": "advice", "count": cnt, "places": _places(hits),
                    "fix": advice_fix or fix}
        return {"rule": rule, "limit": _r(lim), "value": _r(worst),
                "status": "pass", "count": 0, "places": []}
    # If the caller provided a raw list of violating/closest items, judge from items for exact counts.
    if "items" in stat:
        return _judge_min(rule, stat["items"], min_lim, rec_lim, fix=fix, advice_fix=advice_fix)
    return _judge_min(rule, [{"v": worst, **(stat.get("places") or [{}])[0]}], min_lim, rec_lim,
                      fix=fix, advice_fix=advice_fix)


def _metric_row(rule: str, measured: dict, min_lim: float | None, rec_lim: float | None = None,
                fix: str = "", advice_only: bool = False, advice_fix: str = "") -> dict | None:
    """Judge a worker measurement entry that may be either a list of items or a summary dict."""
    if min_lim is None and rec_lim is None:      # the fab publishes no limit: nothing to judge
        return None
    val = measured.get(rule)
    if val is None:
        return {
            "rule": rule, "limit": _r(min_lim if min_lim is not None else rec_lim),
            "value": None, "status": "skip", "count": 0, "places": []}
    if isinstance(val, list):
        return _judge_min(rule, val, min_lim, rec_lim, fix=fix, advice_only=advice_only, advice_fix=advice_fix)
    # Summary dict: {"worst": float|None, "items": [...], "total": int}
    items = val.get("items") or []
    worst = val.get("worst")
    if worst is None and not items:
        return {"rule": rule, "limit": _r(min_lim if min_lim is not None else rec_lim),
                "value": None, "status": "skip", "count": 0, "places": []}
    if items:
        row = _judge_min(rule, items, min_lim, rec_lim, fix=fix, advice_only=advice_only, advice_fix=advice_fix)
        if row is not None and row["status"] in ("fail", "advice"):
            # Preserve exact total count reported by the worker when the list was truncated.
            if row["status"] == "fail" and val.get("fail_count") is not None:
                row["count"] = max(row["count"], int(val["fail_count"]))
            elif row["status"] == "advice" and val.get("advice_count") is not None:
                # An advice-only rule has its violations in the worker's fail count.
                total = int(val["advice_count"]) + (int(val.get("fail_count") or 0) if advice_only else 0)
                row["count"] = max(row["count"], total)
            elif val.get("count") is not None:
                row["count"] = max(row["count"], int(val["count"]))
        return row
    lim = min_lim if min_lim is not None else rec_lim
    if advice_only:
        hit = worst < lim - EPS
        row = {"rule": rule, "limit": _r(lim), "value": _r(worst),
               "status": "advice" if hit else "pass",
               "count": int(val.get("count", 1)) if hit else 0, "places": _places(val.get("places")) if hit else []}
        if hit:
            row["fix"] = advice_fix or fix
        return row
    if min_lim is not None and worst < min_lim - EPS:
        row = {"rule": rule, "limit": _r(min_lim), "value": _r(worst),
               "status": "fail", "count": int(val.get("fail_count", val.get("count", 1))),
               "places": _places(val.get("places")), "fix": fix}
        if rec_lim is not None:
            row["recommended"] = _r(rec_lim)
        return row
    if rec_lim is not None and worst < rec_lim - EPS:
        return {"rule": rule, "limit": _r(min_lim), "recommended": _r(rec_lim),
                "value": _r(worst), "status": "advice",
                "count": int(val.get("advice_count", val.get("count", 1))),
                "places": _places(val.get("places")), "fix": advice_fix or fix}
    row = {"rule": rule, "limit": _r(min_lim), "value": _r(worst), "status": "pass", "count": 0, "places": []}
    if rec_lim is not None:
        row["recommended"] = _r(rec_lim)
    return row


def _check_board_size(board: dict, lim: dict) -> list[dict]:
    rows = []
    w, h = board.get("width_mm"), board.get("height_mm")
    bmin = lim.get("board_min_mm")
    bmax = lim.get("board_max_mm")
    if bmin and len(bmin) == 2:
        lim_s = f"{_fmt_num(bmin[0])}x{_fmt_num(bmin[1])}"
        if w is None or h is None:
            rows.append({"rule": "board_size_min", "limit": lim_s, "value": None, "status": "skip", "count": 0, "places": []})
        else:
            ok = w >= bmin[0] - EPS and h >= bmin[1] - EPS
            row = {"rule": "board_size_min", "limit": lim_s, "value": f"{_fmt_num(_r(w, 2))}x{_fmt_num(_r(h, 2))}",
                   "status": "pass" if ok else "fail", "count": 0 if ok else 1, "places": []}
            if not ok:
                row["fix"] = f"make the board outline at least {lim_s} mm (or panelize)"
            rows.append(row)
    if bmax and len(bmax) == 2:
        lim_s = f"{_fmt_num(bmax[0])}x{_fmt_num(bmax[1])}"
        if w is None or h is None:
            rows.append({"rule": "board_size_max", "limit": lim_s, "value": None, "status": "skip", "count": 0, "places": []})
        else:
            # Board can be rotated 90 degrees in production.
            lo_b, hi_b = min(w, h), max(w, h)
            lo_l, hi_l = min(bmax[0], bmax[1]), max(bmax[0], bmax[1])
            ok = lo_b <= lo_l + EPS and hi_b <= hi_l + EPS
            row = {"rule": "board_size_max", "limit": lim_s, "value": f"{_fmt_num(_r(w, 2))}x{_fmt_num(_r(h, 2))}",
                   "status": "pass" if ok else "fail", "count": 0 if ok else 1, "places": []}
            if not ok:
                row["fix"] = f"shrink the board outline to at most {lim_s} mm"
            rows.append(row)
    return rows


def _check_2oz_advice(measured: dict, cap: dict, layer_count: int, copper_oz: float,
                      copper_oz_source: str, mask_color: str | None,
                      has_table: bool = False, copper_key: str | None = "1") -> dict | None:
    """Advice row showing copper weight (from stackup or 1 oz default) and which 2 oz limits would fail."""
    if has_table and copper_key is None:
        return {"rule": "copper_weight", "limit": None, "value": f"{_fmt_num(copper_oz)} oz ({copper_oz_source})",
                "status": "skip", "count": 0, "places": [],
                "note": f"No published limits for {_fmt_num(copper_oz)} oz on {layer_count} layers."}
    if copper_oz > 2.0 + EPS:
        return None
    if copper_oz >= 2.0 - EPS:
        return {"rule": "copper_weight", "limit": "2 oz", "value": f"{_fmt_num(copper_oz)} oz ({copper_oz_source})",
                "status": "pass", "count": 0, "places": []}
    lim2, _, _ = _resolve_limits(cap, layer_count, 2.0, mask_color)
    checks = [
        ("track_width", lim2.get("track_width_min_mm")),
        ("track_spacing", lim2.get("track_space_min_mm")),
        ("pad_to_track", lim2.get("pad_to_track_min_mm")),
        ("pth_annular_ring", lim2.get("pth_annular_min_mm")),
        ("mask_bridge", lim2.get("mask_bridge_active_min_mm")),
    ]
    would_fail = []
    for key, lim_v in checks:
        if lim_v is None:
            continue
        r = _metric_row(key, measured, lim_v)
        if r and r["status"] == "fail":
            would_fail.append(f"{key} {r['value']} < {r['limit']}")
    val_s = f"{_fmt_num(copper_oz)} oz ({copper_oz_source})"
    if would_fail:
        return {"rule": "copper_weight", "limit": "1 oz / 2 oz", "value": val_s,
                "status": "advice", "count": len(would_fail), "places": [],
                "fix": "if ordering 2 oz copper, fix: " + "; ".join(would_fail)}
    return {"rule": "copper_weight", "limit": "1 oz / 2 oz", "value": val_s,
            "status": "pass", "count": 0, "places": []}


def judge(measured: dict, profile: dict, copper_oz: float | None = None,
          copper_oz_source: str = "default", mask_color: str | None = None) -> dict:
    """Evaluate raw measurements against a fab profile's ``capabilities`` key."""
    cap = profile.get("capabilities")
    if not isinstance(cap, dict):
        return {
            "profile": profile.get("name"),
            "label": profile.get("label"),
            "note": f"fab profile '{profile.get('name')}' has no 'capabilities' key — no limits were checked",
            "counts": {"fail": 0, "advice": 0, "pass": 0, "skip": 0},
            "rows": [],
        }

    board = measured.get("board") or {}
    layer_count = int(board.get("copper_layers") or measured.get("copper_layers") or 2)
    oz = float(copper_oz if copper_oz is not None else measured.get("copper_oz") or 1.0)
    oz_src = copper_oz_source if copper_oz is not None else (measured.get("copper_oz_source") or "default")
    mcol = mask_color if mask_color is not None else measured.get("mask_color")

    lim, lcls, ck = _resolve_limits(cap, layer_count, oz, mcol)
    rows: list[dict] = []

    def add(r):
        if r is not None:
            rows.append(r)

    rows.extend(_check_board_size(board, lim))

    add(_metric_row("track_width", measured, lim.get("track_width_min_mm"),
                    fix=f"widen tracks to at least {_fmt_num(lim.get('track_width_min_mm'))} mm"))
    add(_metric_row("track_spacing", measured, lim.get("track_space_min_mm"),
                    fix=f"increase spacing between different-net copper (tracks, vias, pads, zones, graphics) to at least {_fmt_num(lim.get('track_space_min_mm'))} mm"))
    add(_metric_row("pad_to_track", measured, lim.get("pad_to_track_min_mm"),
                    fix=f"move tracks so clearance to different-net pads is at least {_fmt_num(lim.get('pad_to_track_min_mm'))} mm"))
    add(_metric_row("pth_annular_ring", measured, lim.get("pth_annular_min_mm"), lim.get("pth_annular_rec_mm"),
                    fix=f"enlarge the plated pad or shrink the drill so the annular ring is at least {_fmt_num(lim.get('pth_annular_min_mm'))} mm",
                    advice_fix=f"recommended annular ring is {_fmt_num(lim.get('pth_annular_rec_mm'))} mm"))
    add(_metric_row("via_hole", measured, lim.get("via_hole_min_mm"), lim.get("via_hole_rec_mm"),
                    fix=f"enlarge via drill to at least {_fmt_num(lim.get('via_hole_min_mm'))} mm",
                    advice_fix=f"preferred minimum via drill is {_fmt_num(lim.get('via_hole_rec_mm'))} mm"))
    add(_metric_row("via_diameter", measured, lim.get("via_diameter_min_mm"),
                    fix=f"enlarge via diameter to at least {_fmt_num(lim.get('via_diameter_min_mm'))} mm"))
    add(_metric_row("via_diameter_minus_hole", measured, lim.get("via_diameter_minus_hole_min_mm"),
                    fix=f"enlarge via diameter so diameter minus hole is at least {_fmt_num(lim.get('via_diameter_minus_hole_min_mm'))} mm"))
    add(_metric_row("via_hole_to_hole", measured, lim.get("via_hole_to_hole_mm"),
                    fix=f"move vias apart so hole-to-hole gap is at least {_fmt_num(lim.get('via_hole_to_hole_mm'))} mm"))
    add(_metric_row("pad_hole_to_hole", measured, lim.get("pad_hole_to_hole_mm"),
                    fix=f"move pads apart so hole-to-hole gap is at least {_fmt_num(lim.get('pad_hole_to_hole_mm'))} mm"))
    add(_judge_max("drill_max", measured.get("drill_max"), lim.get("drill_max_mm"),
                   fix=f"holes over {_fmt_num(lim.get('drill_max_mm'))} mm are routed, not drilled: check the tolerance you need",
                   advice_only=True))
    add(_metric_row("npth_min", measured, lim.get("npth_min_mm"),
                    fix=f"enlarge non-plated holes to at least {_fmt_num(lim.get('npth_min_mm'))} mm"))
    add(_metric_row("plated_slot_width", measured, lim.get("plated_slot_min_width_mm"),
                    fix=f"widen plated slots to at least {_fmt_num(lim.get('plated_slot_min_width_mm'))} mm"))
    add(_metric_row("plated_slot_length_ratio", measured, lim.get("slot_length_width_ratio_min"),
                    fix=f"make plated slot length at least {_fmt_num(lim.get('slot_length_width_ratio_min'))}x its width"))
    add(_metric_row("npth_slot_width", measured, lim.get("npth_slot_min_width_mm"),
                    fix=f"widen non-plated slots to at least {_fmt_num(lim.get('npth_slot_min_width_mm'))} mm"))
    add(_metric_row("via_hole_to_track", measured, lim.get("via_hole_to_track_mm"),
                    fix=f"move tracks so clearance to via holes is at least {_fmt_num(lim.get('via_hole_to_track_mm'))} mm"))
    add(_metric_row("pth_to_track", measured, lim.get("pth_to_track_min_mm"), lim.get("pth_to_track_rec_mm"),
                    fix=f"move tracks so clearance to PTH holes is at least {_fmt_num(lim.get('pth_to_track_min_mm'))} mm",
                    advice_fix=f"recommended PTH-to-track clearance is {_fmt_num(lim.get('pth_to_track_rec_mm'))} mm"))
    add(_metric_row("npth_to_track", measured, lim.get("npth_to_track_mm"),
                    fix=f"move tracks so clearance to NPTH holes is at least {_fmt_num(lim.get('npth_to_track_mm'))} mm"))
    add(_metric_row("copper_to_edge", measured, lim.get("copper_to_edge_mm"),
                    fix=f"pull copper back at least {_fmt_num(lim.get('copper_to_edge_mm'))} mm from the board edge and cutouts"))
    add(_metric_row("smd_pad_gap", measured, lim.get("smd_pad_gap_min_mm"),
                    fix=f"increase spacing between different-net SMD pads to at least {_fmt_num(lim.get('smd_pad_gap_min_mm'))} mm"))
    smd_min = lim.get("smd_pad_min_mm")
    if smd_min and len(smd_min) == 2:
        add(_metric_row("smd_pad_min", measured, min(smd_min[0], smd_min[1]),
                        fix=f"enlarge SMD pads to at least {_fmt_num(smd_min[0])}x{_fmt_num(smd_min[1])} mm"))
    add(_metric_row("mask_bridge", measured, lim.get("mask_bridge_active_min_mm"),
                    fix=f"increase pad gap to at least {_fmt_num(lim.get('mask_bridge_active_min_mm'))} mm for a soldermask bridge"
                        + (f" ({mcol} mask)" if mcol else "")))
    add(_metric_row("silk_line_width", measured, lim.get("silk_line_min_mm"),
                    fix=f"widen silkscreen lines and text strokes to at least {_fmt_num(lim.get('silk_line_min_mm'))} mm: {SILK_FIX}",
                    advice_only=True))
    add(_metric_row("silk_text_height", measured, lim.get("silk_text_height_min_mm"),
                    fix=f"increase silkscreen text height to at least {_fmt_num(lim.get('silk_text_height_min_mm'))} mm: {SILK_FIX}"))
    add(_metric_row("silk_to_pad", measured, lim.get("silk_to_pad_mm"),
                    fix=f"move silkscreen at least {_fmt_num(lim.get('silk_to_pad_mm'))} mm away from pads: {SILK_FIX}"))
    add(_judge_max("plugged_vias", measured.get("plugged_vias"), lim.get("plugged_via_max_mm"),
                   fix=f"plugged via hole exceeds {_fmt_num(lim.get('plugged_via_max_mm'))} mm; order tented vias", advice_only=True))
    add(_metric_row("same_net_track_space", measured, lim.get("same_net_track_space_mm"),
                    fix=f"spread parallel same-net tracks to at least {_fmt_num(lim.get('same_net_track_space_mm'))} mm (or join them)",
                    advice_only=True))

    # Advice-only checks not listed as numeric limits on the fab page.
    vip = measured.get("via_in_pad") or []
    rows.append({
        "rule": "via_in_pad",
        "limit": "filled",
        "value": f"{len(vip)} SMD pad{'s' if len(vip) != 1 else ''} with via holes" if vip else "0",
        "status": "advice" if vip else "pass",
        "count": len(vip),
        "places": _places(vip) if vip else [],
        **({"fix": "solder runs into the hole; via-in-pad must be filled"} if vip else {}),
    })
    ant = measured.get("antenna_copper")
    if ant is not None:          # no row on a board without an antenna area; no fab limit is involved
        rows.append({
            "rule": "antenna_copper",
            "limit": "none",
            "value": len(ant),
            "status": "advice" if ant else "pass",
            "count": len(ant),
            "places": _places(ant),
            **({"fix": "keep tracks, vias, pours and other parts out of the antenna area"} if ant else {}),
        })
    layers_cfg = cap.get("layers") or {}
    table = (layers_cfg.get(lcls) or {}).get("copper") or {}
    add(_check_2oz_advice(measured, cap, layer_count, oz, oz_src, mcol,
                          has_table=bool(table), copper_key=ck))

    # A weight with no published data is not judged by a thinner copper's limit: say what was skipped.
    notes = list(measured.get("notes") or [])
    if layers_cfg and lcls not in layers_cfg:
        notes.append(f"no published limits for {layer_count} layers: track, spacing, ring and board size were not checked")
    if table:
        have = {r["rule"] for r in rows}
        missing = [rule for rule, key in (
            ("track_width", "track_width_min_mm"), ("track_spacing", "track_space_min_mm"),
            ("pad_to_track", "pad_to_track_min_mm"), ("pth_annular_ring", "pth_annular_min_mm"),
            ("mask_bridge", "mask_bridge_active_min_mm")) if lim.get(key) is None and rule not in have]
        for rule in missing:
            val = measured.get(rule) or {}
            rows.append({"rule": rule, "limit": None, "value": val.get("worst"), "status": "skip",
                         "count": 0, "places": []})
        if missing:
            notes.append(f"no published limit for {_fmt_num(oz)} oz copper on {layer_count} layers, "
                         f"not checked: {', '.join(missing)}")

    counts = {"fail": 0, "advice": 0, "pass": 0, "skip": 0}
    for r in rows:
        counts[r["status"]] = counts.get(r["status"], 0) + 1

    return {
        "profile": profile.get("name"),
        "label": profile.get("label"),
        "layers": layer_count,
        "layer_class": lcls,
        "copper_oz": oz,
        "copper_oz_source": oz_src,
        "copper_key": ck,
        "mask_color": mcol,
        "source": cap.get("source"),
        "checked": cap.get("checked"),
        "counts": counts,
        "rows": rows,
        **({"notes": notes} if notes else {}),
    }


def format_passed(row: dict) -> str:
    """Compact string for a passing row: ``rule: value (limit)``."""
    return f"{row['rule']}: {_fmt_num(row.get('value'))} ({_fmt_num(row.get('limit'))})"


def compact_report(res: dict) -> dict:
    """Keep verify output small: issues (fail + advice) in full, passed rows as short strings."""
    out = {
        "profile": res.get("profile"),
        "counts": res.get("counts"),
    }
    for k in ("layers", "copper_oz", "copper_oz_source", "mask_color", "source", "checked", "note", "notes"):
        if res.get(k) is not None:
            out[k] = res[k]
    rows = res.get("rows") or []
    out["issues"] = [r for r in rows if r["status"] in ("fail", "advice")]
    out["passed"] = [format_passed(r) for r in rows if r["status"] == "pass"]
    return out


def silk_limits(pr) -> dict:
    """The silkscreen limits of the active fab profile, for the silk_fix op."""
    prof = FP.active(pr, None)
    cap = prof.get("capabilities")
    if not isinstance(cap, dict):
        raise ToolError(f"fab profile '{prof.get('name')}' has no capabilities, so it gives no silkscreen limits",
                        code="NO_FAB_LIMITS",
                        fix="use a fab profile with capabilities (fab_export(profile='list') shows them) or add "
                            "capabilities to your own profile: docs/FAB_PROFILES.md")
    from ..pcb import board as B
    stack = read_stackup(B.board_path(pr))
    lim = _resolve_limits(cap, stack["copper_layers"], stack["copper_oz"], stack["mask_color"])[0]
    return {k: lim[k] for k in ("silk_text_height_min_mm", "silk_line_min_mm", "silk_to_pad_mm") if lim.get(k) is not None}


def check_board(pr, profile: str | dict | None = None, timeout: int = 180) -> dict:
    """Measure ``pr.pcb`` in the pcbnew worker and judge against ``profile``."""
    prof = profile if isinstance(profile, dict) else FP.active(pr, profile)
    cap = prof.get("capabilities")
    if not isinstance(cap, dict):
        return judge({}, prof)
    from ..pcb import board as B
    from ..pcb import worker
    pcb_path = B.board_path(pr)
    stack = read_stackup(pcb_path)
    lim_pass, _, _ = _resolve_limits(cap, stack["copper_layers"], stack["copper_oz"], stack["mask_color"])
    if "mask_bridge_active_min_mm" in lim_pass:
        lim_pass["mask_bridge_min_mm"] = lim_pass["mask_bridge_active_min_mm"]
    smd_min = lim_pass.get("smd_pad_min_mm")
    if isinstance(smd_min, (list, tuple)) and len(smd_min) == 2:
        lim_pass["smd_pad_min_mm"] = min(smd_min[0], smd_min[1])
    res = worker.run("board", {"pcb": str(pcb_path), "save": False, "summary": False,
                               "ops": [{"op": "fab_measure", "limits": lim_pass}]}, timeout=timeout)
    measured = res["results"][0]
    return judge(measured, prof, copper_oz=stack["copper_oz"],
                 copper_oz_source=stack["copper_oz_source"], mask_color=stack["mask_color"])
