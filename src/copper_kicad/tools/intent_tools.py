"""intent: which pin each support part serves (stated, inferred, checked)."""
from __future__ import annotations

from .. import intent as I
from .. import project as P
from ..mcp.registry import Result, ToolError, tool

PROJECT = {"type": "string", "description": "Project folder or .kicad_pro/.kicad_sch path. Omit to use the active project."}


def _sheets(pr):
    from ..sch.model import Schematic
    return [(f, Schematic.load(f, pr.name)) for f in pr.sheets()]


def record(pr, sheet=None, while_open="refuse") -> dict:
    """Store what a hand-drawn sheet says before it is re-laid: afterwards that evidence is gone. {ref: 'REF.PIN'}"""
    from ..sch import ops as O
    from ..sch.netlist import export_netlist
    from ..sch.pro.engine import sheet_state
    f, _path = O.sheet_file(pr, sheet)
    if not f.exists():
        return {}
    sch = O.load_sheet(pr, sheet, create=False)
    if sheet_state(sch) != "hand":
        return {}
    here = {s.ref for s in sch.symbols(include_power=False)}
    got = {p["ref"]: p["serves"] for p in I.infer(export_netlist(pr), [sch]) if p["serves"] and p["ref"] in here}
    if got:
        O.apply_ops(pr, [{"op": "set_field", "ref": r, "field": I.FIELD, "value": v} for r, v in got.items()],
                    while_open=while_open, sheet=str(f))
    return got


@tool("intent", """Design intent: which pin each support part serves. ERC, DRC and the netlist cannot tell a buck's input capacitor
from any other capacitor on that rail; the symbol field Serves='U1.VIN' (optional limit: 'U1.VIN <=3mm') can. Sheet layout and
board placement put the part at that pin.
State it when you place the part: sch_apply set_field ref, field 'Serves', value 'REF.PIN' (batch ids work).
- check (default): broken statements, rail capacitors nobody assigned, and on a board the measured pad-to-pin distance. `mm` is the approximate gap between the capacitor and served pin pad edges (pad boxes); `ground_mm` is the equivalent gap to the served component's matching ground pad, not routed length or distance to a via.
- infer: proposals for rail capacitors from the drawn wires; write=true stores high and medium confidence ones, never low
Example: intent() · intent(action='infer', write=true)""",
      {"project": PROJECT,
       "action": {"type": "string", "enum": ["check", "infer"]},
       "write": {"type": "boolean", "description": "infer: store the proposals (default false)"},
       "while_open": {"type": "string", "enum": ["refuse", "revert"]}},
      title="Design intent", destructive=True, group="schematic")
def intent(project=None, action="check", write=False, while_open="refuse"):
    from ..sch.netlist import export_netlist
    pr = P.resolve(project)
    nl = export_netlist(pr)
    if action == "infer":
        sheets = _sheets(pr)
        props = I.infer(nl, [s for _f, s in sheets])
        good = {p["ref"]: p["serves"] for p in props if p["serves"]}
        written = []
        if write and good:
            from ..sch import ops as O
            for f, s in sheets:
                here = sorted({x.ref for x in s.symbols(include_power=False)} & set(good))
                if here:
                    O.apply_ops(pr, [{"op": "set_field", "ref": r, "field": I.FIELD, "value": good[r]} for r in here],
                                while_open=while_open, sheet=str(f))
                    written += here
        low = [p["ref"] for p in props if not p["serves"]]
        return Result({"proposals": props, "written": written},
                      summary=f"{len(good)} proposal(s), {len(written)} written, {len(low)} for you to decide"
                              + (f": {', '.join(low)}" if low else ""))
    if action != "check":
        raise ToolError("action must be 'check' or 'infer'", code="BAD_ARGUMENT")
    snap = None
    if pr.pcb.exists():
        from ..pcb import board
        snap = board.read(pr, what=["geom"])
        if not snap.get("footprints"):
            snap = None
    r = I.check(nl, snap)
    errs = sum(1 for f in r["findings"] if f["severity"] == "error")
    return Result({"ok": not errs, "board_measured": snap is not None, **r},
                  summary=f"{len(r['stated'])} stated, {errs} error(s), {len(r['findings']) - errs} other finding(s)")
