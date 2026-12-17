# Test cases

Each script sends real, encoded messages over UDP to the running backend, the
same way the roadside unit (RSU) and the GPS bridge do. You then watch the UI.
They read the ports from `deploy.env`, so nothing needs configuring.

**Before running any of them:** start the UI (`./scripts/run_all.sh`), and run the
scripts from the `msight_onboard_ui/` folder in the same conda env as the backend.

| Folder | Script | What it tests |
|---|---|---|
| `j2735/` | `test_ica.py` | ICA messages: vehicle cards |
| | `test_rsa.py` | RSA messages: road hazard cards, and the distance filter |
| | `test_sdsm.py` | SDSM messages: detected objects on the map |
| | `test_all.py` | ICA, RSA, SDSM and GPS together, as on the road |
| `gps/` | `test_gps.py` | This car's GPS position |
| `./` | `watch_in_ui.sh`, `play_all_in_ui.sh` | Play the collision cases into the running UI and watch (see below) |
| | `run_each_case.sh` | Run collision cases one at a time, no UI needed, with `-q` / `-v` / `-vv` detail (see below) |
| `collision/` | `test_collision.py` | Collision warnings for one car and one pedestrian, with PASS/FAIL |
| | `replay_intersection.py` | A real recorded drive at a real intersection, replayed onto the map |
| | `check_against_lab.py` | Accuracy: every recorded drive vs the lab's results (no UI needed) |
| | `measure_false_warnings.py` | False warnings: every warning judged against the car's and pedestrian's RTK (no UI needed) |
| | `check_left_turns.py` | Left-turn path prediction vs real left turns (no UI needed) |
| | `check_mcity.py` | The Mcity maps: a made-up right / left turn into a pedestrian at every Mcity intersection (no UI needed) |

`common.py` and `collision/recorded_data.py` are shared helpers, not tests.

## Watching the cases in the UI: `watch_in_ui.sh`

The easiest way to check the collision warnings with your own eyes. With the UI
running (`./scripts/run_all.sh`, open in the browser), in a second terminal:

```bash
./test_cases/watch_in_ui.sh                          # the 10 field-test cases (12/14 at Main & State)
./test_cases/watch_in_ui.sh places                   # turns from every approach, the other crosswalks, next-lane cars
./test_cases/watch_in_ui.sh edge                     # borderline: just inside / just outside each limit
./test_cases/watch_in_ui.sh all                      # everything
./test_cases/watch_in_ui.sh van-vru-right v2v-merge  # just these
```

For each case it prints what happens and what the UI should show, waits for
Enter, plays it (about 15 s), prints the automatic PASS/FAIL (from the warning the
backend actually sent the UI), and asks what you saw. The summary at the end lists
both; if they disagree, look at that case again. `s` skips a case, `q` stops.

To run them all in a row with no input, just watching the browser:

```bash
./test_cases/play_all_in_ui.sh                       # the 10 field-test cases, about 4 min
./test_cases/play_all_in_ui.sh places                # 18 cases from every approach, about 8 min
./test_cases/play_all_in_ui.sh edge                  # 13 borderline cases, about 6 min
./test_cases/play_all_in_ui.sh all                   # everything
```

Same cases and descriptions (both scripts read them from `ui_cases.sh`), the
automatic PASS/FAIL after each, and a summary at the end; exit code 0 only if all passed.

## Each case on its own, with more or less detail: `run_each_case.sh`

Runs the collision cases one at a time through the backend's code (no UI needed;
`--ui` plays them into the running UI instead), with a summary at the end:

```bash
./test_cases/run_each_case.sh                        # the supervisor's 4 field cases + their -late versions
./test_cases/run_each_case.sh case1                  # case 1 from all 4 approaches: plain, -just-warns, -just-misses
./test_cases/run_each_case.sh -q close               # all 32 close cases, PASS/FAIL only (~45 s)
./test_cases/run_each_case.sh -v lanes               # the plain cases from every approach, a line per second
./test_cases/run_each_case.sh -vv case3-left-cross-from-east-just-misses   # every frame, with the backend's gap
./test_cases/run_each_case.sh --ui case1-merge-from-east-just-warns case1-merge-from-east-just-misses
```

| Level | Prints |
|---|---|
| `-q` | PASS / FAIL |
| (none) | when it warned and the backend's gap or distance; for close cases the true gap and how close the backend came to its limit |
| `-v` | + a line per second: distance between them, the warning the UI got |
| `-vv` | + every frame (10 a second); for vehicles the backend's gap in every frame even when it is too big to warn (`*` = under the limit) |

