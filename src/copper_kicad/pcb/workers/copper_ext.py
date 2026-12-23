"""Extra pcbnew worker ops: imported outlines, elegance measurements, silkscreen tidy, track polish.

Loaded by ``board.py`` right before it runs (``import copper_ext``), so every op here is available
to the normal ``board`` worker; it can also be run as the worker script itself. Ops:

    outline_shapes   write an outline given as line / arc / circle prims (+ cutouts, inward offset)
    outline_prop     set / clear keys of the COPPER_OUTLINE board property (provenance, height limits)
    footprint_keepout  rule areas that forbid footprints (enclosure ribs under the board)
    elegance_extra   everything the elegance score needs that only pcbnew knows (read-only)
    silk_tidy2       re-seat reference designators that are unreadable (the score's own definition)
    polish           merge collinear segments, chamfer 90 degree corners, centre pad entries
    emc_measure      return paths, dead pour, signal vias, parallel runs, pad places (read-only)

It also upgrades two helpers of ``board.py`` in place: ``outline_info`` (polygon always present,
decimated; cutouts; area; provenance) and ``fp_local_geom`` (adds the fab-layer box ``lfab``).
"""
import importlib.util
import bisect
import math
import os
import sys
import time

_main = sys.modules.get("__main__")
if _main is not None and hasattr(_main, "OPS") and hasattr(_main, "edge_shapes"):
    B = _main
else:
    import board as B  # noqa: N812

P = B.P
op, mm, tomm, V, vxy, uuid, WorkerError = B.op, B.mm, B.tomm, B.V, B.vxy, B.uuid, B.WorkerError
_PKG = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, os.path.join(_PKG, *rel.split("/")))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ir = _load("copper_cad_ir", "cad/ir.py")
silkcheck = _load("copper_silkcheck", "review/silkcheck.py")

PROP = "COPPER_OUTLINE"


# ── board property (provenance, height limits) ────────────────────────────
def get_prop(b):
    try:
        raw = ""
        for k, v in dict(b.GetProperties()).items():      # keys come back as wxString objects
            if str(k) == PROP:
                raw = str(v)
    except Exception:  # noqa: BLE001
        return {}
    out = {}
    for part in str(raw).split(";"):
        if "=" in part:
            k, v = part.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def set_prop(b, update=None, unset=()):
    cur = get_prop(b)
    for k in unset:
        cur.pop(k, None)
    for k, v in (update or {}).items():
        if v is None:
            cur.pop(k, None)
        else:
            cur[str(k)] = str(v).replace(";", ",").replace("=", ":")
    pr = b.GetProperties()
    pr[PROP] = ";".join("%s=%s" % kv for kv in cur.items())
    b.SetProperties(pr)
    return cur


@op("outline_prop")
def op_outline_prop(b, a, ctx):
    cur = set_prop(b, a.get("set"), a.get("unset") or ())
    ctx["modified"] = True
    return {"property": cur}


# ── outline_info / fp_local_geom upgrades ─────────────────────────────────
def outline_info2(b):
    bb = b.GetBoardEdgesBoundingBox()
    if not B.edge_shapes(b) or bb.GetWidth() <= 0:
        return None
    d = {"bbox": [tomm(bb.GetLeft()), tomm(bb.GetTop()), tomm(bb.GetRight()), tomm(bb.GetBottom())],
         "width": tomm(bb.GetWidth()), "height": tomm(bb.GetHeight())}
    try:
        ps = P.SHAPE_POLY_SET()
        if b.GetBoardPolygonOutlines(ps, False) and ps.OutlineCount() > 0:
            k = max(range(ps.OutlineCount()), key=lambda i: abs(ps.Outline(i).Area()))
            o = ps.Outline(k)
            full = [vxy(o.CPoint(i)) for i in range(o.PointCount())]
            pts = full
            for tol in (0.05, 0.1, 0.2, 0.5):
                if len(pts) <= 400:
                    break
                pts = ir.decimate(full, tol)
                d["polygon_tol"] = tol
            d["polygon"] = [[round(x, 4), round(y, 4)] for x, y in pts]
            holes = []
            for i in range(ps.HoleCount(k)):
                h = ps.Hole(k, i)
                hp = [vxy(h.CPoint(j)) for j in range(h.PointCount())]
                if len(hp) > 48:
                    hp = ir.decimate(hp, 0.05)
                holes.append([[round(x, 4), round(y, 4)] for x, y in hp])
            if holes:
                d["holes"] = holes
            if full:
                xs = [q[0] for q in full]
                ys = [q[1] for q in full]
                d["bbox"] = [min(xs), min(ys), max(xs), max(ys)]
                d["width"], d["height"] = round(max(xs) - min(xs), 4), round(max(ys) - min(ys), 4)
            d["area"] = round(ps.Area() / 1e12, 3)
            d["closed"] = True
        else:
            d["closed"] = False
    except Exception:  # noqa: BLE001
        pass
    pr = get_prop(b)
    if pr.get("src"):
        d["src"] = pr["src"]
    return d


_orig_local_geom = B.fp_local_geom


def fp_local_geom2(fp):
    out = _orig_local_geom(fp)          # the footprint is now at the origin, unrotated, front side
    try:
        box = None
        for g in fp.GraphicalItems():
            if g.GetClass() == "PCB_SHAPE" and g.GetLayer() == P.F_Fab:
                q = B._bb(g)
                box = q if box is None else [min(box[0], q[0]), min(box[1], q[1]), max(box[2], q[2]), max(box[3], q[3])]
        if box:
            out["lfab"] = box
    except Exception:  # noqa: BLE001
        pass
    return out


B.outline_info = outline_info2
B.fp_local_geom = fp_local_geom2


# ── outline from prims ────────────────────────────────────────────────────
def _circle(b, c, r, width, layer):
    s = P.PCB_SHAPE(b)
    s.SetShape(P.SHAPE_T_CIRCLE)
    s.SetCenter(V(c[0], c[1]))
    s.SetEnd(V(c[0] + r, c[1]))
    s.SetLayer(layer)
    s.SetWidth(mm(width))
    b.Add(s)
    return s


def _flat(loop, err=0.002):
    """Loop -> polygon points with a chord error below ``err`` mm."""
    pts = []
    for p in loop:
        if p[0] == "L":
            q = [p[1], p[2]]
        else:
            r = p[2] if p[0] == "C" else ((ir.circle3(p[1], p[2], p[3]) or (None, 1.0))[1])
            da = 2 * math.acos(max(0.0, 1 - err / max(r, err * 2)))
            q = ir.prim_pts(p, da=max(min(da, math.pi / 24), math.pi / 720))
        pts += q if p[0] == "C" else q[:-1]
    return pts


def _offset_loop(loop, delta):
    """Offset a closed loop by ``delta`` mm (negative = inward) with round corners; arcs are re-fitted."""
    if abs(delta) < 1e-9:
        return loop
    if len(loop) == 1 and loop[0][0] == "C":
        r = loop[0][2] + delta
        if r <= 0.05:
            raise WorkerError("a circular contour vanishes at this clearance", "OUTLINE_SELF_CHECK")
        return [("C", loop[0][1], r)]
    lc = P.SHAPE_LINE_CHAIN()
    for x, y in _flat(loop):
        lc.Append(P.VECTOR2I(mm(x), mm(y)))
    lc.SetClosed(True)
    ps = P.SHAPE_POLY_SET()
    ps.AddOutline(lc)
    if delta < 0:
        ps.Deflate(mm(-delta), P.CORNER_STRATEGY_ROUND_ALL_CORNERS, 2000)
    else:
        ps.Inflate(mm(delta), P.CORNER_STRATEGY_ROUND_ALL_CORNERS, 2000)
    if ps.OutlineCount() < 1:
        raise WorkerError("the outline vanishes at this clearance", "OUTLINE_SELF_CHECK", "use a smaller outline_clearance")
    k = max(range(ps.OutlineCount()), key=lambda i: abs(ps.Outline(i).Area()))
    o = ps.Outline(k)
    pts = [(o.CPoint(i).x / 1e6, o.CPoint(i).y / 1e6) for i in range(o.PointCount())]
    segs = [("L", pts[i], pts[(i + 1) % len(pts)]) for i in range(len(pts)) if math.dist(pts[i], pts[(i + 1) % len(pts)]) > 1e-7]
    return ir.simplify(segs, tol=0.01)


def _write_loop(b, loop, width, layer):
    n = 0
    for p in loop:
        if p[0] == "L":
            if math.dist(p[1], p[2]) > 1e-6:
                B._seg(b, p[1][0], p[1][1], p[2][0], p[2][1], width, layer)
                n += 1
        elif p[0] == "A":
            B._arc(b, p[1], p[2], p[3], width, layer)
            n += 1
        else:
            _circle(b, p[1], p[2], width, layer)
            n += 1
    return n


@op("outline_shapes")
def op_outline_shapes(b, a, ctx):
    """a = {"outer": [prims], "cutouts": [[prims]], "offset": mm (negative = inward), "replace": True,
            "line_width": 0.05, "provenance": {...}}
    prim = ["L", x0, y0, x1, y1] | ["A", sx, sy, mx, my, ex, ey] | ["C", cx, cy, r]"""
    outer = ir.prims_from_json(a["outer"])
    cutouts = [ir.prims_from_json(c) for c in a.get("cutouts") or []]
    off = float(a.get("offset") or 0.0)
    if off:
        outer = _offset_loop(outer, off)
        cutouts = [_offset_loop(c, -off) for c in cutouts]
    removed = 0
    if a.get("replace", True):
        for s in B.edge_shapes(b):
            b.Delete(s)
            removed += 1
    width = float(a.get("line_width", 0.05))
    n = _write_loop(b, outer, width, P.Edge_Cuts)
    for c in cutouts:
        n += _write_loop(b, c, width, P.Edge_Cuts)
    expect = abs(ir.poly_area(_flat(outer))) - sum(abs(ir.poly_area(_flat(c))) for c in cutouts)
    ps = P.SHAPE_POLY_SET()
    ok = b.GetBoardPolygonOutlines(ps, False)
    area = ps.Area() / 1e12 if ok else 0.0
    if not ok or ps.OutlineCount() < 1 or abs(area - expect) > 0.005 * max(expect, 1e-9):
        raise WorkerError("the written outline does not form the expected closed board (file %.2f mm2, board %.2f mm2); "
                          "nothing was saved" % (expect, area), "OUTLINE_SELF_CHECK",
                          "pass outline_layer / outline_pick to choose a cleaner contour, or fix the drawing")
    kd = {"lines": 0, "arcs": 0, "circles": 0}
    for lp in [outer] + cutouts:
        for k, v in ir.kinds(lp).items():
            kd[k] += v
    prov = dict(a.get("provenance") or {})
    if prov:
        set_prop(b, prov, unset=("top", "bottom", "placed", "file", "mode"))
    kz = _footprint_keepouts(b, a.get("keepouts_bottom") or [], "copper-encl-bottom-", P.B_Cu) if "keepouts_bottom" in a else None
    ctx["modified"] = True
    ctx["needs_fill"] = True
    return {"edge_shapes_removed": removed, "edge_shapes_added": n, "shapes": kd, "area": round(area, 3),
            "outline": B.outline_info(b), "keepouts": kz}


def _footprint_keepouts(b, polys, prefix, layer):
    removed = 0
    for z in list(b.Zones()):
        if z.GetIsRuleArea() and z.GetZoneName().startswith(prefix):
            b.Delete(z)
            removed += 1
    made = []
    for i, poly in enumerate(polys):
        z = P.ZONE(b)
        z.SetIsRuleArea(True)
        z.SetDoNotAllowZoneFills(False)
        z.SetDoNotAllowTracks(False)
        z.SetDoNotAllowVias(False)
        z.SetDoNotAllowPads(False)
        z.SetDoNotAllowFootprints(True)
        ls = P.LSET()
        ls.AddLayer(layer)
        z.SetLayerSet(ls)
        o = z.Outline()
        o.NewOutline()
        for x, y in poly:
            o.Append(mm(x), mm(y))
        z.SetZoneName("%s%d" % (prefix, i + 1))
        b.Add(z)
        made.append(z.GetZoneName())
    return {"added": made, "removed": removed}


@op("holes_multi")
def op_holes_multi(b, a, ctx):
    """Mounting holes at given positions, several sizes in one go:
    a = {"groups": [{"size": "M3", "positions": [[x, y], ...]}], "lib_path", "reserved_refs", "net", "plated"}.
    Board-only H* MountingHole footprints are replaced (the rule of the ``holes`` op); mounting holes that
    come from the schematic are never touched, and a position within 0.5 mm of one is skipped."""
    lib = a.get("lib_path")
    groups = [g for g in a.get("groups") or [] if g.get("positions")]
    if groups and not lib:
        raise WorkerError("MountingHole footprint library not found", "LIB_NOT_FOUND",
                          "library(action='repair') so the stock 'MountingHole' library is in the fp-lib-table")
    removed, kept = [], []
    for fp in list(b.GetFootprints()):
        r = fp.GetReference()
        if "MountingHole" not in str(fp.GetFPID().GetUniStringLibId()):
            continue
        if fp.IsBoardOnly() and r.startswith("H"):
            b.Delete(fp)
            removed.append(r)
        else:
            kept.append(vxy(fp.GetPosition()))
    used = {f.GetReference() for f in b.GetFootprints()} | set(a.get("reserved_refs") or [])
    added, skipped, k = [], 0, 0
    for g in groups:
        size = g.get("size")
        if size not in B.HOLES:
            raise WorkerError("hole size must be one of %s" % sorted(B.HOLES), "BAD_ARGUMENT")
        name, dia = B.HOLES[size]
        if a.get("plated"):
            name += "_Pad"
        for x, y in g["positions"]:
            if any(math.hypot(x - q[0], y - q[1]) <= 0.5 for q in kept):
                skipped += 1
                continue
            k += 1
            while "H%d" % k in used:
                k += 1
            href = "H%d" % k
            used.add(href)
            fp = P.FootprintLoad(lib, name)
            if fp is None:
                raise WorkerError("footprint MountingHole:%s not found in %s" % (name, lib), "FOOTPRINT_NOT_FOUND")
            fp.SetFPID(P.LIB_ID("MountingHole", name))
            fp.SetReference(href)
            fp.SetValue(size)
            fp.SetBoardOnly(True)
            fp.SetExcludedFromBOM(True)
            fp.SetExcludedFromPosFiles(True)
            fp.Reference().SetVisible(False)
            fp.SetPosition(V(x, y))
            fp.SetLocked(True)
            if a.get("net"):
                for pad in fp.Pads():
                    if pad.GetAttribute() != P.PAD_ATTRIB_NPTH:
                        pad.SetNet(B.net_item(b, a["net"], create=True))
            b.Add(fp)
            added.append({"ref": href, "at": [x, y], "size": size})
    ctx["modified"] = True
    return {"removed": removed, "added": added, "skipped_schematic_holes": skipped}


