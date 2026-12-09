"""Lean verdicts -> GaP ``ValidationIssue`` (hooked into ``gap.runtime.validate``).

Issue codes (prefix of the message):

  LN1 error    enforced rule violated (with counterexample path)
  LN2 error    exit label without a route (runtime PipelineError otherwise)
  LN3 error    liveness: some reachable state cannot reach an end node
  LN4 warning  state space too large; rule not proved
  LN5 warning  provisional (learned, unapproved) rule would reject this graph
  LN6 warning  routing for an undeclared exit label (dead edge)
  LN7 warning  script tool calls not statically bounded
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from . import lean
from .export import export_workflow
from .rules import RuleStore
from .skills import load_skills, skills_from_registry

try:  # use GaP's own class when available
    from gap_core.errors import ValidationIssue  # type: ignore
except ImportError:  # pragma: no cover - standalone mode
    @dataclass
    class ValidationIssue:  # type: ignore[no-redef]
        severity: str
        node_id: str
        field: str | None
        message: str

        def __str__(self) -> str:
            loc = f"{self.node_id}.{self.field}" if self.field else self.node_id
            return f"[{self.severity}] {loc}: {self.message}"


def format_event(e: dict[str, Any]) -> str:
    k = e["kind"]
    if k == "enter":
        return f"enter {e.get('sg')}"
    if k == "exit":
        return f"exit {e.get('sg')} --{e.get('label')}-->"
    if k == "finish":
        return f"finish {e.get('name')} ({e.get('label')})"
    loc = f"{e.get('sg')}:" if e.get("sg") else "recovery:"
    pose = f" @ {e['pose']}" if "pose" in e else ""
    q = e.get("qty") or {}
    items = q.items() if isinstance(q, dict) else (tuple(x) for x in q)
    qty = "".join(f" {k}={_dec(v)}" for k, v in items)
    return f"{loc}{e.get('name')}{pose}{qty}"


def _dec(v: Any) -> str:
    """'5404319552844595/4503599627370496' -> '1.2' (display only)."""
    try:
        n, _, d = str(v).partition("/")
        return f"{int(n) / int(d or 1):.6g}"
    except ValueError:
        return str(v)


def format_path(events: list[dict[str, Any]], limit: int = 12) -> str:
    evs = events if len(events) <= limit else events[-limit:]
    prefix = "... -> " if len(events) > limit else ""
    return prefix + " -> ".join(format_event(e) for e in evs)


def check_workflow(
    wf: Any,
    *,
    store: RuleStore | None = None,
    skills: list[dict[str, Any]] | None = None,
    max_states: int = 100_000,
) -> tuple[dict[str, Any], list[dict[str, str]]]:
    """Run Lean on a workflow; returns (raw Lean report, export notes)."""
    store = store or RuleStore()
    skills = skills if skills is not None else load_skills()
    graph, notes = export_workflow(wf, skills)
    report = lean.check(graph, store.for_lean(), skills, max_states=max_states)
    return report, notes


def issues_from_report(report: dict[str, Any], notes: list[dict[str, str]],
                       store: RuleStore | None = None) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    for r in report["rules"]:
        status = r["status"]
        if status in ("proved", "runtime-only"):
            continue
        cex = r.get("counterexample") or []
        node = (cex[-1].get("sg") if cex else None) or "<workflow>"
        if status == "violated":
            msg = f"rule {r['id']} violated on path: {format_path(cex)}"
            if r["enforced"]:
                issues.append(ValidationIssue("error", node, None, f"[LN1] {msg}"))
                if store is not None and r["ruleStatus"] == "active":
                    store.record_rejection(r["id"])
            else:
                issues.append(ValidationIssue("warning", node, None, f"[LN5] provisional {msg}"))
        elif status == "tooLarge":
            issues.append(ValidationIssue("warning", "<workflow>", None,
                f"[LN4] rule {r['id']} not proved: state space exceeded ({r['explored']} states)"))
        else:
            issues.append(ValidationIssue("error", "<workflow>", None,
                f"[LN1] rule {r['id']}: certificate check failed ({status})"))
    for sg, label in report["missingRoutes"]:
        issues.append(ValidationIssue("error", sg, "exit",
            f"[LN2] exit label {label!r} has no route in the top-level conditional_edges"))
    for sg, label in report["deadRoutes"]:
        issues.append(ValidationIssue("warning", sg, "exit",
            f"[LN6] route for {label!r}, which is neither a success value nor on_error"))
    live = report["liveness"]
    if live["status"] != "proved":
        stuck = ", ".join(live.get("stuck", [])[:8])
        issues.append(ValidationIssue("error", "<workflow>", None,
            f"[LN3] liveness ({live['status']}): states that cannot reach an end node: {stuck}"))
    for n in notes:
        issues.append(ValidationIssue("warning", n["node"], None, f"[LN7] {n['message']}"))
    return issues


def merged_skills(skill_registry: Any | None, names: list[str]) -> list[dict[str, Any]]:
    """SKILL.md skills, overridden/extended by GaP's live registry when given."""
    skills = load_skills()
    if skill_registry is None:
        return skills
    reg = {s["name"]: s for s in skills_from_registry(skill_registry, names)}
    return [reg.get(s["name"], s) for s in skills] + [s for n, s in reg.items()
                                                      if all(x["name"] != n for x in skills)]


def lean_validation_issues(wf: Any, *, skill_registry: Any | None = None,
                           store: RuleStore | None = None) -> list[ValidationIssue]:
    """Entry point used by the GaP validator hook (``install()`` or the source patch)."""
    from .integrate import active

    if not active():
        return []
    store = store or RuleStore()
    names = sorted({getattr(sg, "skill", "") for sg in getattr(wf, "subgraphs", {}).values()})
    skills = merged_skills(skill_registry, names)
    try:
        report, notes = check_workflow(wf, store=store, skills=skills)
    except lean.LeanError as exc:
        return [ValidationIssue("error", "<workflow>", None, f"[LN0] Lean checker failed: {exc}")]
    return issues_from_report(report, notes, store)
