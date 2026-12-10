#!/usr/bin/env bash
# Offline Python 3.11 reproduction for the Pagehold shift review and probe-4
# admission workflow.  Uses only the standard library and the source tree.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
export PYTHONPATH="$ROOT/src${PYTHONPATH:+:$PYTHONPATH}"
PY="${PYTHON:-python3}"

echo "== Python =="
"$PY" --version

echo "== Regression tests (existing manual flow + new admission flow) =="
"$PY" -m unittest discover -s tests -v

echo "== End-to-end reproduction (fresh ledgers under state/repro) =="
"$PY" -m pagehold repro --workdir "${PAGEHOLD_REPRO_DIR:-state/repro}"

echo "OK: reproduction and regression suite completed."
