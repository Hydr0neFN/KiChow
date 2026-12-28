"""Design intent: which pin a support part serves.

A netlist cannot say it. Ten capacitors between +5V and GND are interchangeable to ERC, DRC and a netlist compare, but
not to the circuit: one is the buck's input capacitor, another decouples the gate driver. The intent is one symbol field,

    Serves = "U1.VIN"            the part belongs at pin VIN (name or number) of U1
    Serves = "U1.VIN <=3mm"      ... and its pad must end within 3 mm of that pin on the board

It lives in the schematic, KiCad carries it to the footprint, and three consumers read it: the sheet layout
(sch/pro/blocks.py), the board placement (pcb/place.py) and the checks in this module.
"""
from __future__ import annotations

import math
import re

FIELD = "Serves"
LIMIT_SMALL, LIMIT_BULK = 4.0, 8.0          # mm, pad edge to pad edge; bulk = above 2.2 uF
_ITEM = re.compile(r"^\s*([A-Za-z#][\w#]*)\.(.+?)\s*(?:<=?\s*([\d.]+)\s*mm)?\s*$")


def parse(text: str):
    """'U1.VIN <=3mm' -> ('U1', 'VIN', 3.0); None when it is not REF.PIN."""
    m = _ITEM.match(text or "")
    if not m:
        return None
    try:
        return m.group(1), m.group(2), float(m.group(3)) if m.group(3) else None
    except ValueError:
        return None


def clean(name: str) -> str:
    return re.sub(r"~\{([^}]*)\}", r"\1", name or "").strip().upper()


def pin_matches(pin: str, number: str, name: str) -> bool:
    """By number or by name; KiCad's netlist and pads write the name of a pin as 'VDD' or as 'VDD_6'."""
    n, want = clean(name), clean(pin)
    return str(number) == pin or (bool(n) and (n == want or n == f"{want}_{number}".upper()))


def rename(text: str, alias: dict) -> str:
    """The field text with a batch-local id replaced by the final reference."""
    p = parse(text)
    if p and p[0] in alias:
        return text.replace(p[0], alias[p[0]], 1)
    return text


# ── netlist view ──
def _index(nl: dict):
    pins: dict = {}
    for net, nodes in nl["nets"].items():
        for n in nodes:
            pins.setdefault(n["ref"], []).append({**n, "net": net})
    return pins


def _is_gnd(net: str) -> bool:
    from .sch import layout as LAY
    return LAY.is_ground(net.rsplit("/", 1)[-1])


def _prefix(ref: str) -> str:
    return re.sub(r"\d.*$", "", ref).upper()


def rail_caps(nl: dict, pins: dict | None = None) -> dict:
    """{ref: (rail net, pin number)} of every capacitor between a net with a supply pin on it and ground."""
    pins = pins or _index(nl)
    out = {}
    for ref, ps in pins.items():
        if _prefix(ref) != "C" or len(ps) != 2:
            continue
        hot = [p for p in ps if not _is_gnd(p["net"])]
        if len(hot) != 1:
            continue
        if any(_supply_pin(n) or _prefix(n["ref"]) == "L" for n in nl["nets"][hot[0]["net"]] if n["ref"] != ref):
            out[ref] = (hot[0]["net"], hot[0]["pin"])
    return out


_SUPPLY = re.compile(r"^(\+?\d+V\d*|\d+[.]\d+|[AD]?V(CC|DD|IN|BUS|BAT|S|M|OUT|REF)\w*|IN|PVIN|OUT|VI|VO)$", re.I)


def _supply_pin(n: dict) -> bool:
    if _prefix(n["ref"]) in ("C", "R", "L", "FB", "D", "J", "P", "CN", "TP", "H", "#PWR", "#FLG") or n["ref"].startswith("#"):
        return False
    return "power" in (n.get("pin_type") or "") or bool(_SUPPLY.match(clean(n.get("pin_name") or "")))


# ── infer ──
def _wire_groups(sch):
    """point -> group id over drawn wires only (labels and power symbols do not join anything here)."""
    key = lambda p: (round(p[0], 2), round(p[1], 2))                                        # noqa: E731
    up: dict = {}

    def find(a):
        up.setdefault(a, a)
        while up[a] != a:
            up[a] = up[up[a]]
            a = up[a]
        return a
    from . import sexpr
    segs = [(key(w["a"]), key(w["b"])) for w in sch.wires()]
    for a, b in segs:
        up[find(a)] = find(b)
    for j in sch.items("junction"):
        at = sexpr.find(j, "at")
        p = key((float(at[1]), float(at[2])))
        for a, b in segs:
            cross = (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])
            if abs(cross) < 0.02 and min(a[0], b[0]) - 0.01 <= p[0] <= max(a[0], b[0]) + 0.01 \
                    and min(a[1], b[1]) - 0.01 <= p[1] <= max(a[1], b[1]) + 0.01:
                up[find(p)] = find(a)
    return lambda p: find(key(p))


