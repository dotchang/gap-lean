"""Plug gap-lean into an *unmodified* GaP installation.

    import gap_lean
    gap_lean.install()                      # or install("path/to/gap-lean.yaml")

``install`` wraps, at runtime, the same four places that
``patches/gap-lean-*.patch`` edit in GaP's source:

==========================  =====================================================
validator                   ``gap.runtime.validate.validate_workflow`` also returns
                            gap-lean issues (LN0-LN7)
executor events             ``WorkflowExecutor._run_subgraph`` / ``_run_recovery``
                            call ``executor.lean_event_hook`` (enter/exit/finish),
                            used by :class:`gap_lean.shield.Shield`
subgraph authoring          ``subgraph_runner._structural_subgraph_errors`` also
                            reports subgraph-local Lean violations to the agent
regeneration                ``multi_agent._codegen_attempt`` passes the previous
                            attempt's errors (Lean counterexamples) to the next one
==========================  =====================================================

Every wrapper is idempotent, and is skipped when GaP already carries the
corresponding patch. Nothing here changes behaviour that GaP did not already
have, except adding issues/feedback and the optional event hook.
"""

from __future__ import annotations

import contextvars
import functools
import inspect
import logging
import sys
import threading
from pathlib import Path
from typing import Any

from . import profile as _profile

logger = logging.getLogger(__name__)

_installed: set[str] = set()
_lock = threading.Lock()
_enabled = True


def set_enabled(on: bool) -> None:
    """Switch the validator / codegen additions on or off (hooks stay installed)."""
    global _enabled
    _enabled = bool(on)


def active() -> bool:
    """False only while an installed integration is switched off (also gates patched GaP)."""
    return _enabled or not _installed


class suspended:
    """``with gap_lean.integrate.suspended(): ...`` runs GaP without gap-lean additions."""

    def __enter__(self) -> None:
        self._prev = _enabled
        set_enabled(False)

    def __exit__(self, *exc: Any) -> None:
        set_enabled(self._prev)


def _replace_everywhere(old: Any, new: Any) -> None:
    """Rebind ``old`` to ``new`` in every loaded module that imported it by name."""
    for mod in list(sys.modules.values()):
        d = getattr(mod, "__dict__", None)
        if not d:
            continue
        for k, v in list(d.items()):
            if v is old:
                d[k] = new


def _src_has(fn: Any, text: str) -> bool:
    try:
        return text in inspect.getsource(fn)
    except (OSError, TypeError):
        return False


# ---------------------------------------------------------------------------
# validator
# ---------------------------------------------------------------------------


def install_validator() -> None:
    with _lock:
        if "validator" in _installed:
            return
        import gap.runtime.validate as v

        if hasattr(v, "_lean_issues"):  # patched GaP: enable its hook instead
            import os

            os.environ.setdefault("GAP_LEAN_CONFIG", str(_profile.current().source or ""))
            os.environ.setdefault("GAP_LEAN_RULES", str(_profile.current().rules_dir))
            _installed.add("validator")
            return
        orig = v.validate_workflow

        @functools.wraps(orig)
        def validate_workflow(wf: Any, *args: Any, **kwargs: Any) -> list:
            issues = orig(wf, *args, **kwargs)
            if not _enabled:
                return issues
            from .validator import lean_validation_issues

            return issues + lean_validation_issues(wf, skill_registry=kwargs.get("skill_registry"))

        validate_workflow.__gap_lean_orig__ = orig  # type: ignore[attr-defined]
        _replace_everywhere(orig, validate_workflow)
        _installed.add("validator")


# ---------------------------------------------------------------------------
# executor events
# ---------------------------------------------------------------------------


def install_executor_hooks() -> None:
    with _lock:
        if "executor" in _installed:
            return
        from gap.runtime.executor import WorkflowExecutor as E

        if _src_has(E._run_subgraph, "lean_event_hook"):  # patched GaP
            _installed.add("executor")
            return
        if not hasattr(E, "lean_event_hook"):
            E.lean_event_hook = None  # type: ignore[attr-defined]
        run_sg, run_rec = E._run_subgraph, E._run_recovery

        @functools.wraps(run_sg)
        def _run_subgraph(self: Any, node_name: str, node: Any, *a: Any, **k: Any) -> Any:
            hook = getattr(self, "lean_event_hook", None)
            if hook is not None:
                hook("enter", node=node_name, sg_def=node.ref or "")
            out = run_sg(self, node_name, node, *a, **k)
            if hook is not None and isinstance(out, dict) and "_exit" in out:
                hook("exit", node=node_name, sg_def=node.ref or "", label=out["_exit"])
            return out

        @functools.wraps(run_rec)
        def _run_recovery(self: Any, node_name: str, node: Any, *a: Any, **k: Any) -> Any:
            out = run_rec(self, node_name, node, *a, **k)
            hook = getattr(self, "lean_event_hook", None)
            if hook is not None:
                hook("finish", node=node_name, status=node.status)
            return out

        E._run_subgraph = _run_subgraph  # type: ignore[method-assign]
        E._run_recovery = _run_recovery  # type: ignore[method-assign]
        _installed.add("executor")


