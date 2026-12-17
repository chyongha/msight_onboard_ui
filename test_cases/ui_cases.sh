# Shared by watch_in_ui.sh (one case at a time, you press Enter) and
# play_all_in_ui.sh (everything in a row, no input). Not run on its own.
#
# Each case: name | what happens | what the UI should show.
# The name is a scenario in test_cases/collision/test_collision.py.

FIELD_CASES=(
"v2v-merge|Field case 1 at Main & State: Avalon waits at the red beside the van (left-turn pocket), then turns right. A through car (#303) on the eastbound middle lane heads for the same lane.|About 1 s after Avalon pulls away: a red VEHICLE card, 'Heading for the lane you are turning into'. Car #303 and your car outlined red, a red X where they meet, a red circle. The van (#404) is NOT highlighted."
"v2v-merge-late|Same, but the through car gets there 6 s after Avalon.|NO card. Nothing turns red."
"van-vru-right|Field case 2: Avalon waits beside the van, then turns right on red. A pedestrian (#202) crosses east on the south crosswalk, right in front.|A red PEDESTRIAN card as Avalon pulls away (about 1 s after; the pedestrian is only 3.5 m ahead, so the countdown is short). Pedestrian #202 turns red. The van is NOT highlighted."
"van-vru-right-late|Same, but the pedestrian gets there 8 s after Avalon.|NO card."
"v2v-left-cross|Field case 3: Avalon waits westbound, then turns left past the van waiting opposite. An oncoming through car (#303, middle lane) crosses its turn.|About 1 s after Avalon pulls away: a red VEHICLE card, 'Crossing your left turn'. Car #303 and your car outlined red, a red X where they cross."
"v2v-left-cross-late|Same, but the oncoming car gets there 6 s after Avalon.|NO card."
"van-vru-left|Field case 4: Avalon turns left past the van waiting opposite. A pedestrian (#202) crosses east on the south crosswalk where Avalon turns in.|A red PEDESTRIAN card with 'While you turn left' as Avalon pulls away. Pedestrian #202 turns red."
"van-vru-left-late|Same, but the pedestrian gets there 8 s after Avalon.|NO card."
"v2v-van-only|Avalon turns right on red beside the stopped van; nobody else around.|NO card. A stopped van never warns."
"v2v-straight|Avalon drives straight west while an oncoming car drives straight east.|NO card: vehicle warnings are only for turns."
)
BASIC_CASES=(
"mcity-collision|At Main & State, a car drives north and turns right as a pedestrian crosses the road it turns into.|A red PEDESTRIAN card, pedestrian turns red, red X."
"mcity-no-collision|Same, but the pedestrian crosses 12 s after the car.|NO card."
"mcity-left-turn|At Main & State, a car drives east and turns left as a pedestrian crosses there.|A red PEDESTRIAN card with 'While you turn left'."
)

PLACE_CASES=(
"v2v-from-north-left|Avalon comes down from the NORTH, waits, then turns left (east). An oncoming northbound car (#303) crosses its turn.|About 1 s after Avalon pulls away: a red VEHICLE card, 'Crossing your left turn'. #303 and your car red, a red X in the middle of the intersection."
"v2v-from-north-left-late|Same, the northbound car 6 s after Avalon.|NO card."
"v2v-from-south-left|Avalon in the left-turn pocket from the SOUTH turns left (west). An oncoming southbound car (#303, inner lane) crosses.|A red VEHICLE card, 'Crossing your left turn'."
"v2v-from-west-left|Avalon comes from the WEST and turns left (north). An oncoming westbound car (#303) crosses.|A red VEHICLE card, 'Crossing your left turn'."
"v2v-from-north-right|Avalon comes from the NORTH and turns right (west). A westbound car (#303) heads for the same lane.|A red VEHICLE card, 'Heading for the lane you are turning into'. Red X on the west road."
"v2v-from-west-right|Avalon comes from the WEST (curb lane) and turns right (south). A southbound car (#303) heads for the same lane.|A red VEHICLE card, 'Heading for the lane you are turning into'. Red X on the south road."
"v2v-from-east-right|Avalon comes from the EAST and turns right (north). A northbound car (#303) heads for the same lane.|A red VEHICLE card, 'Heading for the lane you are turning into'. Red X on the north road."
"v2v-from-east-right-late|Same, the northbound car 6 s after Avalon.|NO card."
"v2v-next-lane-right|Avalon turns right from the west curb lane at the same moment the car beside it (middle lane) goes straight.|NO card: they never share a lane."
"v2v-next-lane-left|Avalon turns left from the east at the same moment the car beside it (curb lane) goes straight.|NO card."
"v2v-two-lane-exit|Avalon turns left (from the west) into the 2-lane north road; a northbound car goes straight into the OUTER lane at the same time.|A red VEHICLE card even so: Avalon could end up in either lane, so the backend can't rule it out."
"vru-north-crosswalk|Avalon comes from the EAST and turns right; a pedestrian (#202) walks across the NORTH road.|A red PEDESTRIAN card, #202 red."
"vru-north-crosswalk-late|Same, the pedestrian 8 s after Avalon.|NO card."
"vru-west-crosswalk|Avalon comes from the NORTH and turns right; a pedestrian crosses the WEST road.|A red PEDESTRIAN card."
"vru-south-crosswalk-from-west|Avalon comes from the WEST and turns right; a pedestrian crosses the SOUTH road.|A red PEDESTRIAN card."
"vru-east-crosswalk-left|Avalon comes from the NORTH and turns left; a pedestrian crosses the EAST road.|A red PEDESTRIAN card with 'While you turn left'."
"vru-west-crosswalk-left|Avalon turns left from the SOUTH pocket; a pedestrian crosses the WEST road.|A red PEDESTRIAN card with 'While you turn left'."
"vru-north-crosswalk-left|Avalon comes from the WEST and turns left; a pedestrian crosses the NORTH road.|A red PEDESTRIAN card with 'While you turn left'."
)
# Borderline: Avalon drives through at a steady 6 m/s (no stop). The vehicle cases
# are built 0.2 s inside / outside the V2V limits in deploy.env, so they follow it
# (each case prints its numbers when it starts).
EDGE_CASES=(
"edge-merge-ahead-inside|Avalon turns right (from the south) at 6 m/s; the 9 m/s through car reaches the merge point 0.33 s AHEAD of it: side by side.|A red VEHICLE card, 'Predicted N s apart' with N about 0.3."
"edge-merge-ahead-outside|Same, 0.73 s ahead: Avalon comes in behind a faster car, no braking needed.|NO card."
"edge-merge-behind-inside|The through car gets to the merge point 0.81 s BEHIND Avalon: it would have to brake harder than 3.4 m/s2.|A red VEHICLE card, 'Predicted N s apart'."
"edge-merge-behind-outside|Same, 1.21 s behind: easing off is enough.|NO card."
"edge-cross-after-inside|Avalon turns left (from the east); the oncoming car gets to the crossing point 0.2 s less than V2V_CROSS_GAP_S after Avalon has cleared it.|A red VEHICLE card, 'Crossing your left turn'."
"edge-cross-after-outside|Same, 0.2 s over the limit after.|NO card (a single-frame blip is filtered out)."
"edge-cross-before-inside|The oncoming car clears the crossing point 0.2 s under the limit before Avalon gets there.|A red VEHICLE card, 'Crossing your left turn'."
"edge-vru-after-3.6|Avalon turns right; a pedestrian reaches its path 3.6 s after Avalon passed: still predicted within 2 m.|A red PEDESTRIAN card, 'Predicted to pass within 2.0 m' (about)."
"edge-vru-after-4.1|Same, 4.1 s after: over 2 m.|NO card."
"edge-vru-walk-1.1|Field case 2 without the van; the pedestrian walks slowly, 1.1 m/s.|A red PEDESTRIAN card."
"edge-vru-walk-0.8|Same, the pedestrian creeps at 0.8 m/s: counts as standing.|NO card."
"edge-block-2.0|A car (#505) waits 2.0 m to the side of Avalon's turn, between it and a pedestrian on the east crosswalk.|NO card: within 2.4 m of the path counts as in the way."
"edge-block-2.6|Same car 2.6 m to the side.|A red PEDESTRIAN card: no longer in the way."
)

