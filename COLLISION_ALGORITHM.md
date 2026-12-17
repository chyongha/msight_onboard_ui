# Collision prediction: how it works and what to tune

A reference for evaluating the algorithm in the field: what happens to every SDSM
message, which file does each step, and where every number lives.

Two checks run on every SDSM frame:

- **Vehicle vs pedestrian/cyclist (VRU)**: the lab's algorithm (`collision_engine/`),
  with one change of ours (the blocking rule).
- **Vehicle vs vehicle (V2V)**: ours (`backend/collision/vehicle_conflict.py`), built on
  the paths the lab's code already predicts.

Both only work at a mapped intersection (30 maps in `collision_engine/map_files/`,
including Main & State = `mcity_052_039`).

---

## 1. Which file does what

| Step | File | What it does |
|---|---|---|
| Receive | `backend/network/udp_listener.py` | UDP from the RSU (SDSM/RSA/ICA) and the GPS bridge; hands SDSM to collision prediction |
| Orchestrate | `backend/collision/turn_conflict.py` (`TurnConflictDetector.process`) | Steps 1-12 below, for every SDSM message |
| Parse SDSM | `collision_engine/warning/preprocessing/msg_parser.py` | SDSM objects -> map metres (uses the sensor offset/rotation from config) |
| Track | `collision_engine/warning/preprocessing/kalman_filter.py` | Kalman filter per object: smooth position, speed, heading |
| Lane-match | `collision_engine/warning/preprocessing/map_matcher.py` | HMM: which lanelet each object is in |
| Classify | `collision_engine/warning/preprocessing/movement_classifier.py` | STOP / RIGHT_TURN / LEFT_TURN / LANE_KEEPING per vehicle |
| Predict | `collision_engine/warning/preprocessing/trajectory_predictor.py` | 5 s path along the lane route (vehicles); `preprocessor.py` does the straight-line path for VRUs |
| Glue | `collision_engine/warning/preprocessing/preprocessor.py` | Runs track -> match -> classify -> predict |
| VRU check | `collision_engine/warning/conflict/warning_generator.py` (`WarningEngine`) + `conflict_detector.py` (`detect_rt_conflicts`, `_blocked_by_vehicle`) | Turning vehicle vs moving VRU, plus how long a warning stays |
| V2V check | `backend/collision/vehicle_conflict.py` | Turning vehicle vs other moving vehicles: crossing / merge |
| UI message | `backend/v2x/alert_formatter.py` (`format_conflict`) | Conflict -> the card the UI shows |
| UI | `frontend/src/composables/useSocket.js`, `components/MapView.vue` | Card, red highlights, X at the meeting point |
| Settings | `deploy.env` / `deploy.local.env` -> `backend/core/config.py`; `collision_engine/configs/*.yaml` | See section 5 |
| Maps | `collision_engine/map_files/<name>/lanelet2.osm`; Mcity ones built by `scripts/make_mcity_maps.py` | Lanes and which ones turn |

---

## 2. Every SDSM message (`turn_conflict.py`, `process`)

1. **Filter**: only SDSM from the sensor system in `COLLISION_SOURCE` (from the first letter
   of its source ID: O = ouster, M = msight, D = derq), and only at the mapped intersection
   nearest this car's GPS (within `COLLISION_SITE_RADIUS_M`). The log says once per source ID
   whether it is used (`[collision] using SDSM from source ...` / `... NOT used ...`).
2. **Parse** the objects into map metres.
3. **Clock check**: the SDSM time jumping back > 1 s or a gap > 5 s restarts tracking; late packets are dropped.
4. **ID 0** is reserved for this car (a sensor object with ID 0 is renamed).
5. **Merge** the halves of one sensor frame (Ouster sends each 0.1 s frame as two messages).
6. **This car**: the nearest SDSM vehicle within `COLLISION_EGO_MATCH_M` of the GPS is assumed to be
   this car seen by the sensor and is replaced by the GPS position (ID 0, 5.0 x 2.0 m).
   No GPS fix newer than `COLLISION_EGO_MAX_AGE_S` -> no warnings at all.
