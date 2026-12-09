"""``gap-lean`` command line.

  gap-lean init [DIR] --profile manipulation|mobile|mobile-manipulator
  gap-lean profile                  resolved profile, active and disabled rules
  gap-lean check WORKFLOW [--json]
  gap-lean feedback WORKFLOW        repair prompt for an LLM agent (empty + exit 0 when OK)
  gap-lean mine FAILURE_TRACE --success-traces DIR [--success-graphs WF ...] [--propose]
  gap-lean rules list | approve ID --by NAME | retire ID --by NAME --reason TEXT
  gap-lean retirements --success-traces DIR
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

from . import traces
from .export import export_workflow
from .feedback import format_feedback
from .miner import mine, suggest_retirements
from .rules import RuleStore
from .skills import load_skills
from .validator import check_workflow, issues_from_report


TEMPLATES = Path(__file__).resolve().parent / "profiles"


def _cmd_init(a: argparse.Namespace) -> int:
    d = Path(a.dir)
    cfg = d / "gap-lean.yaml"
    if cfg.exists() and not a.force:
        print(f"{cfg} exists (use --force to overwrite)", file=sys.stderr)
        return 1
    src = TEMPLATES / f"{a.profile}.yaml"
    d.mkdir(parents=True, exist_ok=True)
    shutil.copy(src, cfg)
    for sub in ("rules/core", "rules/learned"):
        (d / sub).mkdir(parents=True, exist_ok=True)
        (d / sub / ".gitkeep").touch()
    print(f"wrote {cfg} (template: {a.profile}); edit groups/params/tools for your robot,")
    print("then: gap-lean profile   # shows which pack rules are active / disabled")
    return 0


def _cmd_profile(a: argparse.Namespace) -> int:
    store = RuleStore(a.rules) if a.rules else RuleStore()
    print(json.dumps(store.profile.describe(), indent=2, ensure_ascii=False))
    print("\nactive rules:")
    for r in store.for_lean():
        print(f"  {r['status']:12s} {r['id']:40s} {r.get('description', '')}")
    dis = store.disabled()
    if dis:
        print("\ndisabled rules:")
        for d in dis:
            print(f"  {d['id']:40s} {d['reason']}")
    return 0


def _cmd_check(a: argparse.Namespace) -> int:
    store = RuleStore(a.rules) if a.rules else RuleStore()
    report, notes = check_workflow(a.workflow, store=store)
    if a.json:
        print(json.dumps({"report": report, "notes": notes}, indent=2, ensure_ascii=False))
    else:
        proved = [r["id"] for r in report["rules"] if r["status"] == "proved"]
        print(f"graph {report['graph']!r}: {'OK' if report['ok'] else 'REJECTED'}")
        print(f"  proved ({len(proved)}): {', '.join(proved)}")
        print(f"  liveness: {report['liveness']['status']}")
        for i in issues_from_report(report, notes):
            print(f"  {i}")
    return 0 if report["ok"] else 1


def _cmd_feedback(a: argparse.Namespace) -> int:
    store = RuleStore(a.rules) if a.rules else RuleStore()
    report, notes = check_workflow(a.workflow, store=store)
    errors = [i for i in issues_from_report(report, notes) if i.severity == "error"]
    text = format_feedback(errors, store=store)
    if text:
        print(text)
    return 1 if text else 0


def _cmd_mine(a: argparse.Namespace) -> int:
    store = RuleStore(a.rules) if a.rules else RuleStore()
    skills = load_skills()
    failure = traces.load(a.failure)
    successes = traces.load_dir(a.success_traces) if a.success_traces else []
    graphs = [export_workflow(w, skills)[0] for w in (a.success_graphs or [])]
    res = mine(failure, successes=successes, success_graphs=graphs, store=store, skills=skills,
               margin=a.margin, propose=a.propose)
    for r in res:
        c, rep = r["candidate"], r["report"]
        mark = "stored as provisional" if r["stored"] else ""
        print(f"[{rep['verdict']}] {c['id']} ({c['kind']}, {rep.get('staticScope', '?')}) {mark}")
        print(f"    {c['description']}")
        for reason in rep.get("reasons", []):
            print(f"    - {reason}")
    return 0


def _cmd_rules(a: argparse.Namespace) -> int:
    store = RuleStore(a.rules) if a.rules else RuleStore()
    if a.action == "list":
        for r in store.all():
            print(f"{r['status']:12s} {r['id']:45s} {r.get('description', '')}")
    elif a.action == "approve":
        store.approve(a.id, by=a.by)
        print(f"approved {a.id}")
    elif a.action == "retire":
        store.retire(a.id, by=a.by, reason=a.reason)
        print(f"retired {a.id}")
    return 0


def _cmd_retirements(a: argparse.Namespace) -> int:
    store = RuleStore(a.rules) if a.rules else RuleStore()
    succ = traces.load_dir(a.success_traces)
    for s in suggest_retirements(store, succ, load_skills(), rejection_threshold=a.threshold):
        print(f"{s['id']}: {s['reason']} {s['evidence'][:3]}")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="gap-lean")
    p.add_argument("--config", help="gap-lean.yaml (default: $GAP_LEAN_CONFIG or the nearest one)")
    p.add_argument("--rules", help="rules directory (default: the profile's `rules`)")
    sub = p.add_subparsers(dest="cmd", required=True)

    i = sub.add_parser("init")
    i.add_argument("dir", nargs="?", default=".")
    i.add_argument("--profile", choices=sorted(x.stem for x in TEMPLATES.glob("*.yaml")),
                   default="manipulation")
    i.add_argument("--force", action="store_true")
    i.set_defaults(fn=_cmd_init)

    pr = sub.add_parser("profile")
    pr.set_defaults(fn=_cmd_profile)

    c = sub.add_parser("check")
    c.add_argument("workflow")
    c.add_argument("--json", action="store_true")
    c.set_defaults(fn=_cmd_check)

    f = sub.add_parser("feedback")
    f.add_argument("workflow")
    f.set_defaults(fn=_cmd_feedback)

    m = sub.add_parser("mine")
    m.add_argument("failure")
    m.add_argument("--success-traces")
    m.add_argument("--success-graphs", nargs="*")
    m.add_argument("--margin", type=float, default=0.02)
    m.add_argument("--propose", action="store_true", help="store accepted candidates as provisional")
    m.set_defaults(fn=_cmd_mine)

    r = sub.add_parser("rules")
    r.add_argument("action", choices=["list", "approve", "retire"])
    r.add_argument("id", nargs="?")
    r.add_argument("--by", default="")
    r.add_argument("--reason", default="")
    r.set_defaults(fn=_cmd_rules)

    t = sub.add_parser("retirements")
    t.add_argument("--success-traces", required=True)
    t.add_argument("--threshold", type=int, default=5)
    t.set_defaults(fn=_cmd_retirements)

    a = p.parse_args(argv)
    if a.config:
        from .profile import set_current

        set_current(a.config)
    if a.cmd == "rules" and a.action in ("approve", "retire") and (not a.id or not a.by):
        p.error("approve/retire need ID and --by")
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
