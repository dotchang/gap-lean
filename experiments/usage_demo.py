"""Usage demo: the mobile_patrol example on GaP's real WorkflowExecutor with a simulated base.

Five scenarios, each run with the Lean shield (profile examples/mobile_patrol/gap-lean.yaml):
  A  normal patrol + docking
  B  the second waypoint comes from a perception output at runtime and lands in the keep-out zone
  C  the docking creep speed is computed at runtime (0.9 m/s > 0.5)
  D  localisation forgot base.get_pose: the shield does not know where the robot is
  E  the robot starts 7 m from the first waypoint (max_step 6 m per command)

Writes out/usage_demo.json (shield logs + simulated trajectory) for the report and video.
"""

from __future__ import annotations

import copy
import json
import shutil
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EX = ROOT / "examples" / "mobile_patrol"
OUT = ROOT / "experiments" / "out"

from gap.runtime.executor import WorkflowExecutor  # noqa: E402
from gap_core.errors import PipelineError  # noqa: E402
from gap_core.tools import ToolRegistry  # noqa: E402

import gap_lean  # noqa: E402
from gap_lean import profile  # noqa: E402
from gap_lean.shield import Shield  # noqa: E402

TOOLS = ["base.get_pose", "lidar.scan", "base.navigate_to", "base.set_velocity", "base.stop", "dock.engage"]


def scenario(key: str, raw: dict) -> tuple[dict, dict]:
    r = copy.deepcopy(raw)
    scan = {}
    if key == "B":
        r["subgraphs"]["patrol_sg"]["nodes"]["wp2"]["inputs"]["goal"] = {"$ref": "wp1.next_goal"}
        scan["next_goal"] = {"x": 2.6, "y": 0.4, "yaw": 3.14}
    if key == "C":
        r["subgraphs"]["dock_sg"]["nodes"]["creep"]["inputs"]["linear"] = {"$ref": "scan.speed"}
        scan["speed"] = -0.9
    if key == "D":
        sg = r["subgraphs"]["localize_sg"]
        del sg["nodes"]["pose"]
        sg["edges"] = [["START", "scan"], ["scan", "localized"], ["localized", "END"]]
    return r, scan


def run(key: str, raw: dict, prof) -> dict:
    r, extra = scenario(key, raw)
    pose = {"x": -3.0, "y": 1.0} if key == "E" else {"x": -1.5, "y": 0.5}
    traj = [dict(pose, t="start")]
    calls = []
    reg = ToolRegistry()

    def make(n):
        def f(**kw):
            calls.append({"tool": n, "args": kw})
            if n == "base.get_pose":
                return {"x": pose["x"], "y": pose["y"], "yaw": 0.0}
            if n == "lidar.scan":
                return {"speed": extra.get("speed", -0.1)}
            if n == "base.navigate_to":
                pose.update(x=kw["goal"]["x"], y=kw["goal"]["y"])
                traj.append(dict(pose, t=n))
                return {"ok": True, "next_goal": extra.get("next_goal")}
            if n == "base.set_velocity":
                pose["x"] += kw["linear"] * kw.get("duration", 1.0)
                traj.append(dict(pose, t=n))
            if n == "base.stop":
                traj.append(dict(pose, t=n))
            return {"ok": True}
        return f
    for n in TOOLS:
        reg.register_callable(n, make(n), summary=n)
    with tempfile.TemporaryDirectory() as td:
        d = Path(td) / "wf"
        shutil.copytree(EX, d)
        (d / "workflow.json").write_text(json.dumps(r), encoding="utf-8")
        ex = WorkflowExecutor(d, tool_registry=reg)
        shield = Shield.from_profile(r, profile=prof).attach(ex)
        try:
            try:
                ex.execute()
            except PipelineError:
                pass
        finally:
            shield.detach()
    return {"key": key, "status": ex.exit_status, "log": shield.log, "calls": calls, "traj": traj}


def main():
    prof = profile.set_current(EX / "gap-lean.yaml")
    gap_lean.install(EX / "gap-lean.yaml", codegen=False)
    raw = json.loads((EX / "workflow.json").read_text(encoding="utf-8"))
    res = [run(k, raw, prof) for k in "ABCDE"]
    OUT.mkdir(exist_ok=True)
    (OUT / "usage_demo.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    for x in res:
        blocked = [(e["event"]["name"], e["violated"]) for e in x["log"] if not e["executed"]]
        print(x["key"], x["status"], [c["tool"] for c in x["calls"]], blocked)


if __name__ == "__main__":
    main()
