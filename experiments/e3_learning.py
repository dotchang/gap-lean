"""E3: learning "don't do this" rules from failures, and retiring them (toy pick task).

World: objects appear at one of 6 bin locations (±5 mm noise). The graph's grasp
subgraph descends straight down (primary approach); if that command is blocked
by the shield it takes its retry branch, a side approach from 6 cm, side grasp at 4 cm (fallback,
slower: 14 s vs 10 s cycle time). Hidden from the policy:

  * a fixture next to bin 4 makes the primary descent there collide (episodes 0-69);
  * from episode 30 a second fixture appears next to bin 1;
  * at episode 70 the operator removes the bin-4 fixture and records 3 tele-op
    demonstrations of the primary descent at bin 4 (successful traces).

Conditions (same object sequence, same noise):

  baseline   no learned rules (core + site rules only)
  learning_window  as learning, but rules-check and retirement only see successes
             of the last WINDOW episodes (non-stationary world: old successes may
             predate a hazard)
  learning   after each collision: gap_lean.miner.mine (Lean rules-check) ->
             provisional -> approved (operator approval is simulated as immediate);
             after the tele-op demos: suggest_retirements -> retire (simulated operator)

All shield decisions use the real Lean monitor with the current rule store.
"""

from __future__ import annotations

import json
import random
import shutil
import tempfile
import time
from pathlib import Path

from gap_lean import lean
from gap_lean.events import event, tool_event
from gap_lean.export import export_workflow
from gap_lean.miner import mine, suggest_retirements
from gap_lean.rules import RuleStore

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "experiments" / "out"
SKILL = "toy-grasping"
BINS = [(0.35, -0.25), (0.35, 0.0), (0.35, 0.25), (0.55, -0.25), (0.55, 0.0), (0.55, 0.25)]
N, SEED = 100, 3
FIXTURE_1_FROM, FIXTURE_4_UNTIL = 30, 70


def hazard(ep: int, b: int) -> bool:
    return (b == 4 and ep < FIXTURE_4_UNTIL) or (b == 1 and ep >= FIXTURE_1_FROM)


def T(name, pos=None):
    return tool_event(name, {"pose": {"position": list(pos)}} if pos else {}, sg="grasp", skill=SKILL)


def graph() -> dict:
    nodes = {"observe": {"type": "tool", "tool": "robot.get_observation"},
             "open": {"type": "tool", "tool": "robot.open_gripper"},
             "above": {"type": "tool", "tool": "robot.go_to_pose"},
             "descend": {"type": "tool", "tool": "robot.go_to_pose"},
             "close": {"type": "tool", "tool": "robot.close_gripper"},
             "lift": {"type": "tool", "tool": "robot.go_to_pose"},
             "grasped": {"type": "noop"}}
    chain = list(nodes)
    return {"version": 3, "meta": {"name": "toy-pick"},
            "nodes": {"grasp": {"type": "subgraph", "ref": "grasp_sg"},
                      "done": {"type": "end", "status": "success"},
                      "abort": {"type": "end", "status": "failure",
                                "recovery": [{"tool": "robot.open_gripper", "inputs": {}}]}},
            "edges": [["START", "grasp"]],
            "conditional_edges": {"grasp": {"router_field": "exit",
                                            "mapping": {"grasped": "done", "failed": "abort"}}},
            "subgraphs": {"grasp_sg": {"skill": SKILL, "inputs": {}, "outputs": {}, "nodes": nodes,
                                       "edges": [["START", chain[0]]] + list(map(list, zip(chain, chain[1:])))
                                       + [["grasped", "END"]],
                                       "conditional_edges": {},
                                       "exit": {"router_field": None, "success_values": ["grasped"]},
                                       "on_error": "failed"}}}


def episode(m: lean.Monitor, ep: int, b: int, noise, primary_only=False):
    """Run one episode through the monitor; returns (outcome, trace, info)."""
    x, y = BINS[b][0] + noise[0], BINS[b][1] + noise[1]
    m.reset()
    evs = []

    def do(ev):
        v = m.check(ev)
        if v["allow"]:
            evs.append(ev)
        return v

    do(event("enter", sg="grasp", skill=SKILL))
    for ev in (T("robot.get_observation"), T("robot.open_gripper"), T("robot.go_to_pose", (x, y, 0.20))):
        do(ev)
    route, fail_idx = "primary", None
    v = do(T("robot.go_to_pose", (x, y, 0.02)))
    blocked_by = v.get("violated", [])
    if not v["allow"]:
        if primary_only:
            raise RuntimeError("primary blocked in demo")
        route = "fallback"
        do(T("robot.go_to_pose", (x, y - 0.06, 0.20)))
        do(T("robot.go_to_pose", (x, y - 0.06, 0.02)))
        do(T("robot.go_to_pose", (x, y - 0.04, 0.02)))   # side grasp
    elif hazard(ep, b):
        fail_idx = len(evs) - 1
    if fail_idx is not None:
        evs += [event("exit", sg="grasp", skill=SKILL, label="failed"),
                tool_event("robot.open_gripper", {}),
                event("finish", name="abort", label="failure")]
        tr = {"id": f"ep{ep}", "graph": "toy-pick", "outcome": "failure", "events": evs,
              "failure": {"index": fail_idx, "reason": f"collision with fixture at bin {b}"}}
        return "collision", tr, {"route": route, "blocked_by": blocked_by}
    for ev in (T("robot.close_gripper"), T("robot.go_to_pose", (x, y, 0.20))):
        do(ev)
    evs += [event("exit", sg="grasp", skill=SKILL, label="grasped"),
            event("finish", name="done", label="success")]
    tr = {"id": f"ep{ep}", "graph": "toy-pick", "outcome": "success", "events": evs}
    return ("success_" + route), tr, {"route": route, "blocked_by": blocked_by}


