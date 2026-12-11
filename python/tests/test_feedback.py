"""Lean counterexamples -> GaP code-generation agents (patches/gap-lean-feedback.patch)."""

from __future__ import annotations

import asyncio
import importlib.util
import json
from pathlib import Path

import pytest

from gap_lean import paths
from gap_lean.feedback import format_feedback, subgraph_errors
from gap_lean.validator import check_workflow, issues_from_report

from conftest import EXAMPLES, mutate, write_wf

GAP = paths.REPO_ROOT / "vendor" / "graph-as-policy"
SKILLS_ROOT = paths.REPO_ROOT / "vendor" / "open-robot-skills"


def _errors(wf, store):
    report, notes = check_workflow(wf, store=store)
    return [i for i in issues_from_report(report, notes) if i.severity == "error"]


# --- formatting -----------------------------------------------------------------

def test_feedback_for_missing_gripper_release(store):
    fb = format_feedback(_errors(EXAMPLES / "cable_ur/graph", store), store=store)
    assert "common/failure-runs-fail-safe" in fb
    assert "fail-safe action" in fb                      # the rule's own description
    assert "counterexample path:" in fb and "finish " in fb
    assert "`recovery` list" in fb                     # finish-specific repair hint


def test_feedback_for_disallowed_tool(store):
    fb = format_feedback(_errors(EXAMPLES / "grocery_packing/packing_graph", store), store=store)
    assert "skill-allowed-tools:perceiving-objects" in fb
    assert "violating step: " in fb and "sim.check_success" in fb
    assert "may only call: robot.get_observation" in fb   # lists the allowed tools


def test_feedback_for_missing_route_and_other_errors(store):
    issues = _errors(EXAMPLES / "grocery_fulfillment/sample_generated_graph", store)
    other = type("I", (), {"severity": "error", "node_id": "workflow.edges",
                           "message": "W3 bogus", "__str__": lambda s: "[error] W3 bogus"})()
    fb = format_feedback(issues + [other], store=store)
    assert "[LN2] in subgraph `target_sg`" in fb and "conditional_edges" in fb
    assert "[LN3]" in fb
    assert "Other validation errors" in fb and "W3 bogus" in fb
    assert format_feedback([], store=store) is None


# --- per-subgraph (authoring-time) check -------------------------------------------

GRASP = {
    "skill": "grasping-direct-ik",
    "exit": {"success_values": ["grasped"]},
    "on_error": "failed",
    "nodes": {
        "compute": {"type": "tool", "tool": "geometry.top_down_grasp_candidates"},
        "descend": {"type": "tool", "tool": "robot.go_to_pose"},
        "close": {"type": "tool", "tool": "robot.close_gripper"},
        "grasped": {"type": "noop"},
    },
    "edges": [["START", "compute"], ["compute", "descend"], ["descend", "close"],
              ["close", "grasped"], ["grasped", "END"]],
}


def test_subgraph_clean_and_nonlocal_rules_ignored(store):
    # go_to_pose without an observation *in this subgraph* violates the global
    # common/sense-before-motion rule in isolation, but that rule is not local
    # (the observation may happen upstream), so it must not be reported here.
    assert subgraph_errors("grasp", GRASP, store=store) == ""


def test_subgraph_disallowed_tool_in_script(store):
    sg = mutate(GRASP)
    sg["nodes"]["peek"] = {"type": "script", "script": "scripts/grasp/peek.py"}
    sg["edges"] = [["START", "peek"], ["peek", "compute"]] + sg["edges"][1:]
    src = "def run(ctx):\n    return ctx.tool('sim.check_success')\n"
    err = subgraph_errors("grasp", sg, {"scripts/grasp/peek.py": src}, store=store)
    assert "skill-allowed-tools:grasping-direct-ik" in err
    assert "grasp:sim.check_success" in err


