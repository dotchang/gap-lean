# gap-lean: Lean-verified behaviour rules (reference for coding agents)

Use this together with GaP's `agent/skills/gap` skill when authoring or repairing
`workflow.json` graphs.

## Validate

```bash
gap-lean check <graph_dir>            # human-readable; exit 1 when rejected
gap-lean check <graph_dir> --json     # full report incl. counterexample paths
gap-lean feedback <graph_dir>         # the same repair prompt GaP's codegen agents receive
gap-lean profile                      # which rules apply to this project (gap-lean.yaml)
```

A graph is accepted only when every enforced rule is **proved** (or runtime-only), every
exit label is routed, and every reachable state can still reach an end node.

## Reading issues

| code | meaning | typical fix |
|---|---|---|
| LN1 | rule violated; the message shows a **counterexample path** (`enter sg -> sg:tool -> exit sg --label--> -> finish end`) | change the graph so that path is impossible (add the missing tool node, reorder nodes, add recovery) |
| LN2 | an exit label (often `on_error`) has no route | add the label to the subgraph's top-level `conditional_edges.mapping` |
| LN3 | some reachable state cannot reach an end node | give loops an exit to `done`/`abort` |
| LN4 | state space too large | split the subgraph / reduce parallel fan-out |
| LN5 | provisional (learned) rule would reject | not blocking; mention it in your report |
| LN6 | route for an undeclared label | rename the mapping key to a declared success value / on_error |
| LN7 | script tool calls not statically bounded | prefer literal `ctx.tool("name", ...)`; keep calls within the skill's `allowed_tools` |

Do **not** edit `rules/core/*.json`, the rule packs, or the `gap-lean.yaml` params/`disable`
list to make a graph pass. Learned rules are managed with
`gap-lean rules list|approve|retire` by a human operator.

## Runtime

At run time the shield blocks any tool call that would violate an enforced rule; the
blocked call raises inside the node, GaP routes to the subgraph's `on_error`, and the
failure end's recovery runs. Save `shield.trace()` of failed runs — `gap-lean mine` turns
them into candidate rules.
