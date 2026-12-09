"""gap_lean — Lean 4 verified behaviour rules for Graph-as-Policy (GaP).

Usage in a GaP project (no GaP patch needed)::

    import gap_lean
    gap_lean.install()            # reads ./gap-lean.yaml (or $GAP_LEAN_CONFIG)

Layers:
  * profile    : gap-lean.yaml — binds the generic rule packs to one robot's tools
  * integrate  : runtime hooks into an unmodified GaP (validator, executor, codegen)
  * export     : GaP workflow.json -> abstract graph JSON (Lean's input model)
  * lean       : calls the `gaplean` executable (check / rules-check / eval-traces / monitor)
  * validator  : Lean verdicts -> GaP ValidationIssue (codes LN1..LN7)
  * shield     : runtime shield around NodeContext.tool + executor event hook
  * rules      : rule store with lifecycle (core / active / provisional / retired)
  * miner      : failure traces -> candidate rules; success traces -> retirement candidates
"""

from .export import export_workflow
from .integrate import install
from .profile import Profile
from .rules import RuleStore

__all__ = ["export_workflow", "install", "Profile", "RuleStore"]
