"""Skill contracts (``SKILL.md`` frontmatter ``gap.allowed_tools``)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from . import paths


def _frontmatter(path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---"):
        return {}
    _, fm, _ = text.split("---", 2)
    return yaml.safe_load(fm) or {}


def load_skills(root: Path | None = None) -> list[dict[str, Any]]:
    """Return ``[{"name", "allowedTools"}]`` for every skill bundle under ``root``
    (default: every skills root of the active profile; earlier roots win)."""
    if root is None:
        from .profile import current

        seen: dict[str, dict[str, Any]] = {}
        for r in current().skills_dirs:
            for s in load_skills(r):
                seen.setdefault(s["name"], s)
        return list(seen.values())
    root = Path(root)
    out: list[dict[str, Any]] = []
    if not root.exists():
        return out
    for md in sorted(root.glob("*/SKILL.md")):
        fm = _frontmatter(md)
        name = fm.get("name") or md.parent.name
        gap = fm.get("gap") or {}
        allowed = gap.get("allowed_tools")
        out.append({"name": name, "allowedTools": list(allowed) if allowed is not None else None})
    return out


def skills_from_registry(registry: Any, names: list[str]) -> list[dict[str, Any]]:
    """Duck-typed adapter for GaP's ``SkillRegistry`` (``registry.get(name).meta``)."""
    out = []
    for n in names:
        try:
            info = registry.get(n) if n in registry else None
        except Exception:
            info = None
        meta = getattr(info, "meta", None)
        allowed = getattr(meta, "allowed_tools", None)
        if allowed is not None:
            out.append({"name": n, "allowedTools": list(allowed)})
    return out


def allowed_tools(skills: list[dict[str, Any]], name: str) -> list[str] | None:
    for s in skills:
        if s["name"] == name:
            return s.get("allowedTools")
    return None