What to run: `field`, `case1` … `case4`, `close`, `lanes`, `edge`, `all`, or any
case name or the start of names. `--help` lists them.

The **close cases** (`-just-warns` / `-just-misses`) sit 0.1 s either side of where
the backend's decision flips, with Avalon starting from the stop line as in the field.
The flip points come from sweeping the backend, so they show where it really draws
the line (which is not always the configured limit, see below). They are stored in
`collision/close_cases.json` together with the V2V limits they were found with;
after changing `V2V_CROSS_GAP_S` / `V2V_MERGE_HEADWAY_S`, run
`python test_cases/collision/test_collision.py --calibrate` (about 4 min). Until
then the vehicle close cases are skipped and say why.

Where the backend flips with the limits at 1.0 s crossing / 2.0 s merge:

| Case | from the south | north | west | east |
|---|---|---|---|---|
| 1 merge (true headway) | 2.70 s | 2.32 s | 2.65 s | 1.76 s |
| 2 pedestrian, right turn (s after Avalon) | 5.88 s | 5.80 s | 5.79 s | 5.66 s |
| 3 left cross (true crossing gap) | 4.37 s | 2.80 s | 3.54 s | 3.51 s (the field case) |
| 4 pedestrian, left turn (s after Avalon) | 5.88 s | 7.32 s | 6.20 s | 7.09 s |

Why the vehicle ones are not exactly the limits:
- Avalon starts from a stop, and while it speeds up the backend predicts it at 4.5 m/s,
  so its merge headway reads low early on (up to ~0.7 s low), then settles to the truth.
- Case 3: the oncoming car's lane (or, still upstream on the west approach, the lanes
  it is in) can also turn RIGHT into the road Avalon turns into, and from the south and
  west Avalon may end in either of two lanes. The backend checks those possible paths
  too and warns about them as a merge (2.0 s limit), so a left turn warns about an
  oncoming car up to ~3.5 s behind. Which of merge / crossing it shows can change, so
  the close vehicle cases only check warning or not.
- Case 1 from the north and case 3 from the south: past the flip the backend never
  compares the two at all; vehicle checks run only while Avalon is turning, and the car
  isn't close enough before Avalon finishes the turn.

---

## j2735/

### test_ica.py
Each ICA shows as a blue vehicle card and a red pin on the map, then clears after about 5 s.

```bash
python test_cases/j2735/test_ica.py                  # all 7 scenarios, 4 s apart
python test_cases/j2735/test_ica.py hard-braking     # just one
python test_cases/j2735/test_ica.py --list           # names: stop-line, hard-braking, hazard-stop-braking,
                                                     #   hazard-lights, loss-of-control, disabled, crash
```

### test_rsa.py
Each RSA shows as a card and a red pin on the map, then clears after about 5 s.

```bash
python test_cases/j2735/test_rsa.py                  # all 6 scenarios, 4 s apart
python test_cases/j2735/test_rsa.py black-ice        # just one
python test_cases/j2735/test_rsa.py --list           # names: pedestrian-accident, runaway-vehicle,
                                                     #   wet-pavement, debris, black-ice, vehicle-fire
python test_cases/j2735/test_rsa.py out-of-range     # distance filter (needs RELEVANCE_FILTER=1)
```

`out-of-range` sends a 100 m RSA with the car 400 m away (the backend prints
"hidden" and no card appears), then 20 m away (card appears). With
`RELEVANCE_FILTER=0` in `deploy.env`, both are shown.

### test_sdsm.py
Objects appear on the map and in the SDSM box (no cards). One message per second.

```bash
python test_cases/j2735/test_sdsm.py                 # moving: 2 vehicles + 1 pedestrian, until Ctrl+C
python test_cases/j2735/test_sdsm.py still           # the same 3 standing still, 30 s
python test_cases/j2735/test_sdsm.py vehicle         # one vehicle with every optional field, 20 s
python test_cases/j2735/test_sdsm.py obstacle        # one obstacle (grey), 20 s
python test_cases/j2735/test_sdsm.py signal-loss     # 10 s, then stops: markers clear within ~5 s
python test_cases/j2735/test_sdsm.py still --seconds 60
```

### test_all.py
SDSM and GPS every 0.5 s in the background, plus ICA/RSA.

