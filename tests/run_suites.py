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
SPLIT = ("pcb", "guided_route", "tokens", "schematic_pro3", "elegance")        # these take test names as arguments
DEFAULT_SECONDS = 6
# Measured in CI with three jobs at a time, the mean of KiCad 10.0.9 and 10.0.6: a test of a file in SPLIT, or a file.
# The name of a file in SPLIT stands for its other tests.
SECONDS = {
    "verify": 232, "schematic_pro3": 162, "outline": 158, "sch_style": 152, "schematic_pro": 148,
    "v2_consboards": 136, "patch_fixtures": 122, "agent_conversations": 119, "schematic_pro2": 116, "schematic": 111,
    "agent_commands": 83, "board_review": 70, "v2_pairs": 68, "v2_engine": 63, "parts_speed": 55, "neutral": 52,
    "stock_symbols": 47, "pcb": 46, "sch_wire_safety": 45, "fab_check": 39, "v2_oracle": 34, "v2_tune": 32,
    "v2_diag": 32, "agent_drivers": 30, "parts": 28, "v2_search": 26, "install": 24, "agent_protocol": 23,
    "patch_live": 22, "v2_fanout": 19, "focus": 17, "electrical_review": 12, "install_hardening": 12, "v2_power": 11,
    "elegance": 14,
    "test_replay_short_path_budgets": 227,
    "test_replay_long_flow_has_no_unrequested_images": 160,
    "test_replay_foreign_board_keeps_its_footprints_and_hand_placement": 152,
    "test_e2e_safety_contracts_hold_under_both_engines": 92,
    "test_pro2_is_used_and_netlist_is_identical": 92,
    "test_autoroute_hands_leftovers_to_the_guided_router": 91,
    "test_pregate_has_no_false_reject_on_what_the_gate_accepted": 89,
    "test_fix5_no_connect_leads_fields_together_rails_once": 71,
    "test_pass_through_tvs_is_bridged_by_a_bar": 69,
    "test_route_existing_board_adds_only_missing_wiring": 62,
    "test_locked_parts_unlock_move_and_skips_are_reported": 61,
    "test_class_d_rp2040_caps_hang_on_two_rail_bars": 47,
    "test_autoroute_keeps_best_round_when_a_later_round_fails": 45,
    "test_full_flow": 43,
    "test_replay_hand_routed_demo_is_left_alone": 41,
    "test_no_wire_runs_through_a_global_name": 39,
    "test_route_polishes_only_its_own_tracks_and_reports_elegance": 39,
    "test_polish_merges_chamfers_and_never_touches_old_or_locked_tracks": 38,
    "test_four_layer_planes_reserved_and_fanned_out": 38,
    "test_e2e_dry_run_compare_and_bad_plans_never_touch_the_board": 33,
    "test_auto_size_place_score_and_safety_through_the_tools": 32,
    "test_class_i_feedback_pin_on_the_output_rail_is_wired_to_the_output_node": 33,
    "test_plane_fanout_keeps_the_escape_lanes_of_ic_pins_free": 31,
    "test_e2e_existing_copper_routes_the_same_whatever_the_footprint_order": 30,
    "test_ship_sch_tidy_defaults_to_pro2_and_explains_a_fallback": 29,
    "test_e2e_pour_board_is_deterministic_and_drc_clean": 27,
    "test_pour_via_into_another_island_is_not_a_join": 24,
    "test_sync_moves_copper_of_renamed_nets_and_drops_orphans": 23,
    "test_e2e_destructive_combinations_never_leave_a_ripped_up_board": 22,
    "test_auto_size_is_analytic_bounded_and_can_fail": 20,
    "test_place_sizes_a_board_without_outline_and_refuses_when_unsafe": 18,
    "test_silk_tidy_fixes_bad_references_and_leaves_good_and_locked_ones": 16,
    "test_candidates_are_scored_and_the_best_is_kept": 16,
    "test_layer_changes_and_pour_layers_are_validated": 22,
    "test_place_around_rotated_locked_and_bottom_parts": 22,
    "test_unseen_designs_are_laid_out_in_pro2": 22,
    "test_explicit_route_and_moves_refuse_shorts": 20,
    "test_duplicate_reference_on_another_sheet_does_not_block_the_layout": 20,
    "test_explicit_route_edit_and_guard": 19,
    "test_fix2_no_wire_wraps_between_two_multi_pin_parts": 18,
    "test_e2e_ripup_removes_teardrops_and_matches_kicads_refill": 16,
    "test_sync_follows_symbol_paths_when_references_swap": 16,
    "test_e2e_plan_then_route_no_pour": 15,
    "test_power_patterns_match_local_label_nets": 15,
    "test_pour_joins_islands_holding_pads": 14,
    "test_pcb_read_counts_teardrops_and_setup_lists_what_it_counts": 14,
    "test_symfix_engine_level2_or_hint": 14,
    "test_sync_footprint_swap_keeps_reference_text_position": 13,
    "test_mounting_holes_never_reuse_schematic_references": 13,
    "test_opamp_feedback_is_a_loop_above_the_body": 13,
    "test_rf_modules_antenna_on_edge_with_keepouts": 12,
    "test_pregate_runs_before_the_kicad_gate": 12,
    "test_relayout_of_a_pro2_sheet_changes_nothing": 12,
    "test_e2e_four_layers_locked_track_and_open_board_guard": 11,
    "test_sync_updates_fields_and_removes": 10,
    "test_e2e_default_heuristics_leave_ground_for_the_pour": 10,
    "test_hierarchical_multi_unit_demo_sync": 10,
    "test_usb_connector_mouth_on_edge": 10,
    "test_drc_refills_zones_and_records_the_result": 8,
    "test_replay_board_build_keeps_existing_work_and_resumes": 1,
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
