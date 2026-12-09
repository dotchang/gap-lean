"""Rule store with lifecycle.

Layout::

    <pack>/*.json          generic rule packs shipped with gap-lean (status: core),
                           written against the profile's groups/params
    rules/core/*.json      the project's own immutable "constitution" (status: core)
    rules/learned/*.json   proposed from failures (provisional -> active -> retired)
    rules/stats.json       rejection counters used for retirement suggestions

Lifecycle policy (the Lean side guarantees monotonicity: adding an enforced
rule can only shrink the set of accepted graphs/actions):

* ``propose``  : new rule enters as ``provisional`` (reported as warnings, never blocks)
* ``approve``  : a human promotes it to ``active`` (enforced statically and at runtime)
* ``retire``   : a human demotes it to ``retired``; core rules can never be retired
"""

from __future__ import annotations

import datetime as _dt
import json
import re
from pathlib import Path
from typing import Any

from . import paths
from .profile import Profile, current

PACKS_DIR = Path(__file__).resolve().parent / "packs"


class MissingBinding(KeyError):
    """A pack rule refers to a group/param the profile does not bind."""

STATUSES = ("core", "active", "provisional", "retired")


def _now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")


def _slug(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", s)


def expand(node: Any, profile: Profile) -> Any:
    """Resolve ``{"group": g}``, ``{"param": p}`` and ``{"poseInAny": boxes}`` placeholders."""
    if isinstance(node, list):
        return [expand(x, profile) for x in node]
    if not isinstance(node, dict):
        return node
    if set(node) == {"param"}:
        name = node["param"]
        if name not in profile.params:
            raise MissingBinding(f"param {name!r}")
        return expand(profile.params[name], profile)
    if set(node) == {"group"}:
        name = node["group"]
        if name not in profile.groups:
            raise MissingBinding(f"group {name!r}")
        atoms = [{"toolPrefix": t[:-1]} if t.endswith("*") else {"tool": t}
                 for t in profile.groups[name]]
        return {"or": atoms}
    if set(node) == {"poseInAny"}:
        boxes = expand(node["poseInAny"], profile)
        return {"or": [{"poseIn": b} for b in boxes]}
    return {k: expand(v, profile) for k, v in node.items()}


class RuleStore:
    def __init__(self, root: Path | str | None = None, profile: Profile | None = None):
        self.profile = profile or current()
        self.root = Path(root) if root else self.profile.rules_dir
        self.core_dir = self.root / "core"
        self.learned_dir = self.root / "learned"
        self.stats_path = self.root / "stats.json"

    # -- loading ----------------------------------------------------------

    def _files(self) -> list[Path]:
        out: list[Path] = []
        for d in (self.core_dir, self.learned_dir):
            if d.exists():
                out += sorted(d.glob("*.json"))
        return out

    def pack_rules(self) -> list[dict[str, Any]]:
        out = []
        for pack in self.profile.packs:
            d = PACKS_DIR / pack
            if not d.is_dir():
                raise FileNotFoundError(f"unknown rule pack {pack!r} (available: "
                                        f"{', '.join(sorted(x.name for x in PACKS_DIR.iterdir()))})")
            for f in sorted(d.glob("*.json")):
                r = json.loads(f.read_text(encoding="utf-8"))
                r.setdefault("status", "core")
                r["_file"] = f"pack:{pack}/{f.name}"
                out.append(r)
        return out

    def disabled(self) -> list[dict[str, str]]:
        """Pack/project rules switched off by the profile or lacking a binding."""
        out = []
        for r in self.all():
            if r["id"] in self.profile.disable:
                out.append({"id": r["id"], "reason": "disabled in profile"})
                continue
            try:
                expand(r["formula"], self.profile)
            except MissingBinding as e:
                out.append({"id": r["id"], "reason": f"unbound {e.args[0]}"})
        return out

    def expand(self, rule: dict[str, Any]) -> dict[str, Any]:
        r = {k: v for k, v in rule.items() if not k.startswith("_")}
        r["formula"] = expand(rule["formula"], self.profile)
        return r

    def all(self) -> list[dict[str, Any]]:
        rules = self.pack_rules()
        for f in self._files():
            r = json.loads(f.read_text(encoding="utf-8"))
            r.setdefault("status", "core" if f.parent == self.core_dir else "provisional")
            r["_file"] = str(f)
            rules.append(r)
        return rules

    def for_lean(self, include_provisional: bool = True) -> list[dict[str, Any]]:
        """Rules in the shape Lean parses (extra keys are ignored by Lean)."""
        out = []
        for r in self.all():
            if r["status"] == "retired" or r["id"] in self.profile.disable:
                continue
            if r["status"] == "provisional" and not include_provisional:
                continue
            try:
                out.append(self.expand(r))
            except MissingBinding:
                continue  # reported by disabled()
        return out

    def get(self, rule_id: str) -> dict[str, Any]:
        for r in self.all():
            if r["id"] == rule_id:
                return r
        raise KeyError(rule_id)

    # -- lifecycle --------------------------------------------------------

    def _write(self, rule: dict[str, Any], path: Path | None = None) -> Path:
        path = path or self.learned_dir / f"{_slug(rule['id'])}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        clean = {k: v for k, v in rule.items() if not k.startswith("_")}
        path.write_text(json.dumps(clean, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        return path

    def propose(self, rule: dict[str, Any], *, provenance: dict[str, Any] | None = None,
                lean_report: dict[str, Any] | None = None) -> Path:
        if any(r["id"] == rule["id"] for r in self.all()):
            raise ValueError(f"rule {rule['id']!r} already exists")
        rule = dict(rule)
        rule["status"] = "provisional"
        rule.setdefault("history", []).append({"at": _now(), "event": "proposed"})
        if provenance:
            rule["provenance"] = provenance
        if lean_report:
            rule["leanReport"] = lean_report
        return self._write(rule)

    def approve(self, rule_id: str, *, by: str) -> dict[str, Any]:
        r = self.get(rule_id)
        if r["status"] != "provisional":
            raise ValueError(f"only provisional rules can be approved (status={r['status']})")
        r["status"] = "active"
        r.setdefault("history", []).append({"at": _now(), "event": "approved", "by": by})
        self._write(r, Path(r["_file"]))
        return r

    def retire(self, rule_id: str, *, by: str, reason: str,
               evidence: list[Any] | None = None) -> dict[str, Any]:
        r = self.get(rule_id)
        if r["status"] == "core" or r["_file"].startswith("pack:"):
            raise PermissionError(f"core rule {rule_id!r} cannot be retired")
        r["status"] = "retired"
        entry: dict[str, Any] = {"at": _now(), "event": "retired", "by": by, "reason": reason}
        if evidence:
            entry["evidence"] = evidence
        r.setdefault("history", []).append(entry)
        self._write(r, Path(r["_file"]))
        return r

    # -- statistics for retirement suggestions -----------------------------

    def _stats(self) -> dict[str, Any]:
        if self.stats_path.exists():
            return json.loads(self.stats_path.read_text(encoding="utf-8"))
        return {}

    def record_rejection(self, rule_id: str) -> None:
        st = self._stats()
        st.setdefault(rule_id, {"rejections": 0})["rejections"] += 1
        self.stats_path.parent.mkdir(parents=True, exist_ok=True)
        self.stats_path.write_text(json.dumps(st, indent=2) + "\n", encoding="utf-8")

    def rejections(self, rule_id: str) -> int:
        return self._stats().get(rule_id, {}).get("rejections", 0)