```bash
python test_cases/j2735/test_all.py                  # realistic: an ICA or RSA every 4-15 s, until Ctrl+C
python test_cases/j2735/test_all.py burst            # 6 alerts in 3 s: cards stack, then clear
python test_cases/j2735/test_all.py stack            # alerts a few seconds apart, overlapping
python test_cases/j2735/test_all.py quiet            # 15 s of SDSM + GPS only, then one RSA
```

All four j2735 scripts take `--binary` to send raw bytes like a real RSU
(default is hex text; the backend accepts both).

---

## gps/

### test_gps.py
This car shows as the cyan box on the map and in the GPS box. One fix every 0.5 s.

```bash
python test_cases/gps/test_gps.py                    # moving back and forth, until Ctrl+C
python test_cases/gps/test_gps.py still              # parked in one spot, 15 s
python test_cases/gps/test_gps.py signal-loss        # 10 s, then stops: car and GPS box clear within ~5 s
```

---

## collision/

These need the conda env with lanelet2 (`environment.yml`) and the backend in
`COLLISION_PREDICTION=both_turns` (the default in `deploy.env`; `right_turn` = right turns only).
In the table, "map" means `right_turn` or `both_turns` (`both_turns` for the left-turn cases).

### test_collision.py
One car and one pedestrian (or, for `v2v-*`, Avalon and other vehicles), encoded as real SDSM plus this car's GPS, 10 messages
a second. Prints a table each second and the warning the UI raised, then PASS or FAIL.

| Scenario | What happens | Expect | Backend mode |
|---|---|---|---|
| `collision` (default) | car turns right at Plymouth & Huron Pkwy as a pedestrian crosses there | warning | map |
| `no-collision` | same, but the pedestrian arrives 12 s after the car | no warning | map |
| `no-gps` | same collision, but no GPS for this car | no warning | map |
| `collision-scope-all` | the same collision with `COLLISION_SCOPE=all`: still this car's own (red) | warning | map |
| `nearby` | you wait 35 m back; another car turns right into the pedestrian, `COLLISION_SCOPE=all` | NEARBY warning | map |
| `nearby-scope-ego` | the same with the default `COLLISION_SCOPE=ego` | no warning | map |
| `left-turn` | car in the dedicated left-turn lane turns left as a pedestrian crosses, `both_turns` | warning | map |
| `left-turn-miss` | left turn, but the pedestrian arrives 12 s after the car | no warning | map |
| `left-turn-off` | the left-turn collision with `right_turn` (right turns only) | no warning | map |
| `mcity-collision` | at Mcity (intersection `mcity_052_039`), car drives north and turns right as a pedestrian crosses there | warning | map |
| `mcity-no-collision` | same, but the pedestrian crosses 12 s after the car | no warning | map |
| `mcity-left-turn` | at Mcity, car drives east and turns left as a pedestrian crosses there, `both_turns` | warning | map |
| `v2v-merge` | field-test case 1 at Mcity: Avalon waits at the red beside the van (in the left-turn pocket), then turns right; a through car on green heads for the same lane | vehicle warning (merge) | map |
| `v2v-merge-late` | same, but the through car gets there 6 s after Avalon | no warning | map |
| `v2v-van-only` | Avalon turns right on red beside the stopped van, no other car | no warning | map |
| `v2v-left-cross` | field-test case 3: Avalon waits, then turns left past the van waiting opposite; an oncoming through car (middle lane) crosses its turn, `both_turns` | vehicle warning (crossing) | map |
| `v2v-left-cross-late` | same, but the oncoming car gets there 6 s after Avalon | no warning | map |
| `v2v-straight` | Avalon drives straight west as an oncoming car drives straight east | no warning | map |
| `van-vru-right` | field-test case 2: Avalon waits at the red beside the van, then turns right as a pedestrian crosses east in front (must warn within 1.5 s of pulling away) | warning | map |
| `van-vru-right-late` | same, but the pedestrian gets there 8 s after Avalon | no warning | map |
| `van-vru-right-offlane` | case 2 with the van 3.5 m to Avalon's right where the map has no lane (the lab's original blocking rule fails this one) | warning | map |
| `van-vru-left` | field-test case 4: Avalon turns left past the van waiting opposite as a pedestrian crosses east where it turns in, `both_turns` | warning | map |
| `van-vru-left-late` | same, but the pedestrian gets there 8 s after Avalon | no warning | map |
| `queued-car-blocks` | a car waits on Avalon's turn, between Avalon and a pedestrian: it is in the way, so no warning (the lab's blocking rule, kept) | no warning | map |
| `queued-car-control` | same without the waiting car | warning | map |
| `v2v-from-north-left`, `v2v-from-south-left`, `v2v-from-west-left` | Main & State from the other approaches (the name says where Avalon comes from): left turn, an oncoming car crosses | vehicle warning (crossing) | map |
| `v2v-from-north-right`, `v2v-from-west-right`, `v2v-from-east-right` | right turn, a through car heads for the same lane | vehicle warning (merge) | map |
| `...-late` twins of the six above | the other car 6 s after Avalon | no warning | map |
| `v2v-next-lane-right`, `v2v-next-lane-left` | a car beside Avalon goes straight in its own lane, at the same moment | no warning | map |
| `v2v-two-lane-exit` | left turn into the 2-lane north road; a car goes straight into the outer lane. Avalon may end in either lane | vehicle warning (merge) | map |
| `vru-north-crosswalk`, `vru-west-crosswalk`, `vru-south-crosswalk-from-west`, `vru-east-crosswalk-left`, `vru-west-crosswalk-left`, `vru-north-crosswalk-left` (+ `-late` for the first two) | a pedestrian on another crosswalk where Avalon turns in | warning (late: none) | map |
| `edge-merge-ahead-inside` / `-outside`, `edge-merge-behind-inside` / `-outside` | merge headway 0.2 s under / over `V2V_MERGE_HEADWAY_S` (read from deploy.env, so they follow it); Avalon at a steady 6 m/s | warning / none | map |
| `edge-cross-after-inside` / `-outside`, `edge-cross-before-inside` | crossing gap 0.2 s under / over `V2V_CROSS_GAP_S` | warning / none | map |
| `edge-cross-before-outside` | the oncoming car clears the point 0.2 s more than the limit before Avalon: KNOWN issue, a brief "0.0 s" warning as it drives off the point | (known issue) | map |
| `edge-vru-after-5.6` / `-6.1`, `edge-vru-before-5.6` / `-6.1` | pedestrian this many seconds after / before Avalon: within / beyond the 5 m reach | warning / none | map |
| `edge-vru-walk-1.1` / `-0.8` | pedestrian speed just over / under "stopped" (1.0 m/s) | warning / none | map |
| `edge-block-2.0` / `-2.6` | a car this far beside Avalon's turn: in / out of the 2.4 m blocking band | none / warning | map |
| `case1-merge-from-<approach>` … `case4-vru-left-from-<approach>` | the 4 field cases from all 4 approaches, van in place | warning | map |
| `…-just-warns` / `…-just-misses` | 0.1 s either side of where the backend flips (see `run_each_case.sh` above) | warning / none | map |
| `straight-crossing` | car drives straight, pedestrian crosses in front | warning | straight_line |
| `straight-miss` | pedestrian walks 15 m to the side | no warning | straight_line |
| `straight-passed` | car has just passed a standing pedestrian | no warning | straight_line |
| `straight-stopped` | car stopped while a pedestrian crosses | no warning | straight_line |

