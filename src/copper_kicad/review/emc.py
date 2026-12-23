"""EMC layout and connector advice (``design_review(checks=['emc'])``).

Opt-in and advice only: every finding is "info" and nothing here says that a board passes or fails EMC.
The schematic part (connectors without an ESD part) needs the netlist only. The board part measures
geometry in the pcbnew worker (op ``emc_measure``, read-only) and judges it here.
"""
from __future__ import annotations

import math

from . import design_review as DR
from .common import finding, is_supply_pin, natural_key, parse_value

RULE = "rule of thumb, not from a source"

# every number of this check; "source" says only what the named text says
THRESHOLDS = {
    "return_gap_mm": {
        "value": 10.0,
        "source": RULE + " (why it matters: TI SCAA082A 'Return Current and Loop Areas', a slot in the ground plane "
                  "makes a larger loop area and more radiation; TI SZZA009, holes and cutouts in planes)"},
    "sample_step_mm": {"value": 0.25, "source": RULE + " (sampling step along a track)"},
    "dead_area_mm2": {"value": 25.0, "source": RULE},
    "fix_via_mm": {"value": 0.6, "source": RULE + " (via size used to find a free spot)"},
    "fix_clearance_mm": {"value": 0.2, "source": RULE + " (clearance used to find a free spot)"},
    "via_return_mm": {"value": 5.0, "source": RULE},
    "parallel_deg": {"value": 3.0, "source": RULE},
    "parallel_width_factor": {
        "value": 3.0,
        "source": "TI SCAA082A, crosstalk: keep adjacent traces at least 2 times the trace width apart "
                  "(reading that as an edge gap, so 3 widths centre to centre, is ours)"},
    "parallel_mm": {"value": 20.0, "source": RULE + " (TI SZZA009: crosstalk grows with the parallel distance)"},
    "decoupling_mm": {"value": 5.0, "source": RULE},
    "decoupling_cap_f": {"value": 22e-6, "source": RULE + " (a ceramic input capacitor at a regulator counts)"},
}
MAX_FINDINGS = 10
WORKER_TIMEOUT_S = 600
SLOW_FILL_S = 60                    # a slower zone fill than this: the dead pour pass (one more fill) is skipped
ORDER = ("review_check_failed", "emc_skipped", "connector_no_esd", "return_gap", "dead_ground_area",
         "via_no_return", "parallel_tracks", "decoupling_distance")


def _t(name: str) -> float:
    return THRESHOLDS[name]["value"]


def help_text() -> str:
    intro = (
        "Only when asked for (checks=['emc']): layout and connector advice, all severity info, returned apart under "
        "`emc` (same `limit`). It does not say that a board passes or fails EMC. connector_no_esd (one per connector: "
        "signal lines that reach a chip with no ESD/TVS part; lines that diodes clamp to both ground and a supply are "
        "left out, USB D+/D- are left to usb_esd); on a routed board also "
        "return_gap (track with no ground copper on the neighbouring layer; wide-current nets left out), "
        "dead_ground_area (pour emptied by island removal), via_no_return, parallel_tracks (differential pairs left "
        "out) and decoupling_distance. Worst first; at most 10 runs, areas or vias are listed per kind. The board "
        "file is not written.")
    return intro + "\n\nThresholds:\n" + "\n".join(f"- {k} = {v['value']:g}: {v['source']}" for k, v in THRESHOLDS.items())


def _note(text: str, ftype: str = "emc_skipped") -> dict:
    return finding("info", ftype, text)


def _place(x: float, y: float, layer: str) -> str:
    return f"({x:.1f}, {y:.1f}, {layer})"


def _measure(pr, args: dict) -> dict:
    from ..pcb import board as B
    from ..pcb import worker
    res = worker.run("board", {"pcb": str(B.board_path(pr)), "save": False, "summary": False,
                               "ops": [{"op": "emc_measure", **args}]}, timeout=WORKER_TIMEOUT_S)
    return res["results"][0]


# ── connectors without ESD parts ──────────────────────────────────────────
def _clamped(m, net: str) -> bool:
    """Diodes on ``net`` reach ground and a supply: rail clamps (3-pin parts too), H-bridge flyback diodes."""
    reached = {p["net"] for r in m.comps_on(net, "diode") if not m.comps.get(r, {}).get("dnp")
               for p in m.comp_pins.get(r, [])} - {net}
    return bool(reached & m.gnd and reached & m.power)


