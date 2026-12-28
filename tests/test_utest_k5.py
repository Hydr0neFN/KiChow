"""Regression tests for user-test findings batch k5.

Covers: badinput P2, P4, P6, P9; layers4 P5, P7; kioldver P5; takeover N1, P1, P2, P4, P7.

Run: PYTHONPATH=src python3 tests/test_utest_k5.py
Tests that need KiCad 10 (pcbnew / kicad-cli) skip cleanly when KiCad is absent.
"""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

_TMP = Path(tempfile.mkdtemp(prefix="copper-test-k5-"))
os.environ["COPPER_HOME"] = str(_TMP / "home")
os.environ.setdefault("COPPER_TEST_NO_REPLAY", "1")

from copper_kicad import __version__, project as projmod  # noqa: E402
from copper_kicad.mcp import registry  # noqa: E402
from copper_kicad.mcp.registry import ToolError  # noqa: E402
import copper_kicad.tools.pcb_tools  # noqa: E402,F401
import copper_kicad.tools.project_tools  # noqa: E402,F401
import copper_kicad.tools.sch_tools  # noqa: E402,F401


class Skip(Exception):
    pass


def _need_kicad():
    from copper_kicad.kicad import env
    try:
        inst = env.kicad()
    except ToolError as e:
        raise Skip(str(e))
    if not inst:
        raise Skip("KiCad not installed")
    try:
        from copper_kicad.pcb import board
        ok, why = board.pcbnew_ok() if hasattr(board, "pcbnew_ok") else (True, "")
    except Exception:
        ok, why = True, ""
    if not ok:
        raise Skip(f"pcbnew unavailable: {why}")


def _ok(r: dict) -> dict:
    assert not r.get("isError"), json.dumps(r)[:800]
    return r.get("structuredContent") or {}


def _err(r: dict) -> dict:
    assert r.get("isError"), f"expected error, got: {json.dumps(r)[:500]}"
    return r.get("structuredContent") or {}


def _new_project(name: str, board_size=None) -> projmod.Project:
    args = {"name": name, "dir": str(_TMP)}
    if board_size is not None:
        args["board_size"] = board_size
    _ok(registry.call_tool("project_create", args))
    return projmod.resolve(str(_TMP / name))


def _place_r(ref_id: str, value: str = "10k") -> dict:
    return {"op": "place", "lib_id": "Device:R", "value": value,
            "footprint": "Resistor_SMD:R_0603_1608Metric", "id": ref_id}


def _sch_apply(pr: projmod.Project, ops: list[dict], **kw) -> dict:
    args = {"project": str(pr.dir), "ops": ops, "verify": False, "preview": False, **kw}
    return registry.call_tool("sch_apply", args)


def _bare_project(name: str, pro_data: dict | None = None) -> projmod.Project:
    d = _TMP / name
    d.mkdir(parents=True, exist_ok=True)
    pro = d / f"{name}.kicad_pro"
    pro.write_text(json.dumps(pro_data if pro_data is not None else
                              {"meta": {"filename": pro.name, "version": 3}, "text_variables": {}}, indent=2) + "\n",
                   encoding="utf-8")
    return projmod.Project(d, name)


def _read_silk_state(pcb_path: Path) -> dict:
    from copper_kicad.kicad import env
    py = env.kicad().python
    code = (
        "import json, pcbnew, sys\n"
        "b = pcbnew.LoadBoard(sys.argv[1])\n"
        "out = {}\n"
        "for fp in sorted(b.GetFootprints(), key=lambda f: f.GetReference()):\n"
        "    t = fp.Reference()\n"
        "    p = t.GetPosition()\n"
        "    out[fp.GetReference()] = [p.x, p.y, round(t.GetTextAngleDegrees(), 3), "
        "bool(t.IsVisible()), t.GetTextHeight(), t.GetTextWidth()]\n"
        "print(json.dumps(out))\n"
    )
    res = subprocess.run([str(py), "-c", code, str(pcb_path)], capture_output=True, text=True, check=True)
    return json.loads(res.stdout)


def _move_ref_onto_pad(pcb_path: Path, ref: str):
    from copper_kicad.kicad import env
    py = env.kicad().python
    code = (
        "import pcbnew, sys\n"
        "b = pcbnew.LoadBoard(sys.argv[1])\n"
        "fp = b.FindFootprintByReference(sys.argv[2])\n"
        "pad = list(fp.Pads())[0]\n"
        "fp.Reference().SetPosition(pad.GetPosition())\n"
        "fp.Reference().SetVisible(True)\n"
        "pcbnew.SaveBoard(sys.argv[1], b)\n"
    )
    subprocess.run([str(py), "-c", code, str(pcb_path), ref], capture_output=True, text=True, check=True)


