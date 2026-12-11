# gap-lean: machine-checked behaviour rules for Graph-as-Policy robots (Lean 4, PoC)

English | [日本語](README.ja.md)

[Graph-as-Policy (GaP)](https://github.com/graph-robots/graph-as-policy) runs robots with computation graphs that LLM agents generate. gap-lean writes the behaviour rules those graphs and their execution must obey as formulas in Lean 4. It enforces them in four places.

1. **Static verification.** A checker whose soundness is proved in Lean confirms that a generated graph obeys every rule on *every* execution path. Routers and scripts may take any branch, and `on_error` may fire at any node. If a rule can be broken, the checker returns a concrete counterexample path.
2. **Runtime shield.** Every tool call passes through the same Lean monitor before it reaches the robot. A command that would break a rule is never executed, and the call is routed to the graph's own failure path instead.
3. **Repair loop for the code generator.** Lean's counterexamples and fix hints are fed back to GaP's codegen agents, both when a subgraph is retried and when the whole graph is regenerated.
4. **Learning from failures.** Failed runs propose "don't do this" rules. Lean checks each candidate: it must reject the failure, accept every known success, and be consistent with the core rules. A human then approves it. Rules that contradict later successes become candidates for retirement.

Rules are **data**, not proofs. The checker is proved sound once, so adding a rule, including a learned one, needs no new proof. Adding rules can only make the accepted set smaller (monotonicity is proved too).

[![Mobile robot example: the Lean shield blocks a keep-out goal, an over-speed command and a move with unknown pose](examples/mobile_patrol/media/shield_demo_en.gif)](examples/mobile_patrol/)

*Above: [examples/mobile_patrol](examples/mobile_patrol/) running on GaP's real `WorkflowExecutor` (the robot base is simulated). The allow/block decisions on the right are the Lean monitor's actual output.*

## Use it in any GaP project

The Lean checker and its proofs are the same for a manipulator and for a mobile robot. What differs per robot is a **profile** (`gap-lean.yaml`). It maps the generic rule packs to your tool names and limits, and says how to read positions and speeds from tool arguments. GaP itself is not modified.

```bash
pip install -e path/to/gap-lean/python
(cd path/to/gap-lean/lean && lake build gaplean)   # or point GAP_LEAN_EXE / lean_exe: at a build

cd my-gap-project
gap-lean init --profile mobile      # manipulation | mobile | mobile-manipulator
gap-lean profile                    # active rules, and rules disabled for a missing binding
gap-lean check path/to/graph        # prove the rules, or get counterexamples
```

```python
import gap_lean
gap_lean.install()   # once at start-up: validator, codegen repair loop and executor hooks

from gap_lean.shield import Shield
shield = Shield.from_profile(wf_dir, initial_pose=pose).attach(executor)
executor.execute()
shield.save_trace("run.json")   # feed failures to `gap-lean mine`
```

`install()` wraps four GaP functions at runtime. It is idempotent and is skipped where GaP is already patched. The four functions are:

- `validate_workflow`: the static checks are added to `gap run --validate-only`, to `execute()` and to codegen validation.
- The executor's subgraph and recovery runners: feed enter/exit/finish events to the shield.
- The subgraph agent's structural check: local-rule counterexamples go back to the agent.
- The codegen attempt: residual errors go into every agent's prompt on regeneration.

### A profile in brief

```yaml
packs: [common, mobile]
groups:                       # pack vocabulary -> your tools (trailing * = prefix)
  motion: [base.navigate_to, base.set_velocity]
  sense: [base.get_pose, lidar.scan]
  fail_safe: [base.stop]
params:
  workspace: {lo: [-10, -10, -0.1], hi: [10, 10, 0.1]}
  keep_out: [{lo: [2, -1, -1], hi: [3, 1, 1]}]
  max_speed: 0.5
tools:                        # how to read a position / scalar quantity from arguments
  base.navigate_to: {position: {arg: goal, fields: [x, y], fill: [0]}}
  base.set_velocity: {qty: {speed: {arg: linear, abs: true}}}
state:
  pose_tool: base.get_pose    # its result tells the shield where the robot is
  require_initial_pose: true  # block positioned commands until the pose is known
```

A pack rule whose group or parameter is not bound is reported as **disabled**, never silently weakened. For example, on a base without an arm, `mobile/stop-before-arm-motion` is reported with `unbound group 'arm_motion'`.

### Bundled rule packs

| Rule | Checked | Needs | Meaning |
|---|---|---|---|
| `common/sense-before-motion` | static | groups `motion`, `sense` | observe at least once before moving |
| `common/failure-runs-fail-safe` | static | group `fail_safe` | a failure end runs a fail-safe action (open gripper, stop) in its recovery |
| `common/workspace` | static + runtime | param `workspace` | commanded positions stay inside the workspace box |
| `common/max-step` | runtime | param `max_step` | consecutive commanded positions differ by at most `max_step` per axis |
| `manipulation/plan-before-trajectory` | runtime | groups `plan`, `execute_plan` | execute a trajectory only after planning it in the same visit |
| `manipulation/grip-force-limit` | static + runtime | param `max_grip_force` | grip force limit |
| `mobile/speed-limit` | static + runtime | param `max_speed` | linear speed limit |
| `mobile/yaw-rate-limit` | static + runtime | param `max_yaw_rate` | yaw rate limit |
| `mobile/keep-out-zones` | static + runtime | param `keep_out` (list of boxes) | never target a keep-out zone |
| `mobile/stop-before-arm-motion` | static + runtime | groups `base_motion`, `base_stop`, `arm_motion` | after driving the base by velocity, stop it before moving the arm |

The `allowed_tools` of each skill (`gap.allowed_tools` in `SKILL.md`) also become rules automatically. Project rules go in `rules/core/*.json` and may use the same `{"group": …}` / `{"param": …}` placeholders. Static checks read only literal values; values computed at runtime (`$ref`) are checked by the shield.

## Examples

- [examples/mobile_patrol](examples/mobile_patrol/) is a wheeled robot that localises, patrols two waypoints and docks. It comes with a Mermaid diagram of the graph, six broken variants and the rule that catches each, and five runtime scenarios with pictures.
- The GaP examples (Franka / LIBERO manipulation) are checked with the profile at the repository root, [`gap-lean.yaml`](gap-lean.yaml). For example: `gap-lean check vendor/graph-as-policy/examples/libero_quickstart/graph_planner`.

## Results from the experiments in `experiments/`

| Experiment | Without gap-lean | With gap-lean |
|---|---|---|
| E1: 55 mutated versions of 8 GaP example graphs (missing fail-safe, forbidden tool, out-of-workspace pose, …) | GaP's own validator catches 5 | Lean catches all 55 |
| E2: 2,488 commands, 172 injected faults, executed with and without the shield | 287 unsafe commands executed | 0 executed (with the initial pose known) |
| E3: collisions over 100 runs while learning rules from failures | 22 | 2 (learning with a success window) |

E1 also rejects 3 of the 8 *unmodified* GaP examples, each for a real issue:

- a failure end that never opens the gripper;
- exit labels with no route;
- a perception script calling a tool outside its skill's `allowed_tools`.

The figures and the video are generated by the scripts in `experiments/` (`e1_mutations.py`, `e2_shield.py`, `e3_learning.py`, `usage_demo.py`).

## Repository layout

```
lean/                     Lean 4.36 project (no Mathlib)
  GapLean/Basic.lean        rational positions and boxes, events (with scalar quantities)
  GapLean/PastLTL.lean      past-time LTL, semantics Sat, incremental monitor (Mon.run_v)
  GapLean/Model.lean        abstract graph model and its transition semantics
  GapLean/Check.lean        certificate checker (certOK_sound, live_sound, missingRoutes_sound) + search
  GapLean/Rules.lean        rules as data, JSON, monotonicity
  GapLean/Shield.lean       shield safety (shieldRun_safe), implementation correctness (monAllows_eq)
  GapLean/Api.lean          check / rules-check / eval-traces / monitor over JSON
python/gap_lean/          export, Lean bridge, validator (LN1-LN7), feedback, shield, rules, miner, cli
python/gap_lean/packs/    generic rule packs: common / manipulation / mobile
python/gap_lean/profiles/ profile templates: manipulation / mobile / mobile-manipulator
gap-lean.yaml             profile for the GaP examples (Franka / LIBERO)
rules/core, rules/learned project rules and learned rules (provisional -> active -> retired)
examples/mobile_patrol/   mobile robot example
experiments/              evaluation scripts, outputs and an HTML report
patches/                  optional: the same hooks as source patches to GaP
agent/                    guide for coding agents working with gap-lean
docs/                     survey, design and theorems, integration guide (English; *.ja.md in Japanese)
```

## Setup and tests

```bash
bash scripts/setup.sh                 # fetch pinned GaP + skills into vendor/, lake build, Python env
cd lean && lake exe gaplean-test      # Lean-side tests
lake env lean test/Axioms.lean        # main theorems depend on no sorry
cd ../python && .venv/Scripts/python -m pytest -q   # use .venv/bin/python on Linux/macOS
```

Other commands:

```bash
gap-lean feedback <graph_dir>         # the repair instructions an LLM agent would receive
gap-lean mine failure.json --success-traces traces/ok --success-graphs g1 g2 --propose
gap-lean rules list | approve <id> --by <name>
gap-lean retirements --success-traces traces/ok
```

## Scope and limits

- **What is proved.** Rules that do not depend on positions or quantities (ordering, fail-safe actions, allowed tools) hold on every concrete run once they are proved statically (`certOK_sound_concrete`). Rules that depend on positions or quantities are checked statically on literal values and enforced at runtime by the shield.
- **What is not proved.** Whether the rules themselves are right; this is why learned rules need human approval. Also the gap between the abstract model and the real robot.
- **Geometry.** Regions are axis-aligned boxes. Continuous dynamics such as braking distance and collisions are out of scope; speed and force are checked as limits on the commanded values.
- **GaP versions.** `install()` wraps internal GaP functions and is verified against GaP `e572392`. Upstreaming the hooks in `patches/` (about 100 lines) would make this robust.
- **Mobile tools.** GaP has no mobile-base connector yet, so the mobile example uses placeholder tool names and stub tools.

## Third-party software

- [Graph-as-Policy](https://github.com/graph-robots/graph-as-policy) (`e572392`) and [open-robot-skills](https://github.com/graph-robots/open-robot-skills) (`752dfbd`) are not included in this repository. `scripts/setup.sh` fetches them into `vendor/`. Both ship an Apache License 2.0 `LICENSE` file; GaP's `NOTICE.md` states MIT.
- `patches/` contains diffs to GaP files, provided under the same terms as the upstream files (see `patches/README.md`).
- Everything in `experiments/` (numbers, video, images) is generated by this repository's scripts.
