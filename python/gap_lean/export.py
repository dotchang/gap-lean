"""GaP ``workflow.json`` (schema v3) -> abstract graph for Lean (``GapLean.Model.Graph``).

The abstract graph keeps exactly what the Lean semantics needs:

* top level: start nodes, subgraph nodes with exit labels and routing, end nodes
  with their recovery tool list;
* inside a subgraph: nodes with the tools they may call, internal edges
  (all conditional branches included), terminal nodes and their exit labels.

Script nodes are scanned with ``ast`` for ``ctx.tool("<literal>", ...)`` calls.
When a script's tool set cannot be bounded statically (non-literal tool name,
``ctx`` passed to another function, missing file) the node falls back to the
skill's ``allowed_tools`` — an assumption the runtime shield enforces — and a
note is emitted (LN7).
"""

from __future__ import annotations

import ast
import json
from dataclasses import fields, is_dataclass
from pathlib import Path
from typing import Any

from .skills import allowed_tools


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------


def _to_raw(obj: Any) -> Any:
    """Convert GaP's frozen dataclasses (``gap.runtime.workflow``) to plain JSON-ish data."""
    if is_dataclass(obj) and not isinstance(obj, type):
        if type(obj).__name__ == "Ref":
            return {"$ref": getattr(obj, "path", "")}
        return {f.name: _to_raw(getattr(obj, f.name)) for f in fields(obj)}
    if isinstance(obj, dict):
        return {k: _to_raw(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_to_raw(v) for v in obj]
    if isinstance(obj, Path):
        return str(obj)
    return obj


def load_raw(src: Any) -> tuple[dict[str, Any], Path | None]:
    """Accept a workflow directory, a workflow.json path, a dict or a GaP ``Workflow``."""
    if isinstance(src, (str, Path)):
        p = Path(src)
        if p.is_dir():
            p = p / "workflow.json"
        return json.loads(p.read_text(encoding="utf-8")), p.parent
    if isinstance(src, dict):
        return src, None
    raw = _to_raw(src)
    wdir = raw.get("workflow_dir")
    return raw, Path(wdir) if wdir else None


# ---------------------------------------------------------------------------
# Script scanning
# ---------------------------------------------------------------------------


def scan_script(path: Path) -> tuple[list[str], bool]:
    """Return (literal tool names called via ``*.tool(...)``, bounded?)."""
    try:
        return scan_source(path.read_text(encoding="utf-8"))
    except OSError:
        return [], False


def scan_source(source: str) -> tuple[list[str], bool]:
    """Like :func:`scan_script`, on in-memory source text."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return [], False
    tools: list[str] = []
    bounded = True
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        f = node.func
        if isinstance(f, ast.Attribute) and f.attr == "tool":
            if node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                if node.args[0].value not in tools:
                    tools.append(node.args[0].value)
            else:
                bounded = False
            continue
        # `ctx` escaping into another function may call arbitrary tools.
        for a in list(node.args) + [k.value for k in node.keywords]:
            if isinstance(a, ast.Name) and a.id == "ctx":
                bounded = False
    return tools, bounded


# ---------------------------------------------------------------------------
# Export
# ---------------------------------------------------------------------------


def _literal_data(tool: str, inputs: dict[str, Any], profile: Any) -> tuple[list[str] | None, dict[str, str]]:
    """Position / scalar quantities given as literals in a tool node's inputs (profile-defined)."""
    return profile.extract(tool, inputs, literal_only=True)


def _successors(edges: list[list[str]]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for a, b in edges:
        out.setdefault(a, []).append(b)
    return out


def export_workflow(
    src: Any,
    skills: list[dict[str, Any]] | None = None,
    scripts: dict[str, str] | None = None,
    profile: Any = None,
) -> tuple[dict[str, Any], list[dict[str, str]]]:
    """Return ``(abstract_graph, notes)``. ``notes`` are LN7-style warnings.

    ``scripts`` maps workflow-relative script paths to source text; it takes
    precedence over files on disk (used while an agent is still authoring).
    """
    from .profile import current

    profile = profile or current()
    raw, wdir = load_raw(src)
    skills = skills or []
    notes: list[dict[str, str]] = []

    top_nodes: dict[str, Any] = raw.get("nodes", {})
    top_edges: list[list[str]] = [list(e) for e in raw.get("edges", [])]
    top_cond: dict[str, Any] = raw.get("conditional_edges", {})
    sgdefs: dict[str, Any] = raw.get("subgraphs", {})

    graph: dict[str, Any] = {
        "name": (raw.get("meta") or {}).get("name", ""),
        "start": [b for a, b in top_edges if a == "START"],
        "subgraphs": [],
        "ends": [],
    }

    for name, node in top_nodes.items():
        ntype = node.get("type")
        if ntype == "end":
            graph["ends"].append({
                "id": name,
                "status": node.get("status") or "failure",
                "recovery": [r["tool"] for r in node.get("recovery", [])],
            })
            continue
        if ntype != "subgraph":
            notes.append({"node": name, "message": f"unsupported top-level node type {ntype!r}"})
            continue

        sgdef = sgdefs.get(node.get("ref") or "", {})
        skill = sgdef.get("skill") or sgdef.get("agent") or ""
        exit_decl = sgdef.get("exit") or {}
        success_values = list(exit_decl.get("success_values") or [])
        router_field = exit_decl.get("router_field")
        on_error = sgdef.get("on_error")

        nxt: list[list[str]] = []
        cond = top_cond.get(name)
        if cond:
            nxt += [[label, tgt] for label, tgt in (cond.get("mapping") or {}).items()]
        nxt += [["*", b] for a, b in top_edges if a == name]

        inner_nodes = sgdef.get("nodes") or {}
        inner_edges = [list(e) for e in sgdef.get("edges") or []]
        for src_n, ce in (sgdef.get("conditional_edges") or {}).items():
            for tgt in (ce.get("mapping") or {}).values():
                inner_edges.append([src_n, tgt])

        skill_tools = allowed_tools(skills, skill)
        nodes_out = []
        has_router = False
        has_streaming = False
        for nname, nd in inner_nodes.items():
            t = nd.get("type")
            has_streaming |= bool(nd.get("streaming"))
            if t == "tool":
                tool = nd.get("tool") or ""
                entry: dict[str, Any] = {"id": nname, "tools": [tool], "repeatable": False, "qty": []}
                pose, qty = _literal_data(tool, nd.get("inputs") or {}, profile)
                if pose is not None:
                    entry["pose"] = pose
                entry["qty"] = [[k, v] for k, v in qty.items()]
                nodes_out.append(entry)
            elif t in ("script", "router"):
                has_router |= t == "router"
                script = nd.get("script") or ""
                if scripts is not None and script in scripts:
                    tools, bounded = scan_source(scripts[script])
                else:
                    tools, bounded = scan_script(wdir / script) if wdir else ([], False)
                if not bounded:
                    if skill_tools is not None:
                        tools = sorted(set(tools) | set(skill_tools))
                        notes.append({"node": f"{name}.{nname}", "message":
                            f"script {script!r} tool calls not statically bounded; assuming the "
                            f"allowed_tools of skill {skill!r} (enforced by the runtime shield)"})
                    else:
                        notes.append({"node": f"{name}.{nname}", "message":
                            f"script {script!r} may call tools not visible statically and skill "
                            f"{skill!r} declares no allowed_tools; rules about such tools are "
                            f"enforced only at runtime"})
                nodes_out.append({"id": nname, "tools": tools, "repeatable": True, "qty": []})
            else:  # noop
                nodes_out.append({"id": nname, "tools": [], "repeatable": False, "qty": []})

        succ = _successors(inner_edges)
        uncond = _successors([list(e) for e in sgdef.get("edges") or []])
        preds: dict[str, int] = {}
        for a, b in (sgdef.get("edges") or []):
            preds[b] = preds.get(b, 0) + 1
        fan_out = any(len([b for b in bs if b != "END"]) > 1 for bs in uncond.values())
        join = any(c > 1 for b, c in preds.items() if b != "END")
        parallel = fan_out or join or has_router or has_streaming

        # Sequential prefix of a parallel subgraph: START -> c1 -> ... -> ck where every
        # step has a unique unconditional successor/predecessor and no conditional edges,
        # and ci is a single-tool or noop node (not streaming, not END-adjacent).
        seq_prefix: list[str] = []
        if parallel:
            cond_src = set((sgdef.get("conditional_edges") or {}).keys())
            cur = "START"
            while True:
                nxt_nodes = uncond.get(cur, [])
                if len(nxt_nodes) != 1 or cur in cond_src:
                    break
                c = nxt_nodes[0]
                nd = inner_nodes.get(c)
                if (c == "END" or nd is None or preds.get(c, 0) != 1 or nd.get("streaming")
                        or nd.get("type") not in ("tool", "noop") or "END" in uncond.get(c, [])):
                    break
                seq_prefix.append(c)
                cur = c

        terminals = []
        for a, bs in succ.items():
            if "END" in bs:
                if router_field is None:
                    labels = [a] if a in success_values else []
                else:
                    labels = success_values
                terminals += [[a, lab] for lab in labels]

        graph["subgraphs"].append({
            "id": name,
            "skill": skill,
            "successValues": success_values,
            "onError": on_error,
            "next": nxt,
            "nodes": nodes_out,
            "edges": inner_edges,
            "terminals": terminals,
            "parallel": parallel,
            "seqPrefix": seq_prefix,
        })
    return graph, notes
