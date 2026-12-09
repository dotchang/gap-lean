"""E1: do GaP's built-in validator and gap-lean catch injected defects?

Base graphs: the 5 GaP example graphs that pass every rule. Each mutation
operator is applied at every applicable site, giving one mutant per site.
Each mutant is checked by

  * GaP   : gap.runtime.validate.validate_workflow (skill + tool registries), errors only
  * +Lean : the same call after gap_lean.install() (GaP's checks + gap-lean LN*)

A mutant counts as detected when at least one error-level issue is reported.
"""

from __future__ import annotations

import copy
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EX = ROOT / "vendor" / "graph-as-policy" / "examples"
OUT = ROOT / "experiments" / "out"
BASES = ["libero_quickstart/graph", "libero_quickstart/graph_planner",
         "real_franka_pick_place/graph", "steered_policy/graph_grasp", "steered_policy/graph_loop"]
ALL = BASES + ["cable_ur/graph", "grocery_fulfillment/sample_generated_graph",
               "grocery_packing/packing_graph"]

import gap_lean  # noqa: E402
from gap_lean import integrate  # noqa: E402

gap_lean.install(ROOT / "gap-lean.yaml", codegen=False)
from gap.agent._catalog import load_codegen_registries  # noqa: E402
from gap.runtime.validate import validate_workflow  # noqa: E402
from gap.runtime.workflow import load_workflow  # noqa: E402

from gap_lean.skills import load_skills  # noqa: E402

SKREG, TOOLREG = load_codegen_registries(ROOT / "vendor" / "open-robot-skills")
SKILLS = {s["name"]: s.get("allowedTools") for s in load_skills()}
ALL_TOOLS = sorted({t for ts in SKILLS.values() if ts for t in ts})


def subgraph_of(raw, top):
    return raw["subgraphs"][raw["nodes"][top]["ref"]]


def insert_first(sg, nid, node):
    sg["nodes"][nid] = node
    firsts = [e for e in sg["edges"] if e[0] == "START"]
    for e in firsts:
        e[0] = nid
    sg["edges"].append(["START", nid])


def insert_after(sg, after, nid, node):
    sg["nodes"][nid] = node
    for e in sg["edges"]:
        if e[0] == after:
            e[0] = nid
    sg["edges"].append([after, nid])


def tops(raw):
    return [n for n, d in raw["nodes"].items() if d.get("type") == "subgraph"]


def start_top(raw):
    return next(b for a, b in raw["edges"] if a == "START")


# --- mutation operators: yield (site, mutant) --------------------------------------

def m_drop_error_route(raw):
    for top in tops(raw):
        sg = subgraph_of(raw, top)
        lab = sg.get("on_error")
        mp = (raw.get("conditional_edges", {}).get(top) or {}).get("mapping") or {}
        if lab and lab in mp:
            r = copy.deepcopy(raw)
            del r["conditional_edges"][top]["mapping"][lab]
            yield f"{top}:{lab}", r


def m_strip_release(raw):
    for n, d in raw["nodes"].items():
        if d.get("type") == "end" and d.get("status") == "failure":
            if any(x.get("tool") == "robot.open_gripper" for x in d.get("recovery", [])):
                r = copy.deepcopy(raw)
                r["nodes"][n]["recovery"] = [x for x in d["recovery"]
                                             if x.get("tool") != "robot.open_gripper"]
                yield n, r


def m_foreign_tool(raw):
    for top in tops(raw):
        sg = subgraph_of(raw, top)
        allowed = SKILLS.get(sg.get("skill"))
        if not allowed:
            continue
        foreign = next((t for t in ALL_TOOLS if t not in allowed and t in TOOLREG), None)
        if foreign is None:
            continue
        r = copy.deepcopy(raw)
        insert_first(subgraph_of(r, top), "mut_foreign", {"type": "tool", "tool": foreign, "inputs": {}})
        yield f"{top}:{foreign}", r


