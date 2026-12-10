# mobile_patrol: patrol and docking with a mobile robot

English | [日本語](README.ja.md)

This example shows that gap-lean's rules carry over to robots other than manipulators with nothing more than a profile (`gap-lean.yaml`). The robot localises, patrols two waypoints and returns to its charging dock. Rules proved in Lean act twice:

- **When the graph is built (static check).** gap-lean proves that every execution path of the graph obeys the rules, or returns a counterexample path.
- **While the robot runs (runtime shield).** Values computed at runtime are checked just before each command is sent.

![The shield in action (5 scenarios)](media/shield_demo_en.gif)

*This graph run five ways on GaP's real `WorkflowExecutor`; the robot base is simulated by stub tools. The allow/block decisions on the right are the Lean monitor's actual output. The original video (mp4) is [`experiments/out/usage_demo_en.mp4`](../../experiments/out/usage_demo_en.mp4).*

> The tool names (`base.navigate_to` and so on) are placeholders: GaP has no mobile-base connector yet. On a real robot, map them to your connector's tools in the profile.

## The graph

```mermaid
flowchart LR
  subgraph localize [localize - skill: localizing]
    direction LR
    l1[base.get_pose] --> l2[lidar.scan]
  end
  subgraph patrol [patrol - skill: navigating]
    direction LR
    p1["base.navigate_to<br/>wp1 (4, 2)"] --> p2["base.navigate_to<br/>wp2 (4, -3)"]
  end
  subgraph dock [dock - skill: docking]
    direction LR
    d1["base.navigate_to<br/>(0.5, 0)"] --> d2[lidar.scan] --> d3["base.set_velocity<br/>linear -0.1"] --> d4[base.stop] --> d5[dock.engage]
  end
  START([START]) --> localize
  localize -- localized --> patrol
  patrol -- patrolled --> dock
  dock -- docked --> done(["done: success"])
  localize -- lost --> abort(["abort: failure<br/>recovery: base.stop"])
  patrol -- blocked --> abort
  dock -- failed --> abort

  classDef bad fill:#fde2e1,stroke:#d7261e,color:#7a0e0a;
  class abort bad;
```

The map has a box-shaped keep-out zone at x = 2–3 m, y = −1–1 m (red hatching in the pictures below).

## Files

| File | Contents |
|---|---|
| [`workflow.json`](workflow.json) | The GaP graph: 3 subgraphs; the failure end runs `base.stop` |
| [`gap-lean.yaml`](gap-lean.yaml) | The profile: role names (`motion`, `sense`, `fail_safe`, …) mapped to tools, keep-out zone, speed limit, and how to read positions and speeds from tool arguments |
| [`skills/*/SKILL.md`](skills/) | Tools each skill may use (`gap.allowed_tools`); these become Lean rules automatically |
| `rules/core`, `rules/learned` | Project rules and rules learned from failures (empty to start with) |

The essentials of the profile:

```yaml
packs: [common, mobile]
groups:
  motion: [base.navigate_to, base.set_velocity]
  sense: [base.get_pose, lidar.scan]
  fail_safe: [base.stop]
params:
  keep_out: [{lo: [2.0, -1.0, -1], hi: [3.0, 1.0, 1]}]
  max_speed: 0.5      # m/s
  max_step: 6.0       # m per command, per axis
tools:
  base.navigate_to: {position: {arg: goal, fields: [x, y], fill: [0]}}
  base.set_velocity: {qty: {speed: {arg: linear, abs: true}}}
state:
  pose_tool: base.get_pose
  require_initial_pose: true
```

## Try it

```bash
bash scripts/setup.sh          # once: Lean build and Python environment
cd examples/mobile_patrol
gap-lean profile               # 7 active rules, 1 disabled (arm_motion is not bound)
gap-lean check .
```

```text
graph 'mobile_patrol': OK
  proved (9): common/failure-runs-fail-safe, common/sense-before-motion, common/workspace,
    mobile/keep-out-zones, mobile/speed-limit, mobile/yaw-rate-limit,
    skill-allowed-tools:docking, skill-allowed-tools:localizing, skill-allowed-tools:navigating
  liveness: proved
```

## Static check: break the graph and see what catches it

Each row edits `workflow.json` and runs `gap-lean check .`. All six are automated in [`python/tests/test_profiles.py`](../../python/tests/test_profiles.py).

| Edit | Caught by |
|---|---|
| Move wp2's goal to (2.5, 0), inside the keep-out zone | `mobile/keep-out-zones` |
| Set the docking speed to `linear: -1.2` | `mobile/speed-limit` |
| Empty the `abort` recovery | `common/failure-runs-fail-safe` |
| Patrol before localising | `common/sense-before-motion` |
| Move wp1 off the map, to (14, 2) | `common/workspace` |
| Use `dock.engage` inside the patrol skill | `skill-allowed-tools:navigating` |

A rejection comes with a concrete path to the violation. After `gap_lean.install()`, GaP's codegen agents receive the same counterexamples as repair instructions.

```text
graph 'mobile_patrol': REJECTED
  [error] patrol: [LN1] rule mobile/keep-out-zones violated on path: ... -> enter patrol
          -> patrol:base.navigate_to @ ['4', '2', '0'] -> patrol:base.navigate_to @ ['5/2', '0', '0']
  [error] dock: [LN1] rule mobile/speed-limit violated on path: ... -> dock:lidar.scan
          -> dock:base.set_velocity speed=1.2 yaw_rate=0
```

## Runtime shield: stopping values computed at runtime

The static check cannot see values computed at runtime (`$ref`), such as perception results. The shield asks Lean just before arguments reach a tool. A blocked command is never sent to the robot; the call goes to GaP's own failure path instead (`on_error` → `abort` → `base.stop`).

| | |
|---|---|
| ![A](media/usage_A_en.png) **A Normal**: everything allowed, docking succeeds | ![B](media/usage_B_en.png) **B** The next waypoint, taken from perception output, is (2.6, 0.4), inside the keep-out zone → blocked by `mobile/keep-out-zones` |
| ![C](media/usage_C_en.png) **C** The docking speed is computed at runtime as 0.9 m/s (limit 0.5) → blocked by `mobile/speed-limit` | ![D](media/usage_D_en.png) **D** `base.get_pose` was never called, so the pose is unknown → blocked by `shield/initial-pose-unknown` |
| ![E](media/usage_E_en.png) **E** The goal is 7 m from the observed pose (limit 6 m per command) → blocked by `common/max-step` | |

In an application:

```python
import gap_lean
from gap_lean.shield import Shield

gap_lean.install()                                   # reads ./gap-lean.yaml
shield = Shield.from_profile(wf_dir).attach(executor)
executor.execute()
shield.save_trace("run.json")                        # on failure, `gap-lean mine` proposes a rule
```

To regenerate the video and the pictures:

```bash
cd experiments
../python/.venv/Scripts/python usage_demo.py    # run the 5 scenarios on GaP's executor -> out/usage_demo.json
../python/.venv/Scripts/python usage_video.py --en   # -> out/usage_demo_en.mp4, out/usage_[A-E]_en.png
                                                     # (without --en: Japanese labels)
```

(Use `../python/.venv/bin/python` on Linux and macOS.)

## Port it to your robot

1. Start from a template: `gap-lean init --profile mobile`, or `mobile-manipulator` for a base with an arm.
2. Match `groups` and `tools` to your connector's tool names and arguments. Put your map bounds, keep-out zones and speed limits in `params`.
3. Run `gap-lean profile` to see which rules are disabled.
4. Run `gap-lean check` on your existing graphs.

See [docs/integration.md](../../docs/integration.md) (in Japanese) for details.
