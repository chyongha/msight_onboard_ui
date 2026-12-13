#!/usr/bin/env bash
# Plays the collision test cases into the RUNNING UI one at a time, so you can
# watch each one and judge it yourself.
#
# For each case it says what will happen and what the UI should show, waits for
# Enter, sends it (real SDSM + this car's GPS, 10 messages a second), prints the
# automatic PASS/FAIL (from the warnings the backend sent the UI), then asks
# what YOU saw. A summary of both verdicts comes at the end.
# (play_all_in_ui.sh runs them all in a row with no input.)
#
#   1. start the UI:      ./scripts/run_all.sh      (and open it in the browser)
#   2. in a 2nd terminal: ./test_cases/watch_in_ui.sh            # the field-test cases
#                         ./test_cases/watch_in_ui.sh places     # turns from every approach, other crosswalks
#                         ./test_cases/watch_in_ui.sh edge       # just inside / just outside each limit
#                         ./test_cases/watch_in_ui.sh all        # everything
#                         ./test_cases/watch_in_ui.sh van-vru-right v2v-merge   # just these
#
# Run from msight_onboard_ui/ with the conda env that has lanelet2 active
# (conda activate msight_warning), or set PYTHON=/path/to/python.
set -u
cd "$(dirname "$0")/.." || exit 1
. test_cases/ui_cases.sh

select_cases "$@" || exit 1
check_ready || exit 1

cat <<EOF

Open http://localhost:$PORT and leave the map on "Following GPS" (it moves to
Main & State, Mcity, when a case starts). Each case takes about 15 s.
For each one: read what you should see, press Enter, and watch the UI.

EOF

SUMMARY=()
n=0
for c in "${CASES[@]}"; do
  n=$((n + 1))
  IFS='|' read -r name about expect <<< "$c"
  echo "======================================================================"
  echo " Case $n of ${#CASES[@]}: $name"
  echo "======================================================================"
  echo " What happens:   $about"
  echo " You should see: $expect"
  echo
  read -r -p " Press Enter to run it (s = skip, q = quit) " key
  case "$key" in
    q|Q) break ;;
    s|S) SUMMARY+=("$(printf '%-30s %-10s %s' "$name" "skipped" "-")"); echo; continue ;;
  esac

  run_case "$name"

  echo
  read -r -p " Did the UI show what was described above? [y/n/?] " seen
  case "$seen" in y|Y) seen="yes" ;; n|N) seen="NO" ;; *) seen="not sure" ;; esac
  SUMMARY+=("$(printf '%-30s %-10s %s' "$name" "$AUTO" "$seen")")

  echo; echo " Waiting ${CARD_CLEAR_S} s for the card to clear..."; sleep "$CARD_CLEAR_S"; echo
done

echo "======================================================================"
printf ' %-20s %-10s %s\n' "case" "automatic" "you saw it"
for line in "${SUMMARY[@]}"; do echo " $line"; done
echo "======================================================================"
echo " automatic = the warning the backend actually sent the UI matched the expectation"
echo " If the two columns disagree, that case is worth a closer look."