def infer(nl: dict, sheets: list) -> list[dict]:
    """Proposals for rail capacitors without the field. A capacitor wired to a pin on the drawing is explicit (high);
    one possible user on the rail is a safe guess (medium); several users and no wire is 'low' and never written."""
    pins = _index(nl)
    caps = rail_caps(nl, pins)
    info = {(p["ref"], str(p["pin"])): p for ps in pins.values() for p in ps}
    wired: dict = {}
    from .sch.pro.engine import sheet_state
    for sch in sheets:
        if sheet_state(sch) == "engine":      # KiChow drew these wires: its own guess is no evidence of the designer's intent
            continue
        group = _wire_groups(sch)
        members: dict = {}
        for s in sch.symbols(include_power=False):
            for p in s.pins_world():
                members.setdefault(group(p["xy"]), []).append((s.ref, str(p["number"])))
        for refs in members.values():
            for r, num in refs:
                if r in caps and str(caps[r][1]) == num:
                    wired[r] = [info[m] for m in refs if m != (r, num) and m in info]
    out = []
    for c in sorted(caps, key=lambda r: (_prefix(r), int(re.sub(r"\D", "", r) or 0))):
        if (nl["components"][c].get("fields") or {}).get(FIELD):
            continue
        net = caps[c][0]
        cands, conf, why = [], "low", ""
        for test, cf, w in ((_supply_pin, "high", "wired to this supply pin on the drawing"),
                            (lambda n: _prefix(n["ref"]) in ("L", "FB"), "medium", "wired to this inductor on the drawing")):
            cands = [n for n in wired.get(c, []) if test(n)]
            if cands:
                conf, why = cf, w
                break
        if not cands:
            cands = [n for n in nl["nets"][net] if _supply_pin(n)]
            conf, why = "medium", "the only part on this rail with a supply pin"
        refs = sorted({n["ref"] for n in cands})
        if len(refs) != 1:
            out.append({"ref": c, "net": net, "confidence": "low", "serves": None,
                        "candidates": [f"{n['ref']}.{n.get('pin_name') or n['pin']}" for n in cands][:8]})
            continue
        best = sorted(cands, key=lambda n: ("power" not in (n.get("pin_type") or ""),
                                            not _SUPPLY.match(clean(n.get("pin_name") or "")), str(n["pin"])))[0]
        name = clean(best.get("pin_name") or "")
        pin = name if name and not re.search(r"[\s<]", name) and not name.isdigit() else best["pin"]
        out.append({"ref": c, "net": net, "confidence": conf, "serves": f"{best['ref']}.{pin}", "why": why})
    return out


# ── check ──
def _resolve(nl, pins, ref, text):
    """-> (served ref, [pins on a shared net], limit, None) or (.., error text)."""
    p = parse(text)
    if not p:
        return None, [], None, f"'{text}' is not REF.PIN"
    served, pin, lim = p
    if served not in nl["components"]:
        return served, [], lim, f"there is no part {served}"
    hits = [n for n in pins.get(served, []) if pin_matches(pin, n["pin"], n.get("pin_name") or "")]
    if not hits:
        return served, [], lim, f"{served} has no connected pin '{pin}'"
    mine = {n["net"] for n in pins.get(ref, [])}
    shared = [n for n in hits if n["net"] in mine]
    if not shared:
        return served, [], lim, f"{ref} is not connected to {served}.{pin} (net {hits[0]['net']})"
    return served, shared, lim, None


def _pad_gap(a, ax, ay, b, bx, by):
    """Gap between two pads as axis-aligned boxes (mm)."""
    dx = max(0.0, abs(ax - bx) - (a[0] + b[0]) / 2)
    dy = max(0.0, abs(ay - by) - (a[1] + b[1]) / 2)
    return math.hypot(dx, dy)


def _pad_box(fp, pad):
    w, h = pad.get("w", 0.0), pad.get("h", 0.0)
    return (h, w) if round(fp.get("rot", 0)) % 180 == 90 else (w, h)


