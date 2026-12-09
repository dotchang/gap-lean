"""Runtime shield: every tool call goes through the Lean monitor before it runs.

Two attachment points in GaP:

* ``NodeContext.tool``  — the single dispatch path for every tool call (wrapped here);
* ``WorkflowExecutor.lean_event_hook`` — enter / exit / finish events (installed
  without patching GaP by :func:`gap_lean.integrate.install_executor_hooks`, or by
  ``patches/gap-lean-hooks.patch``).

Known robot pose: the step-size rule compares a command with the last *known*
position. The shield learns it from (a) ``initial_pose=`` / :meth:`seed_pose`,
(b) the result of the profile's ``state.pose_tool`` (e.g. ``robot.get_ee_pose``,
``base.get_pose``) and (c) every executed command. With
``state.require_initial_pose: true`` a positioned command is blocked while no
pose is known (``shield/initial-pose-unknown``) — otherwise the first command of a
run could not be step-checked.

Semantics (proved in ``GapLean.Shield.shieldRun_safe``): a tool call that would
violate an enforced rule is *not executed*; the executed trace therefore always
satisfies every enforced rule. A blocked call raises :class:`ShieldViolation`
(an ``Exception``), which GaP routes to the subgraph's ``on_error`` exit, i.e.
to the graph's own failure path with its recovery actions.

Exit / finish events cannot be blocked (they have already happened); they are
recorded as observations, and a violation is reported in the trace log.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

from .events import event, tool_event
from .export import load_raw
from .lean import Monitor
from .profile import Profile, current

UNKNOWN_POSE = "shield/initial-pose-unknown"


class ShieldViolation(Exception):
    def __init__(self, ev: dict[str, Any], violated: list[str]):
        self.event = ev
        self.violated = violated
        super().__init__(f"shield blocked {ev.get('name') or ev['kind']}: violates {', '.join(violated)}")


class Shield:
    def __init__(self, workflow: Any, rules: list[dict], skills: list[dict], *,
                 mode: str = "enforce", profile: Profile | None = None,
                 initial_pose: Any = None):
        if mode not in ("enforce", "observe"):
            raise ValueError(mode)
        self.profile = profile or current()
        self._pose_known = False
        raw, _ = load_raw(workflow)
        self.workflow_name = (raw.get("meta") or {}).get("name", "")
        self.mode = mode
        # subgraph definition name -> skill;  top-level node currently running each definition
        self._skill = {k: (v.get("skill") or v.get("agent") or "") for k, v in raw.get("subgraphs", {}).items()}
        self._active_node: dict[str, str] = {}
        self.monitor = Monitor(rules, skills)
        self.log: list[dict[str, Any]] = []
        self.outcome: str | None = None
        self._lock = threading.Lock()
        self._orig_tool = None
        if initial_pose is not None:
            self.seed_pose(initial_pose)

    @classmethod
    def from_profile(cls, workflow: Any, *, profile: Profile | None = None,
                     mode: str = "enforce", initial_pose: Any = None) -> "Shield":
        """Rules and skills of the profile (packs + project rules + SKILL.md contracts)."""
        from .rules import RuleStore
        from .skills import load_skills

        profile = profile or current()
        return cls(workflow, RuleStore(profile=profile).for_lean(), load_skills(), mode=mode,
                   profile=profile, initial_pose=initial_pose)

    def seed_pose(self, position: Any) -> None:
        """Tell the monitor where the robot is (not a command; recorded as an observation)."""
        from .events import vec3

        pos = position if isinstance(position, list) and all(isinstance(x, str) for x in position) \
            else (self.profile.position_of(position) or vec3(position))
        if pos is None:
            raise ValueError(f"cannot read a position from {position!r}")
        name = self.profile.state.get("pose_tool") or "gap_lean.state"
        ev = event("tool", name=name, pose=pos)
        with self._lock:
            v = self.monitor.commit(ev)
            self._record(ev, v, executed=True)
            self._pose_known = True

    # -- event construction -------------------------------------------------

    def _context(self, node_id: str | None) -> tuple[str, str]:
        if not node_id or node_id.endswith(".recovery"):
            return "", ""
        sg_def = node_id.split(".", 1)[0]
        return self._active_node.get(sg_def, sg_def), self._skill.get(sg_def, "")

    def _record(self, ev: dict[str, Any], verdict: dict[str, Any], executed: bool) -> None:
        self.log.append({"event": ev, "allow": verdict["allow"], "violated": verdict["violated"],
                         "warnings": verdict["warnings"], "executed": executed})

    # -- decision points -----------------------------------------------------

    def on_tool(self, node_id: str | None, name: str, kwargs: dict[str, Any]) -> None:
        sg, skill = self._context(node_id)
        ev = tool_event(name, kwargs, sg=sg, skill=skill, profile=self.profile)
        with self._lock:
            if ("pose" in ev and not self._pose_known and self.mode == "enforce"
                    and self.profile.state.get("require_initial_pose")):
                v = {"allow": False, "violated": [UNKNOWN_POSE], "warnings": []}
                self._record(ev, v, executed=False)
                raise ShieldViolation(ev, v["violated"])
            if "pose" in ev:
                self._pose_known = True
            if self.mode == "enforce":
                v = self.monitor.check(ev)
                self._record(ev, v, executed=v["allow"])
                if not v["allow"]:
                    raise ShieldViolation(ev, v["violated"])
            else:
                v = self.monitor.commit(ev)
                self._record(ev, v, executed=True)

    def on_event(self, kind: str, **info: Any) -> None:
        with self._lock:
            if kind == "enter":
                self._active_node[info["sg_def"]] = info["node"]
                ev = event("enter", sg=info["node"], skill=self._skill.get(info["sg_def"], ""))
                if self.mode == "enforce":
                    v = self.monitor.check(ev)
                    self._record(ev, v, executed=v["allow"])
                    if not v["allow"]:
                        raise ShieldViolation(ev, v["violated"])
                    return
            elif kind == "exit":
                ev = event("exit", sg=info["node"], skill=self._skill.get(info["sg_def"], ""),
                           label=info["label"])
            elif kind == "finish":
                ev = event("finish", name=info["node"], label=info["status"])
                self.outcome = info["status"]
            else:
                return
            v = self.monitor.commit(ev)
            self._record(ev, v, executed=True)

    # -- attachment ------------------------------------------------------------

    def attach(self, executor: Any | None = None) -> "Shield":
        from gap.runtime.context import NodeContext  # type: ignore

        if self._orig_tool is not None:
            return self
        orig = NodeContext.tool
        shield = self

        pose_tool = self.profile.state.get("pose_tool")

        def tool(ctx: Any, name: str, **kwargs: Any) -> Any:
            shield.on_tool(getattr(ctx, "_node_id", None), name, kwargs)
            out = orig(ctx, name, **kwargs)
            if pose_tool and name == pose_tool:
                try:
                    shield.seed_pose(out)
                except ValueError:
                    pass
            return out

        NodeContext.tool = tool  # type: ignore[method-assign]
        self._orig_tool = orig
        if executor is not None:
            from .integrate import install_executor_hooks

            install_executor_hooks()
            executor.lean_event_hook = self.on_event
        return self

    def detach(self) -> None:
        if self._orig_tool is not None:
            from gap.runtime.context import NodeContext  # type: ignore

            NodeContext.tool = self._orig_tool  # type: ignore[method-assign]
            self._orig_tool = None
        self.monitor.close()

    # -- trace export (input for the rule miner) ------------------------------

    def trace(self, trace_id: str = "") -> dict[str, Any]:
        executed = [e["event"] for e in self.log if e["executed"]]
        blocked = [i for i, e in enumerate(self.log) if not e["executed"]]
        out: dict[str, Any] = {"id": trace_id, "graph": self.workflow_name,
                               "outcome": self.outcome or "unknown", "events": executed}
        if blocked:
            out["blocked"] = [self.log[i] for i in blocked]
        return out

    def save_trace(self, path: Path | str, trace_id: str = "") -> None:
        Path(path).write_text(json.dumps(self.trace(trace_id), indent=2), encoding="utf-8")
