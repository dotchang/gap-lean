# Design: Specifying and Verifying Behaviour Rules with GaP × Lean 4

English | [日本語](design.ja.md)

## 1. Overview

```
GaP (Python)                                       Lean 4 (lean/, GapLean)
workflow.json ─export.py─▶ abstract graph JSON ─▶ gaplean check   ─▶ LN1..LN7 → ValidationIssue
rules/*.json + SKILL.md(allowed_tools) ─────────▶ (Rule = data, checker is proven)
NodeContext.tool / lean_event_hook ─────────────▶ gaplean monitor ─▶ allow / block (ShieldViolation → on_error)
failure traces ─miner.py─▶ candidate rules ─▶ gaplean rules-check ─▶ provisional ─(human approves)▶ active
success traces ─▶ gaplean eval-traces ─▶ retirement candidates for overly strong rules ─(human approves)▶ retired
LN* + counterexample path ─feedback.py─▶ fix instructions ─▶ GaP subgraph_agent retry / all agents on regeneration
```

There are three design principles.

1. **Rules are data; the checker is proven once.** Adding or learning rules requires no new proofs.
2. **Do not trust the search; trust only the check.** BFS (unverified) produces a certificate of an inductive invariant, and the proven `certOK` checks it.
3. **Use the same definitions for static analysis and runtime.** The incremental past-time LTL monitor `Mon.step` is used both in the product exploration with the graph and in the runtime shield.

## 2. Rule language

A rule always has the form "always (G) φ", where φ is past-time LTL over finite traces. Rules are written in JSON.

```json
{"id": "common/failure-runs-fail-safe", "status": "core", "scope": "static",
 "formula": {"implies": [
   {"and": [{"kind": "finish"}, {"label": "failure"}]},
   {"since": [{"not": {"kind": "exit"}}, {"group": "fail_safe"}]}]}}
```

**Atomic propositions (predicates on a single event)**
- `tool`, `toolPrefix`, `kind` (enter / tool / exit / finish)
- `sg`, `skill`, `label`, `name`
- `hasPose`, `poseIn` (axis-aligned box), `stepWithin` (within d on each axis of the previous commanded position)
- `hasQty n`, `qtyIn {name, lo, hi}` (scalar quantities of a command, such as velocity, force or angular velocity; `lo`/`hi` may be omitted)

**Operators**
- Primitive: `not`, `and`, `or`, `implies`, `prev`, `since`
- Derived: `once`, `hist`, `sinceEnter` (has held at least once since entering the current subgraph), `anyTool`

**`status`**
- `core`: immutable. Cannot be removed.
- `active`: enforced.
- `provisional`: warning only.
- `retired`: disabled.

**`scope`**
- `static` / `both` (default): used both in static checking and at runtime.
- `runtime`: not checked statically. Used for properties the abstract model cannot distinguish, such as the call order inside a script node.

**`local`** (optional, default false)
- When `true`, the rule is also used in the early check at subgraph creation (§8 ①).
- Set it only on rules that look only at events from `enter` onward (e.g. those using `sinceEnter`). The final verdict is always made by checking the whole graph, so forgetting to set it does not reduce safety.

**Placeholders** (expanded on the Python side before being passed to Lean; they do not affect the Lean checker or proofs)
- `{"group": g}`: the `or` of the tools listed in the profile's `groups.g`. Entries ending in `*` become `toolPrefix`.
- `{"param": p}`: the value of the profile's `params.p`.
- `{"poseInAny": boxes}`: lies in any one of the list of boxes.
- A rule containing an unbound placeholder is reported as invalid (`gap-lean profile`).

For generic rule packs (`python/gap_lean/packs/`) and the profile mechanism, see [integration.md](integration.md).

A skill's `allowed_tools` is automatically converted into a core rule `G(skill S ∧ kind=tool → ∨ tool tᵢ)`.

## 3. Formal semantics (`GapLean/Model.lean`)

`Graph.toLTS` converts an abstract graph into a labelled transition system. This is the **definition** of the formal semantics of the GaP executor (`gap/runtime/executor.py`). Every approximation is on the sound side (it includes more executions than actually occur).

- **Routers and conditional edges**: every branch is assumed possible.
- **Script nodes**: assumed to emit an arbitrary sequence (zero or more) over the declared tool set.
  - The tool set is obtained by extracting `ctx.tool("...")` with `ast`.
  - If it cannot be extracted, the skill's `allowed_tools` is used. The runtime shield guarantees that this assumption actually holds.