def _has_routed_copper(part, fp: dict, snapshot: dict) -> bool:
    segs = snapshot.get("track_segs") or []
    if not segs:
        return False
    side_layer = "B.Cu" if fp.get("side") == "bottom" else "F.Cu"
    for p in part.pads:
        if not p.get("net") or p.get("type") == "npth":
            continue
        px, py = part.pad_pos(p)
        bw, bh = _pad_box(fp, p)
        hx, hy = bw / 2, bh / 2
        is_tht = p.get("type") == "tht"
        for seg in segs:
            if len(seg) < 6:
                continue
            x1, y1, x2, y2, hw, lay = seg[:6]
            if lay not in ("*", side_layer) and not is_tht:
                continue
            tol = float(hw) + 0.05
            dx, dy = x2 - x1, y2 - y1
            l2 = dx * dx + dy * dy
            t = 0.0 if l2 == 0 else max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / l2))
            cx, cy = x1 + t * dx, y1 + t * dy
            if (abs(x1 - px) <= hx + tol and abs(y1 - py) <= hy + tol) or \
               (abs(x2 - px) <= hx + tol and abs(y2 - py) <= hy + tol) or \
               (abs(cx - px) <= hx + tol and abs(cy - py) <= hy + tol):
                return True
    return False


def check(nl: dict, snapshot: dict | None = None) -> dict:
    """{'stated': [...], 'findings': [...]}; with a board snapshot also the measured pad distances."""
    from .pcb.place import Part
    from .review.common import finding
    from .sch import layout as LAY
    pins = _index(nl)
    fps = {f["ref"]: f for f in (snapshot or {}).get("footprints") or []}
    stated, fs = [], []
    for ref, c in sorted(nl["components"].items()):
        text = (c.get("fields") or {}).get(FIELD)
        if not text:
            continue
        served, hits, lim, err = _resolve(nl, pins, ref, text)
        if err:
            fs.append(finding("error", "intent_broken", f"{ref}: {FIELD}='{text}' but {err}", items=[ref],
                              fix=f'sch_apply(ops=[{{"op":"set_field","ref":"{ref}","field":"{FIELD}","value":"REF.PIN"}}])'))
            continue
        row = {"ref": ref, "serves": text, "net": hits[0]["net"]}
        a, b = fps.get(ref), fps.get(served)
        if a and b:
            nums = {str(h["pin"]) for h in hits}
            nets = {h["net"] for h in hits}

            pa, pb = Part(a), Part(b)            # a snapshot's pad x / y are footprint-local: only pad_pos is on the board

            def gap(match_net, only=None):
                return min((_pad_gap(_pad_box(a, p), *pa.pad_pos(p), _pad_box(b, q), *pb.pad_pos(q))
                            for p in pa.pads if p.get("net") in match_net
                            for q in pb.pads if q.get("net") == p.get("net")
                            and (only is None or str(q.get("num")) in only)), default=None)
            d = gap(nets, nums)
            uf = (LAY.cap_farads(c.get("value") or "") or 0) * 1e6 if _prefix(ref) == "C" else 0
            limit = lim or (LIMIT_BULK if uf > 2.2 else LIMIT_SMALL)
            gnd = gap({p["net"] for p in a.get("pad_list") or [] if p.get("net") and _is_gnd(p["net"])})
            row.update(mm=None if d is None else round(d, 2), limit_mm=limit,
                       ground_mm=None if gnd is None else round(gnd, 2),
                       distance_metric="edge-to-edge between pad bounding boxes")
            if d is None:
                fs.append(finding("warning", "intent_unmeasured", f"{ref} -> {text}: the board pads carry other nets than the "
                                  "schematic", items=[ref, served], fix="pcb_sync()"))
            elif d > limit + 1e-6:
                fix = (f"Checkpoint first; moving {ref} can disconnect its traces. Move it, check DRC and reroute affected nets until none are open."
                       if _has_routed_copper(pa, a, snapshot or {}) else
                       f"pcb_place(auto=true, refs=['{ref}']) or move it")
                fs.append(finding("error", "intent_far",
                                  f"{ref} sits {d:.1f} mm from {text.split()[0]} (edge-to-edge between pad bounding boxes; limit {limit:g} mm)",
                                  items=[ref, served], fix=fix))
            if a.get("side") != b.get("side"):
                fs.append(finding("info", "intent_other_side", f"{ref} is on the other side of the board than {served}",
                                  items=[ref, served]))
        elif snapshot is not None:
            fs.append(finding("warning", "intent_unmeasured", f"{ref} or {served} is not on the board", items=[ref, served],
                              fix="pcb_sync()"))
        stated.append(row)
    for ref, (net, _pin) in sorted(rail_caps(nl, pins).items()):
        if (nl["components"][ref].get("fields") or {}).get(FIELD):
            continue
        users = sorted({n["ref"] for n in nl["nets"][net] if _supply_pin(n)})
        if len(users) > 1:
            fs.append(finding("warning", "intent_missing", f"{ref} on {net} could belong to {', '.join(users)}: the design does "
                              "not say which", items=[ref], fix="intent(action='infer') proposes; or set the field yourself"))
    return {"stated": stated, "findings": fs}
