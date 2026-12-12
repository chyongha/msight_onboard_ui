# Running msight_onboard_ui on the vehicle

Four programs make up the system. Most of the time two terminals are enough
(Option 1 below).

| Program | Command | What it does |
|---|---|---|
| GPS/INS driver | `ros2 launch oxts run.py` | Publishes the car's GPS on the ROS2 topic `/ins/nav_sat_fix` |
| GPS bridge | `python3 backend/network/gps_bridge.py` | Forwards that GPS to the backend (UDP port 4003) |
| Backend | `python3 backend/app.py` | Receives ICA / RSA / SDSM from the RSU, predicts collisions, and serves the UI at **http://localhost:5000** |
| Frontend dev server (optional) | `npm run dev` | Live-reloading UI at http://localhost:3000, only needed when editing the UI |

Folder names below: `msight_onboard_ui` is this project and `~/ros_ws` is the
ROS2 workspace with the oxts driver. Use the real paths on the vehicle (for example,
the project may be cloned as `ui`, and `ros_ws` may be under `~/Documents/utils`).

---

## Step 1. Check the settings in `deploy.env`

All ports and hosts are in `deploy.env`. Every program reads it by itself, so there
is no need to `export` or `source` it. Edit it if anything doesn't match the vehicle:

```bash
# --- UDP ports the RSU sends to ---
UDP_ICA_PORT=3436
UDP_RSA_PORT=3434
UDP_SDSM_PORT=3435
EGO_UDP_PORT=4003               # the car's GPS, from gps_bridge.py

# --- Backend and UI ---
BACKEND_HOST=0.0.0.0            # 0.0.0.0 = other devices can open the UI too
BACKEND_PORT=5000               # the UI is at http://<this computer>:5000

# --- GPS bridge ---
RUN_GPS_BRIDGE=0                # 1 = run_all.sh also starts gps_bridge.py (Option 1)
ROS_SETUP=                      # needed when RUN_GPS_BRIDGE=1, e.g. /home/<user>/ros_ws/install/setup.sh
GPS_TARGET_HOST=127.0.0.1       # where the bridge sends GPS (the backend's IP)

# --- Codec (leave commented if v2xlib.py is in backend/codec/v2xlib/) ---
# PYV2XLIB_VENDOR_DIR=/path/to/folder/containing/v2xlib.py

# --- Collision prediction ---
COLLISION_MODE=right_turn       # right_turn = lab's map-based algorithm, simple = straight line
COLLISION_SOURCE=ouster         # which sensor's SDSM to use: ouster, derq or msight
COLLISION_SCOPE=ego             # ego = only warn when this car is at risk
                                # all = also show other SDSM vehicles turning into a pedestrian (orange NEARBY card, no beep)
COLLISION_TURN=1                # 1 = warn for right and left turns, 0 = right turns only
                                # (left = from a dedicated left-turn lane; the old name COLLISION_LEFT_TURN still works)
COLLISION_V2V=1                 # 1 = also warn when another vehicle will cross or merge with a turn
V2V_CROSS_GAP_S=1.5             # crossing: warn when the two pass the crossing point less than this apart
V2V_MERGE_HEADWAY_S=2.5         # merging: warn when the two reach the merge point less than this apart
```

To change settings on this computer only, put just those lines in a new file
`deploy.local.env` next to `deploy.env`. It overrides `deploy.env` and is not in
git, so `git pull` never overwrites it. Restart the programs after any change.

The rest of the settings (thresholds, logging, frontend dev server) are explained
in the comments inside `deploy.env` and `backend/core/config.py`.

---

## Step 2. Install (once)

Pick whichever works on the vehicle computer. All three end with a `.venv/` folder
holding every Python package, including lanelet2 for collision prediction.

**Option A: with sudo**

```bash
sudo apt install python3-venv nodejs npm     # nodejs/npm are optional (only for npm run dev)
cd msight_onboard_ui
./scripts/setup.sh
```

