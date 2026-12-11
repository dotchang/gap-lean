# Integration Guide for Other GaP Projects

English | [日本語](integration.ja.md)

gap-lean can be added to any project that uses GaP in the following three steps. No patches to GaP itself are required.

1. Install the package and build the Lean checker.
2. Put a `gap-lean.yaml` (robot profile) in the project.
3. Call `gap_lean.install()` once at startup.

The rules are written as "generic packs that do not depend on tool names". The profile maps them onto the project's actual tool names, how coordinates are read, and numeric parameters. The same checker and the same proofs are used for both manipulation and mobile robots.

## 1. Installation

```bash
pip install -e path/to/gap-lean/python          # gap_lean package (bundles packs and templates)
(cd path/to/gap-lean/lean && lake build gaplean) # Lean checker. Specify its location with GAP_LEAN_EXE or lean_exe:
cd my-gap-project
gap-lean init --profile mobile                   # creates gap-lean.yaml and rules/{core,learned}
gap-lean profile                                 # shows the active rules, and the rules disabled due to missing bindings
```

There are three templates (`python/gap_lean/profiles/`).

| Template | Packs | Intended for |
|---|---|---|
| `manipulation` | common + manipulation | Arm + gripper (GaP's standard `robot.*` tools) |
| `mobile` | common + mobile | Wheeled mobile robot (2D navigation, velocity commands) |
| `mobile-manipulator` | common + manipulation + mobile | Mobile base + arm |

The only thing the application has to do is the following one line.

```python
import gap_lean
gap_lean.install()            # reads ./gap-lean.yaml (or $GAP_LEAN_CONFIG)
```

`install()` wraps four places in GaP at runtime. All of them are idempotent, and if GaP has already been patched, the corresponding part does nothing.

| Wrapped location | Effect |
|---|---|
| `validate_workflow` | Adds LN0–LN7 to GaP's own validation. Applies to `gap run --validate-only`, `execute()`, and code-generation validation alike |
| `WorkflowExecutor._run_subgraph` / `_run_recovery` | Passes enter / exit / finish events to the shield |
| `subgraph_runner._structural_subgraph_errors` | When a subgraph is created, returns local-rule violations to the agent together with counterexamples |
| `multi_agent._codegen_attempt` | On regeneration, inserts the errors remaining from the previous attempt into every agent's instructions |

The runtime shield is used as follows.

```python
from gap_lean.shield import Shield
shield = Shield.from_profile(wf_dir, initial_pose=robot_pose).attach(executor)
executor.execute(); shield.save_trace("run.json")      # on failure, pass it to gap-lean mine
```

Inside `gap_lean.integrate.suspended()`, the additional Lean checks can be temporarily turned off (useful for comparative experiments, for example).

## 2. Profile `gap-lean.yaml`

```yaml
robot: patrol-bot
packs: [common, mobile]
rules: ./rules                 # core/ (project-specific invariant rules) and learned/ (learned rules)
skills: [./skills]             # automatically turns gap.allowed_tools in SKILL.md into rules
groups:                        # vocabulary referenced by the packs → actual tool names (a trailing * is a prefix match)
  motion: [base.navigate_to, base.set_velocity]
  sense: [base.get_pose, lidar.scan]
  fail_safe: [base.stop]
params:                        # numeric values referenced by the packs
  workspace: {lo: [-10, -10, -0.1], hi: [10, 10, 0.1]}
  keep_out: [{lo: [2, -1, -1], hi: [3, 1, 1]}]
  max_speed: 0.5
tools:                         # how to read "position" and "scalar quantities" from tool arguments
  base.navigate_to: {position: {arg: goal, fields: [x, y], fill: [0]}}
  base.set_velocity: {qty: {speed: {arg: linear, abs: true}}}
  "*": {position: {arg: [pose, target_pose, goal_pose]}}
state:
  pose_tool: base.get_pose     # updates the shield's "current position" from this tool's return value
  result: {arg: null, fields: [x, y], fill: [0]}
  require_initial_pose: true   # blocks position-bearing commands until the position is known
disable: []                    # pack rules explicitly disabled (subject to review)
```

**Rules without bindings are not silently weakened; they are shown as "disabled".** If a group or parameter referenced by a pack rule is missing from the profile, that rule is disabled and is listed by `gap-lean profile` with the reason. Example: on a mobile robot without an arm, `mobile/stop-before-arm-motion` is shown as `unbound group 'arm_motion'`.

**Reading positions (`tools.*.position`)**
- `arg`: the argument name. A dot-separated path can also be used. If several are listed, the first one found is used.
- `field`: a part within that value.
- `fields`: the sequence of component names (e.g. `[x, y]`).
- `fill`: values used to fill in missing components. For 2D, `fill: [0]` sets z = 0.
- If nothing is specified, GaP's `Se3Pose` (`{"position": [...]}`) and arrays `[x, y, z]` are read.

**Scalar quantities (`tools.*.qty`)**
- Written in the form `{name: {arg, abs, scale}}`. The name is used in a rule's `hasQty` / `qtyIn`.
- Static checking reads only values written as literals (values given by `$ref` are not read). At runtime, the actual arguments are read.

**Scope of guarantees for positions and scalar quantities**
- For rules that do not depend on pose or scalar quantities, a static proof carries over directly to concrete executions (`certOK_sound_concrete`).
- For rules that do depend on them, only literal values are checked statically, and runtime values are enforced by the shield (`staticScope: partial-runtime-enforced`).

**`require_initial_pose`**
- Experiment 2 (runtime shield) found a problem where the first command of each run slipped past the step-size check. This setting is the countermeasure.
- The current position reaches the shield in one of the following ways: passing `initial_pose=`, the return value of `state.pose_tool`, or an executed command.
- If a position-bearing command arrives while the position is unknown, it is blocked as `shield/initial-pose-unknown`.
- `true` is recommended on real robots.

## 3. Rule packs

| ID | Scope | Required bindings | Description |
|---|---|---|---|
| `common/sense-before-motion` | Static | groups `motion`, `sense` | Observe at least once before moving |
| `common/failure-runs-fail-safe` | Static | group `fail_safe` | A recovery that ends in failure performs a fail-safe action (opening the gripper, stopping, etc.) |
| `common/workspace` | Static + runtime | param `workspace` | Commanded positions lie inside the workspace box |
| `common/max-step` | Runtime | param `max_step` | The change between consecutive commanded positions is within `max_step` on each axis |
| `manipulation/plan-before-trajectory` | Runtime | groups `plan`, `execute_plan` | Trajectory execution only after planning within the same visit |
| `manipulation/grip-force-limit` | Static + runtime | param `max_grip_force` (+ qty `grip_force`) | Upper limit on grip force |
| `mobile/speed-limit` | Static + runtime | param `max_speed` (+ qty `speed`) | Upper limit on translational speed |
| `mobile/yaw-rate-limit` | Static + runtime | param `max_yaw_rate` (+ qty `yaw_rate`) | Upper limit on yaw (turning) rate |
| `mobile/keep-out-zones` | Static + runtime | param `keep_out` (list of boxes) | Do not target keep-out zones |
| `mobile/stop-before-arm-motion` | Static + runtime | groups `base_motion`, `base_stop`, `arm_motion` | After the base has been moved by a velocity command, stop it before moving the arm |

In addition to this table, `skill-allowed-tools:<skill>` rules are generated automatically from each skill's `allowed_tools`.

**Project-specific rules**
- Place them in `rules/core/*.json`. The format is the same as in `docs/design.md` §2.
- `{"group": ...}` / `{"param": ...}` / `{"poseInAny": ...}` can also be used.
- Rules with `status: core` cannot be deleted.

**Rules learned from failures** (`gap-lean mine`)
- They go into `rules/learned/`.
- The learner reads positions and scalar quantities through the profile, so it works on mobile robots as is (`tests/test_profiles.py::test_mobile_region_rule_from_failure`).

**Custom packs**
- Put rule JSON files in `python/gap_lean/packs/<name>/` and add the name to the profile's `packs:`.
- Examples: outdoor robots, drones (3D no-fly zones, altitude limits), human-robot collaboration (speed and force limits expressed with `qty`).

## 4. Example: mobile robot (`examples/mobile_patrol/`)

Three subgraphs: localization → patrol of 2 waypoints → docking. A failure termination executes `base.stop`. The tool names are illustrative placeholders; map them to your actual connector in the profile.

```bash
cd examples/mobile_patrol && gap-lean check .    # 9 rules are proved
```

`tests/test_profiles.py` verifies the following with this example.

| Kind | Case | Result |
|---|---|---|
| Static (mutation) | Goal inside a keep-out zone | Rejected by `mobile/keep-out-zones` |
| Static (mutation) | Literal speed of 1.2 m/s | Rejected by `mobile/speed-limit` |
| Static (mutation) | Failure termination without a stop | Rejected by `common/failure-runs-fail-safe` |
| Static (mutation) | Moving before localization | Rejected by `common/sense-before-motion` |
| Static (mutation) | Goal outside the map | Rejected by `common/workspace` |
| Static (mutation) | Using a docking tool in the patrol skill | Rejected by `skill-allowed-tools:navigating` |
| Runtime (GaP executor) | A speed determined at runtime (`$ref`) exceeds the limit | The shield blocks it and control passes to `base.stop` in the recovery |
| Runtime (GaP executor) | Moving without calling `base.get_pose` | Blocked by `shield/initial-pose-unknown`. Passes if `initial_pose=` is given |
| Runtime (GaP executor) | A goal 9 m away from the position obtained by `base.get_pose` | Blocked by `common/max-step` |
| Base + arm | Moving the arm while the base is moving | Rejected by `mobile/stop-before-arm-motion`. Allowed after `base.stop` |

## 5. Limitations

- Geometry is limited to axis-aligned boxes. Polygonal regions and orientation (yaw / attitude) constraints are approximated by combinations of boxes or by scalar quantities (`qty`).
- Continuous dynamics (braking distance, collisions) are not handled. Speed and force are checked as upper bounds on the commanded values.
- GaP itself does not yet have a mobile-robot connector. The tools in `examples/mobile_patrol` have placeholder names, and the tests use stub tools.
- Because `install()` wraps private GaP functions (such as `_run_subgraph`), it needs to be updated when the GaP version changes.
  - In the long term, it would be preferable to have hooks equivalent to `patches/gap-lean-*.patch` merged into GaP itself (the diff against the relevant parts of GaP totals about 100 lines).
  - Version confirmed to work: GaP `e572392`.