def _add_dummy_segment(pcb_path: Path, net_name: str, x1=110.0, y1=110.0, x2=115.0, y2=110.0):
    from copper_kicad.kicad import env
    py = env.kicad().python
    code = (
        "import pcbnew, sys\n"
        "b = pcbnew.LoadBoard(sys.argv[1])\n"
        "t = pcbnew.PCB_TRACK(b)\n"
        "t.SetStart(pcbnew.VECTOR2I(int(float(sys.argv[3])*1e6), int(float(sys.argv[4])*1e6)))\n"
        "t.SetEnd(pcbnew.VECTOR2I(int(float(sys.argv[5])*1e6), int(float(sys.argv[6])*1e6)))\n"
        "t.SetWidth(int(0.25*1e6))\n"
        "t.SetLayer(pcbnew.F_Cu)\n"
        "ni = b.FindNet(sys.argv[2])\n"
        "if ni is not None: t.SetNet(ni)\n"
        "b.Add(t)\n"
        "pcbnew.SaveBoard(sys.argv[1], b)\n"
    )
    subprocess.run([str(py), "-c", code, str(pcb_path), net_name, str(x1), str(y1), str(x2), str(y2)],
                   capture_output=True, text=True, check=True)


# ── badinput P6 ───────────────────────────────────────────────────────────
def test_badinput_p6_pcb_setup_validation():
    _need_kicad()
    pr = _new_project("p6", board_size=[40, 30])
    pro0, pcb0 = pr.pro.read_bytes(), pr.pcb.read_bytes()
    cases = [
        ({"default_track": 0}, "default_track"),
        ({"default_track": -0.2}, "default_track"),
        ({"default_track": float("nan")}, "default_track"),
        ({"power_track": 0}, "power_track"),
        ({"power_track": -0.4}, "power_track"),
        ({"silk_text": 0}, "silk_text"),
        ({"silk_text": -1.0}, "silk_text"),
        ({"via": [0, 0.3]}, "via"),
        ({"via": [0.6, 0]}, "via"),
        ({"via": [0.6, 0.6]}, "via"),
        ({"via": [0.3, 0.6]}, "via"),
        ({"via": [0.6, -0.3]}, "via"),
        ({"via": [0.6]}, "via"),
        ({"holes": "M3", "hole_inset": 0}, "hole_inset"),
        ({"holes": "M3", "hole_inset": -5}, "hole_inset"),
    ]
    for kwargs, field in cases:
        e = _err(registry.call_tool("pcb_setup", {"project": str(pr.dir), "render": False, **kwargs}))
        assert e.get("error") == "BAD_ARGUMENT", f"{kwargs} -> {e}"
        msg = e.get("message") or ""
        assert field in msg and "mm" in msg.lower(), f"{kwargs} msg missing field/mm: {msg!r}"
        assert pr.pro.read_bytes() == pro0, f"{kwargs} mutated .kicad_pro"
        assert pr.pcb.read_bytes() == pcb0, f"{kwargs} mutated .kicad_pcb"
    # Omissions still work
    _ok(registry.call_tool("pcb_setup", {"project": str(pr.dir), "holes": "M3", "render": False}))
    _ok(registry.call_tool("pcb_setup", {"project": str(pr.dir), "power_track": 0.6, "render": False}))