7. **Track, lane-match, classify, predict** (the lab's preprocessor):
   - an object is only used after `warmup_frames` frames;
   - **stopped** below `stopped_speed` (vehicles AND VRUs): no path, never checked;
   - vehicle class: on a turn lanelet -> that turn; in a right-only or left-only approach lane
     -> that turn; in a lane allowing straight AND right -> **always RIGHT_TURN**;
     otherwise lane keeping;
   - vehicle path: along the lane route for `prediction_time_horizon` seconds every `dt`,
     at the vehicle's speed but **never slower than `min_pred_speed` (4.5 m/s)**;
     past the mapped lanes it continues straight;
   - VRU path: straight line at its current velocity.
8. **VRU check** (section 3).
9. Keep conflicts with time-to-conflict <= `ttc_threshold`, and only this car's
   (plus other cars' as NEARBY with `COLLISION_SCOPE=all`).
10. Mark which warnings are new (for the log line).
11. Build the UI message: the X at the predicted meeting point and the warning circle.
12. **V2V check** (section 4), if `COLLISION_V2V=1`.

---

## 3. Vehicle vs VRU (pedestrian / cyclist)

**Who is checked**: every vehicle that is moving AND has a right-turn or left-turn path
(straight-driving vehicles are never checked against VRUs), against every VRU that is
moving (speed >= `stopped_speed`, i.e. **pedestrians slower than 1.0 m/s are ignored**).
Left turns only with `COLLISION_PREDICTION=both_turns`.

**A pair is a conflict when ALL of these hold** (`conflict_detector.py`, `detect_rt_conflicts`):

1. **Close enough**: at some moment in the 5 s, the vehicle's and the VRU's predicted
   positions at the same time are within `spatial_threshold` (2.0 m; the lab ships 5.0), measured edge to edge
   (centre distance minus both half-diagonals).
2. **Walking toward it**: the VRU is moving toward the point where the paths cross
   (or, if they don't cross, the midpoint of their closest approach), not away from it.
3. **Crossing, not alongside**: the vehicle's direction there and the VRU's direction differ
   by at least `min_crossing_angle_deg` (30 deg).
4. **Nothing in the way** (`_blocked_by_vehicle`, `enable_vehicle_blocking`): no other
   vehicle is ON the turning vehicle's path before the conflict point. "On the path" =
   its centre within half the two vehicles' widths + `BLOCK_MARGIN_M` (0.5 m) of the path,
   about 2.4 m. *(Our change: the lab used both half-diagonals, about 5 m, so a van stopped
   in the next lane "blocked" and the pedestrian it hides got no warning.)*

**Time to conflict** = when the first of the two reaches the crossing point.
Then step 9 keeps it only if that is <= `ttc_threshold` (5 s).

**How long a warning lasts** (`warning_generator.py`): once raised, the pair stays active
while the VRU is still within `spatial_threshold` of the vehicle's predicted path, even if
conditions 1-4 stop holding for a frame. It ends when the VRU leaves that range or the
vehicle no longer has a turn path (e.g. it stopped).

---

## 4. Vehicle vs vehicle (ours, `vehicle_conflict.py`)

**Who is checked**: a moving vehicle with a turn path (this car only, unless
`COLLISION_SCOPE=all`) against every other moving vehicle, using each of the other
vehicle's paths (right turn, left turn, straight). Stopped vehicles have no path, so a
car waiting at a light never triggers it.

**Skipped**: a vehicle already in the same lane (its position within `SAME_LANE_M` (1.75 m)
of the other's path, heading within 30 deg): that is following, not a turn conflict.

**Where the paths meet** (`_meeting`): the first point where the two paths properly cross,
or, if they don't, the first point of the turning vehicle's path within `MEET_M` (1.0 m)
of the other's path.

**Crossing or merge**:

| | When | Warns if | Setting |
|---|---|---|---|
| **crossing** (e.g. left turn across an oncoming car) | they meet at >= `CROSS_MIN_ANGLE_DEG` (30 deg) and go separate ways | each car needs a moment to pass the point: (own length/2 + other width/2 + `PASS_MARGIN_M` 0.5 m) / its speed. Warn when those moments overlap or are less than **`V2V_CROSS_GAP_S` (1.0 s)** apart | `deploy.env` |
| **merge** (e.g. right turn into a through car's lane) | they end up in the same lane: within `MERGE_JOIN_M` (10 m) after meeting, the turning path gets within 1.75 m of the other's, going its way, and stays there for `MERGE_CHECK_M` (3 m). The other car's path is carried on straight past its 5 s end for this | the one coming in second would have to brake harder than **`V2V_MERGE_BRAKE_MS2` (3.4 m/s²)** not to hit the one ahead, or they would be side by side. When it gets there: room = how far the first is past the point − half of each length; braking = (its speed − the first's)² / (2 × room) (DRAC). A car just following (no faster) never warns | `deploy.env` |

Both: only when the first of them gets there within `ttc_threshold` (5 s).

**Turning on and off** (`VehicleConflictTracker`): a warning starts after it is found in
**2 frames in a row** and stays **0.5 s** after the last frame it was found.

**Time to conflict** on the card = when the first of the two reaches the meeting point.

---

## 5. Where to change each number

Restart the backend (`./scripts/run_all.sh`) after any change.
Three places, from easiest to hardest:

- **A. `deploy.env`** (shared, in git) or **`deploy.local.env`** (this computer only, not in
  git, wins over `deploy.env`): our settings, read by `backend/core/config.py`.
- **B. `collision_engine/configs/general_configs.yaml`**: the lab's settings, used at every
  intersection. To change one intersection/sensor only, put the same keys in
  `collision_engine/configs/intersection_configs/<map name>.yaml` or
  `collision_engine/configs/<source>_configs/<map name>.yaml` (they override the general file;
  for the Mcity maps none exist yet, so the general file is all that applies).
- **C. A constant in the code**: change the line, nothing else.

### "How far / how early it warns"

| I want to change | Setting | Now | Where |
|---|---|---|---|
| How far ahead (time) a warning may be | `ttc_threshold` | 5.0 s | B `warning:` |
| How far ahead paths are predicted | `prediction_time_horizon` (keep >= `ttc_threshold`) | 5.0 s | B `warning:` |
| Prediction time step | `dt` | 0.1 s | B `warning:` |
| How close vehicle and VRU must come (VRU check, and how long a VRU warning lasts) | `spatial_threshold` | 2.0 m | B `warning:` |
| Angle below which vehicle and VRU count as "alongside" (no warning) | `min_crossing_angle_deg` | 30 deg | B `warning:` |
| Speed the turn is assumed to happen at, at least | `min_pred_speed` | 4.5 m/s | B `lane_matching:` |
| V2V: crossing gap | `V2V_CROSS_GAP_S` | 1.0 s | A |
| V2V: merge braking (DRAC) the second car may need | `V2V_MERGE_BRAKE_MS2` | 3.4 m/s² | A |
| V2V: the other car's paths end where they turn harder than it could at its speed / measured over / what counts as a turn | `MAX_SIDE_ACCEL_MS2` 5.0 m/s² (speed² × curvature), `CURVE_WINDOW_M` 3.0 m, `TURN_DEG` 45 within `TURN_WINDOW_M` 15 m (and ending up 45° off, so lane shifts don't count) | | C top of `backend/collision/vehicle_conflict.py` |
| V2V: a car in a straight-or-right lane also gets its straight-in-lane path (the lab only predicts the right turn there) | | | C `backend/collision/turn_conflict.py`, `_add_straight_paths` |
| V2V: a turning car speeding up gets its path re-timed: from / at most / levelling off at / measured over | `ACCEL_MIN_MS2` 0.5, `ACCEL_MAX_MS2` 2.5 m/s², `TURN_SPEED_CAP_MS` 6.0 m/s (or its speed, if faster), `ACCEL_WINDOW_S` 0.5 s | | C top of `backend/collision/vehicle_conflict.py` |
| V2V: how close paths count as "meeting" / "same lane" / merge check length / crossing angle / passing margin | `MEET_M` 1.0 m, `SAME_LANE_M` 1.75 m, `MERGE_CHECK_M` 3.0 m, `MERGE_JOIN_M` 10.0 m, `CROSS_MIN_ANGLE_DEG` 30, `PASS_MARGIN_M` 0.5 m | | C top of `backend/collision/vehicle_conflict.py` |
| V2V: frames before a warning starts / how long it stays | `confirm_frames=2`, `hold_s=0.5` | | C `backend/collision/turn_conflict.py`, `_Site.__init__` (`VehicleConflictTracker(...)`) |

### "Who counts"

| I want to change | Setting | Now | Where |
|---|---|---|---|
| Below this speed an object is "stopped" and never checked (vehicles AND pedestrians) | `stopped_speed` | 1.0 m/s | B `motion:` (`vru_moving_speed` there is not used) |
| Frames before a new object is used | `warmup_frames` | 5 (0.5 s) | B `kalman_filter:` |
| Frames an object survives without being seen | `max_missed_frames` | 15 | B `kalman_filter:` |
| Kalman smoothing (position noise / how fast speed and heading adapt) | `r_std`, `acc_std` | 0.5 m, 10.0 | B `kalman_filter:` |
| Size used when the sensor sends none | `vehicle_length/width`, `vru_length/width` | 4.0 x 1.5, 0.5 x 0.5 m | B `road_user:` |
| Size of this car | `_EGO_LENGTH_M`, `_EGO_WIDTH_M` | 5.0 x 2.0 m | C top of `backend/collision/turn_conflict.py` |
| Whether a vehicle on the path blocks a VRU warning | `enable_vehicle_blocking` | true | B `warning:` |
| How close to the path a vehicle must be to block | `BLOCK_MARGIN_M` (+ half widths) | 0.5 m | C `collision_engine/warning/conflict/conflict_detector.py` |
| Left turns too | `COLLISION_PREDICTION` (`both_turns`, or `right_turn` for right only) | both_turns | A |
| V2V on/off | `COLLISION_V2V` | 1 | A |
| Only this car, or other cars too (NEARBY) | `COLLISION_SCOPE` | `all` in deploy.env (`ego` recommended for the test) | A |
| Which sensor's SDSM is used | `COLLISION_SOURCE` | ouster | A |

### "Matching this car and the map"

| I want to change | Setting | Now | Where |
|---|---|---|---|
| SDSM vehicle this close to the GPS = this car | `COLLISION_EGO_MATCH_M` | 5.0 m | A |
| GPS older than this = no warnings | `COLLISION_EGO_MAX_AGE_S` | 1.0 s | A |
| How close to an intersection's map the car must be | `COLLISION_SITE_RADIUS_M` | 150 m | A |
| Fixed intersection instead of nearest | `COLLISION_LOCATION` | auto | A (e.g. `mcity_052_039`) |
| Lane-matching search radius | `mm_search_radius_veh` / `_vru` | 5.0 m / 1.0 m | C defaults in `collision_engine/warning/preprocessing/preprocessor.py` |
| Snap distance for building a path along a lane | `max_snap_dist` | 2.0 m | B `lane_matching:` |
| Heading difference allowed when matching a lane | `heading_tolerance_deg` | 90 deg | B `lane_matching:` |
| Below this speed, where a turn lane and a straight lane overlap, the path is predicted along the turn | `turning_speed_threshold` | 9.0 m/s | B `lane_matching:` (used by `trajectory_predictor.py` when choosing the lane to predict along) |
| Sensor objects shifted / rotated relative to the map | `trajectory_preprocessing: offset: [x, y]` (m), `rotate_angle` (deg) | none for Mcity | B, new file `collision_engine/configs/<source>_configs/<map name>.yaml` (copy the shape of `ouster_configs/huronPkwy_plymouth.yaml`) |
| How much road around each Mcity intersection is mapped (vehicles beyond it only get a straight-line path) | `ROAD_BEFORE_AFTER_M` | 50 m (40 m at Main & State) | C `scripts/make_mcity_maps.py`, then rebuild the maps |

### "What the UI does"

| I want to change | Setting | Now | Where |
|---|---|---|---|
| Card stays on screen after the last update | `CLEAR_AFTER_MS` | 7 s | C `frontend/src/composables/useSocket.js`, then `npm run build` |
| Red highlight / X clears after the last update | `CONFLICT_HIGHLIGHT_MS` | 1 s | same |
| Card wording | `_format_vehicle_conflict`, `format_conflict` | | C `backend/v2x/alert_formatter.py` |

---

## 6. Known limits (worth recording when they happen)

- **No warning while this car is stopped**: it has no path until it moves faster than
  `stopped_speed`. In field case 2 (pedestrian 3.5 m ahead at a red light) the warning comes
  about 1 s after pulling away.
- **Paths assume at least 4.5 m/s**, so a car creeping or pulling away is predicted to arrive
  earlier than it really does (the time to conflict on the card reads short).
- **A lane allowing straight and right is always predicted as a right turn**: a car going
  straight there gets warnings meant for a right turn.
- **Straight-driving vehicles are never checked against pedestrians**, and V2V only covers
  the turning vehicle (a car turning across this car while this car goes straight is not warned).
- **Pedestrians slower than 1.0 m/s** count as standing still and are not checked.
- **Lane matching of stopped vehicles is loose**: a van waiting in a turn pocket may be
  matched to the turn lanelet or the next lane (this is why the blocking rule is geometric).
- **SDSM from a source other than `COLLISION_SOURCE` is shown on the map but never used**
  (watch for the `[collision] ... NOT used ...` line at the start).

## 7. What the log shows during a run

| Line | Meaning |
|---|---|
| `[collision] at mcity_052_039 ...` | the intersection picked from this car's GPS |
| `[collision] using SDSM from source 'O081' (ouster)` | SDSM from this sensor is used for prediction |
| `[collision] SDSM from source 'RTK1' ... NOT used ...` | shown on the map, never used for warnings |
| `[udp ...] SDSM  Possible collision in 3.6 s: vehicle #303` | a NEW warning (one line when it starts, not every frame) |
| `[udp ...] SDSM  from 192.168.x.x: 3 object(s) (summarized every 10s)` | SDSM is arriving |
| `[udp ...] ego GPS from 127.0.0.1: lat ..., lon ... (summarized every 10s)` | this car's GPS is arriving |
| `[udp ...] SDSM  arriving on port 3434, which deploy.env assigns to RSA ...` | ports don't match the RSU (still handled correctly) |

Only the start of each warning is logged, not raw SDSM or GPS, so a run can't be replayed
afterwards from this log. To check timings later, record the raw messages (e.g. a packet
capture of the UDP ports: `sudo tcpdump -i any -w run.pcap udp portrange 3434-3436 or udp port 4003`).

After changing any number, run the checks (conda env `msight_warning`, from this folder):

```bash
python test_cases/collision/test_collision.py --check     # 29 scenarios, PASS/FAIL
python test_cases/collision/check_mcity.py                # every turn at every Mcity intersection
python test_cases/collision/check_against_lab.py          # 90 recorded drives vs the lab (~10 min)
```
