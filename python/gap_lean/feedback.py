"""Lean verdicts -> repair feedback for GaP's code-generation agents.

Two entry points, both called from the GaP patch ``patches/gap-lean-feedback.patch``:

``subgraph_errors(sg_name, sg_dict, scripts, skill_registry)``
    Authoring-time check of ONE subgraph, run inside ``run_subgraph_agent``'s
    retry loop right after GaP's own structural check (S1-S11). Errors are fed
    back to the same subgraph agent, which still holds its builder context.

    Only *subgraph-local* rules are checked here, because the subgraph is
    analysed without the rest of the workflow:

    * the skill's ``allowed_tools`` rule (a per-event property), and
    * store rules marked ``"local": true`` (the author asserts that the rule
      only looks at events since the last ``enter``, e.g. it uses
      ``sinceEnter``).

    The subgraph is wrapped into a one-subgraph workflow whose exits all lead to
    a synthetic end without recovery; violations at that synthetic ``finish``
    are ignored. This pass is only an early, local filter: the whole workflow is
    still checked post-assembly by ``validate_workflow`` (LN1-LN7).

``format_feedback(issues)``
    Turns the residual validation errors of a rejected attempt into a prompt
    section (rule text, counterexample path, violating step, repair hint). GaP
    sets it as ``CodegenContext.feedback`` for the next regeneration, so every
    agent (coordinator, subgraph agents, checkpoint agent) sees why the previous
    graph was rejected.
"""

from __future__ import annotations

import re
from typing import Any, Iterable

from . import lean
from .export import export_workflow
from .rules import RuleStore
from .validator import format_path, merged_skills

SYNTH_END = "__lean_exit__"

_CODE = re.compile(r"\[(LN\d)\]")
_RULE = re.compile(r"rule (\S+?):? (?:violated|not proved|certificate)")
_PATH = re.compile(r"on path: (.*)$")

HINTS = {
    "LN1": ("change the graph so that NO execution path performs the violating step "
            "without satisfying the rule (every router/script branch and every on_error "
            "exit counts as a possible path)"),
    "LN2": ("add a route for this exit label in the top-level conditional_edges "
            "(typically on_error -> a failure end with recovery), or stop emitting the label"),
    "LN3": ("make sure every subgraph exit eventually reaches an end node; break cycles "
            "that have no exit to an end"),
    "LN4": "simplify the graph (fewer parallel branches / repeated script nodes)",
}


# ---------------------------------------------------------------------------
# Formatting
# ---------------------------------------------------------------------------


def _rule_index(store: RuleStore | None) -> dict[str, dict[str, Any]]:
    try:
        return {r["id"]: r for r in (store or RuleStore()).all()}
    except Exception:  # pragma: no cover - feedback must never crash codegen
        return {}


def _hint(code: str, rule_id: str | None, last_step: str | None,
          skills: list[dict[str, Any]]) -> str:
    if code == "LN1" and rule_id and rule_id.startswith("skill-allowed-tools:"):
        skill = rule_id.split(":", 1)[1]
        allowed = next((s.get("allowedTools") for s in skills if s["name"] == skill), None)
        tools = ", ".join(allowed) if allowed else "(see the skill's allowed_tools)"
        return (f"subgraphs of skill `{skill}` may only call: {tools}. Replace the offending "
                f"tool call (also inside scripts: ctx.tool(...)) or move it to a subgraph "
                f"whose skill allows it")
    if code == "LN1" and last_step and last_step.startswith("finish "):
        return ("the violation happens when the workflow ends: add the required tool to the "
                "`recovery` list of that end node (e.g. robot.open_gripper for failure ends)")
    if code == "LN1" and last_step:
        return (f"the step `{last_step}` is not allowed at that point; on every path to it, "
                f"first perform what the rule requires (or remove/guard the step). "
                + HINTS["LN1"])
    return HINTS.get(code, "fix this error")


def _format_item(n: int, code: str, node: str, rule_id: str | None, path: str | None,
                 msg: str, rules: dict[str, dict[str, Any]],
                 skills: list[dict[str, Any]]) -> str:
    last = path.split(" -> ")[-1] if path else None
    if last and last.startswith("finish "):
        where = f"end node `{last.split()[1]}`"
    elif node.startswith("<"):
        where = "the workflow"
    else:
        where = f"subgraph `{node}`"
    head = f"{n}. [{code}] in {where}"
    if rule_id:
        desc = (rules.get(rule_id) or {}).get("description")
        if desc is None and rule_id.startswith("skill-allowed-tools:"):
            desc = "a subgraph may only call the tools its skill declares in allowed_tools"
        head += f": rule `{rule_id}`" + (f" — {desc}" if desc else "")
    else:
        head += f": {msg}"
    lines = [head]
    if path:
        lines.append(f"   counterexample path: {path}")
        lines.append(f"   violating step: {last}")
    lines.append(f"   how to fix: {_hint(code, rule_id, last, skills)}")
    return "\n".join(lines)