# ── badinput P9 ───────────────────────────────────────────────────────────
def test_badinput_p9_pcb_pour_validation():
    _need_kicad()
    pr = _new_project("p9", board_size=[30, 20])
    _ok(_sch_apply(pr, [_place_r("r1"), {"op": "connect", "pin": "r1.1", "net": "GND"}]))
    _ok(registry.call_tool("pcb_sync", {"project": str(pr.dir), "render": False}))
    _ok(registry.call_tool("pcb_setup", {"project": str(pr.dir), "width": 30, "height": 20, "render": False}))
    _ok(registry.call_tool("pcb_place", {"project": str(pr.dir),
                                         "moves": [{"ref": "R1", "x": 115, "y": 110}], "render": False}))
    _ok(registry.call_tool("pcb_pour", {"project": str(pr.dir), "net": "GND",
                                        "clearance": 0.3, "min_width": 0.25, "render": False}))
    pcb0 = pr.pcb.read_bytes()
    cases = [
        ({"clearance": -0.5}, "clearance"),
        ({"clearance": float("nan")}, "clearance"),
        ({"clearance": float("inf")}, "clearance"),
        ({"min_width": 0}, "min_width"),
        ({"min_width": -0.25}, "min_width"),
        ({"min_width": float("nan")}, "min_width"),
    ]
    for kwargs, field in cases:
        e = _err(registry.call_tool("pcb_pour", {"project": str(pr.dir), "net": "GND", "render": False, **kwargs}))
        assert e.get("error") == "BAD_ARGUMENT", f"{kwargs} -> {e}"
        msg = e.get("message") or ""
        assert field in msg and "mm" in msg.lower(), f"{kwargs} msg missing field/mm: {msg!r}"
        assert pr.pcb.read_bytes() == pcb0, f"{kwargs} mutated .kicad_pcb"
    # Worker-level guard also refuses before deleting zones
    from copper_kicad.pcb import board
    try:
        board.run_ops(pr, [{"op": "zone", "net": "GND", "clearance": -0.5, "min_width": 0.25}])
        raise AssertionError("op_zone accepted negative clearance")
    except ToolError as e:
        assert e.code == "BAD_ARGUMENT"
    assert pr.pcb.read_bytes() == pcb0
    # Zero clearance is allowed
    _ok(registry.call_tool("pcb_pour", {"project": str(pr.dir), "net": "GND",
                                        "clearance": 0, "min_width": 0.25, "render": False}))
    assert "(clearance 0)" in pr.pcb.read_text(encoding="utf-8")


# ── layers4 P5 ────────────────────────────────────────────────────────────
def test_layers4_p5_sync_pad_net_change_hint():
    _need_kicad()
    pr = _new_project("l4p5", board_size=[40, 30])
    _ok(_sch_apply(pr, [
        _place_r("r1"), _place_r("r2"), _place_r("r3"),
        {"op": "connect", "pins": ["r1.1", "r2.1"], "net": "NET_A"},
        {"op": "connect", "pins": ["r1.2", "r3.1"], "net": "NET_B"},
    ]))
    _ok(registry.call_tool("pcb_sync", {"project": str(pr.dir), "render": False}))
    _ok(registry.call_tool("pcb_setup", {"project": str(pr.dir), "width": 40, "height": 30, "render": False}))
    _ok(registry.call_tool("pcb_place", {"project": str(pr.dir), "moves": [
        {"ref": "R1", "x": 118, "y": 115},
        {"ref": "R2", "x": 106, "y": 115, "rot": 180},
        {"ref": "R3", "x": 130, "y": 115},
    ], "render": False}))
    _ok(registry.call_tool("pcb_route", {"project": str(pr.dir), "mode": "tracks", "tracks": [
        {"from": "R1.1", "to": "R2.1", "width": 0.25},
        {"from": "R1.2", "to": "R3.1", "width": 0.25},
    ], "render": False}))
    # Move R1.2 from NET_B to NET_A in schematic
    _ok(_sch_apply(pr, [
        {"op": "disconnect", "pin": "R1.2"},
        {"op": "connect", "pin": "R1.2", "net": "NET_A"},
    ]))
    expected = ("Restore the before-pcb-sync checkpoint, run `pcb_sync(eco=true)`, then route `eco.open`; "
                "or delete the stale copper named in the short findings before routing.")
    sync1 = _ok(registry.call_tool("pcb_sync", {"project": str(pr.dir), "render": False}))
    fixes = [f.get("fix", "") for f in sync1.get("findings") or []]
    assert any(expected == fx for fx in fixes), f"expected ECO hint in findings: {sync1.get('findings')}"
    # Restore before-pcb-sync and run eco=true
    cps = projmod.list_checkpoints(pr)
    cp_id = next(c["id"] for c in cps if "before-pcb-sync" in c["id"])
    projmod.restore_checkpoint(pr, cp_id)
    sync2 = _ok(registry.call_tool("pcb_sync", {"project": str(pr.dir), "eco": True, "render": False}))
    fixes2 = [f.get("fix", "") for f in sync2.get("findings") or []]
    assert not any(expected == fx for fx in fixes2), f"ECO path should clear hint: {sync2.get('findings')}"


