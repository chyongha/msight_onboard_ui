#!/usr/bin/env bash
# Plays ONE collision test case into the running UI, right away, so you can
# watch it on the map. Run it again with the next name for the next case.
#
#   1. start the UI:      ./scripts/run_all.sh   (open it in the browser, map on "Following GPS")
#   2. in a 2nd terminal: ./test_cases/run_each_case.sh CASE [-q | -v | -vv]
#
#   ./test_cases/run_each_case.sh                 # list the cases
#   ./test_cases/run_each_case.sh case1           # play case 1
#   ./test_cases/run_each_case.sh case1-just-warns -v
#
# The cases (N = 1..4, the supervisor's four field cases):
#   caseN               the field case                              -> warning
#   caseN-late          the same, the other car / pedestrian late    -> no warning
#   caseN-just-warns    just close enough to warn                    -> warning
#   caseN-just-misses   0.2 s further apart: just not close enough   -> no warning
#   caseN-from-<dir>    the same case driven from another approach   -> warning
#
# How much this terminal prints:
#   -q     PASS / FAIL only
#   (none) what the case is, what the UI should show, what it raised and the card's text
#   -v     + one line per second: distance between them, the warning the UI got
#   -vv    + every frame (10 a second), and for vehicles the backend's gap in every
#          frame, even when it is too big to warn (* = under the limit)
#
# A case takes about 16 s. Run from anywhere, with the conda env that has lanelet2
# active (conda activate msight_warning), or set PYTHON=/path/to/python.
# Exit code: 0 if the case passed.
set -u
cd "$(dirname "$0")/.." || exit 1
. test_cases/ui_cases.sh   # check_ready

LEVEL=1
NAME=""
for arg in "$@"; do
  case "$arg" in
    -q) LEVEL=0 ;;
    -v) LEVEL=2 ;;
    -vv) LEVEL=3 ;;
    -h|--help) sed -n '2,28p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    -*) echo "Unknown option: $arg (see --help)"; exit 1 ;;
    *) [ -z "$NAME" ] || { echo "One case at a time: $NAME or $arg?"; exit 1; }; NAME="$arg" ;;
  esac
done

PY="${PYTHON:-$(command -v python3)}"
TEST=test_cases/collision/test_collision.py

if [ -z "$NAME" ]; then
  # the list, with what each one should show
  "$PY" - <<'EOF' 2>/dev/null
import contextlib, io, sys
sys.path[:0] = ['backend', 'test_cases/collision', 'test_cases']
with contextlib.redirect_stdout(io.StringIO()):
    import test_collision as T
print('Cases (./test_cases/run_each_case.sh NAME):')
for n, s in T.SCENARIOS.items():
    if n.startswith('case'):
        expect = 'warning   ' if s['expect_warning'] else 'no warning'
        about = s['about']
        if 'close' in s:
            about = about.split('; ', 1)[-1]          # just the timing
        elif '-from-' in n:
            about = n.split('-from-')[1] + ' approach' + (' (its lane may also turn right)' if 'may also turn right' in about else '')
        if not n.endswith(('-late', '-just-warns', '-just-misses')) and '-from-' not in n:
            print()
        print(f'  {n:<20} {expect}  {about}')
EOF
  exit 0
fi

check_ready || exit 1   # sets PY and PORT; the UI must be running
"$PY" "$TEST" --list 2>/dev/null | grep -qx -- "$NAME" || {
  echo "No case called $NAME. Run ./test_cases/run_each_case.sh with no name to list them."; exit 1; }

"$PY" -u "$TEST" "$NAME" --verbose "$LEVEL" 2>&1 | grep -v -e 'websocket-client package' -e '^\[collision\]'
exit "${PIPESTATUS[0]}"
