"""Freerouting (Java) through KiChow's own pcb_route(mode='auto') pipeline, WITHOUT the guided finisher
(finish=False), so the comparison is Freerouting alone. Needs the Java 25 runtime + the Freerouting jar that
`kichow freerouting --install` downloads (only read here); the benchmark never downloads anything."""
from __future__ import annotations

import time
from pathlib import Path

NAME = "Freerouting 2.2.3 via pcb_route(mode='auto'), no guided finish"


def available():
    from copper_kicad.pcb import freerouting
    if freerouting.find_java() is None or not freerouting.jar_path().exists():
        return False, "no Java runtime / Freerouting jar: run `kichow freerouting --install` (the benchmark does not download)"
    return True, ""


def route(project_dir: Path, pcb: Path, options: dict) -> dict:
    from copper_kicad import project as projmod
    from copper_kicad.pcb import route as routemod
    pr = projmod.Project(Path(project_dir), Path(pcb).stem)
    t0 = time.time()
    out = routemod.autoroute(pr, passes=int(options.get("passes", 30)), timeout=int(options.get("timeout", 600)),
                             finish=False, keep_worse=True)
    by = out.get("unrouted_by_net") or {}
    return {"routed": (out.get("unrouted_before") or 0) - (out.get("unrouted_after") or 0),
            "total": out.get("unrouted_before"),
            "failed": [{"net": n, "connections": k, "reason": "left unrouted by Freerouting"} for n, k in sorted(by.items())],
            "skipped": [], "rounds": out.get("rounds"), "timed_out": out.get("timed_out"),
            "reverted": out.get("reverted"), "downloaded": out.get("downloaded"),
            "plane_layers": out.get("plane_layers"), "signal_layers": out.get("signal_layers"),
            "plane_fanout": out.get("plane_fanout"), "necked_nets": out.get("necked_nets"),
            "plan": {"passes": int(options.get("passes", 30)), "timeout": int(options.get("timeout", 600)),
                     "finish": False},
            "phases": {"route_total": round(time.time() - t0, 1), "search": out.get("router_seconds")}}