# ── layers4 P7 ────────────────────────────────────────────────────────────
def test_layers4_p7_pcb_place_bad_moves():
    _need_kicad()
    pr = _new_project("l4p7", board_size=[30, 20])
    _ok(_sch_apply(pr, [_place_r("r1")]))
    _ok(registry.call_tool("pcb_sync", {"project": str(pr.dir), "render": False}))
    _ok(registry.call_tool("pcb_setup", {"project": str(pr.dir), "width": 30, "height": 20, "render": False}))
    pcb0 = pr.pcb.read_bytes()
    bad_cases = [
        ({"ref": "R1", "x": "abc", "y": 110}, "moves[0].x"),
        ({"ref": "R1", "x": 110, "y": "abc"}, "moves[0].y"),
        ({"ref": "R1", "rot": "abc"}, "moves[0].rot"),
        ({"ref": "R1", "x": True, "y": 110}, "moves[0].x"),
        ({"ref": "R1", "x": 110, "y": float("nan")}, "moves[0].y"),
        ({"ref": "R1", "rot": float("inf")}, "moves[0].rot"),
    ]
    for mv, field in bad_cases:
        for auto in (False, True):
            e = _err(registry.call_tool("pcb_place", {"project": str(pr.dir), "auto": auto,
                                                      "moves": [mv], "render": False}))
            assert e.get("error") == "BAD_ARGUMENT", f"auto={auto} {mv} -> {e}"
            msg = e.get("message") or ""
            assert field in msg and "finite number" in msg, f"{mv} msg={msg!r}"
            assert "trace" not in e and "Traceback" not in msg, f"unexpected trace: {e}"
            assert pr.pcb.read_bytes() == pcb0
    # Valid numeric and lock-only moves still work
    _ok(registry.call_tool("pcb_place", {"project": str(pr.dir),
                                         "moves": [{"ref": "R1", "x": 115, "y": 110, "rot": 90}], "render": False}))
    _ok(registry.call_tool("pcb_place", {"project": str(pr.dir),
                                         "moves": [{"ref": "R1", "lock": True}], "render": False}))


# ── takeover P1 ───────────────────────────────────────────────────────────
def test_takeover_p1_scoped_silk_and_unscoped_reporting():
    _need_kicad()
    pr = _new_project("tp1", board_size=[30, 20])
    _ok(_sch_apply(pr, [
        _place_r("r1"), _place_r("r2"),
        {"op": "connect", "pins": ["r1.1", "r2.1"], "net": "SIG1"},
    ]))
    _ok(registry.call_tool("pcb_sync", {"project": str(pr.dir), "render": False}))
    _ok(registry.call_tool("pcb_setup", {"project": str(pr.dir), "width": 30, "height": 20, "render": False}))
    _ok(registry.call_tool("pcb_place", {"project": str(pr.dir), "moves": [
        {"ref": "R1", "x": 112, "y": 110},
        {"ref": "R2", "x": 120, "y": 110},
    ], "render": False}))
    _move_ref_onto_pad(pr.pcb, "R1")
    silk_before = _read_silk_state(pr.pcb)

    # Scoped polish leaves silkscreen unchanged
    _ok(registry.call_tool("pcb_route", {"project": str(pr.dir), "mode": "polish",
                                         "nets": ["SIG1"], "render": False}))
    assert _read_silk_state(pr.pcb) == silk_before, "scoped polish moved silkscreen"

    # Scoped auto mode leaves silkscreen unchanged
    from copper_kicad.pcb import board, route as routemod, setup_ext
    orig_auto = routemod.autoroute
    try:
        def fake_auto(pr_, **kw):
            _add_dummy_segment(pr_.pcb, "/SIG1" if not kw.get("nets") else kw["nets"][0])
            d = board.drc(pr_, parity=True)
            return {"tracks_added": 1, "vias_added": 0, "unrouted_before": 1, "unrouted_after": 0,
                    "seconds": 0.1, "checkpoint": "cp-fake", "drc": d}
        routemod.autoroute = fake_auto
        _ok(registry.call_tool("pcb_route", {"project": str(pr.dir), "mode": "auto",
                                             "nets": ["SIG1"], "render": False}))
        assert _read_silk_state(pr.pcb) == silk_before, "scoped auto route moved silkscreen"
    finally:
        routemod.autoroute = orig_auto

    # Unscoped auto reports committed re-seated/shrunk/hidden refs in changed
    orig_polish = setup_ext.polish
    try:
        def fake_auto2(pr_, **kw):
            d = board.drc(pr_, parity=True)
            return {"tracks_added": 1, "vias_added": 0, "unrouted_before": 1, "unrouted_after": 0,
                    "seconds": 0.1, "checkpoint": "cp-fake", "drc": d}

        def fake_polish(pr_, **kw):
            assert kw.get("silk") is True
            return {"silk": {"moved": ["R1"], "shrunk": ["R2"], "hidden": ["C1"]},
                    "drc": kw.get("drc_before")}

        routemod.autoroute = fake_auto2
        setup_ext.polish = fake_polish
        res = _ok(registry.call_tool("pcb_route", {"project": str(pr.dir), "mode": "auto", "render": False}))
        joined = "\n".join(res.get("changed") or [])
        assert "R1" in joined and "re-seated" in joined, res.get("changed")
        assert "R2" in joined and "shrunk" in joined, res.get("changed")
        assert "C1" in joined and "hidden" in joined, res.get("changed")
    finally:
        routemod.autoroute = orig_auto
        setup_ext.polish = orig_polish

    # Doc statement present
    help_txt = registry.help_text("pcb_route")
    assert "With `nets`, silkscreen is left unchanged." in help_txt


