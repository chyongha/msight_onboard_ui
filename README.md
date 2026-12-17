# msight_onboard_ui

Decodes ICA (Intersection Collision Avoidance), RSA (RoadSideAlert), and
SDSM (Sensor Data Sharing Message) J2735-style messages arriving over UDP
from an MSight roadside unit (RSU). ICA/RSA display a warning banner + a
map pin at the alert location. SDSM is different — real sensor data (a
reporting station plus whatever vehicles/pedestrians/obstacles it
currently sees), not an alert, shown as a live map overlay instead (see
"SDSM (detected objects)" below). Built with Flask + Flask-SocketIO
(backend) and Vue 3 + Vite (frontend).

## Setup on the vehicle's Linux computer

See **[INSTALL.md](INSTALL.md)**: with sudo, without sudo (uv + the built UI, no
Node.js needed), or each piece by hand, plus every setting you might need to change.
The short version, no sudo needed:

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh   # once, only if `python3 -m venv` doesn't work
./scripts/setup.sh                                 # once, and again when requirements change
./scripts/run_all.sh                                       # UI at http://localhost:5000
```

## Setup on macOS (development)

lanelet2 has no pip build for macOS, so the Python side uses conda:

```bash
conda env create -f environment.yml   # once
conda activate msight_onboard
./scripts/fix_lanelet2_macos.sh       # once; without it Python crashes on import lanelet2.core
./scripts/setup.sh                    # installs the frontend
./scripts/run_all.sh                          # dev server at http://localhost:3000, live reload
```

After changing the UI, run `npm run build` in `frontend/` and commit
`frontend/dist/`: that built copy is what the backend serves on the vehicle.

## Configuration

Every setting is in `deploy.env` (in git, with comments); per-computer changes go
in `deploy.local.env`. The full list, and how to change ports, the v2xlib folder,
the collision mode or the GPS bridge, is in
[INSTALL.md → Changing settings](INSTALL.md#changing-settings).

### Test cases

| Folder | What it tests |
|---|---|
| `test_cases/j2735/` | ICA, RSA, SDSM, and all of them together (`test_ica.py`, `test_rsa.py`, `test_sdsm.py`, `test_all.py`) |
| `test_cases/gps/` | This car's GPS position (`test_gps.py`) |
| `test_cases/collision/` | Collision warnings (`test_collision.py`), replaying recorded drives (`replay_intersection.py`), and accuracy vs the lab (`check_against_lab.py`) |

How to run each one is in [test_cases/README.md](test_cases/README.md).
`test_cases/` is not in git (it holds ~83 MB of recorded data), so copy the folder
to the vehicle computer separately if you want to run the tests there.

## Running the real GPS bridge

`backend/network/gps_bridge.py` is what feeds the map's live ego marker from
a *real* vehicle, instead of the test scripts' simulated path - it
subscribes to the real ROS2 topic a vehicle's GPS/INS driver publishes on
(`/ins/nav_sat_fix`, the same mechanism proven in `veh_coord_node/
sub_veh_ros2.py`) and forwards each fix to the backend over UDP.

This needs an actual ROS2 environment - `rclpy` is not a `pip install`able
package, it has to come from a real ROS2 distribution (installed via `apt`
on Ubuntu, or a Docker/VM sandbox for local development on other OSes). Run
it separately from the Flask backend's own Python environment, wherever it
can actually reach the vehicle's ROS2 network - almost certainly the
vehicle's own onboard computer, not necessarily the same machine the
backend runs on:
```bash
GPS_TARGET_HOST=192.168.1.50 EGO_UDP_PORT=4003 python3 backend/network/gps_bridge.py
```
(`GPS_TARGET_HOST` defaults to `127.0.0.1`, `EGO_UDP_PORT` to `4003` - only
override what's actually different from the backend's own `config.py` values.)

Because `test_cases/gps/test_gps.py` sends the exact same
`{lat, lon, timestamp}` JSON to the same port, testing entirely with the
mocks (no ROS2, no vehicle) already exercises the identical backend/
frontend code path `gps_bridge.py` feeds for real - not an approximation of
the real integration, the same one.

## Backend layout

```
backend/
  app.py              Flask + Socket.IO: starts the listeners, serves the built UI
  requirements.txt
  core/               config.py (settings from deploy.env), geometry.py (lat/lon maths)
  codec/              J2735 encoders/decoders (ICA, RSA, SDSM)
  v2x/                decoder.py (bytes -> message), alert_formatter.py (message -> UI alert),
                      relevance.py (RSA distance filter)
  network/            udp_listener.py (RSU and GPS input), gps_bridge.py (ROS2 GPS -> UDP,
                      run separately under ROS's Python)
  collision/          turn_conflict.py (map-based, the lab's algorithm), vehicle_conflict.py
                      (vehicle-to-vehicle), conflict.py (straight-line), intersections.py
```

Run the backend from `backend/` (`python app.py`, as `scripts/run_all.sh` does);
modules import each other from there, e.g. `from core import config`.

## How it works

```
RSU --(UDP, ASCII hex string)--> udp_listener.py --> decoder.py
                                                          |
                                          peeks the ASN.1 CHOICE tag to
                                          tell ICA/RSA/SDSM apart, then
                                          calls the matching decode function
                                                          |
                                                          v
                                              alert_formatter.py
                                     (decoded dict -> {type, warning,
                                      text, lat, lon} for ICA/RSA - SDSM's
                                      own shape is below, it's not an alert)
                                                          |
                                          socketio.emit('warning', ...)  # ICA/RSA only
                                                          |
                                                          v
                                    useSocket.js (frontend) -> MapView.vue
                                                             -> AlertStack.vue (the card stack)

This vehicle's own live GPS position (separate UDP port, separate socket event):

gps_bridge.py --(UDP, JSON: {lat, lon, timestamp})--> udp_listener.py
                                                          |
                                          socketio.emit('ego', ...)
                                                          |
                                                          v
                                    useSocket.js (frontend) -> MapView.vue

SDSM (detected objects) - same UDP port/hex-over-UDP mechanism as ICA/RSA
(decoder.py peeks the same ASN.1 tag), but its own socket event so it never
lands in the alert stack:

RSU --(UDP, ASCII hex string)--> udp_listener.py --> decoder.py --> SDSMDecoder.py
                                                          |
                                              alert_formatter.py's format_sdsm()
                                       (refPos + each object's meters-offset ->
                                        real lat/lon via geometry.offset_latlon())
                                                          |
                                          socketio.emit('sdsm', ...)
                                                          |
                                                          v
                                    useSocket.js (frontend) -> MapView.vue
                                    (its own marker layer/color palette,
                                     shown whenever the map itself is -
                                     see below)
```

### SDSM (detected objects)

SDSM is real sensor data from an RSU - a reporting station (`refPos`) plus
whatever vehicles/pedestrians/obstacles it currently sees, each given as a
meters offset from that station. It is **not an alert** (there's no
single "subject" the way ICA/RSA have one), so it's deliberately kept off
the alert stack: its own `'sdsm'` socket event (not `'warning'`) and its
own map marker layer/color palette. It's also the map's only live-object
overlay - there's no separate "tracking" feed - so there's no dedicated
toggle for it either: it's visible whenever the map is (view mode "Both"
or "Map" in `AlertControls.vue`; "Alerts" mode doesn't render the map at
all, useful for testing ICA/RSA in isolation). `test_cases/j2735/test_sdsm.py`
sends real encoded SDSM frames (via the real
`backend/codec/SDSMEncoder.py`/`SDSMDecoder.py`) to exercise this without
real hardware.

**There is no "all clear" message for alerts.** ICA and RSA are alert-only
message types — their existence *is* the warning. The RSU just stops
sending when there's nothing to report, so the frontend clears the banner
+ map pin after ~3s of silence (`useSocket.js`) rather than waiting for an
explicit `warning: false`.

## Collision prediction (`backend/collision/conflict.py`)

SDSM only reports what the sensor currently sees, so the backend predicts
conflicts itself. Each SDSM frame, it projects this vehicle and every detected
VRU forward 5 s in a straight line. If they are predicted within 3 m for 3
frames in a row, it emits a `CONFLICT` alert on the existing `'warning'` event.

This is a **straight-line baseline**, not the map-based right-turn algorithm in
`msight_warning_app`: it can't anticipate a turn before the heading changes. It
makes no prediction without a fresh GPS fix or while the vehicle is stopped.
Use it with `COLLISION_PREDICTION=straight_line`, or `off` to turn prediction off; thresholds are the `COLLISION_*`
values in `backend/core/config.py`. Test with the `straight-*` scenarios in
`test_cases/collision/test_collision.py` (`--check` runs them without the UI).

### Map-based mode (`backend/collision/turn_conflict.py`)

Set `COLLISION_PREDICTION=right_turn` (right turns only) or `both_turns` (right and left)
to run the lab's algorithm (Kalman tracking, lane maps, turn path prediction). It lives in
`collision_engine/`, copied from `msight_warning_app`, so nothing outside
this folder is needed. It is the default (`COLLISION_PREDICTION=both_turns` in `deploy.env`) and needs
lanelet2, which `scripts/setup.sh` installs on Linux; on macOS see "Setup on
macOS" above.

- **Intersection:** chosen automatically as the mapped intersection nearest
  the car's GPS (within `COLLISION_SITE_RADIUS_M`, default 150 m). Every
  folder in `collision_engine/map_files/` works. Set
  `COLLISION_LOCATION=<folder>` to pin one instead.
- **Sensor:** only SDSM from `COLLISION_SOURCE` (`ouster` by default; also
  `derq`, `msight`) is used, identified by the sourceID's first letter.
  Live msight SDSM labels pedestrians as vehicles, so it can't produce
  pedestrian warnings until that is fixed at the source.
- **Ego:** this car's GPS (`gps_bridge.py`). With no fresh fix, no warnings.

If the mode can't load (wrong env, missing map), the backend logs
`PREDICTION DISABLED` and the rest of the UI keeps running.

### Testing with recorded data

`test_cases/collision/data/` holds real recordings (SDSM from each sensor,
the test car's RTK GPS and BSM) from 90 staged pedestrian-crossing runs at
Ann Arbor intersections, plus the lab's own warning results for them,
copied from `msight_warning_app/data/onboard_offline` (about 85 MB).

Send a made-up collision (car turning right, pedestrian crossing) to the
running UI and see the warning it raises, printed second by second:

```bash
python test_cases/collision/test_collision.py                  # or no-collision, no-gps
```

Replay a real recording into the running UI:

```bash
python test_cases/collision/replay_intersection.py --list
python test_cases/collision/replay_intersection.py huron_plymouth/clear_day_2026-04-02/vru_3
```

Check every recording against the lab's own offline results, no UI needed
(takes about 10 minutes for all of them):

```bash
python test_cases/collision/check_against_lab.py [--intersection huron_plymouth] [--ego rtk]
```

Details for all of these are in [test_cases/README.md](test_cases/README.md).

## Known open items

- **No authentication yet.** `cors_allowed_origins` defaults to `*` and
  there's no token/session check anywhere. Fine for local dev; needs
  addressing before deploying on a network you don't fully control — see
  `msight_old_structure/backend/sockets.py` + `config.py` for a
  token-gate pattern already written elsewhere in this repo tree, not
  yet ported here.
- `geometry.py`'s lat/lon math (used to place SDSM's detected objects from
  their meters-offset) is a flat-earth approximation, fine at intersection
  scale but not meant for anything larger.
- Whether every RSA/ICA message should count as a "warning," or only ones
  above some priority/severity, hasn't been decided — right now arrival
  always means `warning: true`.
