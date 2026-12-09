"""Learning "don't do this" rules from failures — and unlearning them.

Adding (failure trace -> candidate rules -> Lean ``rules-check`` -> provisional):

  A  precondition   the failed call lacked a tool that, in every successful run,
                    preceded the same call within the same subgraph visit
                    G( tool N ∧ skill S → sinceEnter(tool U) )
  B  ordering       the failed call came right after a tool it never follows in success
                    G( ¬(tool N ∧ skill S ∧ prev(tool U)) )
  C  region         the failed call's commanded position (± margin)
                    G( tool N ∧ skill S → ¬poseIn(box) )          (runtime-enforced)
  D  forbid         the tool is never used by the skill in successful runs
                    G( skill S → ¬tool N )

Every candidate must pass Lean's ``rules-check``: it must reject the failure trace,
accept every known-success trace and keep every known-success graph verifiable
under the existing rules. Accepted candidates are stored as ``provisional``;
a human approves them (``RuleStore.approve``).

Removing: an active/provisional learned rule that a *successful* run violates
(observe-mode runs, or runs before the rule existed) is over-strong; rules that
keep rejecting generated graphs are flagged for review. Retirement is applied
by a human (``RuleStore.retire``).
"""

from __future__ import annotations

import hashlib
import json
from fractions import Fraction
from typing import Any

from . import lean
from .rules import RuleStore
from .traces import failure_index


def _rid(kind: str, payload: Any) -> str:
    h = hashlib.sha1(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:8]
    return f"learned-{kind}-{h}"


def _visit_prefix(events: list[dict], i: int) -> list[dict]:
    """Events of the current subgraph visit strictly before position i."""
    out: list[dict] = []
    for j in range(i - 1, -1, -1):
        if events[j]["kind"] == "enter":
            break
        out.append(events[j])
    return list(reversed(out))


def _tools(evs: list[dict]) -> set[str]:
    return {e["name"] for e in evs if e["kind"] == "tool"}


def propose_candidates(failure: dict, successes: list[dict], *,
                       margin: float = 0.02) -> list[dict[str, Any]]:
    evs = failure["events"]
    k = failure_index(failure)
    e = evs[k]
    if e["kind"] != "tool":
        return []
    name, skill = e["name"], e.get("skill", "")
    ctx = {"tool": name, "skill": skill}
    guard = [{"tool": name}, {"skill": skill}] if skill else [{"tool": name}]
    cands: list[dict[str, Any]] = []

    # occurrences of the same call in successful runs
    occ: list[set[str]] = []
    prev_in_success: set[str] = set()
    used_by_skill = False
    for t in successes:
        tev = t["events"]
        for i, x in enumerate(tev):
            if x["kind"] == "tool" and x.get("skill", "") == skill and x["name"] == name:
                used_by_skill = True
                vp = _visit_prefix(tev, i)
                occ.append(_tools(vp))
                if vp and vp[-1]["kind"] == "tool":
                    prev_in_success.add(vp[-1]["name"])

    seen = _tools(_visit_prefix(evs, k))
    # A: missing precondition
    if occ:
        required = set.intersection(*occ)
        for u in sorted(required - seen):
            f = {"implies": [{"and": guard}, {"sinceEnter": {"tool": u}}]}
            cands.append({"id": _rid("pre", [ctx, u]), "kind": "precondition", "formula": f,
                          "description": f"in skill {skill!r}, {name} requires {u} earlier in the same subgraph visit"})
    # B: forbidden ordering
    vp = _visit_prefix(evs, k)
    if vp and vp[-1]["kind"] == "tool" and vp[-1]["name"] not in prev_in_success:
        u = vp[-1]["name"]
        f = {"not": {"and": guard + [{"prev": {"tool": u}}]}}
        cands.append({"id": _rid("order", [ctx, u]), "kind": "ordering", "formula": f,
                      "description": f"in skill {skill!r}, {name} must not immediately follow {u}"})
    # C: forbidden region around the failing commanded position
    if e.get("pose"):
        p = [Fraction(x) for x in e["pose"]]
        m = Fraction(*float(margin).as_integer_ratio())
        box = {"lo": [str(c - m) for c in p], "hi": [str(c + m) for c in p]}
        f = {"implies": [{"and": guard}, {"not": {"poseIn": box}}]}
        cands.append({"id": _rid("region", [ctx, box]), "kind": "region", "formula": f,
                      "description": f"in skill {skill!r}, {name} must not target the region around "
                                     f"{[float(c) for c in p]} (±{margin} m)"})
    # D: forbid the tool in this skill altogether
    if not used_by_skill and skill:
        f = {"implies": [{"skill": skill}, {"not": {"tool": name}}]}
        cands.append({"id": _rid("forbid", ctx), "kind": "forbid", "formula": f,
                      "description": f"skill {skill!r} must not call {name}"})
    return cands


def mine(failure: dict, *, successes: list[dict], success_graphs: list[dict],
         store: RuleStore, skills: list[dict], margin: float = 0.02,
         propose: bool = False) -> list[dict[str, Any]]:
    """Generate candidates, filter them with Lean, optionally store accepted ones."""
    existing = store.for_lean(include_provisional=False)
    known = {r["id"] for r in store.all()}
    results = []
    for c in propose_candidates(failure, successes, margin=margin):
        rule = {"id": c["id"], "description": c["description"], "status": "active", "formula": c["formula"]}
        report = lean.rules_check(
            rules=existing, candidate=rule, skills=skills,
            successGraphs=success_graphs,
            successTraces=[{"events": t["events"]} for t in successes],
            failureTraces=[{"events": failure["events"]}],
        )
        res = {"candidate": c, "report": report, "stored": False}
        if propose and report["verdict"] == "accept" and c["id"] not in known:
            store.propose(
                {"id": c["id"], "description": c["description"], "formula": c["formula"], "kind": c["kind"]},
                provenance={"failureTrace": failure.get("id", ""), "graph": failure.get("graph", ""),
                            "blamedEvent": failure["events"][failure_index(failure)],
                            "successTraces": len(successes), "successGraphs": len(success_graphs)},
                lean_report={k: report[k] for k in ("verdict", "staticScope", "reasons")},
            )
            known.add(c["id"])
            res["stored"] = True
        results.append(res)
    return results


def suggest_retirements(store: RuleStore, successes: list[dict], skills: list[dict], *,
                        rejection_threshold: int = 5) -> list[dict[str, Any]]:
    """Learned rules contradicted by successful runs, or that keep rejecting graphs."""
    learned = [r for r in store.all() if r["status"] in ("active", "provisional") and
               "learned" in r.get("_file", "")]
    if not learned:
        return []
    lean_rules = [store.expand(r) | {"status": "active"} for r in learned]
    out = lean.eval_traces(lean_rules, [], [{"id": t.get("id", str(i)), "events": t["events"]}
                                            for i, t in enumerate(successes)])
    evidence: dict[str, list[dict]] = {}
    for t in out["traces"]:
        for v in t["violations"]:
            evidence.setdefault(v["rule"], []).append({"trace": t["id"], "index": v["index"]})
    suggestions = []
    for r in learned:
        ev = evidence.get(r["id"], [])
        rej = store.rejections(r["id"])
        if ev:
            suggestions.append({"id": r["id"], "reason": "violated by successful runs", "evidence": ev})
        elif rej >= rejection_threshold:
            suggestions.append({"id": r["id"], "reason": f"rejected {rej} generated graphs; review whether it is over-strong",
                                "evidence": []})
    return suggestions
