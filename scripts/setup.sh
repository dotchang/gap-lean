#!/usr/bin/env bash
# Reproducible setup: pinned GaP + skills, Lean build, Python env.
# GaP is used unmodified (gap_lean.install() hooks in at runtime). Pass --patch to
# apply patches/gap-lean-*.patch instead (the same hooks as source changes).
# Works in Git Bash on Windows and on Linux/macOS. Requires: git, elan (lake), uv.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

GAP_URL=https://github.com/graph-robots/graph-as-policy
GAP_REV=e572392
SKILLS_URL=https://github.com/graph-robots/open-robot-skills
SKILLS_REV=752dfbd

mkdir -p vendor
[ -d vendor/graph-as-policy ] || git clone -q "$GAP_URL" vendor/graph-as-policy
[ -d vendor/open-robot-skills ] || git clone -q "$SKILLS_URL" vendor/open-robot-skills
git -C vendor/graph-as-policy checkout -q "$GAP_REV"
git -C vendor/open-robot-skills checkout -q "$SKILLS_REV"

# optional: hooks as source patches (runtime events + validator; codegen feedback)
[ "${1:-}" = "--patch" ] && for patch in gap-lean-hooks gap-lean-feedback; do
  if git -C vendor/graph-as-policy apply --check "$ROOT/patches/$patch.patch" 2>/dev/null; then
    git -C vendor/graph-as-policy apply "$ROOT/patches/$patch.patch"
    echo "applied $patch.patch"
  else
    echo "$patch.patch already applied (or does not apply cleanly)"
  fi
done

(cd lean && lake build gaplean gaplean-test && lake exe gaplean-test)

cd python
uv venv -q .venv
uv pip install -q -p .venv -e ".[dev]"
# GaP runtime + agent without simulator extras (enough for the executor/codegen E2E tests)
uv pip install -q -p .venv numpy httpx h5py scipy   # + gap.agent (codegen E2E tests)
uv pip install -q -p .venv --no-deps -e ../vendor/graph-as-policy/gap-core -e ../vendor/graph-as-policy
echo "setup done. run: (cd python && .venv/Scripts/python -m pytest -q || .venv/bin/python -m pytest -q)"
