"""Robot profiles + rule packs: the same machinery on a mobile robot and a mobile manipulator."""

from __future__ import annotations

import copy
import json
import shutil
from pathlib import Path

import pytest

from gap_lean import cli, integrate, lean, profile
from gap_lean.events import event, tool_event
from gap_lean.export import export_workflow
from gap_lean.miner import mine
from gap_lean.profile import Profile
from gap_lean.rules import RuleStore
from gap_lean.skills import load_skills
from gap_lean.validator import check_workflow

from conftest import paths

MOBILE = paths.REPO_ROOT / "examples" / "mobile_patrol"
TEMPLATES = paths.REPO_ROOT / "python" / "gap_lean" / "profiles"


@pytest.fixture
def mobile(tmp_path) -> tuple[Profile, RuleStore, dict]:
    d = tmp_path / "patrol"
    shutil.copytree(MOBILE, d)
    prof = profile.set_current(d / "gap-lean.yaml")
    raw = json.loads((d / "workflow.json").read_text(encoding="utf-8"))
    return prof, RuleStore(profile=prof), raw


def check(raw: dict, tmp_path: Path, store: RuleStore):
    d = tmp_path / f"wf{len(list(tmp_path.iterdir()))}"
    d.mkdir()
    (d / "workflow.json").write_text(json.dumps(raw), encoding="utf-8")
    report, _ = check_workflow(d, store=store, skills=load_skills())
    return report, sorted(r["id"] for r in report["rules"] if r["status"] == "violated")


def node(raw, sg, n):
    return raw["subgraphs"][sg]["nodes"][n]


# --- profile mechanics -----------------------------------------------------------

def test_tool_extraction(mobile):
    prof, _, _ = mobile
    pose, qty = prof.extract("base.navigate_to", {"goal": {"x": 1.5, "y": -2, "yaw": 3.0}})
    assert pose == ["3/2", "-2/1", "0/1"] and qty == {}
    pose, qty = prof.extract("base.set_velocity", {"linear": -0.25, "angular": 0.5})
    assert pose is None and qty == {"speed": "1/4", "yaw_rate": "1/2"}
    # literal-only extraction (static export) ignores $ref inputs
    assert prof.extract("base.navigate_to", {"goal": {"$ref": "plan.goal"}}, literal_only=True) == (None, {})
    assert prof.position_of({"x": 1.0, "y": 2.0, "yaw": 0.0}) == ["1/1", "2/1", "0/1"]


def test_pack_expansion_and_disabled(mobile):
    prof, store, _ = mobile
    ids = {r["id"] for r in store.for_lean()}
    assert {"common/workspace", "mobile/speed-limit", "mobile/keep-out-zones"} <= ids
    assert "manipulation/plan-before-trajectory" not in ids                 # pack not selected
    assert store.disabled() == [{"id": "mobile/stop-before-arm-motion", "reason": "unbound group 'arm_motion'"}]
    speed = next(r for r in store.for_lean() if r["id"] == "mobile/speed-limit")
    assert speed["formula"]["implies"][1] == {"qtyIn": {"name": "speed", "lo": 0, "hi": 0.5}}
    prof.disable.append("mobile/keep-out-zones")
    assert "mobile/keep-out-zones" not in {r["id"] for r in store.for_lean()}
    with pytest.raises(PermissionError):
        store.retire("mobile/speed-limit", by="x", reason="pack rules are not retirable")


def test_glob_group_becomes_tool_prefix():
    prof = Profile.load(paths.REPO_ROOT / "gap-lean.yaml")
    store = RuleStore(profile=prof)
    plan = next(r for r in store.for_lean() if r["id"] == "manipulation/plan-before-trajectory")
    assert {"toolPrefix": "curobo."} in plan["formula"]["implies"][1]["sinceEnter"]["or"]


def test_templates_load():
    for t in TEMPLATES.glob("*.yaml"):
        prof = Profile.load(t)
        store = RuleStore(profile=prof)
        assert store.for_lean(), t.name


def test_cli_init(tmp_path, capsys):
    assert cli.main(["init", str(tmp_path / "proj"), "--profile", "mobile"]) == 0
    assert (tmp_path / "proj" / "gap-lean.yaml").is_file()
    assert (tmp_path / "proj" / "rules" / "learned").is_dir()
    assert cli.main(["init", str(tmp_path / "proj"), "--profile", "mobile"]) == 1   # no overwrite


# --- mobile robot: static verification ----------------------------------------------

def test_mobile_example_passes(mobile, tmp_path):
    _, store, raw = mobile
    report, bad = check(raw, tmp_path, store)
    assert report["ok"] and bad == []
    proved = {r["id"] for r in report["rules"] if r["status"] == "proved"}
    assert {"mobile/speed-limit", "mobile/keep-out-zones", "common/sense-before-motion"} <= proved


