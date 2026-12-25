"""Optional second look at a schematic: a small decision model answers yes/no questions about pictures of it.

KiChow's own checks measure geometry and stay in charge. This is advice on top: it never changes a verdict,
never edits, and is off until the USER config names a provider (pictures of the design leave this process).

Whole sheets do not work: small faults vanish when a sheet is scaled down to one picture. So a sheet is cut
into 90 x 64 mm tiles that overlap, and tiles without a symbol or text are skipped.
"""
from __future__ import annotations

import io
import math
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .look_providers import LookError

TILE = (90.0, 64.0)
OVERLAP = 14.0
PX_PER_MM = 12.7
MAX_TILES = 60          # per call; the rest is reported as not checked
THRESHOLD = 0.5

# id -> (question, what "yes" looks like, what "no" looks like, finding code)
QUESTIONS = {
    "text": ("Does any text on this schematic print over another text, so that the letters collide?",
             "Two texts overlap and are hard to read.", "Every text stands clear of the other texts.", "LOOK_TEXT_OVERLAP"),
    "part": ("Is any component symbol drawn on top of another component symbol?",
             "The bodies of two components overlap.", "All component bodies are clear of each other.", "LOOK_PARTS_OVERLAP"),
    "wire": ("Does a wire run straight through the body of a component?",
             "A wire line crosses the inside of a component body.", "Wires end at the pins and pass around the bodies.",
             "LOOK_WIRE_THROUGH_PART"),
    "loose": ("Is any component shifted away from its wires, so that wire ends stop beside its pins without touching them?",
              "A two-pin part is off its wires; wires end in empty space next to it.", "Every component pin meets its wire.",
              "LOOK_PART_OFF_WIRE"),
}


def _boxes(sch) -> list[tuple[str, list[float]]]:
    """(reference or '', box) of everything worth looking at."""
    out = []
    for s in sch.symbols():
        ref = "" if s.is_power else s.ref
        out.append((ref, list(s.body_bbox())))
        out += [("", list(b)) for b in s.field_boxes()]
    for la in sch.labels():
        x, y = la["at"][0], la["at"][1]
        out.append(("", [x, y, x, y]))
    return out


def _starts(lo: float, hi: float, size: float) -> list[float]:
    span = hi - lo
    if span <= size:
        return [(lo + hi - size) / 2]
    n = math.ceil((span - size) / (size - OVERLAP)) + 1
    return [lo + i * (span - size) / (n - 1) for i in range(n)]


def tiles(boxes: list) -> list[dict]:
    """[{'box': [x0, y0, x1, y1] mm, 'refs': [...]}] covering every box; empty regions are left out."""
    if not boxes:
        return []
    bs = [b for _r, b in boxes]
    x0, y0 = min(b[0] for b in bs) - 3, min(b[1] for b in bs) - 3
    x1, y1 = max(b[2] for b in bs) + 3, max(b[3] for b in bs) + 3
    out = []
    for ty in _starts(y0, y1, TILE[1]):
        for tx in _starts(x0, x1, TILE[0]):
            t = [max(0.0, tx), max(0.0, ty), max(0.0, tx) + TILE[0], max(0.0, ty) + TILE[1]]
            hit = [(r, b) for r, b in boxes if b[2] > t[0] and b[0] < t[2] and b[3] > t[1] and b[1] < t[3]]
            if hit:
                out.append({"box": [round(v, 1) for v in t], "refs": sorted({r for r, _b in hit if r})})
    return out


def pictures(sheet: Path, sch, todo: list[dict]) -> list[bytes]:
    """One PNG per tile, cut from a single render of the sheet."""
    from PIL import Image as PImage
    from .. import render
    w, h = sch.page_size()
    with tempfile.TemporaryDirectory(prefix="copper-look-", ignore_cleanup_errors=True) as d:
        png = render.schematic(sheet, Path(d), width=round(w * PX_PER_MM), crop_mm=[0, 0, w, h], max_sheets=1)[0].path
        out = []
        with PImage.open(png) as im:
            im.load()
            k = im.width / w
            for t in todo:
                buf = io.BytesIO()
                im.crop(tuple(min(m, round(v * k)) for v, m in zip(t["box"], (im.width, im.height) * 2))).convert("RGB").save(buf, "PNG")
                out.append(buf.getvalue())
    return out


def look(sheets: list, provider) -> dict:
    """sheets: [(path, Schematic)]. {'findings', 'checked', 'not_checked', 'answered_by', 'why_not'}"""
    jobs, over = [], 0
    for path, sch in sheets:
        todo = tiles(_boxes(sch))
        room = MAX_TILES - len(jobs)
        over += max(0, len(todo) - room)
        todo = todo[:max(0, room)]
        if todo:
            jobs += [(Path(path).name, t, png) for t, png in zip(todo, pictures(Path(path), sch, todo))]
    stop, qs = threading.Event(), {k: v[:3] for k, v in QUESTIONS.items()}

    def one(job):
        if stop.is_set():
            return None, "skipped after an earlier failure"
        try:
            return provider.ask(job[2], qs), None
        except LookError as e:
            if e.fatal:
                stop.set()
            return None, str(e)

    with ThreadPoolExecutor(provider.parallel) as ex:
        answers = list(ex.map(one, jobs))
    findings, who, why = [], set(), {}
    for (name, t, _png), (ans, err) in zip(jobs, answers):
        if ans is None:
            why[err] = why.get(err, 0) + 1
            continue
        probs, backend = ans
        who.add(backend)
        for k, p in probs.items():
            if p >= THRESHOLD:
                findings.append({"severity": "info", "code": QUESTIONS[k][3], "message": QUESTIONS[k][1], "sheet": name,
                                 "crop": t["box"], "refs": t["refs"], "probability": round(p, 2)})
    if over:
        why[f"more than {MAX_TILES} pictures: name one sheet"] = over
    findings.sort(key=lambda f: -f["probability"])
    bad = sum(why.values())
    return {"findings": findings, "checked": len(jobs) + over - bad, "not_checked": bad, "answered_by": sorted(who), "why_not": why}