def _exposed(m) -> dict:
    """{connector: [(pin, net, chip, chip pin)]} for signal lines that reach a chip with no ESD part on the net."""
    covered = {n for f in DR.check_usb_esd(m) for n in f.get("nets", [])}
    out: dict = {}
    for ref in sorted(m.comps, key=natural_key):
        if m.kind.get(ref) != "connector" or m.comps[ref].get("dnp"):
            continue
        seen = set()
        for p in sorted(m.comp_pins.get(ref, []), key=lambda p: natural_key(p["pin"])):
            net = p["net"]
            if net in seen or net in covered or net in m.power or net in m.gnd or net.startswith("unconnected-"):
                continue
            seen.add(net)
            fitted = [n for n in m.nets[net] if n["ref"] != ref and not m.comps.get(n["ref"], {}).get("dnp")]
            if _clamped(m, net) or any(DR._esd_part(m, n["ref"]) for n in fitted):
                continue
            chips = sorted((n for n in fitted if m.kind.get(n["ref"]) == "ic" and n["ref"] not in m.loads
                            and not is_supply_pin(n)),        # a power input is not a signal line
                           key=lambda n: (natural_key(n["ref"]), natural_key(n["pin"])))
            if chips:
                out.setdefault(ref, []).append((p["pin"], net, chips[0]["ref"], chips[0]["pin"]))
    return out


def _pad(pads: dict, ref: str, pin: str, near: list | None = None):
    """The pad ``ref.pin`` as (x, y, layer); of several with that number, the one nearest to ``near``."""
    found = [(x, y, layer) for num, _net, x, y, layer in pads.get(ref, []) if num == pin]
    if not found:
        return None
    return min(found, key=lambda q: math.dist(q[:2], near[:2])) if near else found[0]


def _connectors(m, pads: dict) -> list[dict]:
    out = []
    for ref, lines in _exposed(m).items():
        parts, at, layer = [], None, None
        for pin, net, chip, chip_pin in lines:
            a = _pad(pads, ref, pin)
            b = _pad(pads, chip, chip_pin, a) if a else None
            text = f"{net} (to {chip}.{chip_pin}"
            if a and b:
                text += f", {math.dist(a[:2], b[:2]):.1f} mm from {ref}.{pin} at {_place(*a)}"
                at, layer = at or [a[0], a[1]], layer or a[2]
            parts.append(text + ")")
        where = f" at {_place(at[0], at[1], layer)}" if at else ""
        out.append(finding(
            "info", "connector_no_esd",
            f"advice: {ref}{where} has {len(lines)} signal net(s) that reach a chip pin with no ESD/TVS part: "
            + "; ".join(parts),
            fix=(f"for a connector that people or cables can touch: a TVS/ESD diode as near to {ref} as the design "
                 "rules allow (TI SLVA680), or a series resistor in each line between the connector and the chip. A "
                 "connector used only inside the case can stay as it is"),
            items=[f"{ref}.{pin}" for pin, *_ in lines], at=at, nets=[net for _pin, net, *_ in lines]))
    return out


# ── board part ────────────────────────────────────────────────────────────
def _return_gaps(data: dict) -> list[dict]:
    runs = sorted((r for r in data["return_gap"] if r["len"] >= _t("return_gap_mm")),
                  key=lambda r: (-r["len"], r["net"], r["layer"]))
    return [finding(
        "info", "return_gap",
        f"advice: net {r['net']} runs {r['len']:.1f} mm on {r['layer']} with no ground copper on the neighbouring "
        f"layer, around {_place(r['x'], r['y'], r['layer'])}",
        fix=("give the return current a path under this run: move the track or the part that cuts the ground pour, "
             "reconnect a cut-off pour area with a ground via, or route the signal where the pour is continuous"),
        at=[r["x"], r["y"]], net=r["net"]) for r in runs[:MAX_FINDINGS]]


def _dead_areas(data: dict) -> list[dict]:
    out = []
    for d in sorted(data["dead"], key=lambda d: (-d["area"], d["layer"], d["x"], d["y"]))[:MAX_FINDINGS]:
        place, name = _place(d["x"], d["y"], d["layer"]), d["net"]
        fix = (f"add one ground via at ({d['x']:.2f}, {d['y']:.2f}, {d['layer']}) on net {name} and refill the zones"
               if d["via"] else
               f"no free spot for a via reaches {name} copper on another layer: move a track or part to open a path "
               f"for the pour, or add a {name} via where one fits")
        out.append(finding(
            "info", "dead_ground_area",
            f"advice: {d['area']:g} mm2 of the {name} pour on {d['layer']} stays empty because the island there is "
            f"removed, at {place}", fix=fix, at=[d["x"], d["y"]]))
    return out


def _vias(data: dict) -> list[dict]:
    limit = _t("via_return_mm")
    far = [v for v in data["vias"] if v["dist"] is None or v["dist"] > limit]
    if not far:
        return []
    far.sort(key=lambda v: (-(v["dist"] if v["dist"] is not None else math.inf), v["net"], v["x"], v["y"]))
    worst = "; ".join(
        f"{v['net']} at {_place(v['x'], v['y'], v['layers'])} "
        + (f"{v['dist']:.1f} mm" if v["dist"] is not None else "no ground via or pad on the board")
        for v in far[:MAX_FINDINGS])
    return [finding(
        "info", "via_no_return",
        f"advice: {len(far)} signal via(s) have no ground via or plated ground pad within {limit:g} mm; worst: {worst}",
        fix="add a ground via next to each of these signal vias, so the return current can change layer there",
        at=[far[0]["x"], far[0]["y"]])]


