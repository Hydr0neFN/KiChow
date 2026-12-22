"""sch_second_look: optional advice from a decision model that looks at pictures of the sheet."""
from __future__ import annotations

from .. import config
from .. import project as P
from ..mcp.registry import Result, ToolError, tool


@tool("sch_second_look", """Optional: a decision model looks at close-ups of the drawn sheets and flags likely overlaps, wires through parts and
parts off their wires. Advice only: confirm each finding with render(target='schematic', crop=[...]). Off until the
user's config sets second_look; it sends pictures of the design to that server.""",
      {"project": {"type": "string", "description": "Project folder or .kicad_pro/.kicad_sch path. Omit to use the active project."},
       "sheet": {"type": "string", "description": "default: all"}},
      title="Second look", read_only=True, open_world=True, group="schematic",
      help="""Set it up in the USER file ($COPPER_HOME/config.json); a project file cannot turn it on or redirect it.
See docs/CONFIG.md, 'Second look'. `not_checked` > 0 means those pictures got no answer: that is not a pass.
`answered_by` names the model or backend that really answered.""")
def sch_second_look(project=None, sheet=None):
    from ..review import look_providers, second_look
    from ..sch import ops as O
    from ..sch.model import Schematic
    pr = P.resolve(project)
    st = config.load(pr).get("second_look") or {}
    if not st.get("provider"):
        raise ToolError("the second look is off", code="NOT_CONFIGURED",
                        fix=f"optional: set second_look in {config.user_file()} (docs/CONFIG.md). Copper's own checks do not need it")
    try:
        provider = look_providers.make(st)
    except ValueError as e:
        raise ToolError(str(e), code="BAD_CONFIG", fix=f"edit second_look in {config.user_file()}")
    files = [O.sheet_file(pr, sheet)[0]] if sheet else pr.sheets()
    r = second_look.look([(f, Schematic.load(f, pr.name)) for f in files], provider)
    if not r["checked"] and r["not_checked"]:
        raise ToolError("no picture was checked: " + "; ".join(r["why_not"]), code="LOOK_FAILED",
                        fix="this is not a pass and not a fault in the design. Check the server, or go on without it")
    return Result({"advisory": True, **r},
                  summary=f"{len(r['findings'])} thing(s) to look at in {r['checked']} picture(s)"
                          + (f"; {r['not_checked']} NOT checked" if r["not_checked"] else "")
                          + f"; answered by {', '.join(r['answered_by']) or 'nobody'}")
