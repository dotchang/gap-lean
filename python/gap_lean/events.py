"""Event encoding shared by the shield, traces and the miner.

Poses are sent to Lean as exact rationals ("p/q" strings) obtained from
``float.as_integer_ratio()``, so the Lean-side geometric checks see exactly
the commanded IEEE-754 value — no decimal rounding in between.
"""

from __future__ import annotations

from fractions import Fraction
from typing import Any


def rat(x: float | int | Fraction | str) -> str:
    if isinstance(x, str):
        return x
    f = Fraction(x) if not isinstance(x, float) else Fraction(*x.as_integer_ratio())
    return f"{f.numerator}/{f.denominator}"


def vec3(v: Any) -> list[str] | None:
    try:
        xs = list(v)
    except TypeError:
        return None
    if len(xs) != 3:
        return None
    try:
        return [rat(float(x)) for x in xs]
    except (TypeError, ValueError):
        return None


def pose_position(value: Any) -> list[str] | None:
    """Extract a commanded position from a GaP ``Se3Pose`` / dict / array."""
    if isinstance(value, dict):
        if "position" in value:
            return vec3(value["position"])
        if "pose" in value:
            return pose_position(value["pose"])
        return None
    pos = getattr(value, "position", None)
    if pos is not None:
        return vec3(pos)
    return None


POSE_KWARGS = ("pose", "target_pose", "goal_pose")


def event(
    kind: str,
    *,
    name: str = "",
    sg: str = "",
    skill: str = "",
    label: str = "",
    pose: list[str] | None = None,
    qty: dict[str, str] | None = None,
) -> dict[str, Any]:
    ev: dict[str, Any] = {"kind": kind}
    if name:
        ev["name"] = name
    if sg:
        ev["sg"] = sg
    if skill:
        ev["skill"] = skill
    if label:
        ev["label"] = label
    if pose is not None:
        ev["pose"] = pose
    if qty:
        ev["qty"] = qty
    return ev


def tool_event(name: str, kwargs: dict[str, Any], *, sg: str = "", skill: str = "",
               profile: Any = None) -> dict[str, Any]:
    """A tool-call event; position / scalar quantities are read as the profile says."""
    from .profile import current

    pose, qty = (profile or current()).extract(name, kwargs)
    return event("tool", name=name, sg=sg, skill=skill, pose=pose, qty=qty)
