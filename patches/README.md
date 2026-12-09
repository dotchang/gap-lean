# GaP hook patches (optional)

These diffs modify files of [Graph-as-Policy](https://github.com/graph-robots/graph-as-policy)
at revision `e572392`. GaP is distributed under the Apache License 2.0 (its `LICENSE`
file; its `NOTICE.md` states MIT). The modified portions are provided under the same terms
as the upstream files they change.

- `gap-lean-hooks.patch`: executor event hook + validator hook (`gap/runtime/`)
- `gap-lean-feedback.patch`: Lean counterexamples into the codegen repair loop (`gap/agent/`)

They are not needed for normal use: `gap_lean.install()` applies the same hooks at runtime
without modifying GaP. Apply with `bash scripts/setup.sh --patch`.