@op("edge_pads_solid")
def op_edge_pads_solid(b, a, ctx):
    """Through-hole pads of the given footprints (within ``reach`` mm of the board edge when given) get a
    solid zone connection. Used for the shell tabs of connectors placed flush with the edge: squeezed
    between the edge and the pin row, a thermal relief there loses spokes (KiCad: starved_thermal), and a
    shell tab is a mechanical anchor that wants solid copper anyway."""
    ol = B.outline_info(b)
    if not ol:
        return {"pads": []}
    x0, y0, x1, y1 = ol["bbox"]
    reach = float(a.get("reach", 1e9))
    done = []
    for ref in a.get("refs") or []:
        fp = B.fp_by_ref(b, ref)
        for pad in fp.Pads():
            if pad.GetAttribute() != P.PAD_ATTRIB_PTH or pad.GetNetCode() <= 0:
                continue
            q = B._bb(pad)
            near = min(q[0] - x0, x1 - q[2], q[1] - y0, y1 - q[3])
            if near <= reach and pad.GetLocalZoneConnection() == P.ZONE_CONNECTION_INHERITED:
                pad.SetLocalZoneConnection(P.ZONE_CONNECTION_FULL)
                done.append("%s.%s" % (ref, pad.GetNumber()))
    if done:
        ctx["modified"] = True
        ctx["needs_fill"] = True
    return {"pads": done}


@op("pads_solid")
def op_pads_solid(b, a, ctx):
    """Give the named pads ("REF.PAD") a solid zone connection (a thermal relief that cannot form its
    minimum number of spokes is a DRC error; solid copper is KiCad's own remedy)."""
    done = []
    for spec in a.get("pads") or []:
        try:
            ref, num = str(spec).rsplit(".", 1)
            fp = B.fp_by_ref(b, ref)
        except Exception:  # noqa: BLE001
            continue
        for pad in fp.Pads():
            if pad.GetNumber() == num and pad.GetLocalZoneConnection() != P.ZONE_CONNECTION_FULL:
                pad.SetLocalZoneConnection(P.ZONE_CONNECTION_FULL)
                done.append(spec)
    if done:
        ctx["modified"] = True
        ctx["needs_fill"] = True
    return {"pads": sorted(set(done))}


# ── measurements for the elegance score ───────────────────────────────────
def _silk_prims(g, ref, side, out):
    cls = g.GetClass()
    if cls in ("PCB_TEXT", "PCB_TEXTBOX"):
        try:
            if not g.IsVisible():
                return
        except Exception:  # noqa: BLE001
            pass
        q = B._bb(g)
        w = 0.1
        for x1, y1, x2, y2 in ((q[0], q[1], q[2], q[1]), (q[2], q[1], q[2], q[3]), (q[2], q[3], q[0], q[3]),
                               (q[0], q[3], q[0], q[1]), (q[0], q[1], q[2], q[3])):
            out.append(["s", ref, side, x1, y1, x2, y2, w])
        return
    if cls != "PCB_SHAPE":
        return
    w = max(tomm(g.GetWidth()), 0.05)
    sh = g.GetShape()
    if sh == P.SHAPE_T_SEGMENT:
        s, e = vxy(g.GetStart()), vxy(g.GetEnd())
        out.append(["s", ref, side, s[0], s[1], e[0], e[1], w])
    elif sh == P.SHAPE_T_CIRCLE:
        c = vxy(g.GetCenter())
        out.append(["c", ref, side, c[0], c[1], tomm(g.GetRadius()), w])
    elif sh == P.SHAPE_T_ARC:
        pts = ir.prim_pts(("A", tuple(vxy(g.GetStart())), tuple(vxy(g.GetArcMid())), tuple(vxy(g.GetEnd()))), da=math.pi / 8)
        for i in range(len(pts) - 1):
            out.append(["s", ref, side, round(pts[i][0], 4), round(pts[i][1], 4), round(pts[i + 1][0], 4), round(pts[i + 1][1], 4), w])
    else:
        pts = []
        try:
            if sh == P.SHAPE_T_RECT:
                pts = [vxy(p) for p in g.GetRectCorners()]
            elif sh == P.SHAPE_T_POLY:
                o = g.GetPolyShape().Outline(0)
                pts = [vxy(o.CPoint(i)) for i in range(o.PointCount())]
        except Exception:  # noqa: BLE001
            pts = []
        if not pts:
            q = B._bb(g)
            pts = [[q[0], q[1]], [q[2], q[1]], [q[2], q[3]], [q[0], q[3]]]
        for i in range(len(pts)):
            a_, b_ = pts[i], pts[(i + 1) % len(pts)]
            out.append(["s", ref, side, a_[0], a_[1], b_[0], b_[1], w])


def collect(b, planes=True):
    """Everything about silk, pads, courtyards, vias, planes and the outline that the score needs."""
    refs, courts, pads, silk, fab, marks = [], {}, [], [], {}, {}
    for fp in b.GetFootprints():
        ref = fp.GetReference()
        side = "bottom" if fp.IsFlipped() else "top"
        t = fp.Reference()
        vis = bool(t.IsVisible()) and t.GetLayer() in (P.F_SilkS, P.B_SilkS)
        r = {"ref": ref, "visible": vis, "side": "bottom" if t.GetLayer() == P.B_SilkS else "top",
             "locked": bool(t.IsLocked()) or bool(fp.IsLocked() and not fp.IsBoardOnly()), "h": tomm(t.GetTextHeight()),
             "angle": round(t.GetTextAngleDegrees(), 2)}
        if fp.IsBoardOnly():
            r["board_only"] = True
        if vis:
            r["box"] = B._bb(t)
        refs.append(r)
        cb, has = B.fp_abs_bbox(fp)
        courts[ref] = {"box": cb, "side": side, "courtyard": bool(has)}
        for pad in fp.Pads():
            q = B._bb(pad)
            if pad.GetAttribute() == P.PAD_ATTRIB_NPTH:
                mask = 3
            else:
                mask = (1 if pad.IsOnLayer(P.F_Cu) else 0) | (2 if pad.IsOnLayer(P.B_Cu) else 0)
            if mask:
                pads.append([q[0], q[1], q[2], q[3], mask, ref])
        fbox = None
        for g in fp.GraphicalItems():
            lay = g.GetLayer()
            if lay in (P.F_SilkS, P.B_SilkS):
                _silk_prims(g, ref, "top" if lay == P.F_SilkS else "bottom", silk)
            elif lay in (P.F_Fab, P.B_Fab) and g.GetClass() == "PCB_SHAPE":
                q = B._bb(g)
                fbox = q if fbox is None else [min(fbox[0], q[0]), min(fbox[1], q[1]), max(fbox[2], q[2]), max(fbox[3], q[3])]
            if g.GetClass() == "PCB_TEXT" and "pcb edge" in g.GetText().lower():
                marks[ref] = vxy(g.GetPosition())
        if fbox:
            fab[ref] = fbox
    for d in b.GetDrawings():
        if d.GetLayer() in (P.F_SilkS, P.B_SilkS):
            _silk_prims(d, "", "top" if d.GetLayer() == P.F_SilkS else "bottom", silk)
    vias = []
    for t in b.GetTracks():
        if t.GetClass() == "PCB_VIA":
            q = vxy(t.GetPosition())
            vias.append([q[0], q[1], tomm(t.GetWidth(P.F_Cu))])
    ol = B.outline_info(b)
    out = {"refs": refs, "courts": courts, "pads": pads, "silk": silk, "vias": vias, "fab": fab, "edge_marks": marks,
           "edge": {"bbox": ol["bbox"], "polygon": ol.get("polygon"), "holes": ol.get("holes") or []} if ol else {},
           "board_area": (ol or {}).get("area"), "outline_closed": bool(ol and ol.get("closed")), "props": get_prop(b)}
    ds = b.GetDesignSettings()
    out["rules"] = {"copper_edge": tomm(ds.m_CopperEdgeClearance), "hole_clearance": tomm(ds.m_HoleClearance)}
    if planes:
        pl = []
        for z in b.Zones():
            if z.GetIsRuleArea() or B._is_teardrop(z):
                continue
            for lay in z.GetLayerSet().Seq():
                if not P.IsCopperLayer(lay):
                    continue
                try:
                    fpoly = z.GetFilledPolysList(lay)
                    pl.append({"layer": b.GetLayerName(lay), "net": z.GetNetname(), "islands": int(fpoly.OutlineCount()),
                               "area": round(fpoly.Area() / 1e12, 2)})
                except Exception:  # noqa: BLE001
                    pass
        out["planes"] = pl
    return out


@op("elegance_extra")
def op_elegance_extra(b, a, ctx):
    return collect(b)


# ── silkscreen: re-seat unreadable references ─────────────────────────────
_W = {"edge": 1000.0, "under_part": 400.0, "pad": 300.0, "text": 200.0, "silk": 150.0, "small": 0.0, "angle": 0.0}


@op("silk_tidy2")
def op_silk_tidy2(b, a, ctx):
    """Move reference designators that are bad by ``silkcheck.problems`` to a clean spot next to their
    part (0 or 90 degrees, at most ``max_dist`` mm away). Readable references, locked text and locked
    parts are left alone. refs=[...] limits the pass to those parts. hide='auto' hides a reference
    that fits nowhere (at most 15 % of all); otherwise it stays where it was and is reported."""
    only = set(a.get("refs") or [])
    hide = a.get("hide", "never")
    if hide == "if_auto":       # only a layout that is entirely Copper's own may lose a designator
        hide = "auto" if get_prop(b).get("placed") == "auto" else "never"
    min_size = float(a.get("min_size", 0.8))
    max_dist = float(a.get("max_dist", 4.0))
    extra = collect(b, planes=False)
    gap = float(a.get("pad_gap") or 0.0)     # silk_fix: a reference nearer to a pad than the fab limit is bad
    if gap:
        extra["pads"] = [[p[0] - gap, p[1] - gap, p[2] + gap, p[3] + gap] + p[4:] for p in extra["pads"]]
    scene = silkcheck.Scene(extra)
    texts = dict(scene.texts)
    fps = {fp.GetReference(): fp for fp in b.GetFootprints()}
    info = {r["ref"]: r for r in extra["refs"]}
    n_refs = sum(1 for r in extra["refs"] if not r.get("board_only"))
    hidden0 = sum(1 for r in extra["refs"] if not r["visible"] and not r.get("board_only"))

    def probs(ref, box, h, ang):
        return silkcheck.problems(scene, ref, box, info[ref]["side"], h, ang, texts)

    def bad_now(ref):
        r = info[ref]
        return probs(ref, texts[ref][1], r["h"], r["angle"])

    def misleads(ref, box):
        return silkcheck.misleads(scene, ref, box, info[ref]["side"])

    mine = [r["ref"] for r in extra["refs"] if r["visible"] and not r["locked"] and not r.get("board_only")
            and (not only or r["ref"] in only)]
    targets = [ref for ref in mine if bad_now(ref)]
    # readable, but the reader takes it for the name of the part next to it
    wrong = [ref for ref in mine if ref not in targets and misleads(ref, texts[ref][1])]

    def candidates(ref, w, h):
        c = scene.courts[ref]["box"]
        cx, cy = (c[0] + c[2]) / 2, (c[1] + c[3]) / 2
        cw, ch = c[2] - c[0], c[3] - c[1]
        out = []
        for ang in (0, 90):
            tw, th = (w, h) if ang == 0 else (h, w)
            for k, g in enumerate((0.15, 0.4, 0.8, 1.3, 2.0, 3.0)):
                if g > max_dist:
                    break
                for f in (0.0, -0.33, 0.33, -0.5, 0.5):
                    out += [(cx + f * cw, c[1] - g - th / 2, k, ang), (cx + f * cw, c[3] + g + th / 2, k, ang),
                            (c[2] + g + tw / 2, cy + f * ch, k, ang), (c[0] - g - tw / 2, cy + f * ch, k, ang)]
                out += [(c[2] + g + tw / 2, c[1] - g - th / 2, k + 0.5, ang), (c[0] - g - tw / 2, c[1] - g - th / 2, k + 0.5, ang),
                        (c[2] + g + tw / 2, c[3] + g + th / 2, k + 0.5, ang), (c[0] - g - tw / 2, c[3] + g + th / 2, k + 0.5, ang)]
            if cw > tw + 0.6 and ch > th + 0.6:
                out.append((cx, cy, 0.2, ang))
        return out, (cx, cy)

    def best_spot(ref, w, h, height, ranked=None):
        cands, (cx, cy) = candidates(ref, w, h)
        best, clean = None, 0
        side = info[ref]["side"]
        for x, y, k, ang in cands:
            tw, th = (w, h) if ang == 0 else (h, w)
            box = [x - tw / 2, y - th / 2, x + tw / 2, y + th / 2]
            pr = probs(ref, box, height, ang)
            if not pr:
                clean += 1
            pen = sum(_W[p] for p in pr) + 20.0 * silkcheck.own_silk_hits(scene, ref, box, side) \
                + 40.0 * silkcheck.via_hits(scene, box) + 0.5 * k + 0.05 * math.hypot(x - cx, y - cy) + (0.8 if ang else 0.0)
            grown = [box[0] - 0.12, box[1] - 0.12, box[2] + 0.12, box[3] + 0.12]
            if any(silkcheck.hit(grown, p) for p in scene.pads[side]):
                pen += 3.0
            if misleads(ref, box):
                pen += 10.0
            if best is None or pen < best[0]:
                best = (pen, x, y, ang, box, pr)
            if ranked is not None and not pr:
                ranked.append((pen, x, y, ang, box, pr))
        if ranked is not None:
            ranked.sort(key=lambda t: t[0])
        return best, clean

    def dims(t):
        """Text box size at angle 0 and the offset between its position and its box centre."""
        a0 = t.GetTextAngleDegrees()
        t.SetTextAngleDegrees(0)
        q = B._bb(t)
        t.SetTextAngleDegrees(a0)
        return q[2] - q[0], q[3] - q[1]

    def apply(t, x, y, ang):
        t.SetTextAngleDegrees(ang)
        if hasattr(t, "SetKeepUpright"):
            t.SetKeepUpright(True)
        t.SetPosition(V(round(x, 3), round(y, 3)))
        q = B._bb(t)                       # justification: bring the box centre onto the target
        dx, dy = x - (q[0] + q[2]) / 2, y - (q[1] + q[3]) / 2
        if abs(dx) > 0.01 or abs(dy) > 0.01:
            p = t.GetPosition()
            t.SetPosition(P.VECTOR2I(p.x + mm(dx), p.y + mm(dy)))
        return B._bb(t)

    plan = []
    for ref in targets:
        t = fps[ref].Reference()
        w, h = dims(t)
        _, clean = best_spot(ref, w, h, info[ref]["h"])
        plan.append((clean, ref))
    plan.sort()
    moved, crowded, shrunk, hidden = [], [], [], []

    def seat(ref, own_only=False):
        t = fps[ref].Reference()
        orig = (t.GetPosition(), t.GetTextAngleDegrees(), t.GetTextSize(), t.GetTextThickness())
        w, h = dims(t)
        height = info[ref]["h"]
        ranked = []
        best, _ = best_spot(ref, w, h, height, ranked)
        if best[5] and t.GetTextHeight() > mm(min_size) + 1000:
            t.SetTextSize(P.VECTOR2I(mm(min_size), mm(min_size)))
            t.SetTextThickness(mm(0.15))
            w2, h2 = dims(t)
            r2 = []
            b2, _ = best_spot(ref, w2, h2, min_size, r2)
            if not b2[5]:
                best, height, ranked = b2, min_size, r2
                if ref not in shrunk:
                    shrunk.append(ref)
            else:
                t.SetTextSize(orig[2])
                t.SetTextThickness(orig[3])
        # the planned box is an estimate (justification, stroke width, keep-upright): seat, then judge the
        # box pcbnew really draws, and fall through to the next clean candidate when it is not clean
        if own_only:
            ranked = [c for c in ranked if not misleads(ref, c[4])]
        for cand in ranked[:8]:
            box = apply(t, cand[1], cand[2], cand[3])
            if not probs(ref, box, height, cand[3]) and not (own_only and misleads(ref, box)):
                info[ref]["h"], info[ref]["angle"] = height, cand[3]
                texts[ref] = (info[ref]["side"], box)
                return True
        t.SetTextSize(orig[2])
        t.SetTextThickness(orig[3])
        t.SetTextAngleDegrees(orig[1])
        t.SetPosition(orig[0])
        if ref in shrunk:
            shrunk.remove(ref)
        return False

    for _, ref in plan:
        if seat(ref):
            moved.append(ref)
        else:
            crowded.append(ref)
    # repair round: a reference placed early may now collide with one placed later
    for ref in list(moved) + list(crowded):
        if bad_now(ref):
            ok = seat(ref)
            if ok and ref in crowded:
                crowded.remove(ref)
                moved.append(ref)
            elif not ok and ref in moved:
                moved.remove(ref)
                crowded.append(ref)
    for _ in range(2):           # a second round: the first may have cleared the spot another one needs
        for ref in mine:
            if ref in crowded or not misleads(ref, texts[ref][1]):
                continue
            if seat(ref, own_only=True) and ref not in moved:
                moved.append(ref)
    if hide == "auto":
        budget = int(0.15 * n_refs) - hidden0
        for ref in list(crowded):
            if budget <= 0:
                break
            fps[ref].Reference().SetVisible(False)
            texts.pop(ref, None)
            crowded.remove(ref)
            hidden.append(ref)
            budget -= 1
    still = sorted(r["ref"] for r in extra["refs"] if r["ref"] in texts and not r.get("board_only") and bad_now(r["ref"]))
    lost = {ref: misleads(ref, texts[ref][1]) for ref in mine if ref in texts}
    lost = {ref: o for ref, o in sorted(lost.items()) if o}
    if moved or hidden or shrunk:
        ctx["modified"] = True
    return {"misleading_before": len(wrong), "misleading": lost, "moved": sorted(moved), "crowded": sorted(crowded), "shrunk": sorted(shrunk), "hidden": sorted(hidden),
            "bad_before": len(targets), "bad_after": still, "min_size": min_size}