@pytest.mark.parametrize("mutation,expected", [
    ("goal_in_keep_out", ["mobile/keep-out-zones"]),
    ("too_fast", ["mobile/speed-limit"]),
    ("no_stop_on_failure", ["common/failure-runs-fail-safe"]),
    ("navigate_before_localize", ["common/sense-before-motion"]),
    ("goal_off_map", ["common/workspace"]),
    ("dock_tool_in_patrol", ["skill-allowed-tools:navigating"]),
])
def test_mobile_mutations(mobile, tmp_path, mutation, expected):
    _, store, raw = mobile
    r = copy.deepcopy(raw)
    if mutation == "goal_in_keep_out":
        node(r, "patrol_sg", "wp2")["inputs"]["goal"] = {"x": 2.5, "y": 0.0, "yaw": 0.0}
    elif mutation == "too_fast":
        node(r, "dock_sg", "creep")["inputs"]["linear"] = -1.2
    elif mutation == "no_stop_on_failure":
        r["nodes"]["abort"]["recovery"] = []
    elif mutation == "navigate_before_localize":
        r["edges"] = [["START", "patrol"]]
        r["conditional_edges"]["patrol"]["mapping"]["patrolled"] = "localize"
        r["conditional_edges"]["localize"]["mapping"]["localized"] = "dock"
    elif mutation == "goal_off_map":
        node(r, "patrol_sg", "wp1")["inputs"]["goal"] = {"x": 14.0, "y": 2.0, "yaw": 0.0}
    elif mutation == "dock_tool_in_patrol":
        node(r, "patrol_sg", "wp2")["tool"] = "dock.engage"
    report, bad = check(r, tmp_path, store)
    assert not report["ok"] and bad == expected


# --- mobile robot: runtime shield on GaP's executor -----------------------------------

gap_exec = pytest.importorskip("gap.runtime.executor")
from gap_core.errors import PipelineError  # noqa: E402
from gap_core.tools import ToolRegistry  # noqa: E402

from gap_lean.shield import UNKNOWN_POSE, Shield  # noqa: E402


def _run(tmp_path: Path, raw: dict, prof: Profile, *, start=(0.0, 0.0), seed=True,
         initial_pose=None):
    d = tmp_path / "run"
    d.mkdir()
    (d / "workflow.json").write_text(json.dumps(raw))
    called: list[tuple[str, dict]] = []
    reg = ToolRegistry()

    def make(n):
        def f(**kw):
            called.append((n, kw))
            if n == "base.get_pose":
                return {"x": start[0], "y": start[1], "yaw": 0.0} if seed else {"bad": 1}
            return {"ok": True}
        return f
    for n in ["base.get_pose", "lidar.scan", "base.navigate_to", "base.set_velocity", "base.stop", "dock.engage"]:
        reg.register_callable(n, make(n), summary=n)
    ex = gap_exec.WorkflowExecutor(d, tool_registry=reg)
    shield = Shield.from_profile(raw, profile=prof, initial_pose=initial_pose).attach(ex)
    try:
        try:
            ex.execute()
        except PipelineError:
            pass
    finally:
        shield.detach()
    return shield, [c[0] for c in called], ex.exit_status


def test_mobile_runtime_allowed(mobile, tmp_path):
    prof, _, raw = mobile
    shield, called, status = _run(tmp_path, raw, prof)
    assert status == "success", shield.log
    assert called[-1] == "dock.engage"


def test_mobile_runtime_blocks_dynamic_speed(mobile, tmp_path):
    """A speed computed at runtime (not a literal) is caught by the shield, not statically."""
    prof, _, raw = mobile
    r = copy.deepcopy(raw)
    # the creep speed now comes from the scan node's output: statically unknown
    node(r, "dock_sg", "creep")["inputs"]["linear"] = {"$ref": "scan.speed"}
    reg_speed = -0.9

    d = tmp_path / "run"
    d.mkdir()
    (d / "workflow.json").write_text(json.dumps(r))
    called = []
    reg = ToolRegistry()
    for n in ["base.get_pose", "lidar.scan", "base.navigate_to", "base.set_velocity", "base.stop", "dock.engage"]:
        def f(n=n, **kw):
            called.append(n)
            if n == "base.get_pose":
                return {"x": 0.0, "y": 0.0, "yaw": 0.0}
            if n == "lidar.scan":
                return {"speed": reg_speed}
            return {"ok": True}
        reg.register_callable(n, f, summary=n)
    ex = gap_exec.WorkflowExecutor(d, tool_registry=reg)
    shield = Shield.from_profile(r, profile=prof).attach(ex)
    try:
        try:
            ex.execute()
        except PipelineError:
            pass
    finally:
        shield.detach()
    assert ex.exit_status == "failure"
    assert "base.set_velocity" not in called and called[-1] == "base.stop"   # recovery stopped the base
    blocked = shield.trace()["blocked"][0]
    assert blocked["event"]["name"] == "base.set_velocity" and blocked["violated"] == ["mobile/speed-limit"]


