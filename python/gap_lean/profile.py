"""Robot profiles: bind the generic rule packs to one project's robot and tools.

A project using GaP puts a ``gap-lean.yaml`` next to its graphs (or points
``GAP_LEAN_CONFIG`` at one)::

    robot: my-mobile-base
    packs: [common, mobile]          # generic rule packs shipped with gap-lean
    rules: ./rules                   # project rules: core/ (constitution) + learned/
    skills: [./skills]               # SKILL.md roots (gap.allowed_tools)
    groups:                          # vocabulary the pack rules are written against
      motion: [base.navigate_to, base.set_velocity]
      sense:  [base.get_pose, lidar.scan]
      fail_safe: [base.stop]
    params:
      workspace: {lo: [-5, -5, -1], hi: [5, 5, 1]}
      max_speed: 0.5
    tools:                           # how to read positions / scalars from tool arguments
      base.navigate_to: {position: {arg: goal, fields: [x, y], fill: [0]}}
      base.set_velocity: {qty: {speed: {arg: linear, abs: true}}}
      "*": {position: {arg: [pose, target_pose, goal_pose]}}
    state:
      pose_tool: base.get_pose       # its *result* updates the shield's known pose
      require_initial_pose: true     # block the first motion until a pose is known
    disable: [mobile/keep-out-zones] # pack rules switched off (explicit, reviewed)
    lean_exe: /opt/gap-lean/gaplean  # optional; default $GAP_LEAN_EXE or the checkout build

Pack rules refer to ``{"group": NAME}`` and ``{"param": NAME}``; a rule whose
groups/params are not bound by the profile is *disabled* and reported as such
(never silently weakened). Without a config file the built-in GaP manipulation
profile (the repository's ``gap-lean.yaml``) is used.
"""

from __future__ import annotations

import fnmatch
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from . import paths
from .events import rat

CONFIG_NAME = "gap-lean.yaml"


@dataclass
class Profile:
    robot: str = "gap-manipulation"
    root: Path = field(default_factory=lambda: paths.REPO_ROOT)
    packs: list[str] = field(default_factory=lambda: ["common", "manipulation"])
    rules_dir: Path = field(default_factory=paths.rules_dir)
    skills_dirs: list[Path] = field(default_factory=lambda: [paths.skills_dir()])
    groups: dict[str, list[str]] = field(default_factory=dict)
    params: dict[str, Any] = field(default_factory=dict)
    tools: dict[str, dict[str, Any]] = field(default_factory=dict)
    state: dict[str, Any] = field(default_factory=dict)
    disable: list[str] = field(default_factory=list)
    lean_exe: Path | None = None
    source: Path | None = None

    # -- loading ----------------------------------------------------------------

    @classmethod
    def load(cls, path: Path | str) -> "Profile":
        path = Path(path)
        if path.is_dir():
            path = path / CONFIG_NAME
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        root = path.parent.resolve()

        def rel(p: str | Path) -> Path:
            p = Path(os.path.expandvars(str(p)))
            return p if p.is_absolute() else (root / p).resolve()

        skills = data.get("skills", [])
        if isinstance(skills, (str, Path)):
            skills = [skills]
        prof = cls(
            robot=str(data.get("robot", "robot")),
            root=root,
            packs=list(data.get("packs", ["common"])),
            rules_dir=rel(data.get("rules", "rules")),
            skills_dirs=[rel(s) for s in skills],
            groups={k: list(v or []) for k, v in (data.get("groups") or {}).items()},
            params=dict(data.get("params") or {}),
            tools=dict(data.get("tools") or {}),
            state=dict(data.get("state") or {}),
            disable=list(data.get("disable") or []),
            lean_exe=rel(data["lean_exe"]) if data.get("lean_exe") else None,
            source=path.resolve(),
        )
        # explicit environment overrides keep the old single-variable setup working
        if os.environ.get("GAP_LEAN_RULES") and not os.environ.get("GAP_LEAN_CONFIG"):
            prof.rules_dir = Path(os.environ["GAP_LEAN_RULES"])
        if os.environ.get("GAP_LEAN_SKILLS"):
            prof.skills_dirs = [Path(os.environ["GAP_LEAN_SKILLS"])]
        return prof

    # -- argument extraction ---------------------------------------------------------

    def tool_spec(self, tool: str) -> dict[str, Any]:
        if tool in self.tools:
            return self.tools[tool] or {}
        best = None
        for pat, spec in self.tools.items():
            if pat != "*" and fnmatch.fnmatchcase(tool, pat):
                if best is None or len(pat) > len(best[0]):
                    best = (pat, spec)
        if best:
            return best[1] or {}
        return self.tools.get("*", DEFAULT_TOOL) or {}

    def extract(self, tool: str, kwargs: dict[str, Any], *, literal_only: bool = False
                ) -> tuple[list[str] | None, dict[str, str]]:
        """Commanded position (``[x, y, z]`` as ``"p/q"``) and scalar quantities of a call."""
        spec = self.tool_spec(tool)
        pose = None
        if spec.get("position"):
            pose = _position(spec["position"], kwargs, literal_only)
        qty: dict[str, str] = {}
        for name, q in (spec.get("qty") or {}).items():
            v = _get(kwargs, q.get("arg", name), literal_only)
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                x = float(v)
                if q.get("abs"):
                    x = abs(x)
                x *= float(q.get("scale", 1.0))
                qty[name] = rat(x)
        return pose, qty

    def position_of(self, value: Any) -> list[str] | None:
        """Position from a *result* of the state pose tool (``state.result``)."""
        spec = self.state.get("result") or {"arg": None}
        return _position(spec, {None: value}, False)

    # -- introspection -------------------------------------------------------

    def describe(self) -> dict[str, Any]:
        return {"robot": self.robot, "config": str(self.source) if self.source else "(built-in)",
                "packs": self.packs, "rules": str(self.rules_dir),
                "skills": [str(s) for s in self.skills_dirs], "groups": self.groups,
                "params": self.params, "state": self.state, "disable": self.disable}