# ---------------------------------------------------------------------------
# code generation (subgraph agent + regeneration)
# ---------------------------------------------------------------------------

_scripts_by_sg: dict[str, dict[str, str]] = {}
_feedback: contextvars.ContextVar[str | None] = contextvars.ContextVar("gap_lean_feedback", default=None)
_pending: dict[tuple[str, Any], str] = {}


def install_codegen() -> None:
    with _lock:
        if "codegen" in _installed:
            return
        try:
            import gap.agent.multi_agent as ma
            import gap.agent.subgraph_runner as sr
        except ImportError:  # GaP installed without its agent extras
            logger.info("gap.agent not importable; codegen feedback not installed")
            return

        if not hasattr(sr, "_lean_subgraph_errors"):
            ns, st = sr._namespace_scripts, sr._structural_subgraph_errors

            @functools.wraps(ns)
            def _namespace_scripts(sg_name: str, scripts: Any, *a: Any, **k: Any) -> Any:
                out = ns(sg_name, scripts, *a, **k)
                _scripts_by_sg[sg_name] = dict(out or {})
                return out

            @functools.wraps(st)
            def _structural_subgraph_errors(sg_name: str, sg_dict: dict, skills: Any, *a: Any,
                                            **k: Any) -> str:
                err = st(sg_name, sg_dict, skills, *a, **k)
                if err or not _enabled:
                    return err
                try:
                    from .feedback import subgraph_errors

                    return subgraph_errors(sg_name, sg_dict, _scripts_by_sg.get(sg_name), skills)
                except Exception:
                    logger.warning("gap-lean subgraph check failed for %r", sg_name, exc_info=True)
                    return ""

            _replace_everywhere(ns, _namespace_scripts)
            _replace_everywhere(st, _structural_subgraph_errors)

        if not hasattr(ma, "_regeneration_feedback"):
            att, mk, rc = ma._codegen_attempt, ma._make_runner_and_ctx, ma.run_codegen

            @functools.wraps(rc)
            async def run_codegen(*a: Any, **k: Any) -> Any:
                _pending.pop((str(k.get("output_dir")), k.get("task_id")), None)
                return await rc(*a, **k)

            @functools.wraps(att)
            async def _codegen_attempt(**k: Any) -> Any:
                from .feedback import regeneration_feedback

                key = (str(k.get("output_dir")), k.get("task_id"))
                tok = _feedback.set(_pending.pop(key, None))
                try:
                    res = await att(**k)
                finally:
                    _feedback.reset(tok)
                if _enabled and not getattr(res, "success", True):
                    fb = regeneration_feedback(res)
                    if fb:
                        _pending[key] = fb
                return res

            @functools.wraps(mk)
            def _make_runner_and_ctx(*a: Any, **k: Any) -> Any:
                runner, ctx = mk(*a, **k)
                fb = _feedback.get()
                if fb:
                    ctx.feedback = f"{ctx.feedback}\n\n{fb}" if ctx.feedback else fb
                return runner, ctx

            _replace_everywhere(att, _codegen_attempt)
            _replace_everywhere(mk, _make_runner_and_ctx)
            _replace_everywhere(rc, run_codegen)
        _installed.add("codegen")


# ---------------------------------------------------------------------------


def install(config: Path | str | _profile.Profile | None = None, *, validator: bool = True,
            executor: bool = True, codegen: bool = True) -> _profile.Profile:
    """Activate a profile and hook gap-lean into GaP. Returns the active profile."""
    if config is not None:
        _profile.set_current(config)
    set_enabled(True)
    prof = _profile.current()
    if validator:
        install_validator()
    if executor:
        install_executor_hooks()
    if codegen:
        install_codegen()
    return prof


def installed() -> set[str]:
    return set(_installed)