def format_feedback(
    issues: Iterable[Any],
    *,
    store: RuleStore | None = None,
    skills: list[dict[str, Any]] | None = None,
    max_items: int = 12,
) -> str | None:
    """Prompt section explaining why the previous graph was rejected.

    ``issues`` are GaP ``ValidationIssue``s (only ``severity == "error"`` are
    used). Returns ``None`` when there is nothing to report.
    """
    errors = [i for i in issues if getattr(i, "severity", "error") == "error"]
    if not errors:
        return None
    rules = _rule_index(store)
    skills = skills if skills is not None else merged_skills(None, [])

    formal: list[str] = []
    other: list[str] = []
    for i in errors[:max_items]:
        msg = str(getattr(i, "message", i))
        node = getattr(i, "node_id", "<workflow>")
        m = _CODE.search(msg)
        if not m:
            other.append(f"- {i}")
            continue
        rm = _RULE.search(msg)
        pm = _PATH.search(msg)
        formal.append(_format_item(
            len(formal) + 1, m.group(1), node,
            rm.group(1) if rm else None, pm.group(1) if pm else None,
            _CODE.sub("", msg).strip(), rules, skills,
        ))

    out = []
    if formal:
        out += [
            "### Formal behaviour rules (machine-checked with Lean 4) rejected the previous graph",
            "",
            "These rules are proved over ALL execution paths of the graph's abstract model: "
            "routers and scripts may take any branch, and on_error may fire at any node. "
            "A counterexample path is a concrete sequence of events (enter subgraph -> tool "
            "calls -> exit label -> ... -> finish end) on which the rule fails. Produce a graph "
            "for which no such path exists; do not just rename things.",
            "",
            *formal,
        ]
    if other:
        out += ["", "### Other validation errors of the previous graph", "", *other]
    if len(errors) > max_items:
        out.append(f"\n({len(errors) - max_items} more error(s) omitted)")
    return "\n".join(out).strip()


# ---------------------------------------------------------------------------
# Authoring-time (per-subgraph) check
# ---------------------------------------------------------------------------


def _single_subgraph_workflow(sg_name: str, sg_dict: dict[str, Any]) -> dict[str, Any]:
    exit_decl = sg_dict.get("exit") or {}
    labels = list(exit_decl.get("success_values") or [])
    if sg_dict.get("on_error"):
        labels.append(sg_dict["on_error"])
    return {
        "meta": {"name": f"subgraph:{sg_name}"},
        "nodes": {
            sg_name: {"type": "subgraph", "ref": sg_name},
            SYNTH_END: {"type": "end", "status": "success", "recovery": []},
        },
        "edges": [["START", sg_name]],
        "conditional_edges": {sg_name: {"mapping": {lab: SYNTH_END for lab in labels}}}
        if labels else {},
        "subgraphs": {sg_name: sg_dict},
    }


def subgraph_errors(
    sg_name: str,
    sg_dict: dict[str, Any],
    scripts: dict[str, str] | None = None,
    skill_registry: Any | None = None,
    *,
    store: RuleStore | None = None,
) -> str:
    """Newline-joined LN1 errors for subgraph-local rules ("" when clean)."""
    from .integrate import active

    if not active():
        return ""
    store = store or RuleStore()
    skill = sg_dict.get("skill") or ""
    skills = merged_skills(skill_registry, [skill])
    wf = _single_subgraph_workflow(sg_name, sg_dict)
    graph, _notes = export_workflow(wf, skills, scripts=scripts or {})
    rules = [r for r in store.for_lean() if r.get("local")]
    report = lean.check(graph, rules, skills)
    rule_index = _rule_index(store)
    errs: list[str] = []
    for r in report["rules"]:
        if r["status"] != "violated" or not r["enforced"]:
            continue
        cex = r.get("counterexample") or []
        if not cex or cex[-1].get("kind") == "finish":
            continue  # depends on the (unknown) rest of the workflow
        errs.append(_format_item(len(errs) + 1, "LN1", sg_name, r["id"], format_path(cex),
                                 "", rule_index, skills))
    if not errs:
        return ""
    return ("Formal behaviour rules (machine-checked with Lean 4) are violated by this "
            "subgraph:\n" + "\n".join(errs))


# ---------------------------------------------------------------------------
# Regeneration feedback (whole-graph re-roll in GaP's run_codegen)
# ---------------------------------------------------------------------------


def regeneration_feedback(result: Any) -> str | None:
    """Explain a rejected ``PipelineResult`` to the agents of the next regeneration."""
    errors = list(getattr(result, "validation_errors", None) or [])
    if not errors:
        stderr = getattr(result, "execution_stderr", "") or ""
        if stderr.startswith("Post-generation validation failed"):
            return f"### The previous graph failed to load\n\n{stderr}"
        return None
    try:
        text = format_feedback(errors)
    except Exception:  # pragma: no cover - never break codegen on formatting
        text = None
    if text:
        return text
    lines = "\n".join(f"- {e}" for e in errors[:12])
    return f"### Validation errors of the previous graph (avoid them)\n\n{lines}"