DEFAULT_TOOL = {"position": {"arg": ["pose", "target_pose", "goal_pose"]}}


def _get(obj: Any, path: Any, literal_only: bool) -> Any:
    """Dotted lookup in kwargs (dicts, attributes, list indices). ``$ref`` = not literal."""
    if path is None:
        return obj.get(None) if isinstance(obj, dict) else obj
    cur = obj
    for part in str(path).split("."):
        if isinstance(cur, dict):
            if literal_only and "$ref" in cur:
                return None
            cur = cur.get(part)
        elif isinstance(cur, (list, tuple)) and part.isdigit():
            cur = cur[int(part)] if int(part) < len(cur) else None
        else:
            cur = getattr(cur, part, None)
        if cur is None:
            return None
    if literal_only and isinstance(cur, dict) and "$ref" in cur:
        return None
    return cur


def _position(spec: dict[str, Any], kwargs: dict[str, Any], literal_only: bool) -> list[str] | None:
    from .events import pose_position, vec3

    args = spec.get("arg")
    for a in (args if isinstance(args, list) else [args]):
        v = _get(kwargs, a, literal_only)
        if v is None:
            continue
        if spec.get("field"):
            v = _get(v, spec["field"], literal_only)
            if v is None:
                continue
        fields = spec.get("fields")
        if fields:
            comps = [_get(v, f, literal_only) for f in fields]
            if any(not isinstance(c, (int, float)) for c in comps):
                continue
            comps = [float(c) for c in comps] + [float(x) for x in spec.get("fill", [])]
            p = vec3(comps)
        else:
            p = pose_position(v) if isinstance(v, dict) or hasattr(v, "position") else vec3(v)
            if p is None and spec.get("fill") is not None:
                try:
                    p = vec3([float(c) for c in v] + [float(x) for x in spec["fill"]])
                except (TypeError, ValueError):
                    p = None
        if p is not None:
            return p
    return None


# ---------------------------------------------------------------------------
# Current profile
# ---------------------------------------------------------------------------

_current: Profile | None = None


def find_config(start: Path | None = None) -> Path | None:
    env = os.environ.get("GAP_LEAN_CONFIG")
    if env:
        return Path(env)
    d = (start or Path.cwd()).resolve()
    for p in [d, *d.parents]:
        if (p / CONFIG_NAME).is_file():
            return p / CONFIG_NAME
    return None


def current() -> Profile:
    """The active profile: ``set_current`` > ``GAP_LEAN_CONFIG`` > nearest gap-lean.yaml > built-in."""
    global _current
    if _current is None:
        cfg = find_config()
        if cfg is None:
            cfg = paths.REPO_ROOT / CONFIG_NAME
        _current = Profile.load(cfg) if cfg.is_file() else Profile()
    return _current


def set_current(p: Profile | Path | str | None) -> Profile | None:
    global _current
    _current = Profile.load(p) if isinstance(p, (str, Path)) else p
    return _current
