"""Independent Python reference semantics of the rule language.

Used only for differential testing against the Lean monitor: the two
implementations are written separately, so agreement on random traces is
evidence that the JSON encoding / FFI glue (outside Lean's proofs) is right.

Traces here are chronological (oldest first); ``sat(f, tr, i)`` evaluates at
position ``i``. Positions < 0 are false for every formula (as in Lean).
"""

from __future__ import annotations

from fractions import Fraction
from typing import Any


def _q(x: Any) -> Fraction:
    if isinstance(x, str):
        return Fraction(x)
    return Fraction(*float(x).as_integer_ratio()) if isinstance(x, float) else Fraction(x)


def _vec(v: list[Any]) -> list[Fraction]:
    return [_q(x) for x in v]


def fill_poses(events: list[dict]) -> list[dict]:
    last = None
    out = []
    for e in events:
        e2 = dict(e)
        e2["prevPose"] = last
        out.append(e2)
        if e.get("pose") is not None:
            last = e["pose"]
    return out


def _atom(key: str, val: Any, e: dict) -> bool:
    kind = e["kind"]
    if key == "tool":
        return kind == "tool" and e.get("name", "") == val
    if key == "toolPrefix":
        return kind == "tool" and e.get("name", "").startswith(val)
    if key == "kind":
        return kind == val
    if key in ("sg", "skill", "label", "name"):
        return e.get(key, "") == val
    if key == "hasPose":
        return e.get("pose") is not None
    if key == "poseIn":
        if e.get("pose") is None:
            return False
        p, lo, hi = _vec(e["pose"]), _vec(val["lo"]), _vec(val["hi"])
        return all(lo[i] <= p[i] <= hi[i] for i in range(3))
    if key == "stepWithin":
        if e.get("pose") is None or e.get("prevPose") is None:
            return True
        d, p, q = _q(val), _vec(e["pose"]), _vec(e["prevPose"])
        return all(abs(p[i] - q[i]) <= d for i in range(3))
    raise ValueError(key)


def sat(f: Any, tr: list[dict], i: int) -> bool:
    if i < 0:
        return False
    if f is True:
        return True
    if f is False:
        return False
    ((k, v),) = f.items()
    e = tr[i]
    if k == "not":
        return not sat(v, tr, i)
    if k == "and":
        return all(sat(g, tr, i) for g in v)
    if k == "or":
        return any(sat(g, tr, i) for g in v)
    if k == "implies":
        return (not sat(v[0], tr, i)) or sat(v[1], tr, i)
    if k == "prev":
        return sat(v, tr, i - 1)
    if k == "since":
        a, b = v
        for j in range(i, -1, -1):
            if sat(b, tr, j):
                return True
            if not sat(a, tr, j):
                return False
        return False
    if k == "once":
        return any(sat(v, tr, j) for j in range(i + 1))
    if k == "hist":
        return all(sat(v, tr, j) for j in range(i + 1))
    if k == "sinceEnter":
        return sat({"since": [{"not": {"kind": "enter"}}, v]}, tr, i)
    if k == "anyTool":
        return any(_atom("tool", t, e) for t in v)
    return _atom(k, v, e)


def first_violation(f: Any, events: list[dict]) -> int | None:
    tr = fill_poses(events)
    for i in range(len(tr)):
        if not sat(f, tr, i):
            return i
    return None
