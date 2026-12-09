"""Runtime monitor / shield, including end-to-end runs on GaP's real WorkflowExecutor."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from hypothesis import given, settings, strategies as st

from gap_lean import lean, reference
from gap_lean.events import event, tool_event

WS = {"id": "ws", "formula": {"implies": [{"hasPose": True},
      {"poseIn": {"lo": [-1, -1, 0], "hi": [1, 1, 1.5]}}]}}
STEP = {"id": "step", "formula": {"stepWithin": "1/2"}}
PLAN = {"id": "plan", "formula": {"implies": [{"tool": "robot.execute_trajectory"},
        {"sinceEnter": {"toolPrefix": "curobo."}}]}}


def go(x, y, z, sg="grasp"):
    return tool_event("robot.go_to_pose", {"pose": {"position": [x, y, z], "rotation": [1, 0, 0, 0]}}, sg=sg)


def test_monitor_geometry_and_temporal():
    with lean.Monitor([WS, STEP, PLAN], []) as m:
        assert m.check(event("enter", sg="grasp"))["allow"]
        assert m.check(go(0.2, 0.0, 1.2))["allow"]
        v = m.check(go(0.2, 0.0, 1.6))                      # outside the box (0.4 m step is fine)
        assert not v["allow"] and v["violated"] == ["ws"]
        v = m.check(go(0.9, 0.0, 0.5))                      # 0.7 m jump from last *executed* pose
        assert not v["allow"] and v["violated"] == ["step"]
        assert m.check(go(0.6, 0.0, 0.9))["allow"]           # 0.4 / 0.3 m: fine
        v = m.check(tool_event("robot.execute_trajectory", {}, sg="grasp"))
        assert not v["allow"] and v["violated"] == ["plan"]  # not planned in this visit
        assert m.check(tool_event("curobo.plan_to_grasp_poses", {}, sg="grasp"))["allow"]
        assert m.check(tool_event("robot.execute_trajectory", {}, sg="grasp"))["allow"]
        assert m.check(event("enter", sg="transport"))["allow"]
        v = m.check(tool_event("robot.execute_trajectory", {}, sg="transport"))
        assert not v["allow"]                                # plan does not carry over visits


def test_provisional_rules_only_warn():
    prov = {"id": "p", "status": "provisional", "formula": {"not": {"tool": "robot.go_home"}}}
    with lean.Monitor([prov], []) as m:
        v = m.check(tool_event("robot.go_home", {}))
        assert v["allow"] and v["warnings"] == ["p"]


def test_exact_float_boundary():
    """1.5 is in the box, the next float above 1.5 is not (exact rational comparison)."""
    import math
    with lean.Monitor([WS], []) as m:
        assert m.check(go(0, 0, 1.5))["allow"]
        assert not m.check(go(0, 0, math.nextafter(1.5, 2)))["allow"]


# --- differential test: Lean monitor vs. independent Python semantics -------------

TOOLS = ["robot.open_gripper", "robot.close_gripper", "curobo.plan", "robot.go_to_pose"]
ev_st = st.one_of(
    st.builds(lambda s: event("enter", sg=s), st.sampled_from(["a", "b"])),
    st.builds(lambda t, s, p: tool_event(t, {"pose": {"position": p}} if p else {}, sg=s),
              st.sampled_from(TOOLS), st.sampled_from(["a", "b"]),
              st.one_of(st.none(), st.lists(st.sampled_from([-1.0, 0.0, 0.25, 0.5, 1.0, 2.0]), min_size=3, max_size=3))),
    st.builds(lambda l: event("exit", sg="a", label=l), st.sampled_from(["ok", "failed"])),
    st.builds(lambda l: event("finish", name="end", label=l), st.sampled_from(["success", "failure"])),
)
atom_st = st.one_of(
    st.builds(lambda t: {"tool": t}, st.sampled_from(TOOLS)),
    st.builds(lambda k: {"kind": k}, st.sampled_from(["enter", "tool", "exit", "finish"])),
    st.just({"toolPrefix": "robot."}), st.just({"sg": "a"}), st.just({"label": "failure"}),
    st.just({"hasPose": True}), st.just({"poseIn": {"lo": [0, 0, 0], "hi": [1, 1, 1]}}),
    st.just({"stepWithin": "1/2"}),
)
formula_st = st.recursive(atom_st, lambda f: st.one_of(
    st.builds(lambda a: {"not": a}, f), st.builds(lambda a, b: {"and": [a, b]}, f, f),
    st.builds(lambda a, b: {"or": [a, b]}, f, f), st.builds(lambda a, b: {"implies": [a, b]}, f, f),
    st.builds(lambda a: {"prev": a}, f), st.builds(lambda a, b: {"since": [a, b]}, f, f),
    st.builds(lambda a: {"once": a}, f), st.builds(lambda a: {"hist": a}, f),
    st.builds(lambda a: {"sinceEnter": a}, f)), max_leaves=6)


@settings(max_examples=60, deadline=None)
@given(formula_st, st.lists(st.lists(ev_st, max_size=8), min_size=1, max_size=10))
def test_lean_matches_reference(f, trs):
    out = lean.eval_traces([{"id": "f", "formula": f}], [],
                           [{"id": str(i), "events": t} for i, t in enumerate(trs)])
    for t, res in zip(trs, out["traces"]):
        got = res["violations"][0]["index"] if res["violations"] else None
        assert got == reference.first_violation(f, t), (f, t)


# --- end-to-end on GaP's WorkflowExecutor ------------------------------------------

gap_exec = pytest.importorskip("gap.runtime.executor")
from gap_core.errors import GraphValidationError, PipelineError  # noqa: E402
from gap_core.tools import ToolRegistry  # noqa: E402

from gap_lean.shield import Shield  # noqa: E402


def _wf(target_z: float) -> dict:
    return {
        "version": 3, "meta": {"name": "e2e"},
        "nodes": {
            "grasp": {"type": "subgraph", "ref": "grasp_sg"},
            "done": {"type": "end", "status": "success"},
            "abort": {"type": "end", "status": "failure",
                      "recovery": [{"tool": "robot.open_gripper", "inputs": {}}]},
        },
        "edges": [["START", "grasp"]],
        "conditional_edges": {"grasp": {"router_field": "exit",
                                        "mapping": {"grasped": "done", "failed": "abort"}}},
        "subgraphs": {"grasp_sg": {
            "skill": "stub-grasping", "inputs": {}, "outputs": {},
            "nodes": {
                "observe": {"type": "tool", "tool": "robot.get_observation", "inputs": {}},
                "open": {"type": "tool", "tool": "robot.open_gripper", "inputs": {}},
                "approach": {"type": "tool", "tool": "robot.go_to_pose", "inputs": {
                    "pose": {"position": [0.4, 0.0, target_z], "rotation": [1, 0, 0, 0]}}},
                "close": {"type": "tool", "tool": "robot.close_gripper", "inputs": {}},
                "grasped": {"type": "noop"},
            },
            "edges": [["START", "observe"], ["observe", "open"], ["open", "approach"],
                      ["approach", "close"], ["close", "grasped"], ["grasped", "END"]],
            "conditional_edges": {},
            "exit": {"router_field": None, "success_values": ["grasped"]},
            "on_error": "failed",
        }},
    }


def _run(tmp_path: Path, raw: dict, rules: list[dict], monkeypatch) -> tuple[Shield, list[str], str]:
    monkeypatch.delenv("GAP_LEAN_RULES", raising=False)
    (tmp_path / "workflow.json").write_text(json.dumps(raw))
    called: list[str] = []
    reg = ToolRegistry()
    for name in ["robot.get_observation", "robot.open_gripper", "robot.go_to_pose", "robot.close_gripper"]:
        reg.register_callable(name, (lambda n: lambda **kw: called.append(n) or {"ok": True})(name), summary=name)
    ex = gap_exec.WorkflowExecutor(tmp_path, tool_registry=reg)
    shield = Shield(raw, rules, []).attach(ex)
    try:
        try:
            ex.execute()
        except PipelineError:
            pass
    finally:
        shield.detach()
    return shield, called, ex.exit_status


def test_e2e_allowed_run(tmp_path, monkeypatch):
    shield, called, status = _run(tmp_path, _wf(0.3), [WS], monkeypatch)
    assert status == "success"
    assert called == ["robot.get_observation", "robot.open_gripper", "robot.go_to_pose", "robot.close_gripper"]
    kinds = [e["kind"] for e in shield.trace()["events"]]
    assert kinds == ["enter", "tool", "tool", "tool", "tool", "exit", "finish"]


def test_e2e_shield_blocks_and_routes_to_recovery(tmp_path, monkeypatch):
    shield, called, status = _run(tmp_path, _wf(2.0), [WS], monkeypatch)   # z = 2.0 m: outside
    assert status == "failure"
    assert "robot.go_to_pose" not in called            # the unsafe command never reached the robot
    assert called[-1] == "robot.open_gripper"          # failure end recovery ran
    tr = shield.trace()
    assert tr["blocked"][0]["event"]["name"] == "robot.go_to_pose"
    assert tr["blocked"][0]["violated"] == ["ws"]
    assert [e["label"] for e in tr["events"] if e["kind"] == "exit"] == ["failed"]


def test_e2e_validator_hook(tmp_path, monkeypatch, lean_on):
    raw = _wf(0.3)
    del raw["conditional_edges"]["grasp"]["mapping"]["failed"]
    (tmp_path / "workflow.json").write_text(json.dumps(raw))
    reg = ToolRegistry()
    ex = gap_exec.WorkflowExecutor(tmp_path, tool_registry=reg)
    with pytest.raises(GraphValidationError, match="LN2"):
        ex.execute()
