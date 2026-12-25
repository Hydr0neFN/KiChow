"""Run one share of the test files on a real KiCad, several processes at a time. Used by kicad-matrix.yml.

    python tests/run_suites.py --shard 1/8 [--jobs 2] [--list]

Every tests/test_*.py runs: a new file needs no entry here, only a ``__main__`` part that runs its tests. The slow tests
of the files in SPLIT have a process of their own, so they spread over the shards; the other tests of such a file stay
together. Every shard computes the same split, so no test is lost. SECONDS only balances the load: what is not listed
there still runs.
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
ELSEWHERE = {"compat"}       # a step of its own in kicad-matrix.yml, because it runs on KiCad 9 too
SPLIT = ("pcb", "guided_route", "tokens", "schematic_pro3")        # these take test names as arguments
DEFAULT_SECONDS = 6
# Measured with KiCad 10.0: a test of a file in SPLIT, or a file. The name of a file in SPLIT stands for its other tests.
SECONDS = {
    "schematic_pro": 175, "elegance": 150, "outline": 145, "schematic_pro2": 120, "agent_conversations": 115, "verify": 107,
    "patch_fixtures": 95, "agent_commands": 90, "board_review": 75, "sch_style": 70, "neutral": 63, "schematic": 62,
    "parts_speed": 54, "sch_wire_safety": 46, "stock_symbols": 40, "install": 33, "agent_drivers": 31, "parts": 30,
    "v2_search": 28, "patch_live": 24, "agent_protocol": 21, "focus": 12, "v2_power": 12, "electrical_review": 12,
    "install_hardening": 11, "schematic_pro3": 175, "pcb": 60,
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
    "test_pour_via_into_another_island_is_not_a_join": 25,
    "test_replay_board_build_keeps_existing_work_and_resumes": 150,
    "test_replay_short_path_budgets": 115,
    "test_replay_long_flow_has_no_unrequested_images": 115,
    "test_replay_foreign_board_keeps_its_footprints_and_hand_placement": 60,
    "test_replay_hand_routed_demo_is_left_alone": 24,
    "test_pro2_is_used_and_netlist_is_identical": 75,
    "test_pass_through_tvs_is_bridged_by_a_bar": 37,
    "test_no_wire_runs_through_a_global_name": 31,
    "test_ship_sch_tidy_defaults_to_pro2_and_explains_a_fallback": 24,
    "test_unseen_designs_are_laid_out_in_pro2": 23,
    "test_class_d_rp2040_caps_hang_on_two_rail_bars": 22,
    "test_class_i_feedback_pin_on_the_output_rail_is_wired_to_the_output_node": 15,
    "test_duplicate_reference_on_another_sheet_does_not_block_the_layout": 14,
    "test_pregate_runs_before_the_kicad_gate": 14,
    "test_fix5_no_connect_leads_fields_together_rails_once": 12,
}


def units() -> list[tuple[float, str, tuple[str, ...]]]:
    """(seconds, file, tests); no tests: the whole file."""
    out: list[tuple[float, str, tuple[str, ...]]] = []
    for path in sorted(HERE.glob("test_*.py")):
        suite, rest = path.stem[len("test_"):], ()
        if suite in ELSEWHERE:
            continue
        if suite in SPLIT:
            names = re.findall(r"^def (test_\w+)", path.read_text(encoding="utf-8"), re.M)
            out += [(float(SECONDS[n]), suite, (n,)) for n in names if n in SECONDS]
            rest = tuple(n for n in names if n not in SECONDS)
            if not rest:
                continue
        out.append((float(SECONDS.get(suite, DEFAULT_SECONDS)), suite, rest))
    return sorted(out, key=lambda u: (-u[0], u[1], u[2]))


def shares(count: int) -> list[list[tuple[float, str, tuple[str, ...]]]]:
    """Longest first, each to the share with the least work."""
    out: list[list[tuple[float, str, tuple[str, ...]]]] = [[] for _ in range(count)]
    load = [0.0] * count
    for u in units():
        i = load.index(min(load))
        out[i].append(u)
        load[i] += u[0]
    return out


def title(suite: str, tests: tuple[str, ...]) -> str:
    return f"{suite} {tests[0]}" if len(tests) == 1 else f"{suite} ({len(tests)} tests)" if tests else suite


def run(suite: str, tests: tuple[str, ...], home: Path) -> tuple[bool, float, str]:
    """One process with its own KiChow and KiCad settings folders."""
    path = HERE / f"test_{suite}.py"
    if "__main__" not in path.read_text(encoding="utf-8"):
        return False, 0.0, f"{path.name} runs no test when it is started directly"
    env = dict(os.environ, KICAD_CONFIG_HOME=str(home / "kicad"), COPPER_HOME=str(home / "copper"),
               PYTHONUNBUFFERED="1")
    (home / "kicad").mkdir(parents=True)
    (home / "copper").mkdir()
    t = time.time()
    p = subprocess.run([sys.executable, str(path), *tests], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       text=True, encoding="utf-8", errors="replace")
    ok = p.returncode == 0
    lost = [n for n in tests if not re.search(rf"^PASS {n}\b", p.stdout, re.M)]
    if ok and lost:
        ok = False
        p.stdout += "\ndid not run: " + ", ".join(lost)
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
        for s, suite, tests in todo:
            print(f"{s:6.0f} {title(suite, tests)}")
        return 0
    failed = []
    with tempfile.TemporaryDirectory(prefix="copper-suites-", ignore_cleanup_errors=True) as tmp, \
            ThreadPoolExecutor(a.jobs) as pool:
        jobs = {pool.submit(run, suite, tests, Path(tmp) / str(k)): title(suite, tests)
                for k, (_, suite, tests) in enumerate(todo)}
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