# ── takeover P4 ───────────────────────────────────────────────────────────
def test_takeover_p4_new_parts_unplaced_fix():
    _need_kicad()
    pr = _new_project("tp4", board_size=[40, 30])
    _ok(_sch_apply(pr, [
        _place_r("r1"), _place_r("r2"),
        {"op": "connect", "pins": ["r1.1", "r2.1"], "net": "N1"},
    ]))
    _ok(registry.call_tool("pcb_sync", {"project": str(pr.dir), "render": False}))
    _ok(registry.call_tool("pcb_setup", {"project": str(pr.dir), "width": 40, "height": 30, "render": False}))
    _ok(registry.call_tool("pcb_place", {"project": str(pr.dir), "moves": [
        {"ref": "R1", "x": 124, "y": 112},
        {"ref": "R2", "x": 112, "y": 112, "rot": 180},
    ], "render": False}))
    _ok(registry.call_tool("pcb_route", {"project": str(pr.dir), "mode": "tracks", "tracks": [
        {"from": "R1.1", "to": "R2.1", "width": 0.25},
    ], "render": False}))
    from copper_kicad.pcb import board
    before_geom = board.read(pr, what=["summary", "footprints"])
    pos0 = {f["ref"]: (f["x"], f["y"]) for f in before_geom["footprints"]}
    tracks0 = before_geom["tracks"]
    assert tracks0 > 0

    _ok(_sch_apply(pr, [_place_r("r3")]))
    sync_res = _ok(registry.call_tool("pcb_sync", {"project": str(pr.dir), "render": False}))
    np_f = [f for f in sync_res.get("findings") or [] if f.get("code") == "NEW_PARTS_UNPLACED"]
    assert np_f, sync_res.get("findings")
    fix = np_f[0].get("fix", "")
    assert "pcb_place(auto=true, refs=['R3'])" in fix, f"unexpected fix: {fix!r}"

    # Following the finding places R3 and preserves R1, R2 and copper
    _ok(registry.call_tool("pcb_place", {"project": str(pr.dir), "auto": True, "refs": ["R3"], "render": False}))
    after_geom = board.read(pr, what=["summary", "footprints"])
    pos1 = {f["ref"]: (f["x"], f["y"]) for f in after_geom["footprints"]}
    assert pos1["R1"] == pos0["R1"] and pos1["R2"] == pos0["R2"]
    assert after_geom["tracks"] == tracks0


