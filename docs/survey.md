# Survey: Formal Verification of Robot Behaviour Rules and Lean 4 (as of December 2026)

English | [日本語](survey.ja.md)

Scope: prior work and technical building blocks for introducing Lean 4 into Graph-as-Policy (GaP) in order to specify and verify robot behaviour rules with mathematical rigour.

> Note: For many of the late-2026 preprints, only the abstract was checked. Such items are marked **[abstract only]**, and general knowledge that was not checked against a source this time is marked **[unverified]**.

## 1. Current state of GaP (Graph-as-Policy)

- Paper: *GaP: A Graph-as-Policy Multi-Agent Self-Learning Harness For Variational Automation Tasks* ([arXiv 2607.05369](https://arxiv.org/abs/2607.05369))
- Code: [graph-robots/graph-as-policy](https://github.com/graph-robots/graph-as-policy) (this PoC is pinned to commit `e572392`); skill collection [open-robot-skills](https://github.com/graph-robots/open-robot-skills) (`752dfbd`)

**Policy representation**
- A policy is represented as `workflow.json` (schema v3). At the top level there are two kinds of node: subgraph nodes and end nodes.
- A subgraph is a DAG made up of tool / script / router / noop nodes.
- Exit labels (`success_values` and `on_error`) determine the transition to the next subgraph.

**Agents**
- The graph is generated in the order coordinator → subgraph agent → coder → checkpoint agent.
- The results of the static validators (W1–W8, S1–S11, SK1–SK4) are fed back into a repair loop.

**Current state of safety** (`docs/source/real-robots/safety.md`)
- All that exists is a call-count guard and Python checkpoints that run only inside simulation.
- There are no workspace limits, no velocity or force limits, and no collision checks.
- The skill contract's `hard_rules` are written in natural language, and `allowed_tools` is not enforced at run time.

**Differences between the paper and the public code**
- The paper's trial runs in Isaac and its self-improvement loop are not included in the public v1.
- The self-improvement loop is published in a separate repository, `agentic-self-learning` (not investigated in this PoC).

## 2. Prior work using Lean 4

| Work | Summary | Implications for GaP |
|---|---|---|
| **LEAP: Lean as Policy** ([2611.36564](https://arxiv.org/abs/2611.36564)) [abstract only] | An LLM writes "behaviour families" in Lean 4. These are checked against a library of physical laws and verified with rigorous interval arithmetic (optionally with the Lean kernel) before execution. Evaluated on RoboCasa365 / LIBERO-Pro | The closest work to this PoC. The authors themselves state explicitly that nothing outside the scope of the specification is guaranteed |
| **LeanSafeHRC** ([2611.37697](https://arxiv.org/abs/2611.37697)) [abstract only] | A Lean 4 runtime safety monitor for human–robot collaboration. The same Lean definitions are used both for execution and for proofs | The same idea as this PoC's design of "using the same `Mon.step` for both static analysis and run time" |
| **LeanPlan** ([2610.08246](https://arxiv.org/abs/2610.08246)) | An LLM outputs a heuristic together with a Lean proof that it is admissible | A model for the "deliver the artefact together with its proof" pattern |
| **Qian & Platzer** ([2611.25303](https://arxiv.org/abs/2611.25303)) | Proofs of ODE reachability in differential dynamic logic (dL) are checked by a fast checker written in Lean 4 | A future extension path: prove continuous dynamics in dL and check the resulting certificates in Lean |
| Galois's Lean controller (2021, [article](https://www.galois.com/articles/real-time-robotics-control-in-the-lean-language)) | A controller for an inverted-pendulum-type robot implemented in Lean 4 (not verified) | The lesson that the Lean runtime is heavy and did not run on a microcontroller |

## 3. Other proof assistants and model checkers

- **KeYmaera X / ModelPlex / VeriPhy** (dL): the most mature approach for verifying hybrid systems.
  - ModelPlex derives runtime monitors from verified models.
  - VeriPhy compiles these to machine code via CakeML while preserving the proofs.
  - There is an application to a "formal safety net" for ground robots ([1903.05073](https://arxiv.org/abs/1903.05073)).
- **Verification of Behavior Trees**
  - Event-B ([2209.14045](https://arxiv.org/abs/2209.14045))
  - BehaVerify (LTL/CTL checking with nuXmv, [2611.22403](https://arxiv.org/abs/2611.22403))
  - Formalisation of stateful BTs ([2411.14165](https://arxiv.org/abs/2411.14165))
  - Fiacre/Tina (LAAS)
- **Rocq/Coq**: verified cell-decomposition motion planning (ITP 2025), ROSCoq (2015).
- **Isabelle**: IsaVODEs (ODE-based CPS verification), deadlock-freedom proofs for RoboChart.
- **Embedding of dL in Lean**: none found.

## 4. Lean 4 building blocks

| Purpose | Component | Treatment in the PoC |
|---|---|---|
| JSON input/output | `Lean.Data.Json`, `deriving FromJson` | Adopted |
| Decidable rationals | core `Rat` | Adopted (in place of the reals) |
| Temporal logic | LeanLTL (ITP 2025, [2507.01780](https://arxiv.org/abs/2507.01780)) | Not adopted. The only fragment needed is past-time LTL, so we implemented it ourselves and proved it as far as monitor correctness |
| Verification of transition systems | Veil (SMT integration), Loom (requires WSL2 on Windows) | Not adopted. Replaced by a certificate-based approach using inductive invariants |
| Decision procedures | `decide`, `bv_decide`, `grind`, `omega` | Proofs rely mainly on `simp` and `omega` |
| Python integration | LeanInteract, PyPantograph, `@[export]` FFI (explicitly documented as unstable) | Integrated via `lake exe` and JSON (stdin/stdout) |

## 5. LLMs and Lean

**Prover performance**
- DeepSeek-Prover-V2: 88.9% on miniF2F
- Goedel-Prover-V2: 90.4% on the same
- Kimina-Prover: 87.7% on the same
- AlphaProof, Aristotle (5 of the 6 problems at IMO 2025)

**Vericoding (generating code and proofs together)**
- The success rate for Lean is 27%, substantially lower than for Dafny (82%) or Verus (44%) ([2509.22908](https://arxiv.org/abs/2509.22908)).
- AlgoVeri likewise reports that Lean's syntax and semantics are an obstacle for LLMs.

**Translating natural language into specifications**: the target is mainly LTL (CoT-TL, ConformalNL2LTL, etc.). Misalignment with the intended meaning remains.

**Conclusions**
- It is premature to have agents write large proofs.
- The realistic approach is to **supply the rules as data and prove the checker only once** (reflection / certificate-based approach).
- The specification (the rules) should be reviewed by humans.

## 6. Runtime verification and shields

- **Shielding**: synthesises, from an LTL safety specification, a shield that overrides the actions of a reinforcement-learning agent (Alshiekh et al., AAAI 2018, [1708.08611](https://arxiv.org/abs/1708.08611)). There are also extensions to LTL modulo theories and to continuous spaces.
- **Verified monitors**: an MTL monitor in Coq (extracted to OCaml), VeriMon / Vydra (Isabelle), ModelPlex + VeriPhy.
- **In the case of Lean**: there is no code extraction; the proven definitions themselves are compiled to C and executed. In this case, the trusted base includes the Lean compiler and runtime.

## 7. Practical constraints (reflected in the design)

1. **Real numbers and continuous dynamics**
   - Mathlib's real numbers are not computable.
   - We therefore work with exact comparisons over rationals (converting IEEE floats exactly to rationals) and with intervals and boxes.
   - Safety of continuous systems will in future be incorporated by checking dL certificates.
2. **Gap with the abstraction**
   - What the proofs guarantee is limited to the abstract semantics.
   - The contents of scripts, perception errors and the behaviour of the real robot are covered by the runtime shield.
3. **Trusted base**
   - The Lean kernel (theorems)
   - The Lean compiler (to execute `certOK` and the like)
   - The definition of the abstract model (`Graph.toLTS`)
   - The exporter (Python)
   - The JSON integration layer (reinforced by differential testing against a Python reference implementation)
4. **Tools change quickly**: Lean is released monthly. This PoC pins it to v4.36.0 via `lean-toolchain`.

## Key links

LEAP https://arxiv.org/abs/2611.36564 · LeanSafeHRC https://arxiv.org/abs/2611.37697 · LeanPlan https://arxiv.org/abs/2610.08246 · Qian & Platzer https://arxiv.org/abs/2611.25303 · Formal Safety Net https://arxiv.org/abs/1903.05073 · BehaVerify https://github.com/verivital/behaverify · LeanLTL https://arxiv.org/abs/2507.01780 · Veil https://github.com/verse-lab/veil · Loom https://reservoir.lean-lang.org/@verse-lab/Loom · LeanInteract https://github.com/augustepoiroux/LeanInteract · Lean FFI https://lean-lang.org/doc/reference/4.32.1/Run-Time-Code/Foreign-Function-Interface/ · Vericoding https://arxiv.org/abs/2509.22908 · AlgoVeri https://arxiv.org/abs/2602.09464 · Shielding https://arxiv.org/abs/1708.08611
