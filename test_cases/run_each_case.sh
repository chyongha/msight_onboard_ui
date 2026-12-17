#!/usr/bin/env bash
# Runs collision test cases one at a time, each in its own run of the backend's
# code (no UI needed), at the level of detail you pick. A summary comes at the end.
#
#   ./test_cases/run_each_case.sh [-q | -v | -vv] [--ui] [WHAT ...]
#
# How much it prints for each case:
#   -q     PASS / FAIL only
#   (none) what happened: when it warned, the backend's gap or distance, and for the
#          close cases the true gap and how close the backend came to its limit
#   -v     + one line per second: distance between them, the warning the UI got
#   -vv    + every frame (10 a second), and for vehicles the backend's gap in every
#          frame, even when it is too big to warn (* = under the limit)
#
# WHAT (default: field):
#   field     the supervisor's 4 field cases and their -late (no warning) versions
#   case1     case 1, merge: Avalon turns right beside the van, a through car heads for the same lane
#   case2     case 2: Avalon turns right beside the van, a pedestrian crosses in front
#   case3     case 3: Avalon turns left past the van, an oncoming car crosses its turn
#   case4     case 4: Avalon turns left past the van, a pedestrian crosses where it turns in
#             (each caseN: from all 4 approaches, the plain case + -just-warns + -just-misses)
#   close     every -just-warns / -just-misses case (all four cases, all approaches)
#   lanes     the plain field cases from all 4 approaches
#   edge      the borderline cases built around the V2V limits and the pedestrian rules
#   all       every test case
#   a name or the start of names, e.g. case1-merge-from-north or case3-left-cross-from-
#
#   --ui      play each case into the RUNNING UI instead (./scripts/run_all.sh first);
#             it prints a line per second and the card's text
#
# Examples:
#   ./test_cases/run_each_case.sh                       # the 8 field cases
#   ./test_cases/run_each_case.sh -q close              # all 32 close cases, PASS/FAIL only
#   ./test_cases/run_each_case.sh -v case1              # case 1 from every approach, a line per second
#   ./test_cases/run_each_case.sh -vv case3-left-cross-from-east-just-misses   # every frame of one case
#
# The close cases sit 0.1 s either side of where the backend's decision flips.
# Those points depend on the V2V limits in deploy.env: after changing the limits run
#   python test_cases/collision/test_collision.py --calibrate      (about 4 min)
# (until then the vehicle close cases are SKIPped and say so).
#
# Run from anywhere, with the conda env that has lanelet2 active
# (conda activate msight_warning), or set PYTHON=/path/to/python.
# Exit code: 0 if no case failed, 1 otherwise.
set -u
cd "$(dirname "$0")/.." || exit 1

LEVEL=1
UI=""
WHAT=()
for arg in "$@"; do
  case "$arg" in
    -q) LEVEL=0 ;;
    -v) LEVEL=2 ;;
    -vv) LEVEL=3 ;;
    --ui) UI=1 ;;
    -h|--help) sed -n '2,45p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    -*) echo "Unknown option: $arg (see --help)"; exit 1 ;;
    *) WHAT+=("$arg") ;;
  esac
done
[ ${#WHAT[@]} -gt 0 ] || WHAT=(field)

PY="${PYTHON:-$(command -v python3)}"
[ -n "$PY" ] || { echo "No python3 found."; exit 1; }
"$PY" -c "import lanelet2" 2>/dev/null || {
  echo "This Python has no lanelet2: $PY"
  echo "Activate the conda env first (conda activate msight_warning), or set PYTHON=..."; exit 1; }
TEST=test_cases/collision/test_collision.py

if [ -n "$UI" ]; then
  PORT="$("$PY" -c "import sys; sys.path.insert(0, 'backend'); from core import config; print(config.PORT)" 2>/dev/null)"
  curl -s -o /dev/null "http://localhost:$PORT/" || {
    echo "The UI isn't running on port $PORT. Start it first:  ./scripts/run_all.sh"; exit 1; }
fi

ALL_NAMES="$("$PY" "$TEST" --list 2>/dev/null | grep -v '^\[')"
FIELD="v2v-merge v2v-merge-late van-vru-right van-vru-right-late v2v-left-cross v2v-left-cross-late van-vru-left van-vru-left-late"

CASES=()
for w in "${WHAT[@]}"; do
  case "$w" in
    field) picked="$(printf '%s\n' $FIELD)" ;;
    case1|case2|case3|case4) picked="$(grep "^$w-" <<<"$ALL_NAMES")" ;;
    close) picked="$(grep -E -- '-just-(warns|misses)$' <<<"$ALL_NAMES")" ;;
    lanes) picked="$(grep -E '^case[1-4]-.*-from-[a-z]+$' <<<"$ALL_NAMES")" ;;
    edge) picked="$(grep '^edge-' <<<"$ALL_NAMES")" ;;
    all) picked="$ALL_NAMES" ;;
    *) picked="$(grep -x -- "$w" <<<"$ALL_NAMES")"
       [ -n "$picked" ] || picked="$(grep -- "^$w" <<<"$ALL_NAMES")" ;;
  esac
  [ -n "$picked" ] || { echo "No test case matches: $w (see --help, or $TEST --list)"; exit 1; }
  while IFS= read -r n; do CASES+=("$n"); done <<<"$picked"
done

echo "${#CASES[@]} case(s), one at a time$([ -n "$UI" ] && echo ', played into the UI (about 20 s each)')"
echo
PASSED=0; FAILED=(); SKIPPED=0; KNOWN=0
i=0
for name in "${CASES[@]}"; do
  i=$((i + 1))
  [ "$LEVEL" -gt 0 ] && echo "[$i/${#CASES[@]}] $name"
  if [ -n "$UI" ]; then
    out="$("$PY" "$TEST" "$name" 2>&1 | grep -v -e 'websocket-client package' -e '^\[collision\]')"
    if [ "$LEVEL" -gt 0 ]; then echo "$out" | sed 's/^/   /'; fi
    verdict="$(grep -oE '^(PASS|FAIL)' <<<"$out" | tail -1)"
    [ "$LEVEL" -eq 0 ] && echo "${verdict:-ERROR} $name"
    sleep 8   # let the card clear before the next case
  else
    out="$("$PY" "$TEST" --check "$name" --verbose "$LEVEL" 2>&1 | grep -v '^\[collision\]')"
    if [ "$LEVEL" -eq 0 ]; then echo "$out" | grep -E '^(PASS|FAIL|SKIP|KNOWN)'; else echo "$out" | sed 's/^/   /'; fi
    verdict="$(grep -oE '^(PASS|FAIL|SKIP|KNOWN)' <<<"$out" | head -1)"
  fi
  case "${verdict:-ERROR}" in
    PASS) PASSED=$((PASSED + 1)) ;;
    SKIP) SKIPPED=$((SKIPPED + 1)) ;;
    KNOWN) KNOWN=$((KNOWN + 1)) ;;
    *) FAILED+=("$name") ;;
  esac
  [ "$LEVEL" -gt 0 ] && echo
done

echo "== $PASSED of $((${#CASES[@]} - SKIPPED - KNOWN)) passed$([ $KNOWN -gt 0 ] && echo ", $KNOWN known issue(s)")$([ $SKIPPED -gt 0 ] && echo ", $SKIPPED skipped")"
for n in "${FAILED[@]+"${FAILED[@]}"}"; do echo "   FAILED: $n"; done
[ ${#FAILED[@]} -eq 0 ]