- **Parallel subgraphs (fan-out / join / router / streaming)**: assumed to execute the straight-line leading node sequence (`seqPrefix`) in order, then emit an arbitrary sequence over the tool set of the remaining nodes.
- **Exceptions**: may occur at any point within a subgraph and leave via the `on_error` exit.
- **End nodes**: emit the recovery tools in order, then reach `finish`.

## 4. Proven theorems (checked with `lake env lean test/Axioms.lean`)

None depend on `sorryAx`; the only axioms used are Lean's standard `propext`, `Classical.choice` and `Quot.sound`.

| Theorem | Statement |
|---|---|
| `Mon.run_v` | The output of the incremental monitor agrees with the semantics `Sat` |
| `Sat_forgetPose`, `certOK_sound_concrete` | For pose-independent rules, guarantees on abstract traces also hold for concrete traces |
| `certOK_sound` | If a certificate passes the check, "always φ" holds on every execution trace of the transition system |
| `rankOK_sound`, `live_sound` | If a rank certificate passes, end is reachable from every reachable state (AG EF done) |
| `missingRoutes_sound` | If no exit label lacks a successor, every exit label has a successor |
| `Accepts.mono`, `GraphSafe.mono`, `allows_mono` | Adding rules only shrinks the set of accepted graphs and allowed actions (learned rules do not weaken existing guarantees) |
| `graphSafe_of_certs` | From a certificate for each enforced rule, it follows that the graph satisfies the whole rule set |
| `shieldRun_safe` | An execution trace that passed through the shield always satisfies all rules, for any sequence of proposals |
| `monAllows_eq` | The verdict of the shield implementation (incremental update of the monitor state) agrees with the specification |
| `Box.contains_iff` | Soundness and completeness of the containment check for rational boxes |

## 5. Trusted base and limitations

**What is trusted**
- The Lean kernel (checking the theorems)
- The Lean compiler (native execution of `certOK` / `rankOK` / `Mon.step`)
- The semantics definition `toLTS`
- The exporter `export.py`
- The JSON interface code

The JSON interface code and the monitor are differentially tested with hypothesis against an independently written Python reference implementation (`reference.py`).

**Outside the scope of the guarantees**
- Correctness of the contents of scripts and perception
- Physical robot dynamics
- Validity of the specification (rules) itself (which is why learned rules are approved by a human)

**Precision**
- Call order inside a script cannot be distinguished statically (handled with `scope: runtime`).
- Parallel subgraphs are coarsely approximated.

## 6. Runtime shield (`python/gap_lean/shield.py`)

- **Hook points**
  - Wraps `NodeContext.tool`. This is the single path through which every tool call, including recovery, passes.
  - Receives enter / exit / finish via the executor's `lean_event_hook`. The hook is installed by `gap_lean.install()` without modifying GaP (it may also be added to GaP itself with `patches/gap-lean-hooks.patch`).
- **Tracking the current position**: obtained from `initial_pose=`, the return value of the profile's `state.pose_tool`, and executed commands. With `state.require_initial_pose: true`, commands carrying a position are blocked while the position is unknown (a countermeasure for the "step size of the first command is not checked" problem found in Experiment 2).
- **On rejection**
  - Raises `ShieldViolation` (an `Exception`).
  - GaP routes this to `on_error`, so the graph's own failure path and recovery take effect.
  - The rejected command never reaches the robot (confirmed by E2E tests).
- **Non-blocking events**: exit and finish are events that have already happened, so they are not blocked but recorded as observations.
- **Pose handling**: IEEE floats are converted exactly to rationals with `as_integer_ratio()` before comparison. Distinguishing the boundary value 1.5 from the next float is also tested.

## 7. Learning from failures (`python/gap_lean/miner.py`)

**Candidate kinds**

| Kind | Description | Static checking |
|---|---|---|
| A Precondition | A tool that always preceded in successful runs was missing | Sound |
| B Order | An immediate-predecessor relation that never occurs in successful runs occurred | Sound |
| C Region | Commanded position at failure ± margin | Partial (enforced at runtime) |
| D Prohibition | A tool the skill never uses in successful runs | Sound |