def _parallel(data: dict) -> list[dict]:
    from ..pcb.guided.plan import find_pairs
    pairs = find_pairs({n for r in data["parallel"] for n in (r["a"], r["b"])})
    runs = sorted((r for r in data["parallel"] if r["len"] >= _t("parallel_mm")
                   and pairs.get(r["a"]) != r["b"] and pairs.get(r["b"]) != r["a"]),
                  key=lambda r: (-r["len"], r["a"], r["b"], r["layer"]))
    return [finding(
        "info", "parallel_tracks",
        f"advice: nets {r['a']} and {r['b']} run parallel for {r['len']:.1f} mm on {r['layer']}, down to "
        f"{r['dist']:.2f} mm centre to centre, around {_place(r['x'], r['y'], r['layer'])}",
        fix=("if one of them switches fast and the other is sensitive: space them at least 3 track widths centre to "
             "centre, shorten the common run, or put ground copper between them"),
        at=[r["x"], r["y"]], nets=[r["a"], r["b"]]) for r in runs[:MAX_FINDINGS]]


def _decoupling(m, pads: dict) -> list[dict]:
    limit = _t("decoupling_mm")
    found = []
    for ref in sorted(m.comps, key=natural_key):
        if m.kind.get(ref) != "ic" or m.comps[ref].get("dnp") or len(m.comp_pins.get(ref, [])) < 3:
            continue
        own = m.ic_grounds(ref)         # the same ground choice as the decoupling check
        if not own or all(DR.is_ground_net(n) for n in own):
            own = m.gnd
        far = []
        for rail, pins in DR._ic_power_rails(m, ref).items():
            caps = [c for c in m.two_pin_between("capacitor", rail, own)
                    if (parse_value(m.comps[c].get("value", "")) or 0) <= _t("decoupling_cap_f")]
            for pin in pins:
                at = _pad(pads, ref, pin)
                if not at:
                    continue
                near = [(math.dist(at[:2], q[:2]), c) for c in caps for p in m.comp_pins[c] if p["net"] == rail
                        for q in [_pad(pads, c, p["pin"], at)] if q]
                if near and min(near)[0] > limit:
                    dist, cap = min(near)
                    far.append((dist, pin, rail, cap, at))
        if far:
            far.sort(key=lambda f: (-f[0], natural_key(f[1])))
            text = "; ".join(f"pin {pin} ({rail}) at {_place(*at)} is {dist:.1f} mm from {cap}"
                             for dist, pin, rail, cap, at in far)
            found.append((far[0][0], finding(
                "info", "decoupling_distance",
                f"advice: {ref} supply {text}, the nearest capacitor of {_t('decoupling_cap_f') * 1e6:g} uF or less",
                fix="move a 100 nF capacitor next to the pin, with a short track to the pin and a short way to ground",
                items=[f"{ref}.{f[1]}" for f in far], at=list(far[0][4][:2]))))
    return [f for _d, f in sorted(found, key=lambda p: -p[0])]


def check(m) -> list[dict]:
    """All emc advice for a review model, in the order of ORDER and worst first within a kind."""
    out: list[dict] = []
    data: dict = {}
    pr = m.pr
    if pr is None or not getattr(pr, "pcb", None) or not pr.pcb.exists():
        out.append(_note("no board file: only the connector part of the emc advice ran"))
    else:
        try:
            data = _measure(pr, {
                "gnd": sorted(m.gnd), "power": sorted(m.power), "skip": sorted(DR._power_path_nets(m)),
                "slow_fill_s": SLOW_FILL_S,
                "step_mm": _t("sample_step_mm"), "dead_area_min_mm2": _t("dead_area_mm2"),
                "via_mm": _t("fix_via_mm"), "clearance_mm": _t("fix_clearance_mm"),
                "parallel_deg": _t("parallel_deg"), "parallel_factor": _t("parallel_width_factor")})
        except Exception as e:  # noqa: BLE001: a worker failure is one note, never a crash
            out.append(_note(f"check emc could not measure the board: {type(e).__name__}: {e}", "review_check_failed"))
        if data and not data["routed"]:
            out.append(_note("the board has no tracks yet: only the connector part of the emc advice ran"))
            data = {}
    pads = data.get("pads", {})
    out += _connectors(m, pads)
    if data:
        out += [_note(n) for n in data["notes"]]
        if m.gnd:
            out += _return_gaps(data) + _dead_areas(data) + _vias(data)
        else:
            out.append(_note("no ground net found: return path, dead pour and signal via advice were skipped"))
        out += _parallel(data) + _decoupling(m, pads)
    return sorted(out, key=lambda f: ORDER.index(f["type"]))      # stable: keeps worst first within a kind