# ── track polish ──────────────────────────────────────────────────────────
_GRAVE = []     # removed items stay referenced (and un-owned) for the life of the worker, see _take_off


def _take_off(b, t):
    """Remove an item from the board without ever letting Python delete it. BOARD.Remove hands the
    C++ object to Python; when that wrapper is garbage-collected pcbnew 10.0 loses its SWIG type table
    (every later GetFootprints()/GetTracks() returns raw SwigPyObjects). So: disown and keep."""
    b.Remove(t)
    try:
        t.thisown = False
    except Exception:  # noqa: BLE001
        pass
    _GRAVE.append(t)


class _Undo:
    def __init__(self, b):
        self.b, self.log = b, []

    def add(self, t):
        self.b.Add(t)
        self.log.append(("add", t))

    def remove(self, t):
        self.log.append(("del", t))
        _take_off(self.b, t)

    def move(self, t, start=None, end=None):
        self.log.append(("mod", t, P.VECTOR2I(t.GetStart()), P.VECTOR2I(t.GetEnd())))
        if start is not None:
            t.SetStart(start)
        if end is not None:
            t.SetEnd(end)

    def mark(self):
        return len(self.log)

    def undo(self, to=0):
        while len(self.log) > to:
            e = self.log.pop()
            if e[0] == "viaw":
                e[1].SetWidth(e[2])
            elif e[0] == "add":
                _take_off(self.b, e[1])
            elif e[0] == "del":
                self.b.Add(e[1])
            else:
                e[1].SetStart(e[2])
                e[1].SetEnd(e[3])


def _nodes(b):
    """(x, y, layer) -> [(track, end index)] over straight segments; extra = points held by arcs / vias."""
    nodes, vias, arcs = {}, set(), set()
    for t in b.GetTracks():
        cls = t.GetClass()
        if cls == "PCB_VIA":
            p = t.GetPosition()
            vias.add((p.x, p.y))
        elif cls == "PCB_ARC":
            for p in (t.GetStart(), t.GetEnd()):
                arcs.add((p.x, p.y, t.GetLayer()))
        else:
            s, e = t.GetStart(), t.GetEnd()
            nodes.setdefault((s.x, s.y, t.GetLayer()), []).append((t, 0))
            nodes.setdefault((e.x, e.y, t.GetLayer()), []).append((t, 1))
    return nodes, vias, arcs


def _other(t, idx):
    p = t.GetEnd() if idx == 0 else t.GetStart()
    return (p.x, p.y)


def _pad_points(b):
    pts = set()
    for fp in b.GetFootprints():
        for pad in fp.Pads():
            p = pad.GetPosition()
            pts.add((p.x, p.y))
    return pts


def _same(t1, t2):
    return t1.GetNetCode() == t2.GetNetCode() and t1.GetWidth() == t2.GetWidth() and t1.GetLayer() == t2.GetLayer()


def _step_merge(b, ok, undo, a):
    n = 0
    padpts = _pad_points(b)
    for t in list(b.GetTracks()):
        if t.GetClass() == "PCB_TRACK" and ok(t) and t.GetStart() == t.GetEnd():
            undo.remove(t)
            n += 1
    seen = {}
    for t in list(b.GetTracks()):
        if t.GetClass() != "PCB_TRACK":
            continue
        s, e = t.GetStart(), t.GetEnd()
        k = (min((s.x, s.y), (e.x, e.y)), max((s.x, s.y), (e.x, e.y)), t.GetLayer(), t.GetNetCode())
        if k in seen and ok(t) and t.GetWidth() <= seen[k].GetWidth():
            undo.remove(t)
            n += 1
        else:
            seen.setdefault(k, t)
    changed = True
    rounds = 0
    while changed and rounds < 50:
        changed = False
        rounds += 1
        nodes, vias, arcs = _nodes(b)
        gone = set()
        for key, lst in nodes.items():
            if len(lst) != 2 or (key[0], key[1]) in vias or key in arcs or (key[0], key[1]) in padpts:
                continue
            (t1, i1), (t2, i2) = lst
            if t1 is t2 or id(t1) in gone or id(t2) in gone or not (ok(t1) and ok(t2) and _same(t1, t2)):
                continue
            ax, ay = _other(t1, i1)[0] - key[0], _other(t1, i1)[1] - key[1]
            cx, cy = _other(t2, i2)[0] - key[0], _other(t2, i2)[1] - key[1]
            la, lc = math.hypot(ax, ay), math.hypot(cx, cy)
            if la < 1 or lc < 1:
                continue
            if abs(ax * cy - ay * cx) <= 1e-4 * la * lc and ax * cx + ay * cy < 0:
                far = P.VECTOR2I(*_other(t2, i2))
                if i1 == 0:
                    undo.move(t1, start=far)
                else:
                    undo.move(t1, end=far)
                undo.remove(t2)
                gone.add(id(t1))
                gone.add(id(t2))
                n += 1
                changed = True
    return n


def _step_vias(b, ok, undo, a):
    """Two vias of one net whose drills overlap (a router artefact; fabs reject overlapping holes): keep
    one, and bring the tracks that ended on the other over to it with a stub inside the kept via's pad."""
    vias = [t for t in b.GetTracks() if t.GetClass() == "PCB_VIA"]
    gone, n = set(), 0
    # a via whose ring is below the board's minimum annular width (a router padstack mix-up: one class's
    # drill with another's diameter) is grown to the minimum when that keeps every clearance
    min_ann = b.GetDesignSettings().m_ViasMinAnnularWidth
    for v in vias:
        w, dr = v.GetWidth(P.F_Cu), v.GetDrillValue()
        if not ok(v) or min_ann <= 0 or (w - dr) / 2 >= min_ann - 1000:
            continue
        want = int(math.ceil((dr + 2 * min_ann) / 50000.0 - 1e-9) * 50000)
        v.SetWidth(want)
        if B.copper_collisions(b, [v], limit=1):
            v.SetWidth(w)
        else:
            undo.log.append(("viaw", v, w))
            a["_ring"] = a.get("_ring", 0) + 1
    for i, v in enumerate(vias):
        if id(v) in gone:
            continue
        for w in vias[i + 1:]:
            if id(w) in gone or w.GetNetCode() != v.GetNetCode() or v.GetNetCode() <= 0:
                continue
            pv, pw = v.GetPosition(), w.GetPosition()
            d = math.hypot(pv.x - pw.x, pv.y - pw.y)
            if d >= max(v.GetDrillValue(), w.GetDrillValue()) or d > min(v.GetWidth(P.F_Cu), w.GetWidth(P.F_Cu)) / 2:
                continue
            keep, drop = (v, w) if ok(w) else (w, v)
            if not ok(drop):
                continue
            pk, pd = keep.GetPosition(), drop.GetPosition()
            if d > 0:
                ends = {}
                for t in b.GetTracks():
                    if t.GetClass() == "PCB_TRACK" and t.GetNetCode() == drop.GetNetCode() and (t.GetStart() == pd or t.GetEnd() == pd):
                        ends[t.GetLayer()] = min(ends.get(t.GetLayer(), t.GetWidth()), t.GetWidth())
                for lay, width in ends.items():
                    st = P.PCB_TRACK(b)
                    st.SetStart(P.VECTOR2I(pd.x, pd.y))
                    st.SetEnd(P.VECTOR2I(pk.x, pk.y))
                    st.SetWidth(width)
                    st.SetLayer(lay)
                    st.SetNet(keep.GetNet())
                    undo.add(st)
                    a.setdefault("_new", set()).add(uuid(st))
            undo.remove(drop)
            gone.add(id(drop))
            n += 1
            if drop is v:
                break
    return n


def _step_chamfer(b, ok, undo, a):
    """Up to three sweeps: a segment shortened at one end is only chamfered at its other end in the next
    sweep, when its new length is known."""
    tot = {"chamfered": 0, "blocked": 0}
    for _ in range(3):
        r = _chamfer_sweep(b, ok, undo, a)
        tot["chamfered"] += r["chamfered"]
        tot["blocked"] = r["blocked"]
        if not r["chamfered"]:
            break
    return tot


def _chamfer_sweep(b, ok, undo, a):
    n = skipped = 0
    max_leg = mm(float(a.get("chamfer", 1.0)))
    padpts = _pad_points(b)
    nodes, vias, arcs = _nodes(b)
    done = set()
    for key, lst in list(nodes.items()):
        if len(lst) != 2 or (key[0], key[1]) in vias or key in arcs or (key[0], key[1]) in padpts:
            continue
        (t1, i1), (t2, i2) = lst
        if t1 is t2 or id(t1) in done or id(t2) in done or not (ok(t1) and ok(t2) and _same(t1, t2)):
            continue
        ax, ay = _other(t1, i1)[0] - key[0], _other(t1, i1)[1] - key[1]
        cx, cy = _other(t2, i2)[0] - key[0], _other(t2, i2)[1] - key[1]
        la, lc = math.hypot(ax, ay), math.hypot(cx, cy)
        if la < 1 or lc < 1 or abs(ax * cx + ay * cy) > 2e-3 * la * lc:
            continue
        leg = min(max_leg, 0.4 * min(la, lc))
        if leg < mm(0.15):
            continue
        p1 = P.VECTOR2I(int(round(key[0] + ax / la * leg)), int(round(key[1] + ay / la * leg)))
        p2 = P.VECTOR2I(int(round(key[0] + cx / lc * leg)), int(round(key[1] + cy / lc * leg)))
        m = undo.mark()
        if i1 == 0:
            undo.move(t1, start=p1)
        else:
            undo.move(t1, end=p1)
        if i2 == 0:
            undo.move(t2, start=p2)
        else:
            undo.move(t2, end=p2)
        t = P.PCB_TRACK(b)
        t.SetStart(p1)
        t.SetEnd(p2)
        t.SetWidth(t1.GetWidth())
        t.SetLayer(t1.GetLayer())
        t.SetNet(t1.GetNet())
        undo.add(t)
        if B.copper_collisions(b, [t], limit=1):
            undo.undo(m)
            skipped += 1
            continue
        a.setdefault("_new", set()).add(uuid(t))
        # both legs are now shorter: do not chamfer their far ends against stale lengths in this sweep
        done.add(id(t1))
        done.add(id(t2))
        n += 1
    return {"chamfered": n, "blocked": skipped}


def _step_pad_entry(b, ok, undo, a):
    n = 0
    nodes, vias, arcs = _nodes(b)
    pads_by_net = {}
    for fp in b.GetFootprints():
        for pad in fp.Pads():
            if pad.GetNetCode() > 0:
                pads_by_net.setdefault(pad.GetNetCode(), []).append(pad)
    ends = {}
    for key, lst in nodes.items():
        for t, i in lst:
            ends.setdefault((key[0], key[1], t.GetNetCode()), 0)
            ends[(key[0], key[1], t.GetNetCode())] += 1
    for key, lst in list(nodes.items()):
        if len(lst) != 1 or (key[0], key[1]) in vias or key in arcs:
            continue
        t, i = lst[0]
        if not ok(t):
            continue
        pt = P.VECTOR2I(key[0], key[1])
        for pad in pads_by_net.get(t.GetNetCode(), ()):
            if not pad.IsOnLayer(t.GetLayer()) or not pad.HitTest(pt):
                continue
            c = pad.GetPosition()
            d = math.hypot(c.x - key[0], c.y - key[1])
            if d <= mm(0.05) or d > mm(2.0) or ends.get((c.x, c.y, t.GetNetCode())) or not pad.HitTest(c):
                break
            sz = pad.GetSize(t.GetLayer())
            s = P.PCB_TRACK(b)
            s.SetStart(pt)
            s.SetEnd(P.VECTOR2I(c.x, c.y))
            s.SetWidth(max(mm(0.1), min(t.GetWidth(), sz.x, sz.y)))
            s.SetLayer(t.GetLayer())
            s.SetNet(t.GetNet())
            m = undo.mark()
            undo.add(s)
            if B.copper_collisions(b, [s], limit=1):
                undo.undo(m)
                break
            a.setdefault("_new", set()).add(uuid(s))
            ends[(c.x, c.y, t.GetNetCode())] = 1
            n += 1
            break
    return n


_STEPS = {"vias": _step_vias, "merge": _step_merge, "chamfer90": _step_chamfer, "pad_entry": _step_pad_entry}