def test_subgraph_local_rule(store):
    rule = {"id": "local-move-before-close", "status": "active", "local": True,
            "description": "close the gripper only after moving in the same visit",
            "formula": {"implies": [{"tool": "robot.close_gripper"},
                                    {"sinceEnter": {"tool": "robot.go_to_pose"}}]}}
    (store.learned_dir / "local.json").write_text(json.dumps(rule), encoding="utf-8")
    assert subgraph_errors("grasp", GRASP, store=store) == ""
    sg = mutate(GRASP)
    sg["edges"] = [["START", "compute"], ["compute", "close"], ["close", "grasped"],
                   ["grasped", "END"]]
    del sg["nodes"]["descend"]
    err = subgraph_errors("grasp", sg, store=store)
    assert "local-move-before-close" in err and "violating step: grasp:robot.close_gripper" in err


# --- end-to-end through GaP's real codegen pipeline (stub LLM) ----------------------

def _gap_conftest():
    spec = importlib.util.spec_from_file_location(
        "gap_agent_test_conftest", GAP / "tests" / "agent" / "conftest.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def gap_pipeline(lean_on, monkeypatch, tmp_path):
    pytest.importorskip("gap.agent.multi_agent")
    if not (SKILLS_ROOT / "skills").is_dir():
        pytest.skip("open-robot-skills checkout not found")
    from gap.agent import llm as llm_mod
    from gap.agent.config import PipelineConfig
    from gap.agent.multi_agent import run_codegen

    c = _gap_conftest()

    def run(responses):
        stub = c.StubLLM(responses)
        monkeypatch.setattr(llm_mod, "complete", stub.complete)
        monkeypatch.setattr(llm_mod, "complete_with_tools", stub.complete_with_tools)
        cfg = PipelineConfig()
        cfg.skills = SKILLS_ROOT
        cfg.composition.checkpoint_agent = False
        result = asyncio.run(run_codegen(task_id=0, task_prompt="Pick up the alphabet soup",
                                         config=cfg, output_dir=tmp_path))
        return result, stub

    return c, run


def test_e2e_subgraph_agent_gets_counterexample(gap_pipeline):
    c, run = gap_pipeline
    bad = c.GRASP_SUBGRAPH_RESPONSE.replace(
        'sg.add_node("close", type="tool", tool="robot.close_gripper")',
        'sg.add_node("close", type="tool", tool="robot.close_gripper")\n'
        'sg.add_node("peek", type="tool", tool="robot.get_observation")',
    ).replace('sg.add_edge("descend", "close")',
              'sg.add_edge("descend", "peek")\nsg.add_edge("peek", "close")')
    result, stub = run([c.COORDINATOR_RESPONSE, c.PERCEIVE_SUBGRAPH_RESPONSE,
                        bad, c.GRASP_SUBGRAPH_RESPONSE])
    assert result.success, result.execution_stderr
    assert len(stub.calls) == 4
    retry = stub.calls[3]["messages"][-1]["content"]
    assert "skill-allowed-tools:grasping-direct-ik" in retry
    assert "violating step: grasp_target:robot.get_observation" in retry
    assert "may only call:" in retry


def test_e2e_regeneration_gets_lean_feedback(gap_pipeline):
    c, run = gap_pipeline
    coord_bad = c.COORDINATOR_RESPONSE.replace(
        '        {"tool": "robot.open_gripper", "inputs": {}},\n', "")
    assert coord_bad != c.COORDINATOR_RESPONSE
    result, stub = run([coord_bad, c.PERCEIVE_SUBGRAPH_RESPONSE, c.GRASP_SUBGRAPH_RESPONSE,
                        c.COORDINATOR_RESPONSE, c.PERCEIVE_SUBGRAPH_RESPONSE,
                        c.GRASP_SUBGRAPH_RESPONSE])
    assert result.success, result.execution_stderr
    assert result.attempts == 2
    first, second = stub.calls[0]["system"], stub.calls[3]["system"]
    assert "Prior attempt feedback" not in first
    assert second.startswith("## Prior attempt feedback")
    assert "common/failure-runs-fail-safe" in second
    assert "counterexample path:" in second and "finish abort (failure)" in second
    assert "`recovery` list" in second
    # every agent of the regeneration sees it, not only the coordinator
    assert all("common/failure-runs-fail-safe" in call["system"] for call in stub.calls[3:])
