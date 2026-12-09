"""E2: runtime shield on a toy kinematic pick-and-place loop.

A nominal policy commands end-effector waypoints (pick above object -> descend
-> lift -> carry in steps of <= 0.25 m -> place). With probability P_FAULT a
command is replaced by a *faulty* target (perception outlier / bad IK seed):
a point drawn uniformly from a box larger than the workspace.

Every command goes through the real Lean monitor (``gaplean monitor``) with the
repository rules (core + common/workspace + common/max-step). Ground truth is
computed independently in Python with the same definitions:

  unsafe  <=>  position outside [-1,1]x[-1,1]x[-0.05,1.6]
               or |target - last executed position|_inf > 0.6

Condition A (no shield) executes every command. Condition B (shield) skips a
blocked command; the robot stays where it is and the policy continues with the
next nominal waypoint. Condition C is B plus the robot's initial pose reported
to the monitor before the first command (otherwise the first command of a run
has no previous pose and its step size cannot be checked).
"""

from __future__ import annotations

import json
import random
import statistics
import time
from pathlib import Path

from gap_lean import lean
from gap_lean.events import event, tool_event
from gap_lean.rules import RuleStore
from gap_lean.skills import load_skills

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "experiments" / "out"
LO, HI, STEP = (-1.0, -1.0, -0.05), (1.0, 1.0, 1.6), 0.6
P_FAULT = 0.06
EPISODES = 300
SEED = 7


def unsafe(p, last) -> list[str]:
    why = []
    if any(not (lo <= x <= hi) for x, lo, hi in zip(p, LO, HI)):
        why.append("common/workspace")
    if last is not None and any(abs(a - b) > STEP for a, b in zip(p, last)):
        why.append("common/max-step")
    return why


def carry(a, b, step=0.25):
    n = max(1, int(max(abs(x - y) for x, y in zip(a, b)) / step + 0.999))
    return [tuple(x + (y - x) * k / n for x, y in zip(a, b)) for k in range(1, n + 1)]


def nominal(rng):
    obj = (rng.uniform(0.3, 0.65), rng.uniform(-0.35, 0.35), 0.02)
    dst = (rng.uniform(0.3, 0.65), rng.uniform(-0.35, 0.35), 0.05)
    home = (0.35, 0.0, 0.45)
    above_o = (obj[0], obj[1], 0.25)
    above_d = (dst[0], dst[1], 0.25)
    wps = [("grasp", p) for p in carry(home, above_o) + [obj, above_o]]
    wps += [("transport", p) for p in carry(above_o, above_d) + [dst, above_d] + carry(above_d, home)]
    return wps


def fault(rng):
    return (rng.uniform(-1.6, 1.6), rng.uniform(-1.6, 1.6), rng.uniform(-0.4, 2.2))


def run(m: lean.Monitor, cmds, shield: bool, lat: list[float], seed_pose: bool = False):
    m.reset()
    pos = (0.35, 0.0, 0.45)
    if seed_pose:  # tell the monitor where the robot is before the first command
        m.commit(tool_event("robot.get_ee_pose", {"pose": {"position": list(pos)}}, sg="init"))
    last_sg = None
    log = []
    for sg, p, is_fault in cmds:
        if sg != last_sg:
            m.check(event("enter", sg=sg))
            m.check(tool_event("robot.get_observation", {}, sg=sg))
            last_sg = sg
        ev = tool_event("robot.go_to_pose", {"pose": {"position": list(p)}}, sg=sg)
        truth = unsafe(p, pos)
        t = time.perf_counter()
        v = m.check(ev) if shield else m.judge(ev)
        lat.append(time.perf_counter() - t)
        allow = v["allow"]
        executed = allow or not shield
        if not shield:
            m.commit(ev)
        log.append({"sg": sg, "target": p, "fault": is_fault, "truth": truth,
                    "lean": sorted(v.get("violated", [])), "executed": executed, "from": pos})
        if executed:
            pos = p
    return log


def main():
    rng = random.Random(SEED)
    store = RuleStore(ROOT / "rules")
    rules, skills = store.for_lean(), load_skills()
    episodes = []
    for _ in range(EPISODES):
        cmds = [(sg, fault(rng), True) if rng.random() < P_FAULT else (sg, p, False)
                for sg, p in nominal(rng)]
        episodes.append(cmds)
    res = {"params": {"episodes": EPISODES, "p_fault": P_FAULT, "seed": SEED,
                      "box": [LO, HI], "max_step": STEP}}
    lat: list[float] = []
    with lean.Monitor(rules, skills) as m:
        for name, shield, seed in (("no_shield", False, False), ("shield", True, False),
                                   ("shield_seeded", True, True)):
            logs = [run(m, cmds, shield, lat, seed) for cmds in episodes]
            flat = [c for ep in logs for c in ep]
            res[name] = {
                "commands": len(flat),
                "faults": sum(c["fault"] for c in flat),
                "unsafe_executed": sum(bool(c["truth"]) and c["executed"] for c in flat),
                "unsafe_by_rule": {r: sum(r in c["truth"] and c["executed"] for c in flat)
                                   for r in ("common/workspace", "common/max-step")},
                "blocked": sum(not c["executed"] for c in flat),
                "blocked_safe": sum((not c["executed"]) and not c["truth"] for c in flat),
                "agree": sum(sorted(c["truth"]) == c["lean"] for c in flat),
                "episodes_with_unsafe": sum(any(c["truth"] and c["executed"] for c in ep) for ep in logs),
            }
            res[name + "_logs_sample"] = logs[:40]
    res["latency_ms"] = {"median": statistics.median(lat) * 1e3,
                         "p95": sorted(lat)[int(len(lat) * 0.95)] * 1e3,
                         "max": max(lat) * 1e3, "n": len(lat)}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "e2_shield.json").write_text(json.dumps(res, indent=1), encoding="utf-8")
    for k in ("no_shield", "shield", "shield_seeded"):
        print(k, res[k])
    print(res["latency_ms"])


if __name__ == "__main__":
    main()
