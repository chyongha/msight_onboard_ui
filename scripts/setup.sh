#!/usr/bin/env bash
# One-time setup after cloning or pulling (run again whenever requirements change):
#   ./scripts/setup.sh
# Never needs sudo; it only writes inside this folder. See INSTALL.md.
#
# Python (Linux): creates .venv/ with every package, including lanelet2.
#   - uses `python3 -m venv` when the system Python is 3.10-3.13 and has venv
#   - otherwise uses uv, which brings its own Python (no sudo):
#       curl -LsSf https://astral.sh/uv/install.sh | sh
#   - USE_UV=1 ./scripts/setup.sh forces uv; PYTHON=python3.12 picks a system Python
# Python (macOS): lanelet2 has no pip build, so use conda (environment.yml) instead.
#
# Frontend: optional. With Node.js 18+ it installs frontend/node_modules (needed to
# change the UI or use the dev server). Without Node, the backend serves the
# already-built UI in frontend/dist, which is in git.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
PYTHON="${PYTHON:-python3}"
UV_PYTHON_VERSION="${UV_PYTHON_VERSION:-3.12}"
export UV_LINK_MODE="${UV_LINK_MODE:-copy}"   # avoids uv's harmless "failed to hardlink" warning

say() { printf '\n== %s\n' "$*"; }
fail() { printf '\nSETUP FAILED: %s\n' "$*" >&2; exit 1; }

find_uv() {
  for c in uv "$HOME/.local/bin/uv" "$HOME/.cargo/bin/uv"; do
    if command -v "$c" >/dev/null 2>&1; then command -v "$c"; return 0; fi
  done
  return 1
}

system_python_ok() {
  command -v "$PYTHON" >/dev/null 2>&1 &&
    "$PYTHON" -c 'import sys; sys.exit(not ((3, 10) <= sys.version_info[:2] <= (3, 13)))' 2>/dev/null
}

# --- Python ---------------------------------------------------------------
if [ "$(uname -s)" = "Linux" ]; then
  say "Python packages -> .venv/"
  if [ "$(uname -m)" != "x86_64" ]; then
    echo "WARNING: this is $(uname -m). lanelet2 only has pip builds for x86_64, so the install"
    echo "         may fail. If it does, set COLLISION_PREDICTION=straight_line in deploy.local.env."
  fi

  UV=""
  if [ -x .venv/bin/python ]; then
    echo "reusing the existing .venv ($(.venv/bin/python --version))"
  elif [ "${USE_UV:-0}" != "1" ] && system_python_ok && "$PYTHON" -m venv .venv >/dev/null 2>&1; then
    echo "created .venv with $("$PYTHON" --version)"
  else
    rm -rf .venv   # a failed `python3 -m venv` leaves a half-made folder behind
    UV="$(find_uv)" || fail "no usable Python: either
    - sudo apt install python3-venv      (needs sudo), or
    - curl -LsSf https://astral.sh/uv/install.sh | sh   (no sudo), then run this again"
    echo "using uv ($UV) with its own Python $UV_PYTHON_VERSION"
    "$UV" venv --python "$UV_PYTHON_VERSION" .venv || fail "uv could not create .venv"
  fi

  if [ -x .venv/bin/pip ] && [ -z "$UV" ]; then
    .venv/bin/pip install --upgrade pip -q
    .venv/bin/pip install -r backend/requirements.txt || fail "pip install failed (see above)"
  else
    UV="${UV:-$(find_uv)}" || fail ".venv has no pip and uv was not found"
    "$UV" pip install --python .venv/bin/python -r backend/requirements.txt || fail "uv pip install failed (see above)"
  fi

  say "Checking the backend loads, including collision prediction"
  (cd backend && ../.venv/bin/python - <<'PY'
import contextlib, io
from core import config
config.COLLISION_LOCATION = 'auto'
import app  # noqa: F401  (Flask, Socket.IO, codec)
with contextlib.redirect_stdout(io.StringIO()):
    from collision.turn_conflict import TurnConflictDetector, load_site, mapped_intersections
    TurnConflictDetector()
    load_site('huronPkwy_plymouth', 'ouster')
print(f'OK: backend loads, lanelet2 works, {len(mapped_intersections())} intersection maps found')
PY
  ) || fail "the backend did not load (see the error above)"
else
  say "macOS: Python packages come from conda, not this script"
  echo "  conda env create -f environment.yml      # once"
  echo "  conda activate msight_onboard"
  echo "  ./scripts/fix_lanelet2_macos.sh          # once"
fi

# --- Frontend --------------------------------------------------------------
say "Frontend"
NODE_MAJOR="$(node -p 'process.versions.node.split(".")[0]' 2>/dev/null || echo 0)"
if [ "$NODE_MAJOR" -ge 18 ] && command -v npm >/dev/null 2>&1; then
  (cd frontend && npm ci --no-audit --no-fund) || fail "npm ci failed (see above)"
  echo "installed frontend/node_modules (Node $(node --version))"
elif [ -f frontend/dist/index.html ]; then
  echo "No Node.js 18+ found: that's fine, the backend will serve the built UI in frontend/dist."
  echo "(Install Node only to change the UI: nvm, no sudo - https://github.com/nvm-sh/nvm)"
else
  fail "no Node.js 18+ and no built UI in frontend/dist. Pull again (dist is in git) or install Node.js."
fi

say "Done. Start everything with:  ./scripts/run_all.sh"