# ── badinput P2 ───────────────────────────────────────────────────────────
def test_badinput_p2_restore_rejects_symlinks():
    if not hasattr(os, "symlink"):
        raise Skip("os.symlink unavailable")
    pr = _bare_project("bp2")
    sub = pr.dir / "sch"
    sub.mkdir()
    root_sch = pr.dir / "bp2.kicad_sch"
    leaf_sch = sub / "power.kicad_sch"
    root_sch.write_text('(kicad_sch (sheet (property "Sheetname" "p") (property "Sheetfile" "sch/power.kicad_sch")))\n',
                        encoding="utf-8")
    leaf_sch.write_text("(kicad_sch (version 20260101) (generator orig))\n", encoding="utf-8")
    cid = projmod.checkpoint(pr, "base", dedupe=False)
    leaf_sch.write_text("(kicad_sch (version 20260101) (generator changed))\n", encoding="utf-8")
    # Normal nested restore works
    restored = projmod.restore_checkpoint(pr, cid)
    assert "sch/power.kicad_sch" in restored
    assert "generator orig" in leaf_sch.read_text(encoding="utf-8")

    # Test symlink destination in project
    outside = _TMP / "bp2-outside.txt"
    outside.write_text("KEEP-ME", encoding="utf-8")
    target = pr.dir / "bp2.kicad_pcb"
    snap_dir = pr.copper_dir / "snapshots" / "symdest"
    snap_dir.mkdir(parents=True)
    (snap_dir / "bp2.kicad_pcb").write_text("OVERWRITE", encoding="utf-8")
    try:
        os.symlink(outside, target)
    except OSError as e:
        raise Skip(f"cannot create symlinks: {e}")
    snaps_before = set(p.name for p in (pr.copper_dir / "snapshots").iterdir())
    try:
        projmod.restore_checkpoint(pr, "symdest")
        raise AssertionError("restore followed destination symlink")
    except ToolError as e:
        assert e.code == "BAD_PATH" and "Restore requires local snapshot and project files" in e.message, e
    assert outside.read_text(encoding="utf-8") == "KEEP-ME"
    assert set(p.name for p in (pr.copper_dir / "snapshots").iterdir()) == snaps_before, "created backup before rejecting"
    target.unlink()

    # Test symlink inside snapshot pointing outside
    snap_src = pr.copper_dir / "snapshots" / "symsrc"
    snap_src.mkdir(parents=True)
    os.symlink(outside, snap_src / "bp2.kicad_pro")
    pro_bytes = pr.pro.read_bytes()
    try:
        projmod.restore_checkpoint(pr, "symsrc")
        raise AssertionError("restore followed snapshot symlink")
    except ToolError as e:
        assert e.code == "BAD_PATH" and "Restore requires local snapshot and project files" in e.message, e
    assert pr.pro.read_bytes() == pro_bytes