```bash
python test_cases/collision/test_collision.py                 # collision, sent to the running UI
python test_cases/collision/test_collision.py no-collision
python test_cases/collision/test_collision.py --check         # no UI: all 116 through the backend code, PASS/FAIL
python test_cases/collision/test_collision.py --check --only edge-   # just the borderline ones, with the backend's own gap/distance
COLLISION_SCOPE=all ./scripts/run_all.sh                              # then, in another terminal:
python test_cases/collision/test_collision.py nearby          # orange NEARBY card in the UI
python test_cases/collision/test_collision.py v2v-merge       # red vehicle card: case 1 at Mcity
```

Vehicle-to-vehicle warnings (`COLLISION_V2V=1`, `backend/collision/vehicle_conflict.py`) compare a turning
vehicle's predicted path with every other moving vehicle's: a **crossing** (paths cross and go
separate ways) warns when the two pass the point less than `V2V_CROSS_GAP_S` (1.0 s) apart, a
**merge** (they end up in one lane) when they get there less than `V2V_MERGE_HEADWAY_S` (2.0 s)
apart, either way only within 5 s. Only while the vehicle is turning; stopped vehicles and cars
already in the same lane are not checked.

A vehicle only suppresses a pedestrian warning when it is on the turning vehicle's path,
between it and the pedestrian (within half the two vehicles' widths + 0.5 m of the path).
The lab's rule used a ~5 m radius, so a van stopped in the next lane suppressed the warning
for a pedestrian it hides (field-test case 2); see `_blocked_by_vehicle` in
`collision_engine/warning/conflict/conflict_detector.py`.

### measure_false_warnings.py
No UI needed. Runs every recorded pedestrian drive through the backend's collision code and
judges each warning frame with the RTK GPS of both the test car and the pedestrian (same
method as the lab's `analysis/07_warning_analysis.py`):

| Bucket | Meaning |
|---|---|
| valid | the pedestrian had started crossing, real paths cross with PET <= 5 s, neither had passed yet |
| before crossing | the pedestrian hadn't started crossing yet |
| after passing | both had already passed the conflict point |
| not a conflict | the real paths never crossed, or PET > 5 s |
| other pedestrian | more than 10 m from the RTK pedestrian: no ground truth, not judged |

Per run: hit / MISS / FALSE ALARM / quiet, the PET, and the real time-to-collision when the
first valid warning appeared (lead). Takes about 10 minutes for all 90 runs.

```bash
python test_cases/collision/measure_false_warnings.py
python test_cases/collision/measure_false_warnings.py --intersection huron_plymouth --sensor ouster
python test_cases/collision/measure_false_warnings.py --csv results.csv    # one row per run
python test_cases/collision/measure_false_warnings.py --scope all          # also count NEARBY warnings
```

### check_left_turns.py
No UI needed (prints a table in the terminal; to see left turns on the map, use
`replay_intersection.py` or `test_collision.py left-turn` with `COLLISION_PREDICTION=both_turns`). Runs the lab's 37 staged left-turn drives (Ouster, mapped intersections) with
`COLLISION_PREDICTION=both_turns`. For frames where the car really turns within 3 s it reports how many
had a left-turn path, and how far the predicted position 1 / 2 / 3 s ahead was from the RTK.

```bash
python test_cases/collision/check_left_turns.py
```

### check_mcity.py
No UI needed. Checks the 15 Mcity intersection maps (`collision_engine/map_files/mcity_*`,
made from Mcity's open-source map by `scripts/make_mcity_maps.py`). At every tagged turn
it drives this car 35 m up the approach and through the turn while a pedestrian waits at
the kerb and crosses the road the car turns into. Each turn runs twice: the pedestrian
meets the car (expect a warning) and arrives 12 s late (expect none). The map is picked
from GPS as in the car. Right now 88 of 88 pass.

```bash
python test_cases/collision/check_mcity.py
python test_cases/collision/check_mcity.py --right-only
python test_cases/collision/check_mcity.py --map mcity_052_039
```

### replay_intersection.py
Replays a real recorded drive (the sensor's SDSM and the test car's GPS) in real
time, so you can watch it on the map at that intersection.

```bash
python test_cases/collision/replay_intersection.py --list     # all 82 drives (45 pedestrian, 37 left-turn) and their sensors
python test_cases/collision/replay_intersection.py huron_plymouth/clear_day_2026-04-02/vru_1
python test_cases/collision/replay_intersection.py huron_plymouth/clear_day_2026-04-02/vru_1 --sensor derq --speed 2
```

Left-turn drives (`left_turn_N`, Ouster only) need the backend started with
`COLLISION_PREDICTION=both_turns` (the default) to show left-turn warnings:

```bash
COLLISION_PREDICTION=both_turns ./scripts/run_all.sh                  # terminal 1
python test_cases/collision/replay_intersection.py glen_huron/clear_day_2026-04-12/left_turn_1 --ego bsm
```

`--sensor` ouster (default) / derq / msight; it must match `COLLISION_SOURCE`
for collision prediction to use it. `--ego rtk` (default, the car's RTK GPS) or
`bsm` (what the car broadcast).

### check_against_lab.py
No UI needed. Runs every recorded drive through the backend's collision code and
compares with the lab's own results (msight_warning_app). One line per drive and a
total (90 of 90 agreed on warn / no warn when last run). Takes about 10 minutes.

```bash
python test_cases/collision/check_against_lab.py
python test_cases/collision/check_against_lab.py --intersection huron_plymouth
python test_cases/collision/check_against_lab.py --ego rtk    # real RTK GPS instead of BSM
```

---

## Notes

- **Backend on another computer:** `MOCK_TARGET_HOST=<its IP> python test_cases/...`
- **Different ports:** set them in `deploy.env`; the scripts and backend both read it.
- **Recorded data** (`collision/data/`, ~125 MB): `scenarios/` raw recordings
  (with `rtk_vru.csv`, the pedestrian's RTK), `lab_results/` the lab's results,
  `regenerated_msight/` msight SDSM with pedestrians relabelled, `left_turn/` the
  lab's staged left-turn drives (Ouster, RTK, BSM).