CARD_CLEAR_S=8   # cards stay up about 7 s; wait this long between cases so each starts clean

# select_cases [all | places | edge | name...]  ->  sets CASES (default: the field cases)
select_cases() {
  if [ $# -eq 0 ]; then
    CASES=("${FIELD_CASES[@]}")
  elif [ "$1" = "all" ]; then
    CASES=("${FIELD_CASES[@]}" "${BASIC_CASES[@]}" "${PLACE_CASES[@]}" "${EDGE_CASES[@]}")
  elif [ "$1" = "places" ]; then
    CASES=("${PLACE_CASES[@]}")
  elif [ "$1" = "edge" ]; then
    CASES=("${EDGE_CASES[@]}")
  else
    CASES=()
    local want c found
    for want in "$@"; do
      found=""
      for c in "${FIELD_CASES[@]}" "${BASIC_CASES[@]}" "${PLACE_CASES[@]}" "${EDGE_CASES[@]}"; do
        [ "${c%%|*}" = "$want" ] && { CASES+=("$c"); found=1; }
      done
      [ -n "$found" ] || { echo "Unknown case: $want"; return 1; }
    done
  fi
}

# check_ready  ->  sets PY and PORT, or explains what's missing and returns 1
check_ready() {
  PY="${PYTHON:-$(command -v python3)}"
  [ -n "$PY" ] || { echo "No python3 found."; return 1; }
  "$PY" -c "import lanelet2" 2>/dev/null || {
    echo "This Python has no lanelet2: $PY"
    echo "Activate the conda env first (conda activate msight_warning), or set PYTHON=..."; return 1; }
  local prediction v2v
  read -r PORT prediction v2v < <("$PY" -c "
import sys; sys.path.insert(0, 'backend')
from core import config
print(config.PORT, config.COLLISION_PREDICTION, int(config.COLLISION_V2V))")
  if ! curl -s -o /dev/null "http://localhost:$PORT/"; then
    echo "The UI isn't running on port $PORT. Start it first:  ./scripts/run_all.sh"; return 1
  fi
  [ "$prediction" = "both_turns" ] || echo "Note: deploy.env has COLLISION_PREDICTION=$prediction; these cases are built for both_turns (the left-turn ones won't warn otherwise)."
  [ "$v2v" = "1" ] || echo "Note: deploy.env has COLLISION_V2V=0, so the vehicle cases won't warn."
  return 0
}

# run_case NAME  ->  plays it into the UI, prints the output, sets AUTO to PASS / FAIL / ERROR
run_case() {
  local out
  out="$("$PY" test_cases/collision/test_collision.py "$1" 2>&1 | grep -v 'websocket-client package')"
  echo "$out" | sed 's/^/   /'
  AUTO="$(echo "$out" | grep -oE '^(PASS|FAIL)' | tail -1)"
  AUTO="${AUTO:-ERROR}"
}