@op("polish")
def op_polish(b, a, ctx):
    """Deterministic clean-up of the tracks named in ``uuids`` (all unlocked tracks with all=true).
    Each step is undone in memory when it leaves any net less connected than before."""
    allowed = None if a.get("all") else set(a.get("uuids") or [])
    nets = set(a.get("nets") or [])
    a["_new"] = set()

    def ok(t):
        if t.IsLocked():
            return False
        if nets and t.GetNetname() not in nets:
            return False
        return allowed is None or uuid(t) in allowed or uuid(t) in a["_new"]
    steps = [s for s in (a.get("steps") or ["vias", "merge", "chamfer90", "merge", "pad_entry"]) if s in _STEPS]
    before = B.unconnected_by_net(b) or {}
    stats, changed = {}, False
    for s in steps:
        undo = _Undo(b)
        res = _STEPS[s](b, ok, undo, a)
        cnt = res if isinstance(res, int) else res.get("chamfered", 0)
        ring = a.pop("_ring", 0) if s == "vias" else 0
        cnt += ring
        after = B.unconnected_by_net(b) if cnt else before
        if after is None or any(after.get(k, 0) > before.get(k, 0) for k in after):
            undo.undo()
            stats.setdefault("reverted", []).append(s)
            continue
        before = after
        if cnt:
            changed = True
        if ring:
            stats["via_rings_fixed"] = stats.get("via_rings_fixed", 0) + ring
        if isinstance(res, dict):
            for k, v in res.items():
                stats[k] = stats.get(k, 0) + v
        else:
            key = {"merge": "merged", "pad_entry": "pad_entries", "vias": "duplicate_vias"}[s]
            stats[key] = stats.get(key, 0) + res
    if a.get("fail_after"):          # test hook: prove that a failing polish leaves the file untouched
        raise WorkerError("polish test hook: forced failure", "POLISH_FORCED_FAILURE")
    if changed:
        ctx["modified"] = True
        ctx["needs_fill"] = True
    stats["steps"] = steps
    a.pop("_new", None)
    return stats


# ── measurements for the fab capability check ────────────────────────────
_FM_MAX_KEEP = 20
_FM_TOL_NM = 1000           # 0.001 mm rounding tolerance
_FM_TOUCH_NM = 5000         # 0.005 mm endpoint / overlap tolerance
_FM_SLIT_NM = 500000        # 0.5 mm: shorter same-net slits next to a shared pad or via are normal
_FM_ERR_NM = 1000           # polygon chord error: within the tolerance, so an exact limit passes


class _FmStat(object):
    """Tracks minimum value, exact fail/advice counts, and worst places."""

    def __init__(self, min_nm=None, rec_nm=None, keep=_FM_MAX_KEEP):
        self.min_nm = int(min_nm) if min_nm is not None else None
        self.rec_nm = int(rec_nm) if rec_nm is not None else None
        self.keep = keep
        self.worst_nm = None
        self.fail_count = 0
        self.advice_count = 0
        self.items = []
        self.seen = {}

    def _count(self, val_nm, step):
        if self.min_nm is not None and val_nm < self.min_nm - _FM_TOL_NM:
            self.fail_count += step
        elif self.rec_nm is not None and val_nm < self.rec_nm - _FM_TOL_NM:
            self.advice_count += step

    def add(self, val_nm, at, x_nm, y_nm, layer="", key=None):
        val_nm = int(round(val_nm))
        # One violating pair counts once, with its smallest gap, however many layers or arc chords it has.
        if key is not None:
            old = self.seen.get(key)
            if old is not None:
                if old[0] <= val_nm:
                    return
                self._count(old[0], -1)
                if old in self.items:
                    self.items.remove(old)
            if val_nm < (self.scan_limit_nm() or 0) - _FM_TOL_NM:
                self.seen[key] = (val_nm, at, int(x_nm), int(y_nm), layer)
        if self.worst_nm is None or val_nm < self.worst_nm:
            self.worst_nm = val_nm
        self._count(val_nm, 1)
        if len(self.items) < self.keep or val_nm < self.items[-1][0]:
            self.items.append((val_nm, at, int(x_nm), int(y_nm), layer))
            self.items.sort(key=lambda t: t[0])
            if len(self.items) > self.keep:
                self.items.pop()

    def scan_limit_nm(self):
        if self.min_nm is not None and self.rec_nm is not None:
            return max(self.min_nm, self.rec_nm)
        return self.min_nm if self.min_nm is not None else self.rec_nm

    def to_dict(self):
        if self.worst_nm is None:
            return {"worst": None, "fail_count": 0, "advice_count": 0, "items": []}
        return {
            "worst": round(self.worst_nm / 1e6, 4),
            "fail_count": self.fail_count,
            "advice_count": self.advice_count,
            "items": [
                {"v": round(t[0] / 1e6, 4), "at": t[1],
                 "x": round(t[2] / 1e6, 4), "y": round(t[3] / 1e6, 4), "layer": t[4]}
                for t in self.items
            ],
        }


def _fm_seg_seg_dist(a0x, a0y, a1x, a1y, b0x, b0y, b1x, b1y):
    """Exact distance between two 2D segments (returns value and midpoint of closest pair)."""
    def _seg_pt(px, py, x0, y0, x1, y1):
        dx, dy = x1 - x0, y1 - y0
        l2 = dx * dx + dy * dy
        if l2 == 0:
            return math.hypot(px - x0, py - y0), x0, y0
        t = max(0.0, min(1.0, ((px - x0) * dx + (py - y0) * dy) / float(l2)))
        qx, qy = x0 + t * dx, y0 + t * dy
        return math.hypot(px - qx, py - qy), qx, qy

    def _cross(ax, ay, bx, by, cx, cy):
        return (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)

    def _on_seg(ax, ay, bx, by, px, py):
        return min(ax, bx) <= px <= max(ax, bx) and min(ay, by) <= py <= max(ay, by)

    d1 = _cross(b0x, b0y, b1x, b1y, a0x, a0y)
    d2 = _cross(b0x, b0y, b1x, b1y, a1x, a1y)
    d3 = _cross(a0x, a0y, a1x, a1y, b0x, b0y)
    d4 = _cross(a0x, a0y, a1x, a1y, b1x, b1y)
    if ((d1 > 0 and d2 < 0) or (d1 < 0 and d2 > 0)) and ((d3 > 0 and d4 < 0) or (d3 < 0 and d4 > 0)):
        denom = float((a1x - a0x) * (b1y - b0y) - (a1y - a0y) * (b1x - b0x))
        t = ((b0x - a0x) * (b1y - b0y) - (b0y - a0y) * (b1x - b0x)) / denom if denom else 0.0
        ix, iy = a0x + t * (a1x - a0x), a0y + t * (a1y - a0y)
        return 0.0, int(round(ix)), int(round(iy))
    if d1 == 0 and _on_seg(b0x, b0y, b1x, b1y, a0x, a0y):
        return 0.0, a0x, a0y
    if d2 == 0 and _on_seg(b0x, b0y, b1x, b1y, a1x, a1y):
        return 0.0, a1x, a1y
    if d3 == 0 and _on_seg(a0x, a0y, a1x, a1y, b0x, b0y):
        return 0.0, b0x, b0y
    if d4 == 0 and _on_seg(a0x, a0y, a1x, a1y, b1x, b1y):
        return 0.0, b1x, b1y
    cands = []
    d, qx, qy = _seg_pt(a0x, a0y, b0x, b0y, b1x, b1y)
    cands.append((d, (a0x + qx) / 2.0, (a0y + qy) / 2.0))
    d, qx, qy = _seg_pt(a1x, a1y, b0x, b0y, b1x, b1y)
    cands.append((d, (a1x + qx) / 2.0, (a1y + qy) / 2.0))
    d, qx, qy = _seg_pt(b0x, b0y, a0x, a0y, a1x, a1y)
    cands.append((d, (b0x + qx) / 2.0, (b0y + qy) / 2.0))
    d, qx, qy = _seg_pt(b1x, b1y, a0x, a0y, a1x, a1y)
    cands.append((d, (b1x + qx) / 2.0, (b1y + qy) / 2.0))
    best = min(cands, key=lambda c: c[0])
    return best[0], int(round(best[1])), int(round(best[2]))


def _fm_poly_segs(ps):
    """Boundary segments (x0, y0, x1, y1) in nm of every outline and hole in a SHAPE_POLY_SET."""
    segs = []
    for i in range(ps.OutlineCount()):
        o = ps.Outline(i)
        n = o.PointCount()
        if n < 2:
            continue
        for j in range(n):
            a = o.CPoint(j)
            b = o.CPoint((j + 1) % n)
            if a.x != b.x or a.y != b.y:
                segs.append((a.x, a.y, b.x, b.y))
        for h in range(ps.HoleCount(i)):
            ho = ps.Hole(i, h)
            m = ho.PointCount()
            if m < 2:
                continue
            for j in range(m):
                a = ho.CPoint(j)
                b = ho.CPoint((j + 1) % m)
                if a.x != b.x or a.y != b.y:
                    segs.append((a.x, a.y, b.x, b.y))
    return segs


def _fm_pt_seg_dist(px, py, x0, y0, x1, y1):
    dx, dy = x1 - x0, y1 - y0
    l2 = dx * dx + dy * dy
    if l2 == 0:
        return math.hypot(px - x0, py - y0)
    t = max(0.0, min(1.0, ((px - x0) * dx + (py - y0) * dy) / float(l2)))
    return math.hypot(px - (x0 + t * dx), py - (y0 + t * dy))


# Every copper shape is an "item": segments with a radius (a track, round pad, via or
# hole is exact that way) or the boundary of a filled polygon (r = 0).
def _fm_item(segs, fill=False, pts=None, **info):
    it = {"segs": segs, "fill": fill, "kind": "", "at": "", "layer": "", "net": "", "id": None}
    it.update(info)
    it["pts"] = pts if pts is not None else [(segs[0][0], segs[0][1])]
    it["bb"] = (min(min(s[0], s[2]) - s[4] for s in segs), min(min(s[1], s[3]) - s[4] for s in segs),
                max(max(s[0], s[2]) + s[4] for s in segs), max(max(s[1], s[3]) + s[4] for s in segs))
    return it


def _fm_poly_item(ps, **info):
    """Item for a SHAPE_POLY_SET, or None when it is empty."""
    segs = [s + (0,) for s in _fm_poly_segs(ps)]
    if not segs:
        return None
    pts = []
    for i in range(ps.OutlineCount()):
        if ps.Outline(i).PointCount():
            p = ps.Outline(i).CPoint(0)
            pts.append((p.x, p.y))
    return _fm_item(segs, True, pts, **info)


def _fm_capsule(cx, cy, sx, sy, deg):
    """(x0, y0, x1, y1, r) of a circle or oval sx by sy turned deg (KiCad: CCW on screen, y down)."""
    half = abs(sx - sy) / 2.0
    vx, vy = (half, 0.0) if sx >= sy else (0.0, half)
    a = math.radians(deg)
    rx = vx * math.cos(a) + vy * math.sin(a)
    ry = vy * math.cos(a) - vx * math.sin(a)
    return (int(round(cx - rx)), int(round(cy - ry)), int(round(cx + rx)), int(round(cy + ry)),
            min(sx, sy) / 2.0)


