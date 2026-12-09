from __future__ import annotations

import copy
import json
import shutil
from pathlib import Path

import pytest

from gap_lean import paths
from gap_lean.rules import RuleStore
from gap_lean.skills import load_skills

EXAMPLES = paths.REPO_ROOT / "vendor" / "graph-as-policy" / "examples"
PLANNER = EXAMPLES / "libero_quickstart" / "graph_planner"


@pytest.fixture(scope="session")
def skills():
    return load_skills()


REPO_PROFILE = paths.REPO_ROOT / "gap-lean.yaml"


@pytest.fixture(autouse=True)
def _repo_profile():
    """Every test starts from the repository profile with GaP integration switched off."""
    from gap_lean import integrate, profile

    profile.set_current(REPO_PROFILE)
    integrate.set_enabled(False)
    yield
    profile.set_current(None)
    integrate.set_enabled(False)


@pytest.fixture
def store(tmp_path: Path) -> RuleStore:
    """A private copy of the repository rules (tests may add/approve/retire)."""
    from gap_lean import profile

    root = tmp_path / "rules"
    shutil.copytree(paths.REPO_ROOT / "rules" / "core", root / "core")
    (root / "learned").mkdir()
    profile.current().rules_dir = root  # validator hooks read the active profile
    return RuleStore(root)


@pytest.fixture
def lean_on(store):
    """gap_lean.install() with the test's private rule store."""
    import gap_lean

    return gap_lean.install()


@pytest.fixture
def planner_raw() -> dict:
    return json.loads((PLANNER / "workflow.json").read_text(encoding="utf-8"))


def write_wf(tmp_path: Path, raw: dict, scripts_from: Path | None = PLANNER) -> Path:
    d = tmp_path / "wf"
    if scripts_from is not None and (scripts_from / "scripts").exists():
        shutil.copytree(scripts_from / "scripts", d / "scripts")
    d.mkdir(exist_ok=True)
    (d / "workflow.json").write_text(json.dumps(raw), encoding="utf-8")
    return d


def mutate(raw: dict) -> dict:
    return copy.deepcopy(raw)
