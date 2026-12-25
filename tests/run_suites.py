"""Run one share of the KiCad test suites, several processes at a time. Used by kicad-matrix.yml.

    python tests/run_suites.py --shard 1/4 [--jobs 2] [--list]

The slow suites (SPLIT) are run one test per process, so their tests spread over the shards; the other suites stay
whole. Every shard computes the same split, so no test is lost. SECONDS only balances the load: a test that is not
listed there still runs.
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

HERE = Path(__file__).resolve().parent
SPLIT = ("pcb", "guided_route")
WHOLE = {"protocol": 3, "schematic": 62, "verify": 107, "focus": 12, "parts": 30, "distribution": 5, "fab_check": 8, "emc_review": 5}
DEFAULT_SECONDS = 6
# measured on a GitHub runner, KiCad 10.0
SECONDS = {
    "test_e2e_safety_contracts_hold_under_both_engines": 162,
    "test_autoroute_hands_leftovers_to_the_guided_router": 109,
    "test_locked_parts_unlock_move_and_skips_are_reported": 72,
    "test_route_existing_board_adds_only_missing_wiring": 69,
    "test_e2e_dry_run_compare_and_bad_plans_never_touch_the_board": 60,
    "test_full_flow": 51,
    "test_four_layer_planes_reserved_and_fanned_out": 51,
    "test_e2e_pour_board_is_deterministic_and_drc_clean": 47,
    "test_autoroute_keeps_best_round_when_a_later_round_fails": 45,
    "test_e2e_existing_copper_routes_the_same_whatever_the_footprint_order": 44,
    "test_plane_fanout_keeps_the_escape_lanes_of_ic_pins_free": 38,
    "test_e2e_destructive_combinations_never_leave_a_ripped_up_board": 32,
    "test_explicit_route_edit_and_guard": 32,
    "test_sync_moves_copper_of_renamed_nets_and_drops_orphans": 31,
    "test_layer_changes_and_pour_layers_are_validated": 26,
    "test_pour_joins_islands_holding_pads": 24,
    "test_explicit_route_and_moves_refuse_shorts": 22,
    "test_e2e_plan_then_route_no_pour": 22,
    "test_e2e_ripup_removes_teardrops_and_matches_kicads_refill": 21,
    "test_place_around_rotated_locked_and_bottom_parts": 21,
    "test_pcb_read_counts_teardrops_and_setup_lists_what_it_counts": 19,
    "test_sync_follows_symbol_paths_when_references_swap": 19,
    "test_sync_footprint_swap_keeps_reference_text_position": 18,
    "test_power_patterns_match_local_label_nets": 17,
    "test_mounting_holes_never_reuse_schematic_references": 16,
    "test_sync_updates_fields_and_removes": 16,
    "test_e2e_four_layers_locked_track_and_open_board_guard": 15,
    "test_e2e_default_heuristics_leave_ground_for_the_pour": 15,
    "test_hierarchical_multi_unit_demo_sync": 14,
    "test_drc_refills_zones_and_records_the_result": 14,
    "test_usb_connector_mouth_on_edge": 14,
    "test_rf_modules_antenna_on_edge_with_keepouts": 13,
}


def units() -> list[tuple[float, str, str]]:
    """(seconds, suite, test); test is "" for a whole suite."""
    out = [(float(s), suite, "") for suite, s in WHOLE.items()]
    for suite in SPLIT:
        names = re.findall(r"^def (test_\w+)", (HERE / f"test_{suite}.py").read_text(encoding="utf-8"), re.M)
        out += [(float(SECONDS.get(n, DEFAULT_SECONDS)), suite, n) for n in names]
    return sorted(out, key=lambda u: (-u[0], u[1], u[2]))


def shares(count: int) -> list[list[tuple[float, str, str]]]:
    """Longest first, each to the share with the least work."""
    out: list[list[tuple[float, str, str]]] = [[] for _ in range(count)]
    load = [0.0] * count
    for u in units():
        i = load.index(min(load))
        out[i].append(u)
        load[i] += u[0]
    return out


def run(suite: str, test: str, home: Path) -> tuple[bool, float, str]:
    """One process with its own KiChow and KiCad settings folders."""
    env = dict(os.environ, KICAD_CONFIG_HOME=str(home / "kicad"), COPPER_HOME=str(home / "copper"),
               PYTHONUNBUFFERED="1")
    (home / "kicad").mkdir(parents=True)
    (home / "copper").mkdir()
    t = time.time()
    p = subprocess.run([sys.executable, str(HERE / f"test_{suite}.py"), *([test] if test else [])], env=env,
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
    ok = p.returncode == 0
    if ok and test and f"PASS {test}" not in p.stdout:
        ok = False
        p.stdout += f"\n{test} did not run"
    return ok, time.time() - t, p.stdout


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--shard", default="1/1")
    ap.add_argument("--jobs", type=int, default=2)
    ap.add_argument("--list", action="store_true")
    a = ap.parse_args()
    i, n = (int(v) for v in a.shard.split("/"))
    if not 1 <= i <= n:
        ap.error("--shard is I/N with 1 <= I <= N")
    todo = shares(n)[i - 1]
    if a.list:
        for s, suite, test in todo:
            print(f"{s:6.0f} {suite} {test}")
        return 0
    failed = []
    with tempfile.TemporaryDirectory(prefix="copper-suites-", ignore_cleanup_errors=True) as tmp, \
            ThreadPoolExecutor(a.jobs) as pool:
        jobs = {pool.submit(run, suite, test, Path(tmp) / str(k)): f"{suite} {test}".strip()
                for k, (_, suite, test) in enumerate(todo)}
        for f in as_completed(jobs):
            ok, seconds, text = f.result()
            print(f"::group::{'PASS' if ok else 'FAIL'} {jobs[f]} ({seconds:.0f}s)\n{text}\n::endgroup::", flush=True)
            if not ok:
                failed.append(jobs[f])
    print(f"shard {a.shard}: {len(todo) - len(failed)}/{len(todo)} passed")
    for name in failed:
        print(f"::error::{name} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