**Option B: without sudo** (no admin rights, or `python3 -m venv` doesn't work)

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh    # installs uv into ~/.local/bin
cd msight_onboard_ui
./scripts/setup.sh                                 # uses uv and its own Python automatically
```

**Option C: by hand**

```bash
cd msight_onboard_ui
python3 -m venv .venv                              # or, without sudo: uv venv --python 3.12 .venv
.venv/bin/pip install -r backend/requirements.txt  # or: uv pip install --python .venv/bin/python -r backend/requirements.txt
cd frontend && npm ci && cd ..                     # optional, only for npm run dev
```

`setup.sh` ends with this line when everything is installed correctly:

```
OK: backend loads, lanelet2 works, 30 intersection maps found
```

Node.js is not required: the UI is already built (`frontend/dist/`) and the backend
serves it. Run `./scripts/setup.sh` again after a `git pull` that changes
`backend/requirements.txt`.

---

## Step 3. Run

### Option 1: everything at once (2 terminals)

Set `RUN_GPS_BRIDGE=1` and `ROS_SETUP=/home/<user>/ros_ws/install/setup.sh` in
`deploy.env` (or `deploy.local.env`) first.

```bash
# Terminal 1 - GPS/INS driver (must run to get the car's GPS)
cd ~/ros_ws
. install/setup.sh
ros2 launch oxts run.py

# Terminal 2 - backend + UI + GPS bridge
cd msight_onboard_ui
./scripts/run_all.sh
```

Open **http://localhost:5000**. `Ctrl+C` in terminal 2 stops all of its programs.

### Option 2: GPS bridge in its own terminal (3 terminals)

Same as Option 1, but the bridge's log is easier to read. Keep `RUN_GPS_BRIDGE=0`.

```bash
# Terminal 1 - GPS/INS driver
cd ~/ros_ws
. install/setup.sh
ros2 launch oxts run.py

# Terminal 2 - backend + UI
cd msight_onboard_ui
./scripts/run_all.sh

# Terminal 3 - GPS bridge
cd ~/ros_ws
. install/setup.sh
cd ~/msight_onboard_ui
python3 backend/network/gps_bridge.py
```

### Option 3: every program separately (if run_all.sh doesn't work)

```bash
# Terminal 1 - GPS/INS driver
cd ~/ros_ws
. install/setup.sh
ros2 launch oxts run.py

# Terminal 2 - backend (also serves the UI at http://localhost:5000)
cd msight_onboard_ui
.venv/bin/python backend/app.py

# Terminal 3 - GPS bridge
cd ~/ros_ws
. install/setup.sh
cd ~/msight_onboard_ui
python3 backend/network/gps_bridge.py

# Terminal 4 - frontend dev server (optional, only when editing the UI)
cd msight_onboard_ui/frontend
npm run dev                      # http://localhost:3000
```

Two things to keep apart:

- The **backend** runs with `.venv/bin/python` (it has lanelet2 and the other packages).
- The **GPS bridge** runs with plain `python3` after `. install/setup.sh` (ROS2's Python,
  which has `rclpy`). Don't activate `.venv` in that terminal.

---

## Step 4. Check that it's working

| Where | What you should see |
|---|---|
| Any terminal, after `. install/setup.sh` | `ros2 topic echo /ins/nav_sat_fix` prints the car's latitude and longitude |
| Backend | `ICA listening on 0.0.0.0:3436`, the same for RSA, SDSM and ego GPS, and `[collision] right-turn mode: auto, 30 mapped intersections, sensor ouster` |
| GPS bridge | `Forwarding GPS fixes to 127.0.0.1:4003` |
| Backend, with `DEBUG_HEX=1` | one line for every packet that arrives from the RSU, labelled with what it really is (SDSM, RSA, ICA); the GPS bridge as a summary every 10 s |
| UI | the GPS box shows coordinates and the cyan car moves on the map; the SDSM box lists objects when the RSU sends SDSM; warnings appear as cards on the right |

## Opening the UI from another device

On a laptop or tablet on the same network, open `http://<vehicle computer's IP>:5000`
(for example http://192.168.2.120:5000). This needs `BACKEND_HOST=0.0.0.0`, which is
the default. Find the IP with `hostname -I`.

If you use the dev server instead, also set `FRONTEND_HOST=0.0.0.0` and
`VITE_BACKEND_URL=http://<vehicle computer's IP>:5000`, then open port 3000.

## Common problems

| Problem | Fix |
|---|---|
| `Address already in use` | Another copy is still running. `ss -ltnup \| grep -E '5000\|343[456]\|4003'` shows which program has the port; stop it, or change the port in `deploy.local.env`. |
| `[collision] PREDICTION DISABLED ... lanelet2` | The backend was started with the wrong Python. Use `./scripts/run_all.sh` or `.venv/bin/python backend/app.py`; run `./scripts/setup.sh` if `.venv` is missing. |
| `ModuleNotFoundError: rclpy` from the GPS bridge | The ROS workspace isn't sourced in that terminal (`. install/setup.sh`), or `.venv` is activated there. |
| GPS box says "No GPS signal yet" | Check `ros2 topic echo /ins/nav_sat_fix` shows data, the bridge is running, and `EGO_UDP_PORT` / `GPS_TARGET_HOST` match the backend. |
| No ICA / RSA / SDSM arriving | The RSU must send to this computer's IP on ports 3436 / 3434 / 3435. With `DEBUG_HEX=1` the backend prints every packet it receives. A firewall can block them (`sudo ufw allow 3434:3436/udp`). |
| UI says "Connecting to backend..." | The backend isn't running, or the page was opened on the wrong port; use http://localhost:5000. |
| No satellite map | The map tiles need internet. Everything else works without it. |

---

## Testing the GPS bridge on a laptop (Docker ROS2)

Without the vehicle, a ROS2 Humble container can stand in for the GPS/INS driver.
`veh_ros2_test.py` (in `veh_coord_node/`, next to this project) publishes fake
fixes on `/ins/nav_sat_fix`. They start at 34.02, -84.19 (not Ann Arbor), so the car
won't appear near a mapped intersection; it only shows that GPS reaches the UI.

```bash
# Shell 1 - fake GPS/INS driver
docker exec -it ros2dev bash
source /opt/ros/humble/setup.bash
cd /workspace/veh_coord_node
python3 veh_ros2_test.py

# Shell 2 - the GPS bridge, sending to the backend on the laptop
docker exec -it ros2dev bash
source /opt/ros/humble/setup.bash
cd /workspace/msight_onboard_ui
GPS_TARGET_HOST=host.docker.internal python3 backend/network/gps_bridge.py
```

Run the backend on the laptop itself (`./scripts/run_all.sh`). For tests without any ROS2
(fake ICA / RSA / SDSM / GPS), see `test_cases/README.md`.
