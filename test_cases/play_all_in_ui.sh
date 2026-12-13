#!/usr/bin/env bash
# Plays every collision test case into the RUNNING UI, one after another, with
# no input needed: just watch the browser. Before each case it prints what will
# happen and what the UI should show; after it, the automatic PASS/FAIL (from
# the warnings the backend actually sent the UI). A summary comes at the end.
# (watch_in_ui.sh is the same, but waits for Enter and asks what you saw.)
#
#   1. start the UI:      ./scripts/run_all.sh      (and open it in the browser)
#   2. in a 2nd terminal: ./test_cases/play_all_in_ui.sh            # the 10 field-test cases, ~4 min
#                         ./test_cases/play_all_in_ui.sh places     # turns from every approach, other crosswalks, ~8 min
#                         ./test_cases/play_all_in_ui.sh edge       # just inside / just outside each limit, ~6 min
#                         ./test_cases/play_all_in_ui.sh all        # everything
#                         ./test_cases/play_all_in_ui.sh van-vru-right v2v-merge   # just these
#
# Run from msight_onboard_ui/ with the conda env that has lanelet2 active
# (conda activate msight_warning), or set PYTHON=/path/to/python.
# Exit code: 0 if every case passed, 1 otherwise.
set -u
cd "$(dirname "$0")/.." || exit 1
. test_cases/ui_cases.sh

select_cases "$@" || exit 1
check_ready || exit 1

echo
echo "Open http://localhost:$PORT and leave the map on \"Following GPS\" (it moves"
echo "to Main & State, Mcity). ${#CASES[@]} cases, about 25 s each. Starting in 5 s..."
sleep 5

SUMMARY=()
failed=0
n=0
for c in "${CASES[@]}"; do
  n=$((n + 1))
  IFS='|' read -r name about expect <<< "$c"
  echo
  echo "======================================================================"
  echo " Case $n of ${#CASES[@]}: $name"
  echo "======================================================================"
  echo " What happens:   $about"
  echo " You should see: $expect"
  echo
  run_case "$name"
  [ "$AUTO" = "PASS" ] || failed=$((failed + 1))
  SUMMARY+=("$(printf '%-30s %s' "$name" "$AUTO")")
  if [ "$n" -lt "${#CASES[@]}" ]; then
    echo; echo " Next case in ${CARD_CLEAR_S} s (letting the card clear)..."; sleep "$CARD_CLEAR_S"
  fi
done

echo
echo "======================================================================"
printf ' %-20s %s\n' "case" "result"
for line in "${SUMMARY[@]}"; do echo " $line"; done
echo "======================================================================"
echo " $((n - failed)) of $n passed (the warning the backend sent the UI matched what was expected)"
[ "$failed" -eq 0 ]