# ── badinput P4 ───────────────────────────────────────────────────────────
def test_badinput_p4_concurrent_sch_apply_lock():
    pr = _bare_project("bp4")
    (pr.dir / "bp4.kicad_sch").write_text(
        '(kicad_sch\n  (version 20260101)\n  (generator "kicad")\n  (uuid "00000000-0000-0000-0000-000000000001")\n  (paper "A4")\n)\n',
        encoding="utf-8")
    env = dict(os.environ, PYTHONPATH=str(ROOT / "src"), COPPER_HOME=str(_TMP / "home"))
    script_one = (
        "import json, os, sys\n"
        "from copper_kicad.mcp import registry\n"
        "import copper_kicad.tools.sch_tools\n"
        "ops = json.loads(sys.argv[2])\n"
        "r = registry.call_tool('sch_apply', {'project': sys.argv[1], 'ops': ops, 'verify': False, 'preview': False, 'layout': 'keep'})\n"
        "print(json.dumps(r))\n"
    )
    # Part A: deterministic contention while parent holds project_lock
    ops_a = [{"op": "place", "lib_id": "Device:R", "value": "10k",
              "footprint": "Resistor_SMD:R_0603_1608Metric", "id": "ra"}]
    sch0 = (pr.dir / "bp4.kicad_sch").read_bytes()
    with projmod.project_lock(pr):
        p = subprocess.run([sys.executable, "-c", script_one, str(pr.dir), json.dumps(ops_a)],
                           env=env, capture_output=True, text=True)
    res = json.loads(p.stdout)
    assert res.get("isError"), f"expected PROJECT_BUSY, got: {res}"
    sc = res.get("structuredContent") or {}
    assert sc.get("error") == "PROJECT_BUSY", sc
    assert "Wait for the other edit, then retry" in (sc.get("fix") or "") + (sc.get("message") or ""), sc
    assert (pr.dir / "bp4.kicad_sch").read_bytes() == sch0

    # Part B: two simultaneous edits - either both survive or one clearly refuses with PROJECT_BUSY
    ops1 = [{"op": "place", "lib_id": "Device:R", "value": "1111",
             "footprint": "Resistor_SMD:R_0603_1608Metric", "id": "r1"}]
    ops2 = [{"op": "place", "lib_id": "Device:R", "value": "2222",
             "footprint": "Resistor_SMD:R_0603_1608Metric", "id": "r2"}]
    p1 = subprocess.Popen([sys.executable, "-c", script_one, str(pr.dir), json.dumps(ops1)],
                          env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    p2 = subprocess.Popen([sys.executable, "-c", script_one, str(pr.dir), json.dumps(ops2)],
                          env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    o1, _ = p1.communicate(timeout=30)
    o2, _ = p2.communicate(timeout=30)
    r1, r2 = json.loads(o1), json.loads(o2)
    text = (pr.dir / "bp4.kicad_sch").read_text(encoding="utf-8")
    has1, has2 = "1111" in text, "2222" in text
    ok1, ok2 = not r1.get("isError"), not r2.get("isError")
    if ok1 and ok2:
        assert has1 and has2, f"both reported success but lost an edit! has1={has1} has2={has2}"
    elif ok1:
        sc2 = r2.get("structuredContent") or {}
        assert has1 and sc2.get("error") == "PROJECT_BUSY", (has1, sc2)
    elif ok2:
        sc1 = r1.get("structuredContent") or {}
        assert has2 and sc1.get("error") == "PROJECT_BUSY", (has2, sc1)
    else:
        raise AssertionError(f"both failed: {r1} / {r2}")


# ── kioldver P5 ───────────────────────────────────────────────────────────
def test_kioldver_p5_legacy_kicad5_folder():
    d = _TMP / "k5_legacy"
    d.mkdir()
    (d / "old.pro").write_text("update=01/01/2020\n", encoding="utf-8")
    (d / "old.sch").write_text("EESchema Schematic File Version 4\n", encoding="utf-8")
    e = _err(registry.call_tool("project_open", {"path": str(d)}))
    assert e.get("error") == "LEGACY_PROJECT" and e.get("error") != "KICAD_TOO_OLD", e
    msg = e.get("message") or ""
    assert "KiCad 5/6 project: open and save it once in KiCad 10, then open the .kicad_pro" in msg, msg

    d2 = _TMP / "k5_only_sch"
    d2.mkdir()
    (d2 / "only.sch").write_text("EESchema\n", encoding="utf-8")
    e2 = _err(registry.call_tool("project_open", {"path": str(d2)}))
    assert e2.get("error") == "LEGACY_PROJECT", e2

    d3 = _TMP / "empty_folder"
    d3.mkdir()
    e3 = _err(registry.call_tool("project_open", {"path": str(d3)}))
    assert e3.get("error") == "NO_PROJECT", e3


# ── takeover N1 ───────────────────────────────────────────────────────────
def test_takeover_n1_indirect_lock_checks_sheet_tree():
    d = _TMP / "tn1"
    d.mkdir()
    pic = d / "pic.kicad_sch"
    shared = d / "shared.kicad_sch"
    separate = d / "separate.kicad_sch"
    pic.write_text('(kicad_sch (sheet (property "Sheetname" "sh") (property "Sheetfile" "shared.kicad_sch")))\n',
                   encoding="utf-8")
    shared.write_text("(kicad_sch)\n", encoding="utf-8")
    separate.write_text("(kicad_sch)\n", encoding="utf-8")
    (d / "~pic.kicad_sch.lck").write_text("user host", encoding="utf-8")
    # Direct lock on pic is refused
    try:
        projmod.guard_writable(pic, format_check=False)
        raise AssertionError("direct lock not enforced")
    except ToolError as e:
        assert e.code == "FILE_OPEN_IN_KICAD"
    # Shared leaf of locked root is refused
    try:
        projmod.guard_writable(shared, format_check=False)
        raise AssertionError("shared leaf lock not enforced")
    except ToolError as e:
        assert e.code == "FILE_OPEN_IN_KICAD"
    # Unrelated sibling root in same folder is allowed
    projmod.guard_writable(separate, format_check=False)


# ── takeover P2 ───────────────────────────────────────────────────────────
def test_takeover_p2_checkpoint_restore_no_stamp():
    env = dict(os.environ, PYTHONPATH=str(ROOT / "src"), COPPER_HOME=str(_TMP / "home"))
    pr = _bare_project("tp2", {"meta": {"filename": "tp2.kicad_pro", "version": 3}, "text_variables": {}})
    sch = pr.dir / "tp2.kicad_sch"
    sch.write_text('(kicad_sch\n  (version 20260101)\n  (generator "kicad")\n  (uuid "00000000-0000-0000-0000-000000000002")\n  (paper "A4")\n)\n',
                   encoding="utf-8")
    pro_nostamp = pr.pro.read_bytes()
    cp_nostamp = projmod.checkpoint(pr, "nostamp", dedupe=False)

    d_old = {"meta": {"filename": "tp2.kicad_pro", "version": 3}, "text_variables": {"COPPER_MCP": "0.0.1"}}
    pr.pro.write_text(json.dumps(d_old, indent=2) + "\n", encoding="utf-8")
    pro_old = pr.pro.read_bytes()
    cp_old = projmod.checkpoint(pr, "oldstamp", dedupe=False)

    sch.write_text(sch.read_text(encoding="utf-8") + "\n", encoding="utf-8")

    def cli_restore(cid: str):
        p = subprocess.run([sys.executable, "-m", "copper_kicad", "tool", "checkpoint",
                            "action=restore", f"id={cid}", f"project={pr.dir}"],
                           env=env, capture_output=True, text=True)
        assert p.returncode == 0, f"restore failed: {p.stdout} {p.stderr}"

    cli_restore(cp_nostamp)
    assert pr.pro.read_bytes() == pro_nostamp, f"no-stamp restore mutated .kicad_pro: {pr.pro.read_text()}"
    diff1 = _ok(registry.call_tool("checkpoint", {"action": "diff", "id": cp_nostamp, "project": str(pr.dir)}))
    assert diff1.get("identical") is True, diff1

    cli_restore(cp_old)
    assert pr.pro.read_bytes() == pro_old, f"old-stamp restore mutated .kicad_pro: {pr.pro.read_text()}"
    diff2 = _ok(registry.call_tool("checkpoint", {"action": "diff", "id": cp_old, "project": str(pr.dir)}))
    assert diff2.get("identical") is True, diff2

    # Normal edit still stamps
    _ok(_sch_apply(pr, [_place_r("r1")], layout="keep"))
    stamped = json.loads(pr.pro.read_text(encoding="utf-8")).get("text_variables", {})
    assert stamped.get(projmod.STAMP_VAR) == __version__, stamped


# ── takeover P7 ───────────────────────────────────────────────────────────
def test_takeover_p7_checkpoint_help_and_local_libs():
    pr = _bare_project("tp7")
    (pr.dir / "sym-lib-table").write_text("(sym_lib_table)\n", encoding="utf-8")
    (pr.dir / "fp-lib-table").write_text("(fp_lib_table)\n", encoding="utf-8")
    (pr.dir / "local.kicad_sym").write_text("(kicad_symbol_lib)\n", encoding="utf-8")
    fp_dir = pr.dir / "libs" / "custom.pretty"
    fp_dir.mkdir(parents=True)
    (fp_dir / "FOO.kicad_mod").write_text("(footprint FOO)\n", encoding="utf-8")

    _ok(registry.call_tool("checkpoint", {"action": "create", "label": "libs", "project": str(pr.dir)}))
    lst = _ok(registry.call_tool("checkpoint", {"action": "list", "project": str(pr.dir)}))
    files = lst.get("files") or []
    assert "sym-lib-table" in files and "fp-lib-table" in files, files
    assert "local.kicad_sym" not in files, files
    assert not any(f.endswith(".kicad_mod") for f in files), files

    help_txt = registry.help_text("checkpoint")
    expected = "Library tables are saved; local .kicad_sym and .kicad_mod files are not. Back those up separately."
    assert expected in help_txt, f"missing note in checkpoint help: {help_txt}"


if __name__ == "__main__":
    fails = skips = 0
    tests = [(k, v) for k, v in list(globals().items()) if k.startswith("test_") and callable(v)]
    for name, fn in tests:
        t0 = time.time()
        try:
            fn()
            print(f"PASS {name} ({time.time() - t0:.1f} s)")
        except Skip as e:
            skips += 1
            print(f"SKIP {name}: {e}")
        except Exception as e:
            fails += 1
            import traceback
            traceback.print_exc()
            print(f"FAIL {name}: {type(e).__name__}: {str(e)[:400]}")
    print(f"{len(tests) - fails - skips} passed, {fails} failed, {skips} skipped")
    shutil.rmtree(_TMP, ignore_errors=True)
    sys.exit(1 if fails else 0)
