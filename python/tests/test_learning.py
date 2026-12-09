"""Learning 'don't do this' rules from failures, approving them, and retiring them."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from gap_lean import lean
from gap_lean.events import event, tool_event
from gap_lean.export import export_workflow
from gap_lean.miner import mine, suggest_retirements
from gap_lean.validator import check_workflow

SKILL = "stub-grasping"


def T(name, pose=None):
    kw = {"pose": {"position": pose}} if pose else {}
    return tool_event(name, kw, sg="grasp", skill=SKILL)


def run(*tools, ok=True, tid=""):
    evs = [event("enter", sg="grasp", skill=SKILL), *tools,
           event("exit", sg="grasp", skill=SKILL, label="grasped" if ok else "failed"),
           event("finish", name="done" if ok else "abort", label="success" if ok else "failure")]
    return {"id": tid, "graph": "e2e", "outcome": "success" if ok else "failure", "events": evs}


SUCCESSES = [
    run(T("robot.get_observation"), T("robot.open_gripper"), T("robot.go_to_pose", [0.4, 0.0, 0.3]),
        T("robot.close_gripper"), tid="s1"),
    run(T("robot.get_observation"), T("robot.open_gripper"), T("robot.go_to_pose", [0.35, 0.05, 0.28]),
        T("robot.close_gripper"), tid="s2"),
]


def graph_raw(with_open: bool = True) -> dict:
    nodes = {"observe": {"type": "tool", "tool": "robot.get_observation"},
             "open": {"type": "tool", "tool": "robot.open_gripper"},
             "approach": {"type": "tool", "tool": "robot.go_to_pose"},
             "close": {"type": "tool", "tool": "robot.close_gripper"},
             "grasped": {"type": "noop"}}
    chain = ["observe", "open", "approach", "close", "grasped"]
    if not with_open:
        del nodes["open"]
        chain.remove("open")
    edges = [["START", chain[0]]] + [[a, b] for a, b in zip(chain, chain[1:])] + [["grasped", "END"]]
    return {"version": 3, "meta": {"name": "learn" + ("" if with_open else "-no-open")},
            "nodes": {"grasp": {"type": "subgraph", "ref": "grasp_sg"},
                      "done": {"type": "end", "status": "success"},
                      "abort": {"type": "end", "status": "failure",
                                "recovery": [{"tool": "robot.open_gripper", "inputs": {}}]}},
            "edges": [["START", "grasp"]],
            "conditional_edges": {"grasp": {"router_field": "exit",
                                            "mapping": {"grasped": "done", "failed": "abort"}}},
            "subgraphs": {"grasp_sg": {"skill": SKILL, "inputs": {}, "outputs": {}, "nodes": nodes,
                                       "edges": edges, "conditional_edges": {},
                                       "exit": {"router_field": None, "success_values": ["grasped"]},
                                       "on_error": "failed"}}}


def write(tmp_path: Path, raw: dict) -> Path:
    d = tmp_path / raw["meta"]["name"]
    d.mkdir()
    (d / "workflow.json").write_text(json.dumps(raw))
    return d


def test_precondition_rule_lifecycle(tmp_path, store, skills):
    good = write(tmp_path, graph_raw(True))
    bad = write(tmp_path, graph_raw(False))
    good_graph = export_workflow(good, skills)[0]

    # failure: closed the gripper without opening it in this visit
    failure = run(T("robot.get_observation"), T("robot.go_to_pose", [0.4, 0.0, 0.3]),
                  T("robot.close_gripper"), ok=False, tid="f1")
    failure["failure"] = {"index": 3, "reason": "object pushed away: gripper was closed"}

    res = mine(failure, successes=SUCCESSES, success_graphs=[good_graph], store=store,
               skills=skills, propose=True)
    accepted = [r for r in res if r["report"]["verdict"] == "accept"]
    assert [r["candidate"]["kind"] for r in accepted] == ["precondition"]
    rid = accepted[0]["candidate"]["id"]
    assert store.get(rid)["status"] == "provisional"
    assert accepted[0]["report"]["staticScope"] == "sound"

    # provisional: warns but does not reject
    r, _ = check_workflow(bad, store=store)
    assert r["ok"] and any(x["id"] == rid and x["status"] == "violated" for x in r["rules"])

    # approved: the graph without `open` is now rejected statically; the good graph still passes
    store.approve(rid, by="operator")
    r, _ = check_workflow(bad, store=store)
    assert not r["ok"]
    assert check_workflow(good, store=store)[0]["ok"]

    # a later *successful* run closes without opening (gripper already open): over-strong rule
    legit = run(T("robot.get_observation"), T("robot.go_to_pose", [0.4, 0.0, 0.3]),
                T("robot.close_gripper"), tid="s3")
    sugg = suggest_retirements(store, SUCCESSES + [legit], skills)
    assert [s["id"] for s in sugg] == [rid] and sugg[0]["evidence"][0]["trace"] == "s3"
    store.retire(rid, by="operator", reason=sugg[0]["reason"], evidence=sugg[0]["evidence"])
    assert check_workflow(bad, store=store)[0]["ok"]
    assert [h["event"] for h in store.get(rid)["history"]] == ["proposed", "approved", "retired"]


def test_region_rule_from_collision(tmp_path, store, skills):
    good_graph = export_workflow(write(tmp_path, graph_raw(True)), skills)[0]
    failure = run(T("robot.get_observation"), T("robot.open_gripper"),
                  T("robot.go_to_pose", [0.5, 0.1, 0.02]), ok=False, tid="f2")
    failure["failure"] = {"index": 3, "reason": "collision with table edge"}
    res = mine(failure, successes=SUCCESSES, success_graphs=[good_graph], store=store,
               skills=skills, propose=True, margin=0.02)
    accepted = [r for r in res if r["report"]["verdict"] == "accept"]
    assert [r["candidate"]["kind"] for r in accepted] == ["region"]
    rid = accepted[0]["candidate"]["id"]
    assert accepted[0]["report"]["staticScope"] == "partial-runtime-enforced"
    store.approve(rid, by="operator")

    with lean.Monitor(store.for_lean(), skills) as m:
        m.check(event("enter", sg="grasp", skill=SKILL))
        v = m.check(T("robot.go_to_pose", [0.4, 0.0, 0.3]))
        assert v["violated"] == ["common/sense-before-motion"]   # core rule: observe first
        assert m.check(T("robot.get_observation"))["allow"]
        assert m.check(T("robot.go_to_pose", [0.4, 0.0, 0.3]))["allow"]
        v = m.check(T("robot.go_to_pose", [0.51, 0.09, 0.03]))
        assert not v["allow"] and v["violated"] == [rid]


def test_candidate_rejecting_success_is_refused(tmp_path, store, skills):
    """A failure that looks exactly like a success cannot produce an accepted rule."""
    failure = dict(SUCCESSES[0], id="f3", outcome="failure")
    failure["failure"] = {"index": 4}
    res = mine(failure, successes=SUCCESSES, success_graphs=[], store=store, skills=skills, propose=True)
    assert all(r["report"]["verdict"] == "reject" for r in res)
    assert all(not r["stored"] for r in res)


def test_core_rules_cannot_be_retired(store):
    with pytest.raises(PermissionError):
        store.retire("common/failure-runs-fail-safe", by="x", reason="y")
