# Installing on the vehicle computer

Three ways to install, from easiest to most manual. All of them end with the same
running app: the UI at **http://localhost:5000**.

| | Needs sudo | Needs Node.js | Best when |
|---|---|---|---|
| [1. With sudo](#1-with-sudo-apt) | yes, once | yes | you are allowed to install system packages |
| [2. Without sudo (uv + built UI)](#2-without-sudo-uv--built-ui) | no | no | you don't have admin rights (recommended for the vehicle) |
| [3. Each piece by hand](#3-each-piece-by-hand) | no | optional | you want control over every step, or run pieces on different computers |

Settings (ports, folders, collision mode, GPS bridge) are the same for all three:
see [Changing settings](#changing-settings).

---

## What gets installed

| Piece | What it is | Needs |
|---|---|---|
| Backend (`backend/`) | Receives ICA/RSA/SDSM and GPS over UDP, predicts collisions, and serves the UI | Python 3.10-3.13 and the packages in `backend/requirements.txt` (lanelet2 included) |
| Frontend, built (`frontend/dist/`) | The UI, already built and in git; the backend serves it at port 5000 | nothing |
| Frontend, dev server (`frontend/`) | The same UI with live reload, at port 3000; only for changing the UI | Node.js 18+ |
| GPS bridge (`backend/gps_bridge.py`) | Sends the car's GPS from ROS2 to the backend; optional | ROS2 (its own Python with `rclpy`) |

Also needed: **x86_64** Linux (lanelet2 has no pip build for ARM), and **internet**
for the satellite map tiles (everything else works offline once installed).

## Before you start: check the computer

None of these need sudo:

```bash
uname -m                                   # x86_64 is required for collision prediction
python3 --version                          # 3.10-3.13 can be used directly (method 1)
python3 -m venv /tmp/venvtest && echo "venv OK"   # missing on many Ubuntus: package python3-venv
node --version                             # 18+ only matters for the dev server
sudo -n true 2>/dev/null && echo "you have sudo"
curl -sI https://pypi.org | head -1        # internet? (needed during install)
```

---

## 1. With sudo (apt)

Ubuntu 24.04:

```bash
sudo apt install python3-venv nodejs npm   # once
git clone <repo-url> msight_onboard_ui && cd msight_onboard_ui
./scripts/setup.sh                         # once, and again when requirements change
./run_all.sh
```

Open **http://localhost:5000**.

- Ubuntu 22.04: `apt`'s Node.js is version 12, too old. Skip `nodejs npm` (the
  built UI doesn't need Node), or install Node 18+ with nvm (see method 2).
- `apt install nodejs npm` is optional in any case; without Node, `run_all.sh`
  uses the built UI.

`setup.sh` creates `.venv/` with every Python package, installs the frontend's
packages if Node is there, then checks that the backend loads and all 15
intersection maps are found. It never needs sudo itself.

## 2. Without sudo (uv + built UI)

[uv](https://docs.astral.sh/uv/) is a single program that installs into your home
folder and downloads its own Python, so neither the system Python nor sudo matters.
The UI comes pre-built in `frontend/dist/`, so Node.js isn't needed.

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh   # once; installs to ~/.local/bin
git clone <repo-url> msight_onboard_ui && cd msight_onboard_ui
./scripts/setup.sh
./run_all.sh
```

Open **http://localhost:5000**.

`setup.sh` uses `python3 -m venv` when it works and falls back to uv when it
doesn't (no venv module, or Python older than 3.10). To always use uv:
`USE_UV=1 ./scripts/setup.sh`. uv's Python version is 3.12 by default
(`UV_PYTHON_VERSION=3.11 ./scripts/setup.sh` to change).

Want the dev server too (only for changing the UI)? Install Node without sudo:

```bash
curl -o- https://raw.githubusercontent.com/nvm-sh/nvm/v0.40.1/install.sh | bash
# open a new terminal, then:
nvm install 20
./scripts/setup.sh        # now also installs frontend/node_modules
```

## 3. Each piece by hand

Everything `setup.sh` and `run_all.sh` do, step by step. Run from the project folder.

### Backend

Create a Python environment, with any one of these:

```bash
python3 -m venv .venv                         # system Python 3.10-3.13 with venv
uv venv --python 3.12 .venv                   # no sudo, any system Python
conda create -n msight python=3.12 && conda activate msight   # if you already use conda
```

Install the packages (the same list either way):

```bash
.venv/bin/pip install -r backend/requirements.txt
# or: .venv/bin/pip install .                 (reads it through pyproject.toml)
# or: uv pip install --python .venv/bin/python -r backend/requirements.txt
```

Run it. It reads `deploy.env` by itself, so no exports are needed:

```bash
cd backend
../.venv/bin/python app.py
```

It prints the four UDP ports it listens on and `[collision] right-turn mode: ...`.
The UI is at http://localhost:5000.

### Frontend

Nothing to do: the backend serves the built UI in `frontend/dist/`.

To change the UI, with Node.js 18+:

```bash
cd frontend
npm ci              # once
npm run dev         # live-reloading UI at http://localhost:3000 (backend must be running)
npm run build       # writes frontend/dist/ - commit it so the vehicle gets the new UI
```

### GPS bridge (optional)

Runs with ROS2's Python, not `.venv` (that's where `rclpy` is):

```bash
source /opt/ros/<distro>/setup.bash
GPS_TARGET_HOST=127.0.0.1 EGO_UDP_PORT=4003 /usr/bin/python3 backend/gps_bridge.py
```

Or let `run_all.sh` start it: `RUN_GPS_BRIDGE=1` and `ROS_SETUP=/opt/ros/<distro>/setup.bash`.

### Running pieces on different computers

- Backend on computer A, browser on B: open `http://<A's IP>:5000` on B. The
  backend listens on all interfaces by default (`BACKEND_HOST=0.0.0.0`).
- The RSU must send to A's IP on the UDP ports, and A's firewall must allow them
  (`sudo ufw allow 3434:3436/udp` if ufw is on - that one needs sudo).
- GPS bridge on another computer: `GPS_TARGET_HOST=<A's IP>`.

---

## Changing settings

All settings are in **`deploy.env`** (shared, in git). To change one on this
computer only, create **`deploy.local.env`** with just the lines you want (it's
not in git, so `git pull` never overwrites it):

```bash
# deploy.local.env - example
UDP_SDSM_PORT=4002
COLLISION_SOURCE=derq
```

Order, last wins: `deploy.env` → `deploy.local.env` → the command line
(`COLLISION_MODE=simple ./run_all.sh`). `backend/config.py` has the same
defaults as `deploy.env`, so the backend runs even without the file.
Restart `run_all.sh` after any change.

| To change | Setting | Default |
|---|---|---|
| Ports the RSU sends to | `UDP_ICA_PORT`, `UDP_RSA_PORT`, `UDP_SDSM_PORT` | 3436, 3434, 3435 |
| Port for the car's GPS | `EGO_UDP_PORT` (backend and GPS bridge both read it) | 4003 |
| Port of the backend and UI | `BACKEND_PORT` | 5000 |
| Port of the dev server | `FRONTEND_PORT` | 3000 |
| Who can reach the backend/UI | `BACKEND_HOST`: `0.0.0.0` everyone, `127.0.0.1` this computer only | 0.0.0.0 |
| Built UI or dev server | `FRONTEND_MODE`: `built`, `dev` or `auto` (dev if `frontend/node_modules` exists) | auto |
| Dev server reachable from a tablet | `FRONTEND_HOST=0.0.0.0` | localhost |
| Folder with `v2xlib.py` + `v2xlib.json` | `PYV2XLIB_VENDOR_DIR`, absolute or relative to the project folder | `backend/codec/v2xlib` |
| Collision prediction on/off | `COLLISION_PREDICTION` 1/0 | 1 |
| Algorithm | `COLLISION_MODE`: `right_turn` (lab's, needs lanelet2) or `simple` (straight line, no map) | right_turn |
| Which sensor's SDSM to use | `COLLISION_SOURCE`: `ouster`, `derq`, `msight` | ouster |
| Pin one intersection | `COLLISION_LOCATION`: a folder in `collision_engine/map_files/` | auto (nearest to GPS) |
| Hide far-away RSAs | `RELEVANCE_FILTER` 1/0 | 1 |
| Log every packet's first bytes | `DEBUG_HEX` 1/0 | 1 |
| Start the GPS bridge | `RUN_GPS_BRIDGE=1`, `ROS_SETUP=/opt/ros/<distro>/setup.bash` | off |
| Python for the GPS bridge | `GPS_BRIDGE_PYTHON` | /usr/bin/python3 |
| Where the bridge sends GPS | `GPS_TARGET_HOST` | 127.0.0.1 |
| Map center before any data | `VITE_DEFAULT_LAT`, `VITE_DEFAULT_LON` (built UI: rebuild after changing) | Plymouth Rd area |

Every `COLLISION_*` threshold is listed in `backend/config.py`.

---

## Updating

```bash
git pull
./scripts/setup.sh    # only needed if backend/requirements.txt or frontend/package.json changed
./run_all.sh
```

After changing UI code on your own computer, run `npm run build` in `frontend/`
and commit `frontend/dist/`, otherwise the vehicle keeps the old UI.

## Troubleshooting

| What you see | Cause and fix |
|---|---|
| `Address already in use` | Another program (or an old copy of this one) has the port. `ss -ltnup \| grep -E '5000\|343[456]\|4003'` shows which; stop it, or change the port in `deploy.local.env`. |
| `[collision] PREDICTION DISABLED: ... lanelet2` | The backend isn't running in `.venv`. Run `./scripts/setup.sh`, then start with `./run_all.sh`. On ARM computers set `COLLISION_MODE=simple`. |
| UI says "Connecting to backend..." | The backend isn't running, or the page was opened from a different port. Open http://localhost:5000. |
| UI loads but no satellite map | No internet; the map tiles come from Esri online. Everything else still works. |
| No ICA/RSA/SDSM arriving | The RSU sends to different ports or another IP. `DEBUG_HEX=1` prints every packet received; check the ports in `deploy.env` and the firewall. |
| `setup.sh` says no usable Python | Install uv (method 2) or `python3-venv` (method 1). |
