#!/usr/bin/env bash
# Starts the backend (which also serves the built UI), the frontend dev server
# if FRONTEND_MODE says so, and gps_bridge.py if RUN_GPS_BRIDGE=1.
# First time on a computer: ./scripts/setup.sh  (see INSTALL.md)
#
# Settings come from deploy.env, overridden by deploy.local.env (this computer
# only, not in git), overridden by anything set on the command line, e.g.
#   COLLISION_PREDICTION=straight_line ./scripts/run_all.sh
set -u
ROOT="$(cd "$(dirname "$0")/.." && pwd)"   # the project folder (this script is in scripts/)

# KEY=value lines, '#' comments; a key that is already set is left alone
# (same rule as backend/core/config.py, so the command line always wins)
load_env() {
  [ -f "$1" ] || return 0
  local line key value
  while IFS= read -r line || [ -n "$line" ]; do
    line="${line%%#*}"
    [[ "$line" == *=* ]] || continue
    key="$(echo "${line%%=*}" | xargs)"
    value="$(echo "${line#*=}" | xargs)"
    [ -n "$key" ] && [ -z "${!key+x}" ] && export "$key=$value"
  done < "$1"
}
load_env "$ROOT/deploy.local.env"
load_env "$ROOT/deploy.env"

# Python: the .venv from scripts/setup.sh if there is one (Linux), else whatever
# python3 is active (e.g. the conda env on macOS)
if [ -x "$ROOT/.venv/bin/python" ]; then
  PY="$ROOT/.venv/bin/python"
else
  PY="$(command -v python3)"
fi
[ -n "$PY" ] || { echo "No Python found - run ./scripts/setup.sh first (see INSTALL.md)"; exit 1; }

# A backend left running (e.g. from a closed terminal) keeps the UDP ports; a
# second one would start without them and silently receive nothing. Stop here.
BUSY="$("$PY" - <<PYEOF
import socket
busy = []
for port in (${UDP_ICA_PORT:-3436}, ${UDP_RSA_PORT:-3434}, ${UDP_SDSM_PORT:-3435}, ${EGO_UDP_PORT:-4003}):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.bind(('0.0.0.0', port))
    except OSError:
        busy.append(str(port))
    finally:
        s.close()
print(' '.join(busy))
PYEOF
)"
if [ -n "$BUSY" ]; then
  echo "UDP port(s) $BUSY already in use: is the backend already running somewhere?"
  echo "Stop it first (find it with: lsof -nP -iUDP:${BUSY%% *})"
  exit 1
fi

# Frontend: built (served by the backend, no Node.js) or dev (Vite dev server)
MODE="${FRONTEND_MODE:-auto}"
if [ "$MODE" = "auto" ]; then
  if [ -d "$ROOT/frontend/node_modules" ] && command -v npm >/dev/null; then MODE=dev; else MODE=built; fi
fi
if [ "$MODE" = "built" ] && [ ! -f "$ROOT/frontend/dist/index.html" ]; then
  echo "frontend/dist is missing: build it with 'cd frontend && npm run build', or use FRONTEND_MODE=dev"; exit 1
fi
if [ "$MODE" = "dev" ] && [ ! -d "$ROOT/frontend/node_modules" ]; then
  echo "FRONTEND_MODE=dev needs frontend/node_modules - run ./scripts/setup.sh with Node.js installed"; exit 1
fi

PORT="${BACKEND_PORT:-5000}"
echo "Python:   $PY"
echo "Frontend: $MODE"
if [ "$MODE" = "dev" ]; then
  echo "Open:     http://localhost:${FRONTEND_PORT:-3000}   (dev server, reloads on code changes)"
else
  echo "Open:     http://localhost:$PORT"
fi

PIDS=()
cleanup() { echo; echo "Stopping..."; kill "${PIDS[@]}" 2>/dev/null; wait 2>/dev/null; exit 0; }
trap cleanup INT TERM

(cd "$ROOT/backend" && exec "$PY" -u app.py) & PIDS+=($!)

if [ "$MODE" = "dev" ]; then
  (cd "$ROOT/frontend" && exec npm run dev) & PIDS+=($!)
fi

if [ "${RUN_GPS_BRIDGE:-0}" = "1" ]; then
  # ROS's own Python (it has rclpy), not the app's .venv; sourced in a subshell
  # so ROS's environment never leaks into the backend
  ( [ -n "${ROS_SETUP:-}" ] && . "$ROS_SETUP"
    cd "$ROOT/backend" && exec "${GPS_BRIDGE_PYTHON:-/usr/bin/python3}" -u network/gps_bridge.py ) & PIDS+=($!)
fi

wait
