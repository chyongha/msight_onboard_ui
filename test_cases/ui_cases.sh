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

CARD_CLEAR_S=8   # cards stay up about 7 s; wait this long between cases so each starts clean

# select_cases [all | name...]  ->  sets CASES (default: the field cases)
select_cases() {
  if [ $# -eq 0 ]; then
    CASES=("${FIELD_CASES[@]}")
  elif [ "$1" = "all" ]; then
    CASES=("${FIELD_CASES[@]}" "${BASIC_CASES[@]}")
  else
    CASES=()
    local want c found
    for want in "$@"; do
      found=""
      for c in "${FIELD_CASES[@]}" "${BASIC_CASES[@]}"; do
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
  local turn v2v
  read -r PORT turn v2v < <("$PY" -c "
import sys; sys.path.insert(0, 'backend')
from core import config
print(config.PORT, int(config.COLLISION_TURN), int(config.COLLISION_V2V))")
  if ! curl -s -o /dev/null "http://localhost:$PORT/"; then
    echo "The UI isn't running on port $PORT. Start it first:  ./scripts/run_all.sh"; return 1
  fi
  [ "$turn" = "1" ] || echo "Note: deploy.env has COLLISION_TURN=0, so the left-turn cases won't warn."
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