def _fm_inside(it, x, y):
    """Even-odd point-in-polygon on a filled item; edges are bucketed in 1 mm rows."""
    rows = it.get("rows")
    if rows is None:
        rows = it["rows"] = {}
        for x0, y0, x1, y1, _r in it["segs"]:
            if y0 != y1:
                for k in range(min(y0, y1) // 1000000, max(y0, y1) // 1000000 + 1):
                    rows.setdefault(k, []).append((x0, y0, x1, y1))
    hit = False
    for x0, y0, x1, y1 in rows.get(y // 1000000, ()):
        if (y0 > y) != (y1 > y) and x < x0 + (y - y0) * (x1 - x0) / float(y1 - y0):
            hit = not hit
    return hit


def _fm_cells(seg, grow, cell):
    """Grid cells near a segment; long ones are cut so a diagonal does not fill its whole bbox."""
    x0, y0, x1, y1 = seg[:4]
    n = int(max(abs(x1 - x0), abs(y1 - y0)) // cell) + 1
    out = set()
    for k in range(n):
        ax, ay = x0 + (x1 - x0) * k // n, y0 + (y1 - y0) * k // n
        bx, by = x0 + (x1 - x0) * (k + 1) // n, y0 + (y1 - y0) * (k + 1) // n
        for cx in range(int((min(ax, bx) - grow) // cell), int((max(ax, bx) + grow) // cell) + 1):
            for cy in range(int((min(ay, by) - grow) // cell), int((max(ay, by) + grow) // cell) + 1):
                out.add((cx, cy))
    return out


def _fm_near(a_items, b_items, radius, want=None):
    """{(i, j): (gap, x, y)} for wanted item pairs at most ``radius`` apart (0 = overlap).

    ``b_items`` None means pairs inside ``a_items`` (i < j).
    """
    same = b_items is None
    other = a_items if same else b_items
    cell = max(int(radius), 1000000)
    grid = {}
    for j, it in enumerate(other):
        for s in it["segs"]:
            entry = (j, s)
            for c in _fm_cells(s, s[4], cell):
                grid.setdefault(c, []).append(entry)
    best = {}
    for i, a in enumerate(a_items):
        if same and i == len(a_items) - 1:
            break
        for s in a["segs"]:
            seen = set()
            for c in _fm_cells(s, s[4] + radius, cell):
                for entry in grid.get(c, ()):
                    j, t = entry
                    if (same and j <= i) or id(entry) in seen:
                        continue
                    seen.add(id(entry))
                    reach = radius + s[4] + t[4]
                    if (min(t[0], t[2]) - max(s[0], s[2]) > reach or min(s[0], s[2]) - max(t[0], t[2]) > reach or
                            min(t[1], t[3]) - max(s[1], s[3]) > reach or min(s[1], s[3]) - max(t[1], t[3]) > reach):
                        continue
                    cur = best.get((i, j))
                    if (cur is not None and cur[0] <= 0) or (want is not None and not want(a, other[j])):
                        continue
                    d, x, y = _fm_seg_seg_dist(*(s[:4] + t[:4]))
                    d = max(0.0, d - s[4] - t[4])
                    if d <= radius and (cur is None or d < cur[0]):
                        best[(i, j)] = (d, x, y)
    # An item wholly inside a filled polygon overlaps it although no edges are near.
    for outer, inner, flip in ((other, a_items, True),) if same else ((other, a_items, True), (a_items, other, False)):
        if not any(it["fill"] for it in outer):
            continue
        pts = sorted((x, y, k) for k, it in enumerate(inner) for x, y in it["pts"])
        xs = [p[0] for p in pts]
        for o, poly in enumerate(outer):
            if not poly["fill"]:
                continue
            bb = poly["bb"]
            for x, y, k in pts[bisect.bisect_left(xs, bb[0]):bisect.bisect_right(xs, bb[2])]:
                if not bb[1] <= y <= bb[3] or (same and k == o):
                    continue
                i, j = (k, o) if flip else (o, k)
                if same and i > j:
                    i, j = j, i
                cur = best.get((i, j))
                if ((cur is None or cur[0] > 0) and (want is None or want(a_items[i], other[j]))
                        and _fm_inside(poly, x, y)):
                    best[(i, j)] = (0.0, x, y)
    return best


def _fm_sweep(a_items, b_items, stat, want=None):
    """Feed wanted pairs into ``stat``, widening the search until the smallest gap is known."""
    if not a_items or (b_items is not None and not b_items):
        return
    other = a_items if b_items is None else b_items
    boxes = [it["bb"] for it in a_items] + [it["bb"] for it in other]
    span = max(max(b[2] for b in boxes) - min(b[0] for b in boxes),
               max(b[3] for b in boxes) - min(b[1] for b in boxes))
    radius, done = max(stat.scan_limit_nm() or 0, 300000) + _FM_TOL_NM, -1.0
    while True:
        for (i, j), (d, x, y) in _fm_near(a_items, b_items, radius, want).items():
            if d > done:
                a, b_ = a_items[i], other[j]
                stat.add(d, "%s - %s" % (a["at"], b_["at"]), x, y, a["layer"] or b_["layer"],
                         key=(a["id"], b_["id"]))
        if (stat.worst_nm is not None and stat.worst_nm <= radius) or radius > 2 * span:
            return
        done, radius = radius, radius * 8


def _fm_related(a, b):
    """True when two pieces of copper are allowed to touch."""
    if a["net"] and a["net"] == b["net"]:
        return True
    if a.get("fp") is not None and a.get("fp") == b.get("fp"):
        if a.get("tie") is not None or (not a["net"] and not b["net"]):
            return True
        if a.get("num") and a.get("num") == b.get("num"):
            return True
    # Net-tie copper has no net of its own: it belongs to every net of its footprint.
    for g, o in ((a, b), (b, a)):
        if g["kind"] == "gfx" and not g["net"] and g.get("tie") is not None and o["net"] in g["tie"]:
            return True
    # Without nets, only a pad next to another footprint's pad or drawn copper is judged.
    if not a["net"] and not b["net"]:
        return {a["kind"], b["kind"]} not in ({"pad"}, {"pad", "gfx"})
    return False


def _fm_pair_rule(a, b):
    """Which spacing rule judges a pair of copper items."""
    if {a["kind"], b["kind"]} == {"pad", "track"}:
        return "pad_to_track"
    if a.get("smd") and b.get("smd"):
        return "smd_pad_gap"
    return "track_spacing"


def _fm_ring_nm(pad_item, hole):
    """Radial annular ring: exact for circle and oval pads, offset holes included."""
    x0, y0, x1, y1, r = hole
    if not pad_item["fill"]:
        p = pad_item["segs"][0]
        ring = p[4] - max(_fm_pt_seg_dist(x0, y0, *p[:4]), _fm_pt_seg_dist(x1, y1, *p[:4])) - r
    elif _fm_inside(pad_item, x0, y0) and _fm_inside(pad_item, x1, y1):
        ring = min(_fm_seg_seg_dist(x0, y0, x1, y1, *s[:4])[0] for s in pad_item["segs"]) - r
    else:
        ring = 0
    return max(0, int(round(ring)))


def _fm_pad_item(pad, cu, err=None, **info):
    shape = pad.GetShape()
    if shape in (P.PAD_SHAPE_CIRCLE, P.PAD_SHAPE_OVAL):
        pos, size = pad.ShapePos(cu), pad.GetSize()
        sy = size.x if shape == P.PAD_SHAPE_CIRCLE else size.y
        seg = _fm_capsule(pos.x, pos.y, size.x, sy, pad.GetOrientationDegrees())
        return _fm_item([seg], **info) if seg[4] > 0 else None
    ps = P.SHAPE_POLY_SET()
    # Inside: arcs never read closer than they are. The ring of a custom pad asks for outside instead.
    pad.TransformShapeToPolygon(ps, cu, 0, _FM_ERR_NM, P.ERROR_INSIDE if err is None else err)
    it = _fm_poly_item(ps, **info)
    if it is not None and err is None and shape == P.PAD_SHAPE_CUSTOM and pad.GetAnchorPadShape(cu) == P.PAD_SHAPE_CIRCLE:
        # KiCad builds this polygon 0.005 mm coarse whatever the error asked for: add the exact round anchor
        o = pad.ShapePos(cu)
        it = _fm_item(it["segs"] + [(o.x, o.y, o.x, o.y, pad.GetSize().x / 2.0)], True, it["pts"], **info)
    return it


def _fm_pad_smd_dims_nm(pad, ps):
    """(w_nm, h_nm) of an SMD pad in its own rotated frame."""
    sh = pad.GetShape()
    if sh in (P.PAD_SHAPE_CUSTOM, P.PAD_SHAPE_TRAPEZOID) and ps.OutlineCount() > 0:
        try:
            ang = math.radians(-pad.GetOrientationDegrees())
        except Exception:  # noqa: BLE001
            ang = 0.0
        ca, sa = math.cos(ang), math.sin(ang)
        pos = pad.GetPosition()
        xs, ys = [], []
        for i in range(ps.OutlineCount()):
            o = ps.Outline(i)
            for j in range(o.PointCount()):
                pt = o.CPoint(j)
                dx, dy = pt.x - pos.x, pt.y - pos.y
                xs.append(dx * ca - dy * sa)
                ys.append(dx * sa + dy * ca)
        if xs and ys:
            return int(round(max(xs) - min(xs))), int(round(max(ys) - min(ys)))
    return pad.GetSizeX(), pad.GetSizeY()


def _fm_copper_layers(b):
    out = []
    for lid in range(P.PCB_LAYER_ID_COUNT):
        if P.IsCopperLayer(lid) and b.IsLayerEnabled(lid):
            out.append((lid, b.GetLayerName(lid)))
    return out


def _fm_track_segs(b):
    """Collect track segments (approximating arcs) and vias from the board."""
    segs = []
    vias = []
    for t in b.GetTracks():
        cls = t.GetClass()
        uid = t.m_Uuid.AsString()
        net = t.GetNetname()
        if cls == "PCB_VIA":
            pos = t.GetPosition()
            top = t.TopLayer()
            vias.append({
                "x": pos.x, "y": pos.y, "d": int(t.GetWidth(top)), "drill": int(t.GetDrill()),
                "net": net, "at": net or "via", "id": uid, "layer": b.GetLayerName(top), "item": t,
            })
            continue
        if cls == "PCB_ARC":
            s, m, e = t.GetStart(), t.GetMid(), t.GetEnd()
            # Chord error of at most _FM_ERR_NM.
            da = min(math.pi / 12, 2 * math.acos(max(0.0, 1.0 - _FM_ERR_NM / max(t.GetRadius(), 1.0))))
            pts = ir.prim_pts(("A", (tomm(s.x), tomm(s.y)), (tomm(m.x), tomm(m.y)), (tomm(e.x), tomm(e.y))),
                              da=da)
            pts = [P.VECTOR2I(mm(p[0]), mm(p[1])) for p in pts]
        else:
            pts = [t.GetStart(), t.GetEnd()]
        w = int(t.GetWidth())
        lid = t.GetLayer()
        for k in range(len(pts) - 1):
            p0, p1 = pts[k], pts[k + 1]
            segs.append(_fm_item(
                [(p0.x, p0.y, p1.x, p1.y, w / 2.0)], kind="track", s=p0, e=p1, w=w, lid=lid,
                layer=b.GetLayerName(lid), net=net, at=net or ("arc" if cls == "PCB_ARC" else "track"),
                id=uid, parent=uid))
    return segs, vias


def _fm_copper_graphics(b, cu_names):
    """(items, stroke widths) for drawings and text on copper layers, footprint ones included."""
    items, widths = [], []

    def handle(g, label, fp_key, tie):
        lid = g.GetLayer()
        cls = g.GetClass()
        if lid not in cu_names:
            return
        info = {"kind": "gfx", "at": label, "layer": cu_names[lid], "lid": lid, "fp": fp_key, "tie": tie,
                "id": g.m_Uuid.AsString(), "net": ""}
        pos = g.GetPosition()
        ps = P.SHAPE_POLY_SET()
        it = None
        if cls in ("PCB_TEXT", "PCB_TEXTBOX", "PCB_FIELD"):
            if not g.IsVisible():
                return
            g.TransformTextToPolySet(ps, 0, _FM_ERR_NM, P.ERROR_INSIDE)
            ps.Simplify()
            widths.append((int(g.GetEffectiveTextPenWidth()), label, pos.x, pos.y, cu_names[lid]))
            it = _fm_poly_item(ps, **info)
        elif cls == "PCB_SHAPE":
            info["net"] = g.GetNetname()
            w = int(g.GetWidth())
            is_line = g.GetShape() == P.SHAPE_T_SEGMENT
            if w > 0 and (is_line or not g.IsSolidFill()):
                widths.append((w, label, pos.x, pos.y, cu_names[lid]))
            if is_line:
                s, e = g.GetStart(), g.GetEnd()
                it = _fm_item([(s.x, s.y, e.x, e.y, w / 2.0)], **info)
            else:
                g.TransformShapeToPolygon(ps, lid, 0, _FM_ERR_NM, P.ERROR_INSIDE)
                ps.Simplify()
                it = _fm_poly_item(ps, **info)
        if it is not None:
            items.append(it)

    for fp in b.GetFootprints():
        ref = fp.GetReference()
        tie = frozenset(p.GetNetname() for p in fp.Pads()) if fp.IsNetTie() else None
        for g in [fp.Reference(), fp.Value()] + list(fp.GraphicalItems()):
            handle(g, ref + " copper", fp.m_Uuid.AsString(), tie)
    for d in b.GetDrawings():
        handle(d, "drawing", None, None)
    return items, widths


def _fm_same_net_space(st, segs, hubs):
    """Add to ``st`` parallel tracks of one net on one layer, 0 < gap < its limit, not touching.

    ``hubs``: pads and vias of that layer (two tracks entering the same one are judged only outside it).
    """
    limit_nm = st.min_nm
    info = []
    for seg in segs:
        dx = seg["e"].x - seg["s"].x
        dy = seg["e"].y - seg["s"].y
        ln = math.hypot(dx, dy)
        if seg["net"] and ln >= 1000:
            info.append(dict(seg, ux=dx / ln, uy=dy / ln))
    touch = {}
    for i, j in _fm_near(info, hubs, _FM_TOUCH_NM, lambda a, b_: a["net"] == b_["net"]):
        touch.setdefault(i, set()).add(j)
    cos_tol = math.cos(math.radians(10.0))
    pairs = _fm_near(info, None, limit_nm, lambda a, b_: (
        a["net"] == b_["net"] and a["parent"] != b_["parent"] and abs(a["ux"] * b_["ux"] + a["uy"] * b_["uy"]) >= cos_tol))
    for (i, j), (d, x, y) in pairs.items():
        sa, sb = info[i], info[j]
        if d <= _FM_TOUCH_NM or d >= limit_nm - _FM_TOL_NM:
            continue
        # Require longitudinal overlap along segment A's direction.
        a0, a1, b0, b1 = (p.x * sa["ux"] + p.y * sa["uy"] for p in (sa["s"], sa["e"], sb["s"], sb["e"]))
        if min(max(a0, a1), max(b0, b1)) - max(min(a0, a1), min(b0, b1)) <= 10000:
            continue
        # Exclude bends and junctions, and pairs entering the same pad or via.
        if any(math.hypot(p.x - q.x, p.y - q.y) <= _FM_TOUCH_NM
               for p in (sa["s"], sa["e"]) for q in (sb["s"], sb["e"])):
            continue
        shared = touch.get(i, set()) & touch.get(j, set())
        if shared:
            # Only the stretch outside the shared pads and vias counts, and only when it is long enough to be a slit.
            lo, hi = max(min(a0, a1), min(b0, b1)), min(max(a0, a1), max(b0, b1))
            open_ = _fm_open_stretch(lo, hi, [hubs[k] for k in shared], sa["ux"], sa["uy"])
            if open_ is None:
                continue
            p, q = ((sa["s"].x + (t - a0) * sa["ux"], sa["s"].y + (t - a0) * sa["uy"]) for t in open_)
            ta, tb = sa["segs"][0], sb["segs"][0]
            d, x, y = _fm_seg_seg_dist(p[0], p[1], q[0], q[1], *tb[:4])
            d = max(0.0, d - ta[4] - tb[4])
            if d <= _FM_TOUCH_NM or d >= limit_nm - _FM_TOL_NM:
                continue
        st.add(d, sa["net"], x, y, sa["layer"])


def _fm_open_stretch(lo, hi, hubs, ux, uy):
    """Longest part of [lo, hi] along (ux, uy) that no hub covers; None when it is under ``_FM_SLIT_NM``."""
    spans = []
    for h in hubs:
        ts = [(s[k] * ux + s[k + 1] * uy, s[4]) for s in h["segs"] for k in (0, 2)]
        spans.append((min(t - r for t, r in ts), max(t + r for t, r in ts)))
    best, at = None, lo
    for a, b in sorted(spans) + [(hi, hi)]:
        end = min(a, hi)
        if end - at > (best[1] - best[0] if best else 0):
            best = (at, end)
        at = max(at, b)
    return best if best and best[1] - best[0] >= _FM_SLIT_NM else None


def _fm_silk_objs(b):
    """(item, footprint or None) for footprint fields and drawings, then board drawings."""
    for fp in b.GetFootprints():
        seen = set()
        for g in [fp.Reference(), fp.Value()] + list(fp.GetFields()) + list(fp.GraphicalItems()):
            uid = g.m_Uuid.AsString()
            if uid not in seen:
                seen.add(uid)
                yield g, fp
    for d in list(b.GetDrawings()):
        yield d, None


def _fm_silk_items(b, ol_ps):
    """Collect visible silkscreen graphics and text on F.SilkS / B.SilkS."""
    line_items = []
    text_items = []
    silk_shapes = {P.F_SilkS: [], P.B_SilkS: []}
    has_ol = ol_ps is not None and ol_ps.OutlineCount() > 0

    def add_shape(ps, lay, label, lname, obj, fp):
        # Ignore silk outside the board outline for silk-to-pad clearance.
        if ps.OutlineCount() > 0 and (not has_ol or ps.Collide(ol_ps, 0)):
            ps.Simplify()
            item = _fm_poly_item(ps, at=label, layer=lname, id=len(silk_shapes[lay]) + lay * 1000000,
                                 obj=obj, fp=fp)
            if item is not None:
                silk_shapes[lay].append(item)

    def handle_item(item, owner_ref, fp):
        lay = item.GetLayer()
        if lay not in (P.F_SilkS, P.B_SilkS):
            return
        lname = "F.SilkS" if lay == P.F_SilkS else "B.SilkS"
        cls = item.GetClass()
        if cls in ("PCB_TEXT", "PCB_TEXTBOX", "PCB_FIELD"):
            try:
                if not item.IsVisible():
                    return
            except Exception:  # noqa: BLE001
                return
            try:
                txt = str(item.GetShownText()).strip()
            except Exception:  # noqa: BLE001
                txt = str(item.GetText()).strip()
            if not txt:
                return
            pos = item.GetPosition()
            label = owner_ref or txt[:12]
            h = int(item.GetTextHeight())
            try:
                pen = int(item.GetEffectiveTextPenWidth())
            except Exception:  # noqa: BLE001
                pen = int(item.GetTextThickness())
            text_items.append((h, label, pos.x, pos.y, lname))
            if pen > 0:
                line_items.append((pen, label, pos.x, pos.y, lname))
            tp = P.SHAPE_POLY_SET()
            try:
                item.TransformTextToPolySet(tp, 0, _FM_ERR_NM, P.ERROR_INSIDE)
            except Exception:  # noqa: BLE001
                try:
                    item.TransformShapeToPolygon(tp, lay, 0, _FM_ERR_NM, P.ERROR_INSIDE)
                except Exception:  # noqa: BLE001
                    pass
            add_shape(tp, lay, label, lname, item, fp)
        elif cls == "PCB_SHAPE":
            try:
                w = int(item.GetWidth())
            except Exception:  # noqa: BLE001
                w = 0
            try:
                solid = bool(item.IsSolidFill())
            except Exception:  # noqa: BLE001
                solid = False
            pos = item.GetPosition()
            label = owner_ref or "silk"
            if w > 0 or not solid:
                line_items.append((w, label, pos.x, pos.y, lname))
            sp = P.SHAPE_POLY_SET()
            try:
                item.TransformShapeToPolygon(sp, lay, 0, _FM_ERR_NM, P.ERROR_INSIDE)
            except Exception:  # noqa: BLE001
                pass
            add_shape(sp, lay, label, lname, item, fp)

    for g, fp in _fm_silk_objs(b):
        handle_item(g, fp.GetReference() if fp is not None else "board", fp)
    return line_items, text_items, silk_shapes


def _fm_antenna(b, copper):
    """Copper of other parts inside the antenna region of an RF module; None without such a region."""
    out = None
    for fp in b.GetFootprints():
        twin = P.FOOTPRINT(fp)               # fp_local_geom moves what it measures
        _GRAVE.append(twin)                  # see _take_off
        ant = B.fp_local_geom(twin).get("antenna")
        if not ant:
            continue
        out = [] if out is None else out
        # 0.01 mm inset: a pour that stops on a keepout drawn to this rectangle is not inside
        x0, y0, x1, y1 = (mm(v) + d for v, d in zip(ant["rect"], (10000, 10000, -10000, -10000)))
        if x1 <= x0 or y1 <= y0:
            continue
        o, ang = fp.GetPosition(), math.radians(fp.GetOrientationDegrees())
        mirror = -1 if fp.IsFlipped() else 1     # a bottom part is the front geometry mirrored in local y
        pts = [(o.x + int(round(x * math.cos(ang) + mirror * y * math.sin(ang))),
                o.y + int(round(mirror * y * math.cos(ang) - x * math.sin(ang))))
               for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]
        region = _fm_item([pts[i] + pts[(i + 1) % 4] + (0,) for i in range(4)], True, pts)
        key, own_zones = fp.m_Uuid.AsString(), {z.m_Uuid.AsString() for z in fp.Zones()}
        others = [c for c in copper if c.get("fp") != key and c["id"] not in own_zones]
        seen = set()
        for (_i, j), (_d, x, y) in sorted(_fm_near([region], others, 0).items()):
            c = others[j]
            k = (c["id"], c["layer"] if c["kind"] == "zone" else "")   # one per item, per layer for pours
            if k not in seen:
                seen.add(k)
                out.append({"v": 1, "at": "%s in %s antenna" % (c["at"], fp.GetReference()),
                            "x": round(x / 1e6, 4), "y": round(y / 1e6, 4), "layer": c["layer"]})
    return out


def _fm_outline(b):
    """The board outline as a polygon set, or None when there is no closed one."""
    ps = P.SHAPE_POLY_SET()
    try:
        ok = bool(b.GetBoardPolygonOutlines(ps, False)) and ps.OutlineCount() > 0
    except Exception:  # noqa: BLE001
        ok = False
    return ps if ok else None


@op("fab_measure")
def op_fab_measure(b, a, ctx):
    """Measure real PCB geometry for the fab capability check (never saves the board, mm)."""
    lim_arg = a.get("limits") or {}

    def _lm(key, default_mm):
        v = lim_arg.get(key)
        if v is None:
            return int(round(default_mm * 1e6))
        return int(round(float(v) * 1e6))

    def _lm_opt(key):
        v = lim_arg.get(key)
        return int(round(float(v) * 1e6)) if v is not None else None

    def _at(v, label, x, y, layer):
        return {"v": round(v / 1e6, 4), "at": label, "x": round(x / 1e6, 4), "y": round(y / 1e6, 4), "layer": layer}

    # Zone fills as saved may be stale or missing: refill in memory (DRC does the same).
    notes = []
    if len(b.Zones()):
        try:
            b.BuildConnectivity()
            filled = P.ZONE_FILLER(b).Fill(b.Zones())
            b.BuildConnectivity()
        except Exception:  # noqa: BLE001
            filled = False
        if not filled:
            notes.append("zone refill failed: zones measured as saved")

    cu_layers = _fm_copper_layers(b)
    ol = B.outline_info(b)
    ol_ps = _fm_outline(b)
    has_ol = ol_ps is not None

    edges = []
    if has_ol:
        edges = [_fm_item([s + (0,)], at="edge", layer="Edge.Cuts", id="edge%d" % k)
                 for k, s in enumerate(_fm_poly_segs(ol_ps))]

    segs, vias = _fm_track_segs(b)

    # Stats accumulators
    st_tw = _FmStat(_lm("track_width_min_mm", 0.2))
    st_ts = _FmStat(_lm("track_space_min_mm", 0.2))
    st_p2t = _FmStat(_lm("pad_to_track_min_mm", 0.2))
    st_ar = _FmStat(_lm("pth_annular_min_mm", 0.254), _lm_opt("pth_annular_rec_mm"))
    st_vh = _FmStat(_lm("via_hole_min_mm", 0.15), _lm_opt("via_hole_rec_mm"))
    st_vd = _FmStat(_lm("via_diameter_min_mm", 0.25))
    st_vdiff = _FmStat(_lm("via_diameter_minus_hole_min_mm", 0.1))
    st_vhh = _FmStat(_lm("via_hole_to_hole_mm", 0.2))
    st_phh = _FmStat(_lm("pad_hole_to_hole_mm", 0.45))
    st_npth = _FmStat(_lm("npth_min_mm", 0.5))
    st_pslot_w = _FmStat(_lm("plated_slot_min_width_mm", 0.5))
    st_nslot_w = _FmStat(_lm("npth_slot_min_width_mm", 1.0))
    st_vht = _FmStat(_lm("via_hole_to_track_mm", 0.2))
    st_ptht = _FmStat(_lm("pth_to_track_min_mm", 0.28), _lm_opt("pth_to_track_rec_mm"))
    st_nptht = _FmStat(_lm("npth_to_track_mm", 0.2))
    st_edge = _FmStat(_lm("copper_to_edge_mm", 0.2))
    st_smd_gap = _FmStat(_lm("smd_pad_gap_min_mm", 0.15))
    st_smd_min = _FmStat(_lm("smd_pad_min_mm", 0.25))
    st_mask = _FmStat(_lm("mask_bridge_min_mm", 0.2))
    st_silk_w = _FmStat(_lm("silk_line_min_mm", 0.15))
    st_silk_h = _FmStat(_lm("silk_text_height_min_mm", 1.0))
    st_silk_pad = _FmStat(_lm("silk_to_pad_mm", 0.15))
    spacing = {"track_spacing": st_ts, "pad_to_track": st_p2t, "smd_pad_gap": st_smd_gap}

    drill_max_items = []
    plugged_vias = []
    slot_ratios = []
    via_in_pad = []
    in_pad = set()

    # Tracks: width
    for seg in segs:
        mx = (seg["s"].x + seg["e"].x) // 2
        my = (seg["s"].y + seg["e"].y) // 2
        st_tw.add(seg["w"], seg["at"], mx, my, seg["layer"])

    # Vias: hole, diameter, diameter-hole, drill max, plugged vias
    via_holes = []
    for v in vias:
        st_vh.add(v["drill"], v["at"], v["x"], v["y"], v["layer"])
        st_vd.add(v["d"], v["at"], v["x"], v["y"], v["layer"])
        st_vdiff.add(v["d"] - v["drill"], v["at"], v["x"], v["y"], v["layer"])
        drill_max_items.append(_at(v["drill"], v["at"], v["x"], v["y"], v["layer"]))
        plugged_vias.append(_at(v["d"], v["at"], v["x"], v["y"], v["layer"]))
        via_holes.append(_fm_item([(v["x"], v["y"], v["x"], v["y"], v["drill"] / 2.0)],
                                  at=v["at"], layer=v["layer"], net=v["net"], id=v["id"],
                                  span=frozenset(lid for lid, _ln in cu_layers if v["item"].IsOnLayer(lid))))

    # Collect pads across all footprints
    pads_by_lid = {lid: [] for lid, _ln in cu_layers}
    mask_pads_by_side = {P.F_Cu: [], P.B_Cu: []}
    pad_holes = []
    pth_holes = []
    npth_holes = []

    for fp in b.GetFootprints():
        ref = fp.GetReference()
        fp_key = fp.m_Uuid.AsString()
        tie = frozenset(p.GetNetname() for p in fp.Pads()) if fp.IsNetTie() else None
        for pad in fp.Pads():
            label = "%s.%s" % (ref, pad.GetNumber())
            attr = pad.GetAttribute()
            net = pad.GetNetname()
            pos = pad.GetPosition()
            uid = pad.m_Uuid.AsString()
            dx, dy = int(pad.GetDrillSizeX()), int(pad.GetDrillSizeY())
            has_hole = bool(pad.HasHole()) and dx > 0 and dy > 0
            is_npth = (attr == P.PAD_ATTRIB_NPTH)
            is_smd = (attr == P.PAD_ATTRIB_SMD)
            is_pth = (attr in (P.PAD_ATTRIB_PTH, P.PAD_ATTRIB_CONN)) and has_hole
            hole = None

            if has_hole:
                is_slot = (pad.GetDrillShape() == P.PAD_DRILL_SHAPE_OBLONG) or (dx != dy)
                hw, hl = min(dx, dy), max(dx, dy)
                hole = _fm_capsule(pos.x, pos.y, dx, dy, pad.GetOrientationDegrees())
                layer_lbl = "F.Cu" if pad.IsOnLayer(P.F_Cu) else ("B.Cu" if pad.IsOnLayer(P.B_Cu) else "")
                hole_item = _fm_item([hole], at=label, layer=layer_lbl, net=net, id=uid, pad=pad)
                # A slot is routed or drilled by its width, so length is not a drill size.
                drill_max_items.append(_at(hw, label, pos.x, pos.y, layer_lbl))
                if is_npth:
                    (st_nslot_w if is_slot else st_npth).add(hw, label, pos.x, pos.y, layer_lbl)
                    npth_holes.append(hole_item)
                else:
                    if is_slot:
                        st_pslot_w.add(hw, label, pos.x, pos.y, layer_lbl)
                        slot_ratios.append({"v": round(hl / float(hw), 4), "at": label, "x": round(pos.x / 1e6, 4),
                                            "y": round(pos.y / 1e6, 4), "layer": layer_lbl})
                    pth_holes.append(hole_item)
                pad_holes.append(hole_item)

            # Copper per layer
            if is_npth and pad.GetSizeX() <= dx and pad.GetSizeY() <= dy:
                continue
            min_annular = None
            min_ann_layer = ""
            for lid, lname in cu_layers:
                # KiCad can leave out the ring on layers where the pad is not connected.
                if not pad.IsOnLayer(lid) or not pad.FlashLayer(lid):
                    continue
                item = _fm_pad_item(pad, lid, kind="pad", at=label, layer=lname, net=net, lid=lid, id=uid,
                                    fp=fp_key, num=pad.GetNumber(), tie=tie, smd=is_smd)
                if item is None:
                    continue
                pads_by_lid[lid].append(item)
                if lid in (P.F_Cu, P.B_Cu) and pad.IsOnLayer(P.F_Mask if lid == P.F_Cu else P.B_Mask):
                    mask_pads_by_side[lid].append(item)
                if is_pth and has_hole:
                    outer = item
                    if pad.GetShape() == P.PAD_SHAPE_CUSTOM:     # an inner polygon would thin the ring
                        outer = _fm_pad_item(pad, lid, err=P.ERROR_OUTSIDE) or item
                    ann = _fm_ring_nm(outer, hole)
                    if min_annular is None or ann < min_annular:
                        min_annular, min_ann_layer = ann, lname
            if min_annular is not None:
                st_ar.add(min_annular, label, pos.x, pos.y, min_ann_layer)

            if is_smd:
                side = P.F_Cu if pad.IsOnLayer(P.F_Cu) else (P.B_Cu if pad.IsOnLayer(P.B_Cu) else None)
                if side is not None:
                    ps = P.SHAPE_POLY_SET()
                    pad.TransformShapeToPolygon(ps, side, 0, _FM_ERR_NM, P.ERROR_INSIDE)
                    w_nm, h_nm = _fm_pad_smd_dims_nm(pad, ps)
                    st_smd_min.add(min(w_nm, h_nm), label, pos.x, pos.y, "F.Cu" if side == P.F_Cu else "B.Cu")

    # Hole to hole: vias, pads, and vias against pads (judged by the via limit)
    # (blind and buried vias on separate layers never meet)
    _fm_sweep(via_holes, None, st_vhh, lambda x, y: bool(x["span"] & y["span"]))
    _fm_sweep(pad_holes, None, st_phh)
    _fm_sweep(via_holes, pad_holes, st_vhh)

    # Filled zones per copper layer
    zones_by_lid = {lid: [] for lid, _ln in cu_layers}
    all_zones = list(b.Zones()) + [z for fp in b.GetFootprints() for z in fp.Zones()]
    for z in all_zones:
        if z.GetIsRuleArea():
            continue
        net = z.GetNetname()
        for lid, lname in cu_layers:
            if not z.GetLayerSet().Contains(lid):
                continue
            item = _fm_poly_item(z.GetFilledPolysList(lid), kind="zone", at=(net or "zone") + " pour",
                                 layer=lname, net=net, id=z.m_Uuid.AsString())
            if item is not None:
                zones_by_lid[lid].append(item)

    graphics, gfx_widths = _fm_copper_graphics(b, dict(cu_layers))
    for w, label, x, y, lname in gfx_widths:
        st_tw.add(w, label, x, y, lname)

    st_sn = _FmStat(_lm("same_net_track_space_mm", 0.25))

    # One pass per copper layer
    for lid, lname in cu_layers:
        l_segs = [s for s in segs if s["lid"] == lid]
        # Through vias are on inner layers too, although their ids are not between top and bottom.
        on = [v for v in vias if v["item"].IsOnLayer(lid)]
        l_vias = [_fm_item([(v["x"], v["y"], v["x"], v["y"], v["d"] / 2.0)], kind="via", at=v["at"],
                           layer=lname, net=v["net"], id=v["id"]) for v in on if v["item"].FlashLayer(lid)]
        l_vholes = [_fm_item([(v["x"], v["y"], v["x"], v["y"], v["drill"] / 2.0)], at=v["at"],
                             layer=lname, net=v["net"], id=v["id"]) for v in on]
        l_pads = pads_by_lid[lid]
        smd = [p for p in l_pads if p["smd"]]
        copper = l_segs + l_vias + l_pads + [g for g in graphics if g["lid"] == lid] + zones_by_lid[lid]

        # Different-net spacing: each pair goes to exactly one rule.
        for rule, first, second in (("track_spacing", copper, None), ("pad_to_track", l_pads, l_segs),
                                    ("smd_pad_gap", smd, None)):
            _fm_sweep(first, second, spacing[rule], lambda x, y, rule=rule: (
                not _fm_related(x, y) and _fm_pair_rule(x, y) == rule))

        # Via / PTH hole to track (different net), NPTH hole to track (any net)
        other_net = lambda h, s: h["net"] != s["net"]  # noqa: E731
        _fm_sweep(l_vholes, l_segs, st_vht, other_net)
        _fm_sweep([h for h in pth_holes if h["pad"].IsOnLayer(lid)], l_segs, st_ptht, other_net)
        _fm_sweep(npth_holes, l_segs, st_nptht)

        # Copper to routed edge
        _fm_sweep(copper, edges, st_edge)

        # Same-net parallel track spacing (advice only)
        _fm_same_net_space(st_sn, l_segs, l_pads + l_vias)

        # Via in SMD pad (advice)
        if lid in (P.F_Cu, P.B_Cu):
            for i, j in sorted(_fm_near(smd, l_vholes, 0)):
                if smd[i]["id"] not in in_pad:
                    in_pad.add(smd[i]["id"])
                    via_in_pad.append({"at": smd[i]["at"],
                                       "x": round(l_vholes[j]["segs"][0][0] / 1e6, 4),
                                       "y": round(l_vholes[j]["segs"][0][1] / 1e6, 4), "layer": lname})

    # Soldermask bridge between pads of different nets
    for side in (P.F_Cu, P.B_Cu):
        _fm_sweep(mask_pads_by_side[side], None, st_mask, lambda x, y: not _fm_related(x, y))

    # Silkscreen (both sides, visible items only, ignore silk outside board for pad clearance)
    silk_lines, silk_texts, silk_shapes = _fm_silk_items(b, ol_ps)
    for w, label, x, y, lname in silk_lines:
        st_silk_w.add(w, label, x, y, lname)
    for h, label, x, y, lname in silk_texts:
        st_silk_h.add(h, label, x, y, lname)
    for s_lay, c_lay in ((P.F_SilkS, P.F_Cu), (P.B_SilkS, P.B_Cu)):
        _fm_sweep(silk_shapes[s_lay], pads_by_lid.get(c_lay, []), st_silk_pad)

    # Antenna area: every kind of copper, on any layer
    antenna_copper = _fm_antenna(b, segs + [
        _fm_item([(v["x"], v["y"], v["x"], v["y"], v["d"] / 2.0)], kind="via", at=v["at"], layer=v["layer"],
                 net=v["net"], id=v["id"]) for v in vias]
        + graphics + [c for lid, _ln in cu_layers for c in pads_by_lid[lid] + zones_by_lid[lid]])

    return {
        "antenna_copper": antenna_copper,
        "board": {
            "width_mm": round(ol["width"], 4) if ol else None,
            "height_mm": round(ol["height"], 4) if ol else None,
            "copper_layers": int(b.GetCopperLayerCount()),
        },
        "notes": notes,
        "track_width": st_tw.to_dict(),
        "track_spacing": st_ts.to_dict(),
        "pad_to_track": st_p2t.to_dict(),
        "pth_annular_ring": st_ar.to_dict(),
        "via_hole": st_vh.to_dict(),
        "via_diameter": st_vd.to_dict(),
        "via_diameter_minus_hole": st_vdiff.to_dict(),
        "via_hole_to_hole": st_vhh.to_dict(),
        "pad_hole_to_hole": st_phh.to_dict(),
        "drill_max": drill_max_items,
        "npth_min": st_npth.to_dict(),
        "plated_slot_width": st_pslot_w.to_dict(),
        "plated_slot_length_ratio": slot_ratios,
        "npth_slot_width": st_nslot_w.to_dict(),
        "via_hole_to_track": st_vht.to_dict(),
        "pth_to_track": st_ptht.to_dict(),
        "npth_to_track": st_nptht.to_dict(),
        "copper_to_edge": st_edge.to_dict(),
        "smd_pad_gap": st_smd_gap.to_dict(),
        "smd_pad_min": st_smd_min.to_dict(),
        "mask_bridge": st_mask.to_dict(),
        "silk_line_width": st_silk_w.to_dict(),
        "silk_text_height": st_silk_h.to_dict(),
        "silk_to_pad": st_silk_pad.to_dict(),
        "plugged_vias": plugged_vias,
        "same_net_track_space": st_sn.to_dict(),
        "via_in_pad": via_in_pad,
    }


# ── silkscreen: make it meet the fab limits ───────────────────────────────
_SF_TOL_NM = 50             # the check compares mm rounded to 4 places
_SF_MARGIN_NM = 1000        # a cut end keeps this much more than the limit
_SF_PIECE_NM = 200000       # shorter pieces of a cut line are dropped
_SF_TEXT = ("PCB_TEXT", "PCB_TEXTBOX", "PCB_FIELD")


def _sf_locked(item, fp):
    return bool(item.IsLocked() or (fp is not None and fp.IsLocked()))     # children do not inherit the flag


def _sf_visible_silk(item):
    if item.GetLayer() not in (P.F_SilkS, P.B_SilkS):
        return False
    if item.GetClass() in _SF_TEXT:
        return bool(item.IsVisible()) and bool(str(item.GetShownText(True)).strip())
    return item.GetClass() == "PCB_SHAPE"


def _sf_thin(item, line):
    """True when the stroke of a silk item is below ``line``, judged like the fab check."""
    if item.GetClass() in _SF_TEXT:
        return 0 < item.GetEffectiveTextPenWidth() < line - _SF_TOL_NM
    w = item.GetWidth()
    return w < line - _SF_TOL_NM and (w > 0 or not item.IsSolidFill())


def _sf_near_pads(b, gap):
    """[(silk item, x, y, pads of its side)] for silk nearer than ``gap`` to a pad, as the fab check sees it."""
    shapes = _fm_silk_items(b, _fm_outline(b))[2]
    out = []
    for s_lay, c_lay in ((P.F_SilkS, P.F_Cu), (P.B_SilkS, P.B_Cu)):
        pads = []
        for fp in b.GetFootprints():
            for pad in fp.Pads():
                if pad.GetAttribute() == P.PAD_ATTRIB_NPTH and pad.GetSizeX() <= pad.GetDrillSizeX() \
                        and pad.GetSizeY() <= pad.GetDrillSizeY():
                    continue
                if pad.IsOnLayer(c_lay) and pad.FlashLayer(c_lay):
                    item = _fm_pad_item(pad, c_lay, id=pad.m_Uuid.AsString())
                    if item is not None:
                        pads.append(item)
        best = {}
        for (i, _j), (d, x, y) in _fm_near(shapes[s_lay], pads, gap).items():
            if d < gap - _SF_TOL_NM and (i not in best or d < best[i][0]):
                best[i] = (d, x, y)
        out += [(shapes[s_lay][i], x, y, pads) for i, (_d, x, y) in sorted(best.items())]
    return out


def _sf_outside(x0, y0, x1, y1, pads, dist):
    """Parts (t0, t1) of a segment whose points all keep ``dist`` from every pad."""
    def at(t):
        return x0 + t * (x1 - x0), y0 + t * (y1 - y0)

    def edge(inside, outside, near):
        for _ in range(50):
            m = (inside + outside) / 2.0
            inside, outside = (m, outside) if near(m) else (inside, m)
        return outside

    box = (min(x0, x1) - dist, min(y0, y1) - dist, max(x0, x1) + dist, max(y0, y1) + dist)
    pads = [p for p in pads if p["bb"][0] <= box[2] and p["bb"][2] >= box[0]
            and p["bb"][1] <= box[3] and p["bb"][3] >= box[1]]
    banned = []
    for p in pads:
        for ax, ay, bx, by, r in p["segs"]:
            reach = dist + r
            if min(ax, bx) - reach > max(x0, x1) or max(ax, bx) + reach < min(x0, x1) \
                    or min(ay, by) - reach > max(y0, y1) or max(ay, by) + reach < min(y0, y1):
                continue

            def gap(t):
                return _fm_pt_seg_dist(*at(t), ax, ay, bx, by)

            lo, hi = 0.0, 1.0              # the distance is convex along the line: find its lowest point
            for _ in range(60):
                m0, m1 = lo + (hi - lo) / 3.0, hi - (hi - lo) / 3.0
                lo, hi = (lo, m1) if gap(m0) < gap(m1) else (m0, hi)
            if gap(lo) >= reach:
                continue

            def near(t):
                return gap(t) < reach

            banned.append((0.0 if near(0.0) else edge(lo, 0.0, near), 1.0 if near(1.0) else edge(lo, 1.0, near)))
    spans, t = [], 0.0
    for a_, b_ in sorted(banned) + [(1.0, 1.0)]:
        if a_ > t:
            x, y = at((t + a_) / 2.0)
            # deep inside a big pad no edge is near
            if not any(p["fill"] and _fm_inside(p, x, y) for p in pads):
                spans.append((t, a_))
        t = max(t, b_)
    return spans


def _sf_segment(owner, like, p0, p1):
    """A new silk line in ``owner`` with the layer, width and style of ``like``."""
    s = P.PCB_SHAPE(owner, P.SHAPE_T_SEGMENT)
    s.SetLayer(like.GetLayer())
    s.SetWidth(like.GetWidth())
    s.SetLineStyle(like.GetLineStyle())
    s.SetStart(P.VECTOR2I(*p0))
    s.SetEnd(P.VECTOR2I(*p1))
    owner.Add(s)
    group = like.GetParentGroup()
    if group is not None:
        group.AddItem(s)
    return s


def _sf_cut(owner, item, pads, gap):
    """Cut a silk line back from the pads. False when there is nothing to cut."""
    s, e = item.GetStart(), item.GetEnd()
    length = math.hypot(e.x - s.x, e.y - s.y)
    spans = _sf_outside(s.x, s.y, e.x, e.y, pads, gap + item.GetWidth() / 2.0 + _SF_MARGIN_NM)
    if spans == [(0.0, 1.0)]:
        return False
    ends = [[(int(round(s.x + t * (e.x - s.x))), int(round(s.y + t * (e.y - s.y)))) for t in span]
            for span in spans if (span[1] - span[0]) * length >= _SF_PIECE_NM]
    for p0, p1 in ends[1:]:
        _sf_segment(owner, item, p0, p1)
    if ends:
        item.SetStart(P.VECTOR2I(*ends[0][0]))
        item.SetEnd(P.VECTOR2I(*ends[0][1]))
    else:
        _take_off(owner, item)
    return True


@op("silk_fix")
def op_silk_fix(b, a, ctx):
    """Silkscreen to the fab limits: a bigger text and pen, wider lines, lines cut back from pads,
    references re-seated. A limit that is not given is not touched; neither is anything locked."""
    lim = a.get("limits") or {}
    height, line, gap = (mm(float(lim.get(k) or 0)) for k in
                         ("silk_text_height_min_mm", "silk_line_min_mm", "silk_to_pad_mm"))
    resized = widened = cut = 0
    for item, fp in _fm_silk_objs(b):
        if not _sf_visible_silk(item) or _sf_locked(item, fp):
            continue
        if item.GetClass() in _SF_TEXT:
            changed = False
            h = item.GetTextHeight()
            if 0 < h < height - _SF_TOL_NM:
                item.SetTextSize(P.VECTOR2I(int(round(item.GetTextWidth() * height / float(h))), height))
                changed = True
            if line and _sf_thin(item, line) and item.GetTextThickness() < line:
                item.SetTextThickness(line)
                changed = True
            resized += changed
        elif line and _sf_thin(item, line):
            item.SetWidth(line)
            widened += 1

    refs = []
    if gap:
        for it, _x, _y, pads in _sf_near_pads(b, gap):
            item, fp = it["obj"], it["fp"]
            if item.GetClass() != "PCB_SHAPE" or _sf_locked(item, fp):
                continue
            owner = b if fp is None else fp
            if item.GetShape() == P.SHAPE_T_SEGMENT:
                cut += _sf_cut(owner, item, pads, gap)
            elif item.GetShape() == P.SHAPE_T_RECT and not item.IsSolidFill() and not item.GetCornerRadius():
                s, e = item.GetStart(), item.GetEnd()
                pts = [(s.x, s.y), (e.x, s.y), (e.x, e.y), (s.x, e.y)]
                sides = [_sf_segment(owner, item, pts[i], pts[(i + 1) % 4]) for i in range(4)]
                _take_off(owner, item)
                cut += sum(_sf_cut(owner, side, pads, gap) for side in sides)

        fps = list(b.GetFootprints())
        names = [fp.GetReference() for fp in fps]
        near = {it["obj"].m_Uuid.AsString() for it, _x, _y, _p in _sf_near_pads(b, gap)}
        for fp in fps:
            t = fp.Reference()
            # a name used twice cannot be told apart by silk_tidy2: leave it for the report
            if t.m_Uuid.AsString() in near and not _sf_locked(t, fp) and not fp.IsBoardOnly() \
                    and names.count(fp.GetReference()) == 1:
                refs.append(fp.GetReference())
    moved = []
    if refs:                 # an empty list would mean every reference; min_size stops any shrinking
        moved = op_silk_tidy2(b, {"refs": refs, "hide": "never", "pad_gap": tomm(gap), "min_size": 1000.0},
                              ctx)["moved"]

    left = []

    def report(item, fp, rule, x, y):
        entry = {"at": fp.GetReference() if fp is not None else "board", "x": round(tomm(x), 4),
                 "y": round(tomm(y), 4), "rule": rule}
        if _sf_locked(item, fp):
            entry["why"] = "locked"
        left.append(entry)

    for item, fp in _fm_silk_objs(b):
        if not _sf_visible_silk(item):
            continue
        p = item.GetPosition()
        if item.GetClass() in _SF_TEXT and item.GetTextHeight() < height - _SF_TOL_NM:
            report(item, fp, "silk_text_height", p.x, p.y)
        if line and _sf_thin(item, line):
            report(item, fp, "silk_line_width", p.x, p.y)
    if gap:
        for it, x, y, _pads in _sf_near_pads(b, gap):
            report(it["obj"], it["fp"], "silk_to_pad", x, y)
    if resized or widened or cut:
        ctx["modified"] = True
    return {"text_resized": resized, "lines_widened": widened, "lines_cut": cut, "refs_moved": moved,
            "left": left[:_FM_MAX_KEEP], "left_count": len(left)}


# ── tracks that connect nothing ───────────────────────────────────────────
@op("prune_tracks")
def op_prune_tracks(b, a, ctx):
    """Remove unlocked tracks of the named nets that no pad needs (a second path, a dead end), the thinnest first,
    and the vias only they used. Filled pours count as connections."""
    nets = set(a.get("nets") or [])
    if not nets:
        raise WorkerError("prune_tracks needs nets", "BAD_ARGUMENT")
    P.ZONE_FILLER(b).Fill(b.Zones())          # a stale fill would show a connection that is not there
    before = B.unconnected_by_net(b)
    if before is None:
        raise WorkerError("the connectivity of the board could not be read", "NO_CONNECTIVITY")
    cand = [t for t in b.GetTracks() if t.GetClass() != "PCB_VIA" and t.GetNetname() in nets and not t.IsLocked()]
    cand.sort(key=lambda t: (t.GetWidth(), -t.GetLength(), t.GetStart().x, t.GetStart().y, t.GetEnd().x, t.GetEnd().y))
    undo, gone, ends = _Undo(b), [], set()
    for t in cand:
        m, net = undo.mark(), t.GetNetname()
        undo.remove(t)
        after = B.unconnected_by_net(b)
        if after is None or after.get(net, 0) > before.get(net, 0):
            undo.undo(m)
            continue
        gone.append(t)
        ends |= {(net, p.x, p.y) for p in (t.GetStart(), t.GetEnd())}
    held = [t for t in b.GetTracks() if t.GetClass() != "PCB_VIA"]
    pours = [z for z in b.Zones() if not z.GetIsRuleArea()]
    vias = 0
    for v in [t for t in b.GetTracks() if t.GetClass() == "PCB_VIA"]:
        p, net = v.GetPosition(), v.GetNetname()
        if (net, p.x, p.y) not in ends or v.IsLocked() or any(t.GetNetname() == net and t.HitTest(p) for t in held) \
                or any(z.GetNetname() == net and z.Outline().Contains(p) for z in pours):
            continue                          # a via in a pour of its net stitches it
        m = undo.mark()
        undo.remove(v)
        after = B.unconnected_by_net(b)
        if after is None or after.get(net, 0) > before.get(net, 0):
            undo.undo(m)
        else:
            vias += 1
    if gone:
        P.ZONE_FILLER(b).Fill(b.Zones())
        after = B.unconnected_by_net(b)
        if after is None or any(n > before.get(k, 0) for k, n in after.items()):
            undo.undo()
            P.ZONE_FILLER(b).Fill(b.Zones())
            return {"tracks": 0, "vias": 0, "length_mm": 0.0, "removed": [], "reverted": "a refilled pour lost a connection"}
        ctx["modified"] = True
        ctx["needs_fill"] = True
    return {"tracks": len(gone), "vias": vias, "length_mm": round(sum(tomm(t.GetLength()) for t in gone), 3),
            "removed": [{"net": t.GetNetname(), "from": vxy(t.GetStart()), "to": vxy(t.GetEnd()),
                         "width": round(tomm(t.GetWidth()), 4), "layer": t.GetLayerName()} for t in gone[:_FM_MAX_KEEP]]}


# ── EMC layout advice: geometry only; review/emc.py judges ─────────────────────
def _emc_fill(zones, lid):
    """Union of the filled copper of ``zones`` on one layer."""
    ps = P.SHAPE_POLY_SET()
    for z in zones:
        if z.GetLayerSet().Contains(lid):
            ps.Append(z.GetFilledPolysList(lid))
    ps.Simplify()
    return ps


def _emc_add(ps, item, lid, grow):
    item.TransformShapeToPolygon(ps, lid, int(grow), _FM_ERR_NM, P.ERROR_OUTSIDE)


def _emc_pieces(ps):
    """One poly set per outline (with its holes) of ``ps``."""
    for i in range(ps.OutlineCount()):
        one = P.SHAPE_POLY_SET()
        one.AddOutline(ps.Outline(i))
        for j in range(ps.HoleCount(i)):
            one.AddHole(ps.Hole(i, j), 0)
        yield one


def _emc_point(ps):
    """A point in ``ps``: the bbox centre of its largest outline if inside, else one of its vertices."""
    one = max(_emc_pieces(ps), key=lambda p: p.Area())
    c = one.BBox().Centre()
    if not one.Contains(c):
        c = one.Outline(0).CPoint(0)
    return c.x, c.y


def _emc_runs(samples, link):
    """Cluster uncovered samples ``(x, y, length)`` that lie within ``link`` of each other."""
    grid = {}
    for i, (x, y, _w) in enumerate(samples):
        grid.setdefault((x // link, y // link), []).append(i)
    seen = [False] * len(samples)
    for i in range(len(samples)):
        if seen[i]:
            continue
        seen[i] = True
        todo, run = [i], []
        while todo:
            k = todo.pop()
            run.append(samples[k])
            x, y = samples[k][0], samples[k][1]
            for cx in (x // link - 1, x // link, x // link + 1):
                for cy in (y // link - 1, y // link, y // link + 1):
                    for j in grid.get((cx, cy), ()):
                        if not seen[j] and math.hypot(samples[j][0] - x, samples[j][1] - y) <= link:
                            seen[j] = True
                            todo.append(j)
        yield run


@op("emc_measure")
def op_emc_measure(b, a, ctx):
    """Geometry for design_review's emc advice. Refills zones in memory; the caller must not save (mm).

    ``gnd`` / ``power``: net names by role; ``skip``: nets left out of the return-path sampling.
    """
    gnd, power, skip = set(a.get("gnd") or ()), set(a.get("power") or ()), set(a.get("skip") or ())
    step = mm(float(a.get("step_mm", 0.25)))
    min_area = float(a.get("dead_area_min_mm2", 25.0)) * 1e12
    via_r = mm(float(a.get("via_mm", 0.6))) // 2
    clear = mm(float(a.get("clearance_mm", 0.2)))
    cos_par = math.cos(math.radians(float(a.get("parallel_deg", 3.0))))
    factor = float(a.get("parallel_factor", 3.0))

    def _signal(net):
        return bool(net) and net not in gnd and net not in power and not net.startswith("unconnected-")

    def _mm(v):
        return round(v / 1e6, 3)

    segs, vias = _fm_track_segs(b)
    fps = list(b.GetFootprints())
    pads = [p for f in fps for p in f.Pads()]
    zones = list(b.Zones()) + [z for f in fps for z in f.Zones()]
    out = {"routed": bool(segs), "notes": [], "return_gap": [], "dead": [], "vias": [], "parallel": [], "pads": {}}
    for f in fps:
        side = "B.Cu" if f.IsFlipped() else "F.Cu"
        out["pads"][f.GetReference()] = [[p.GetNumber(), p.GetNetname(), _mm(p.GetPosition().x),
                                          _mm(p.GetPosition().y), side] for p in f.Pads()]
    if not segs:
        return out

    gzones = [z for z in zones if not z.GetIsRuleArea() and z.GetNetname() in gnd]
    fill_s = 0.0
    if len(b.Zones()):
        b.BuildConnectivity()
        start = time.monotonic()
        filled = P.ZONE_FILLER(b).Fill(b.Zones())
        fill_s = time.monotonic() - start
        if not filled:
            out["notes"].append("zone refill failed: zones measured as saved")
    # stack order, not layer id order: B.Cu has a low id but is the last layer
    lids = sorted((lid for lid, _ in _fm_copper_layers(b)), key=lambda l: (l == P.B_Cu, l))
    name = {lid: b.GetLayerName(lid) for lid in lids}
    fill = {lid: _emc_fill(gzones, lid) for lid in lids}

    # ground copper per layer: pours, plus ground tracks, pads and vias
    ground = {}
    for lid in lids:
        ps = P.SHAPE_POLY_SET(fill[lid])
        for item in list(b.GetTracks()) + pads:
            if item.GetNetname() in gnd and item.IsOnLayer(lid):
                _emc_add(ps, item, lid, 0)
        ps.BuildBBoxCaches()
        ground[lid] = ps

    # a) signal track length with no ground copper on a neighbouring layer
    bare = {}
    for s in segs:
        net, lid = s["net"], s["lid"]
        if not net or net in gnd or net in skip or net.startswith("unconnected-") or lid not in lids:
            continue
        i = lids.index(lid)
        near = [ground[l] for l in lids[max(i - 1, 0):i + 2] if l != lid]
        x0, y0, x1, y1 = s["s"].x, s["s"].y, s["e"].x, s["e"].y
        length = math.hypot(x1 - x0, y1 - y0)
        n = max(1, int(math.ceil(length / step)))
        for k in range(n):
            x, y = int(x0 + (x1 - x0) * (k + 0.5) / n), int(y0 + (y1 - y0) * (k + 0.5) / n)
            pt = P.VECTOR2I(x, y)
            if not any(g.Contains(pt, -1, 0, True) for g in near):
                bare.setdefault((net, lid), []).append((x, y, length / n))
    for (net, lid), samples in sorted(bare.items()):
        run = max(_emc_runs(samples, int(step * 1.6)), key=lambda r: sum(w for _x, _y, w in r))
        total = sum(w for _x, _y, w in run)
        cx, cy = sum(x for x, _y, _w in run) / len(run), sum(y for _x, y, _w in run) / len(run)
        x, y, _w = min(run, key=lambda q: math.hypot(q[0] - cx, q[1] - cy))
        out["return_gap"].append({"net": net, "layer": name[lid], "len": _mm(total), "x": _mm(x), "y": _mm(y)})

    # c) signal vias: distance to the nearest ground via or plated ground pad
    back = [(v["x"], v["y"]) for v in vias if v["net"] in gnd]
    back += [(p.GetPosition().x, p.GetPosition().y) for p in pads
             if p.GetNetname() in gnd and p.GetAttribute() == P.PAD_ATTRIB_PTH]
    for v in vias:
        if _signal(v["net"]):
            d = min((math.hypot(v["x"] - x, v["y"] - y) for x, y in back), default=None)
            out["vias"].append({"net": v["net"], "x": _mm(v["x"]), "y": _mm(v["y"]),
                                "layers": f"{b.GetLayerName(v['item'].TopLayer())}-"
                                          f"{b.GetLayerName(v['item'].BottomLayer())}",
                                "dist": None if d is None else _mm(d)})

    # d) long parallel runs of two signal nets on one layer
    sig = []
    for s in segs:
        dx, dy = s["e"].x - s["s"].x, s["e"].y - s["s"].y
        length = math.hypot(dx, dy)
        if length and _signal(s["net"]):
            sig.append((s, length, dx / length, dy / length))
    cell = mm(2)
    grid = {}
    for j, (s, *_) in enumerate(sig):
        # own width only: a pair's limit is the wider track's, so the wider one's cells already cover it
        for c in _fm_cells((s["s"].x, s["s"].y, s["e"].x, s["e"].y), int(factor * s["w"]), cell):
            grid.setdefault((s["lid"],) + c, []).append(j)
    spans, seen = {}, set()
    for members in grid.values():
        for i in members:
            for j in members:
                sa, la, ux, uy = sig[i]
                sb, _lb, vx, vy = sig[j]
                if sa["net"] >= sb["net"] or (i, j) in seen:
                    continue
                seen.add((i, j))
                if abs(ux * vx + uy * vy) < cos_par:
                    continue
                x0, y0 = sa["s"].x, sa["s"].y
                t = [(q.x - x0) * ux + (q.y - y0) * uy for q in (sb["s"], sb["e"])]
                off = [(q.y - y0) * ux - (q.x - x0) * uy for q in (sb["s"], sb["e"])]
                lo, hi = max(0.0, min(t)), min(la, max(t))
                if hi - lo <= 0 or t[0] == t[1]:
                    continue
                dist = abs(off[0] + (off[1] - off[0]) * ((lo + hi) / 2 - t[0]) / (t[1] - t[0]))
                if dist < factor * max(sa["w"], sb["w"]):
                    spans.setdefault((sa["net"], sb["net"], sa["lid"]), {}).setdefault(i, []).append((lo, hi, dist))
    for (na, nb, lid), by_seg in sorted(spans.items()):
        total, best, gap = 0.0, (0.0, 0, 0), None
        for i, ivs in by_seg.items():
            sa, _la, ux, uy = sig[i]
            merged = []
            for lo, hi, dist in sorted(ivs):
                gap = dist if gap is None else min(gap, dist)
                if merged and lo <= merged[-1][1]:
                    merged[-1][1] = max(merged[-1][1], hi)
                else:
                    merged.append([lo, hi])
            for lo, hi in merged:
                total += hi - lo
                if hi - lo > best[0]:
                    mid = (lo + hi) / 2
                    best = (hi - lo, sa["s"].x + ux * mid, sa["s"].y + uy * mid)
        out["parallel"].append({"a": na, "b": nb, "layer": name[lid], "len": _mm(total), "dist": _mm(gap),
                                "x": _mm(best[1]), "y": _mm(best[2])})

    # b) pour area that is empty only because its islands were removed, per ground net: a via joins one net only.
    # Last: it refills with the islands kept, and that fill stays (the board is not saved).
    if not gzones:
        return out
    if fill_s > float(a.get("slow_fill_s", 60.0)):
        out["notes"].append(f"the board's zone fill took {fill_s:.0f} s: dead ground areas not measured (it needs a second fill)")
        return out
    by_net = {}
    for z in gzones:
        by_net.setdefault(z.GetNetname(), []).append(z)
    cut = {net: {lid: _emc_fill(zs, lid) for lid in lids} for net, zs in by_net.items()}
    modes = [(z, z.GetIslandRemovalMode()) for z in gzones]
    for z, _mode in modes:
        z.SetIslandRemovalMode(P.ISLAND_REMOVAL_MODE_NEVER)
    ok = P.ZONE_FILLER(b).Fill(b.Zones())
    full = {net: {lid: _emc_fill(zs, lid) for lid in lids} for net, zs in by_net.items()} if ok else {}
    for z, mode in modes:
        z.SetIslandRemovalMode(mode)
    if not ok:
        out["notes"].append("zone refill with islands kept failed: dead ground areas not measured")
    for net, lid in ((net, lid) for net in sorted(full) for lid in lids):
        ps = full[net][lid]
        ps.BooleanSubtract(cut[net][lid])
        for piece in _emc_pieces(ps):
            area = piece.Area()
            if area < min_area:
                continue
            # a via must sit in this area and land on this net's copper on another layer, clear of everything else
            spot = P.SHAPE_POLY_SET(piece)
            spot.Deflate(via_r, P.CORNER_STRATEGY_ROUND_ALL_CORNERS, _FM_ERR_NM)
            land, block = P.SHAPE_POLY_SET(), P.SHAPE_POLY_SET()
            for other in lids:
                if other != lid:
                    part = P.SHAPE_POLY_SET(cut[net][other])
                    part.Deflate(via_r, P.CORNER_STRATEGY_ROUND_ALL_CORNERS, _FM_ERR_NM)
                    land.Append(part)
            land.Simplify()
            spot.BooleanIntersection(land)
            for item in list(b.GetTracks()) + pads:
                for other in lids:
                    if item.IsOnLayer(other) and (item.GetNetname() != net or item.GetClass() != "PCB_TRACK"):
                        _emc_add(block, item, other, via_r + clear)
            for z in zones:
                if z.GetIsRuleArea() and z.GetDoNotAllowVias():
                    keep = P.SHAPE_POLY_SET(z.Outline())
                    keep.Inflate(via_r, P.CORNER_STRATEGY_ROUND_ALL_CORNERS, _FM_ERR_NM)
                    block.Append(keep)
            block.Simplify()
            spot.BooleanSubtract(block)
            has_via = spot.OutlineCount() > 0
            inner = P.SHAPE_POLY_SET(spot)
            inner.Deflate(mm(0.1), P.CORNER_STRATEGY_ROUND_ALL_CORNERS, _FM_ERR_NM)     # keep the rounded place legal
            x, y = _emc_point(inner if inner.OutlineCount() else spot if has_via else piece)
            out["dead"].append({"net": net, "layer": name[lid], "area": round(area / 1e12, 1), "x": _mm(x),
                                "y": _mm(y), "via": has_via})
    return out


if __name__ == "__main__":
    B.main()