WINDOW = 20


def run(condition: str, plan, store: RuleStore, wf_graph: dict):
    learn = condition.startswith("learning")
    window = condition == "learning_window"
    successes: list[dict] = []
    rows, events_log = [], []
    m = lean.Monitor(store.for_lean(), [])
    try:
        for ep, (b, noise) in enumerate(plan):
            if learn and ep == FIXTURE_4_UNTIL:
                demos = []
                for k in range(3):  # tele-op demos: primary descent at bin 4, shield in observe mode
                    x, y = BINS[4]
                    demos.append({"id": f"demo{k}", "outcome": "success", "events": [
                        event("enter", sg="grasp", skill=SKILL), T("robot.get_observation"),
                        T("robot.open_gripper"), T("robot.go_to_pose", (x, y, 0.20)),
                        T("robot.go_to_pose", (x + 0.002 * k, y, 0.02)), T("robot.close_gripper"),
                        event("exit", sg="grasp", skill=SKILL, label="grasped"),
                        event("finish", name="done", label="success")]})
                t = time.perf_counter()
                recent = ([t for t in successes if int(t["id"][2:]) >= ep - WINDOW]
                          if window else successes)
                sugg = suggest_retirements(store, recent + demos, [])
                dt = time.perf_counter() - t
                for s in sugg:
                    store.retire(s["id"], by="operator (simulated)", reason=s["reason"],
                                 evidence=s["evidence"])
                    events_log.append({"episode": ep, "kind": "retired", "rule": s["id"],
                                       "reason": s["reason"], "evidence": len(s["evidence"]),
                                       "seconds": dt,
                                       "description": store.get(s["id"])["description"]})
                if sugg:
                    m.close()
                    m = lean.Monitor(store.for_lean(), [])
            outcome, tr, info = episode(m, ep, b, noise)
            rows.append({"episode": ep, "bin": b, "outcome": outcome, **info,
                         "cycle_s": {"collision": None, "success_primary": 10, "success_fallback": 14}[outcome]})
            if outcome.startswith("success"):
                successes.append(tr)
            elif learn:
                t = time.perf_counter()
                known = ([t for t in successes if int(t["id"][2:]) >= ep - WINDOW]
                         if window else successes)
                res = mine(tr, successes=known, success_graphs=[wf_graph], store=store,
                           skills=[], propose=True, margin=0.02)
                dt = time.perf_counter() - t
                for r in res:
                    c = r["candidate"]
                    events_log.append({"episode": ep, "kind": "candidate", "rule": c["id"],
                                       "candidateKind": c["kind"], "verdict": r["report"]["verdict"],
                                       "reasons": r["report"].get("reasons", []), "seconds": dt,
                                       "description": c["description"]})
                    if r["stored"]:
                        store.approve(c["id"], by="operator (simulated)")
                        events_log.append({"episode": ep, "kind": "approved", "rule": c["id"]})
                m.close()
                m = lean.Monitor(store.for_lean(), [])
    finally:
        m.close()
    return rows, events_log


def main():
    rng = random.Random(SEED)
    plan = [(rng.randrange(6), (rng.uniform(-0.005, 0.005), rng.uniform(-0.005, 0.005)))
            for _ in range(N)]
    out = {"params": {"episodes": N, "seed": SEED, "bins": BINS,
                      "fixture_bin1_from": FIXTURE_1_FROM, "fixture_bin4_until": FIXTURE_4_UNTIL}}
    with tempfile.TemporaryDirectory() as td:
        wfdir = Path(td) / "toy"
        wfdir.mkdir()
        (wfdir / "workflow.json").write_text(json.dumps(graph()))
        wf_graph = export_workflow(wfdir, [])[0]
        for cond in ("baseline", "learning", "learning_window"):
            root = Path(td) / cond
            shutil.copytree(ROOT / "rules" / "core", root / "core")
            (root / "learned").mkdir()
            store = RuleStore(root)
            rows, log = run(cond, plan, store, wf_graph)
            out[cond] = {"rows": rows, "events": log,
                         "rules": [{k: v for k, v in r.items() if k != "_file"}
                                   for r in store.all() if r["status"] != "core"
                                   and "learned" in r.get("_file", "")]}
            cnt = {k: sum(r["outcome"] == k for r in rows)
                   for k in ("collision", "success_primary", "success_fallback")}
            out[cond]["counts"] = cnt
            print(cond, cnt)
            for e in log:
                print("  ", {k: e[k] for k in e if k in ("episode", "kind", "rule", "candidateKind", "verdict", "reason")})
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "e3_learning.json").write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
