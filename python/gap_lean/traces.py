"""Execution traces for rule mining.

Native format (written by :meth:`gap_lean.shield.Shield.save_trace`)::

    {"id": str, "graph": str, "outcome": "success" | "failure",
     "events": [event, ...],                     # chronological, executed only
     "failure": {"index": int, "reason": str}}   # optional: the blamed event

``from_dag_trace`` converts GaP's ``dag_trace.json`` best-effort (tool names and
subgraph scopes only; poses are not recovered).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .events import event


def load(path: Path | str) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def load_dir(path: Path | str) -> list[dict[str, Any]]:
    p = Path(path)
    if not p.exists():
        return []
    return [load(f) for f in sorted(p.glob("*.json"))]


def failure_index(trace: dict[str, Any]) -> int:
    """Index of the event blamed for the failure: explicit, else the last tool event."""
    if "failure" in trace and "index" in trace["failure"]:
        return int(trace["failure"]["index"])
    evs = trace["events"]
    for i in range(len(evs) - 1, -1, -1):
        if evs[i]["kind"] == "tool":
            return i
    return len(evs) - 1


def from_dag_trace(path: Path | str, workflow_raw: dict[str, Any]) -> dict[str, Any]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    skill = {k: (v.get("skill") or "") for k, v in workflow_raw.get("subgraphs", {}).items()}
    sg_node = {v.get("ref"): k for k, v in workflow_raw.get("nodes", {}).items() if v.get("type") == "subgraph"}
    events: list[dict[str, Any]] = []
    current = None
    outcome = "unknown"
    for ev in data.get("events", []):
        name = ev.get("node_name", "")
        if ev.get("event_type") == "subcall_recorded":
            sg_def = name.split(".", 1)[0] if "." in name and not name.endswith(".recovery") else ""
            top = sg_node.get(sg_def, sg_def)
            if sg_def and top != current:
                events.append(event("enter", sg=top, skill=skill.get(sg_def, "")))
                current = top
            events.append(event("tool", name=ev["detail"].get("tool", ""), sg=top if sg_def else "",
                                skill=skill.get(sg_def, "") if sg_def else ""))
        elif ev.get("event_type") == "node_error":
            outcome = "failure"
    return {"id": str(path), "graph": (workflow_raw.get("meta") or {}).get("name", ""),
            "outcome": outcome, "events": events}
