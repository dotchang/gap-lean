"""Static verification of GaP workflows (export -> Lean check -> ValidationIssue)."""

from __future__ import annotations

from fractions import Fraction

import pytest

from gap_lean.export import export_workflow, scan_script
from gap_lean.validator import check_workflow, issues_from_report

from conftest import EXAMPLES, PLANNER, mutate, write_wf


def codes(report, notes):
    return sorted({i.message[1:4] for i in issues_from_report(report, notes) if i.severity == "error"})


# --- the shipped examples -----------------------------------------------------

EXPECTED = {
    "libero_quickstart/graph": True,
    "libero_quickstart/graph_planner": True,
    "real_franka_pick_place/graph": True,
    "steered_policy/graph_grasp": True,
    "steered_policy/graph_loop": True,
    # findings (genuine defects w.r.t. the rules, see docs/design.md):
    "cable_ur/graph": False,                         # failure end without gripper release
    "grocery_fulfillment/sample_generated_graph": False,  # on_error labels not routed
    "grocery_packing/packing_graph": False,          # sim.check_success outside allowed_tools
}


@pytest.mark.parametrize("rel,ok", sorted(EXPECTED.items()))
def test_examples(rel, ok, store):
    report, notes = check_workflow(EXAMPLES / rel, store=store)
    assert report["ok"] is ok, issues_from_report(report, notes)


def test_findings_are_the_expected_ones(store):
    r, n = check_workflow(EXAMPLES / "grocery_fulfillment/sample_generated_graph", store=store)
    assert codes(r, n) == ["LN2", "LN3"]
    assert ["target_sg", "not_found"] in r["missingRoutes"]
    r, n = check_workflow(EXAMPLES / "cable_ur/graph", store=store)
    assert [x["id"] for x in r["rules"] if x["status"] == "violated"] == ["common/failure-runs-fail-safe"]
    r, n = check_workflow(EXAMPLES / "grocery_packing/packing_graph", store=store)
    bad = [x for x in r["rules"] if x["status"] == "violated"]
    assert [x["id"] for x in bad] == ["skill-allowed-tools:perceiving-objects"]
    assert bad[0]["counterexample"][-1]["name"] == "sim.check_success"


# --- mutations of a passing graph ---------------------------------------------

def test_missing_route(tmp_path, planner_raw, store):
    raw = mutate(planner_raw)
    del raw["conditional_edges"]["grasp"]["mapping"]["failed"]
    r, n = check_workflow(write_wf(tmp_path, raw), store=store)
    assert not r["ok"] and r["missingRoutes"] == [["grasp", "failed"]]
    assert "LN2" in codes(r, n)


def test_failure_end_without_release(tmp_path, planner_raw, store):
    raw = mutate(planner_raw)
    raw["nodes"]["abort"]["recovery"] = [{"tool": "robot.go_home", "inputs": {}}]
    r, n = check_workflow(write_wf(tmp_path, raw), store=store)
    v = [x for x in r["rules"] if x["status"] == "violated"]
    assert [x["id"] for x in v] == ["common/failure-runs-fail-safe"]
    assert v[0]["counterexample"][-1] == {"kind": "finish", "name": "abort", "label": "failure"}


def test_tool_outside_allowed_tools(tmp_path, planner_raw, store):
    raw = mutate(planner_raw)
    sg = raw["subgraphs"]["target_sg"]  # skill perceiving-objects
    sg["nodes"]["rogue"] = {"type": "tool", "tool": "robot.close_gripper"}
    sg["edges"] = [e for e in sg["edges"] if e != ["filter_obb", "found"]] + [["filter_obb", "rogue"], ["rogue", "found"]]
    r, n = check_workflow(write_wf(tmp_path, raw), store=store)
    v = [x["id"] for x in r["rules"] if x["status"] == "violated"]
    assert v == ["skill-allowed-tools:perceiving-objects"]


def test_literal_pose_outside_workspace(tmp_path, planner_raw, store):
    raw = mutate(planner_raw)
    sg = raw["subgraphs"]["transport_sg"]
    sg["nodes"]["detour"] = {"type": "tool", "tool": "robot.go_to_pose",
                             "inputs": {"pose": {"position": [0.3, 0.0, 2.5], "rotation": [1, 0, 0, 0]}}}
    first = next(e for e in sg["edges"] if e[0] == "START")
    sg["edges"] = [e for e in sg["edges"] if e != first] + [["START", "detour"], ["detour", first[1]]]
    r, n = check_workflow(write_wf(tmp_path, raw), store=store)
    v = {x["id"]: x for x in r["rules"] if x["status"] == "violated"}
    assert "common/workspace" in v
    assert v["common/workspace"]["staticScope"] == "partial-runtime-enforced"
    # exact IEEE-754 value of 0.3, not the decimal 3/10
    pose = [Fraction(x) for x in v["common/workspace"]["counterexample"][-1]["pose"]]
    assert pose == [Fraction(*(0.3).as_integer_ratio()), 0, Fraction(5, 2)]


def test_liveness_failure(tmp_path, planner_raw, store):
    raw = mutate(planner_raw)
    raw["conditional_edges"]["transport"]["mapping"] = {"placed": "transport", "blocked": "transport"}
    r, n = check_workflow(write_wf(tmp_path, raw), store=store)
    assert r["liveness"]["status"] == "failed"
    assert "LN3" in codes(r, n)


def test_runtime_only_rules_are_not_checked_statically(store):
    r, _ = check_workflow(PLANNER, store=store)
    scopes = {x["id"]: x["status"] for x in r["rules"]}
    assert scopes["manipulation/plan-before-trajectory"] == "runtime-only"
    assert scopes["common/max-step"] == "runtime-only"


# --- export details -------------------------------------------------------------

def test_scan_script(tmp_path):
    p = tmp_path / "s.py"
    p.write_text("def run(ctx, x):\n  ctx.tool('robot.open_gripper')\n  ctx.tool('robot.close_gripper', a=1)\n")
    assert scan_script(p) == (["robot.open_gripper", "robot.close_gripper"], True)
    p.write_text("def run(ctx, name):\n  ctx.tool(name)\n")
    assert scan_script(p)[1] is False
    p.write_text("from h import helper\ndef run(ctx):\n  helper(ctx)\n")
    assert scan_script(p)[1] is False


def test_export_parallel_prefix(skills):
    g, _ = export_workflow(EXAMPLES / "grocery_packing/packing_graph", skills)
    sg = next(s for s in g["subgraphs"] if s["id"] == "perceive_next")
    assert sg["parallel"] and sg["seqPrefix"] == ["observe"]
