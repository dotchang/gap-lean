"""Thin bridge to the ``gaplean`` executable (JSON over stdin/stdout)."""

from __future__ import annotations

import json
import subprocess
import threading
from pathlib import Path
from typing import Any

from . import paths


class LeanError(RuntimeError):
    pass


def build() -> None:
    subprocess.run(["lake", "build"], cwd=paths.LEAN_DIR, check=True)


def _exe() -> Path:
    """$GAP_LEAN_EXE > profile `lean_exe` > the checkout's lean/.lake build."""
    import os

    exe = paths.lean_exe()
    if not os.environ.get("GAP_LEAN_EXE"):
        from .profile import current

        if current().lean_exe:
            exe = current().lean_exe
    if not exe.exists():
        raise LeanError(f"gaplean executable not found at {exe}; run `lake build` in {paths.LEAN_DIR} "
                        f"or set GAP_LEAN_EXE / `lean_exe:` in gap-lean.yaml")
    return exe


def call(cmd: str, request: dict[str, Any], timeout: float = 120.0) -> dict[str, Any]:
    proc = subprocess.run(
        [str(_exe()), cmd],
        input=json.dumps(request),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=timeout,
    )
    try:
        out = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise LeanError(f"gaplean {cmd} failed ({proc.returncode}): {proc.stderr or proc.stdout}") from exc
    if "error" in out:
        raise LeanError(f"gaplean {cmd}: {out['error']}")
    return out


def check(graph: dict, rules: list[dict], skills: list[dict], max_states: int = 100_000) -> dict:
    return call("check", {"graph": graph, "rules": rules, "skills": skills, "maxStates": max_states})


def rules_check(**request: Any) -> dict:
    return call("rules-check", request)


def eval_traces(rules: list[dict], skills: list[dict], traces: list[dict]) -> dict:
    return call("eval-traces", {"rules": rules, "skills": skills, "traces": traces})


class Monitor:
    """Long-running ``gaplean monitor`` process (the runtime shield's decision procedure)."""

    def __init__(self, rules: list[dict], skills: list[dict]):
        self._proc = subprocess.Popen(
            [str(_exe()), "monitor"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            bufsize=1,
        )
        self._lock = threading.Lock()
        hello = self._send({"rules": rules, "skills": skills})
        if not hello.get("ready"):
            raise LeanError(f"monitor failed to start: {hello}")
        self.rule_ids: list[str] = hello["rules"]

    def _send(self, msg: dict) -> dict:
        assert self._proc.stdin and self._proc.stdout
        self._proc.stdin.write(json.dumps(msg) + "\n")
        self._proc.stdin.flush()
        line = self._proc.stdout.readline()
        if not line:
            err = self._proc.stderr.read() if self._proc.stderr else ""
            raise LeanError(f"monitor terminated: {err}")
        out = json.loads(line)
        if "error" in out:
            raise LeanError(out["error"])
        return out

    def request(self, op: str, event: dict | None = None) -> dict:
        with self._lock:
            msg: dict[str, Any] = {"op": op}
            if event is not None:
                msg["event"] = event
            return self._send(msg)

    def check(self, event: dict) -> dict:
        """Judge and, if allowed, record as executed (shield semantics)."""
        return self.request("check", event)

    def judge(self, event: dict) -> dict:
        return self.request("judge", event)

    def commit(self, event: dict) -> dict:
        """Record an observed (non-blockable) event regardless of the verdict."""
        return self.request("commit", event)

    def reset(self) -> None:
        self.request("reset")

    def close(self) -> None:
        if self._proc.poll() is None:
            assert self._proc.stdin
            self._proc.stdin.close()
            try:
                self._proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self._proc.kill()

    def __enter__(self) -> "Monitor":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()