**Acceptance conditions (Lean's `rules-check`)**
- It actually rejects the failure trace (not a miss).
- It accepts all known success traces (not overly strong).
- Known successful graphs still pass verification with the existing rules plus the candidate (no regression, satisfiable).

**State transitions**
- Accepted candidates are stored as `provisional` and only produce warnings.
- When a human runs `approve`, they become `active`.

**Retirement (`suggest_retirements`)**
- Conditions for becoming a retirement candidate:
  - A success trace (a run in observe mode, or a run before the rule was introduced) violates the rule.
  - Or the rule repeatedly rejects generated graphs.
- Retirement is confirmed by a human with `retire`. `core` rules cannot be retired.
- The history is kept in `history` and `provenance`.

## 8. Returning counterexamples to the code-generation agents (`python/gap_lean/feedback.py`)

`gap_lean.install()` hooks this in without modifying GaP (to put the same thing into GaP itself, use `patches/gap-lean-feedback.patch`; the patched version is active only when `GAP_LEAN_RULES` or `GAP_LEAN_CONFIG` is set).

GaP's code generation has two levels of repair loop. Lean's results are fed into each.

| Level | Location in GaP | What is passed | Rules checked |
|---|---|---|---|
| ① At subgraph creation | The retry loop of `run_subgraph_agent`, right after GaP's own structural checks (S1–S11) | For each violation: rule ID, description, counterexample path, violating step, fix hint | Subgraph-local rules only |
| ② At whole-graph regeneration | When `run_codegen` starts the next attempt | The remaining errors from the previous attempt (both LN* and GaP's own errors), formatted. Placed at the top of every agent's system prompt via `CodegenContext.feedback` | All rules |

Details of ①:
- The "subgraph-local rules" checked here are the following two.
  - The skill's `allowed_tools` (a property determined by a single event).
  - Rules with `"local": true` in the rule JSON, i.e. rules whose author declared that they "look only at events from `enter` onward" (e.g. using `sinceEnter`).
- Checking method: the target subgraph is wrapped in a single-subgraph workflow in which every exit goes to a synthetic end (no recovery), and this is checked with Lean.
  - Violations at the `finish` of that synthetic end are not reported, since they depend on the rest of the graph.
  - Global rules such as `common/sense-before-motion` are not checked here, since the observation may happen upstream (to avoid false positives).
- Errors are returned to the same agent, which can fix them while still holding the builder's context.

Details of ②:
- Before the patch, GaP regenerated with the same prompt without passing on the previous errors, so it tended to repeat the same mistakes.
- The field `CodegenContext.feedback` already existed in GaP, but nothing set it.

Other notes:
- Infrastructure failures such as a missing Lean executable or a timeout are ignored in ①. `validate_workflow` after assembly reports them as LN0.
- Example fix instructions can be viewed with `gap-lean feedback WORKFLOW`. When using GaP from Claude Code, the same text can be used as fix instructions.
- Tests (`python/tests/test_feedback.py`): run GaP's actual `run_codegen` with a stub LLM returning fixed responses, and confirm the following two.
  - ① A subgraph violating `allowed_tools` is sent back with a counterexample and passes on the second response.
  - ② For a graph whose failure end does not open the gripper, all agents receive the rule, counterexample and fix hint on regeneration, and it passes on the second attempt.
- Known impact: running GaP's own `tests/agent` with Lean checking enabled makes 4 tests fail with LN1. This is because the failure ends of the test graphs only do `go_home` and do not open the gripper, so it is a correct rejection per the rules. With the default (unset), all tests pass.

## 9. Verification results on examples bundled with GaP

| Example | Result | Details |
|---|---|---|
| libero_quickstart ×2, real_franka_pick_place, steered_policy ×2 | OK | All static rules and termination capability were proven |
| grocery_fulfillment/sample_generated_graph | **LN2/LN3** | `on_error` (`not_found` / `failed` / `blocked`) has no successor. The transition table key is `abort` instead. When an exception occurs, recovery does not run and it ends in `PipelineError`. GaP's existing validator cannot detect this |
| cable_ur/graph | **LN1** | The failure terminal `abort` has no recovery and stops without opening the gripper (violates `common/failure-runs-fail-safe`) |
| grocery_packing/packing_graph | **LN1** | The subgraph of the `perceiving-objects` skill calls `sim.check_success`, which is not in `allowed_tools` |

## 10. Future work

1. **Narrowing the repair target**: currently, LN1 from the whole-graph check can only be fixed by regeneration (redoing everything). Partial regeneration, rebuilding with feedback only the subgraphs the counterexample passes through, would be cheaper. Automatic detection of local rules (syntactically determining whether a formula is guarded by `sinceEnter`) would also be useful.
2. **Connecting to the self-learning loop**: identify the integration points with `agentic-self-learning`, and automatically feed failures in simulation to the miner.
3. **Continuous dynamics**: check KeYmaera X / dL proof certificates in Lean (the Qian & Platzer approach). Handle safe ranges for velocity, force and collisions.
4. **Precision inside scripts**: analyse the control flow of script bodies so that call order can also be handled statically.
5. **Reliability of checking**: provide a mode that evaluates `certOK` in the kernel (equivalent to `decide`), giving the option to remove the compiler from the trusted base.
6. **Specification authoring**: a flow in which natural-language `hard_rules` are converted into Rule AST by an LLM and reviewed by a human (P5).