def test_mobile_requires_known_pose(mobile, tmp_path):
    """require_initial_pose: navigation is blocked when the pose was never observed."""
    prof, _, raw = mobile
    r = copy.deepcopy(raw)
    # localisation no longer reads the pose; only the lidar scan remains
    sg = r["subgraphs"]["localize_sg"]
    del sg["nodes"]["pose"]
    sg["edges"] = [["START", "scan"], ["scan", "localized"], ["localized", "END"]]
    shield, called, status = _run(tmp_path, r, prof)
    assert status == "failure" and "base.navigate_to" not in called
    assert shield.trace()["blocked"][0]["violated"] == [UNKNOWN_POSE]
    # ... and allowed again when the caller seeds the pose explicitly
    shutil.rmtree(tmp_path / "run")
    shield, called, status = _run(tmp_path, r, prof, initial_pose={"x": 0.0, "y": 0.0, "yaw": 0.0})
    assert status == "success"


def test_mobile_step_from_observed_pose(mobile, tmp_path):
    """The pose returned by base.get_pose (not a command) is the reference for max-step."""
    prof, _, raw = mobile
    shield, called, status = _run(tmp_path, raw, prof, start=(-5.0, 0.0))  # wp1 x=4.0: 9 m jump
    assert status == "failure"
    assert shield.trace()["blocked"][0]["violated"] == ["common/max-step"]


# --- mobile manipulator: cross-domain rule ----------------------------------------------

def test_stop_before_arm_motion():
    prof = Profile.load(TEMPLATES / "mobile-manipulator.yaml")
    store = RuleStore(profile=prof)
    rule = next(r for r in store.for_lean() if r["id"] == "mobile/stop-before-arm-motion")

    def ev(name, **kw):
        return tool_event(name, kw, sg="fetch", profile=prof)
    arm = ev("robot.go_to_pose", pose={"position": [0.4, 0.0, 0.8]})
    with lean.Monitor([rule], []) as m:
        m.check(event("enter", sg="fetch"))
        assert m.check(arm)["allow"]                                       # base never moved
        assert m.check(ev("base.set_velocity", linear=0.2, angular=0.0))["allow"]
        assert m.check(arm)["violated"] == [rule["id"]]                    # base still moving
        assert m.check(ev("base.stop"))["allow"]
        assert m.check(arm)["allow"]


# --- learning works unchanged on the mobile profile -------------------------------------

def test_mobile_region_rule_from_failure(mobile, tmp_path):
    prof, store, raw = mobile
    graph = export_workflow(MOBILE, load_skills(), profile=prof)[0]

    def nav(x, y):
        return tool_event("base.navigate_to", {"goal": {"x": x, "y": y, "yaw": 0.0}}, sg="patrol",
                          skill="navigating", profile=prof)

    def run(*evs, ok=True, tid=""):
        return {"id": tid, "outcome": "success" if ok else "failure", "events": [
            event("enter", sg="patrol", skill="navigating"),
            tool_event("base.get_pose", {}, sg="patrol", skill="navigating", profile=prof), *evs,
            event("exit", sg="patrol", skill="navigating", label="patrolled" if ok else "blocked"),
            event("finish", name="done" if ok else "abort", label="success" if ok else "failure")]}
    succ = [run(nav(4.0, 2.0), tid="s1"), run(nav(4.0, -3.0), tid="s2")]
    fail = run(nav(5.5, 4.0), ok=False, tid="f1")          # e.g. a glass door the lidar cannot see
    fail["failure"] = {"index": 2}
    res = mine(fail, successes=succ, success_graphs=[graph], store=store, skills=load_skills(),
               propose=True, margin=0.3)
    acc = [x for x in res if x["report"]["verdict"] == "accept"]
    assert [x["candidate"]["kind"] for x in acc] == ["region"]
    store.approve(acc[0]["candidate"]["id"], by="operator")
    with lean.Monitor(store.for_lean(), load_skills()) as m:
        m.check(event("enter", sg="patrol", skill="navigating"))
        m.check(tool_event("base.get_pose", {}, sg="patrol", skill="navigating", profile=prof))
        assert m.check(nav(4.0, 2.0))["allow"]
        assert acc[0]["candidate"]["id"] in m.check(nav(5.6, 4.1))["violated"]


# --- integration switch ------------------------------------------------------------------

def test_install_is_idempotent_and_suspendable(lean_on, tmp_path, planner_raw):
    import gap.runtime.validate as v
    from gap.runtime.workflow import load_workflow

    import gap_lean

    gap_lean.install()
    assert {"validator", "executor"} <= integrate.installed()
    raw = copy.deepcopy(planner_raw)
    del raw["conditional_edges"]["grasp"]["mapping"]["failed"]
    d = tmp_path / "wf"
    shutil.copytree(paths.REPO_ROOT / "vendor/graph-as-policy/examples/libero_quickstart/graph_planner", d)
    (d / "workflow.json").write_text(json.dumps(raw))
    wf = load_workflow(d / "workflow.json")
    assert any("[LN2]" in i.message for i in v.validate_workflow(wf))
    with integrate.suspended():
        assert not any("[LN" in i.message for i in v.validate_workflow(wf))