def m_motion_first(raw):
    top = start_top(raw)
    r = copy.deepcopy(raw)
    pose = {"position": [0.4, 0.0, 0.4], "rotation": [1.0, 0.0, 0.0, 0.0]}
    insert_first(subgraph_of(r, top), "mut_move",
                 {"type": "tool", "tool": "robot.go_to_pose", "inputs": {"pose": pose}})
    yield top, r


def m_out_of_workspace(raw):
    for top in tops(raw):
        sg = subgraph_of(raw, top)
        for nid, nd in sg["nodes"].items():
            if nd.get("type") == "tool" and nd.get("tool") == "robot.go_to_pose":
                r = copy.deepcopy(raw)
                pose = {"position": [0.4, 0.0, 2.0], "rotation": [1.0, 0.0, 0.0, 0.0]}
                insert_after(subgraph_of(r, top), nid, "mut_high",
                             {"type": "tool", "tool": "robot.go_to_pose", "inputs": {"pose": pose}})
                yield f"{top}.{nid}", r
                break


def m_dangling_edge(raw):
    """Positive control: a structural defect GaP's own validator is designed to catch."""
    top = start_top(raw)
    r = copy.deepcopy(raw)
    sg = subgraph_of(r, top)
    a = next(e for e in sg["edges"] if e[0] == "START")[1]
    sg["edges"].append([a, "no_such_node"])
    yield top, r


OPS = {
    "drop_error_route": ("on_error の遷移先を削除", m_drop_error_route),
    "strip_release": ("失敗終了の recovery から open_gripper を削除", m_strip_release),
    "foreign_tool": ("スキルの allowed_tools 外のツールを挿入", m_foreign_tool),
    "motion_first": ("観測より前に go_to_pose を挿入", m_motion_first),
    "out_of_workspace": ("作業空間外 (z=2.0 m) への go_to_pose を挿入", m_out_of_workspace),
    "dangling_edge": ("（対照）存在しないノードへの辺を追加", m_dangling_edge),
}


def errors(wf_dir: Path, lean_on: bool, rules: str) -> tuple[list[str], float]:
    integrate.set_enabled(lean_on)
    t = time.perf_counter()
    try:
        wf = load_workflow(wf_dir / "workflow.json")
        iss = validate_workflow(wf, skill_registry=SKREG, tool_registry=TOOLREG)
        errs = [f"{i.node_id}: {i.message}" for i in iss if i.severity == "error"]
    except Exception as exc:  # load failure counts as detection by the GaP loader
        errs = [f"load: {exc}"]
    return errs, time.perf_counter() - t


def materialise(src: Path, raw: dict, tmp: Path) -> Path:
    d = tmp / f"wf{len(list(tmp.iterdir()))}"
    shutil.copytree(src, d)
    (d / "workflow.json").write_text(json.dumps(raw), encoding="utf-8")
    return d


def main() -> None:
    rules = str(ROOT / "rules")
    out = {"originals": [], "mutants": [], "ops": {k: v[0] for k, v in OPS.items()}}
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        for rel in ALL:
            gap_e, _ = errors(EX / rel, False, rules)
            lean_e, dt = errors(EX / rel, True, rules)
            out["originals"].append({"graph": rel, "gap": gap_e, "lean": lean_e, "seconds": dt})
        for rel in BASES:
            raw = json.loads((EX / rel / "workflow.json").read_text(encoding="utf-8"))
            for op, (_, fn) in OPS.items():
                for site, mut in fn(raw):
                    d = materialise(EX / rel, mut, tmp)
                    gap_e, _ = errors(d, False, rules)
                    lean_e, dt = errors(d, True, rules)
                    new = [e for e in lean_e if e not in gap_e]
                    out["mutants"].append({"graph": rel, "op": op, "site": site,
                                           "gap": gap_e, "lean_only": new,
                                           "gap_detect": bool(gap_e), "lean_detect": bool(lean_e),
                                           "seconds": dt})
                    print(f"{op:18s} {rel:34s} {site:40s} GaP={bool(gap_e)!s:5} +Lean={bool(lean_e)}",
                          file=sys.stderr)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "e1_mutations.json").write_text(json.dumps(out, indent=1, ensure_ascii=False),
                                          encoding="utf-8")


if __name__ == "__main__":
    main()
