"""
All backend settings, read once at startup.

Where a value comes from, first match wins:
  1. an environment variable            e.g. BACKEND_PORT=5050 python app.py
  2. deploy.local.env (project root)    this computer only, not in git - create it to override
  3. deploy.env (project root)          the shared settings, in git
  4. the default written below          same values as deploy.env, so the backend
                                         still runs if that file is missing
"""
import os

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # msight_onboard_ui/


def _load_env_file(name):
    """KEY=value lines; '#' starts a comment. Never overrides a value already set."""
    path = os.path.join(_ROOT, name)
    if not os.path.isfile(path):
        return
    with open(path) as f:
        for line in f:
            line = line.split('#', 1)[0].strip()
            if '=' in line:
                key, value = (part.strip() for part in line.split('=', 1))
                os.environ.setdefault(key, value)


_load_env_file('deploy.local.env')  # loaded first, so it wins over deploy.env
_load_env_file('deploy.env')


def _str(key, default):
    return os.environ.get(key, default)


def _int(key, default):
    return int(os.environ.get(key, default))


def _float(key, default):
    return float(os.environ.get(key, default))


def _bool(key, default):
    return os.environ.get(key, '1' if default else '0') == '1'


def _choice(key, default, allowed):
    """A typo falls back to the default with a warning, so it never stops the UI."""
    value = os.environ.get(key, default).strip().lower()
    if value not in allowed:
        print(f'[config] WARNING: {key}={value!r} is not one of {", ".join(allowed)}; using {default}', flush=True)
        return default
    return value


# --- Backend (Flask + Socket.IO) -------------------------------------------
HOST = _str('BACKEND_HOST', '0.0.0.0')         # 0.0.0.0 = reachable from other devices, 127.0.0.1 = this computer only
PORT = _int('BACKEND_PORT', 5000)
FRONTEND_ORIGIN = _str('FRONTEND_ORIGIN', '*')  # who may open a Socket.IO connection; '*' = anyone

# --- UDP ports the messages arrive on --------------------------------------
UDP_ICA_PORT = _int('UDP_ICA_PORT', 3436)
UDP_RSA_PORT = _int('UDP_RSA_PORT', 3435)
UDP_SDSM_PORT = _int('UDP_SDSM_PORT', 3434)
EGO_UDP_PORT = _int('EGO_UDP_PORT', 4003)      # this car's GPS, from gps_bridge.py
GPS_TARGET_HOST = _str('GPS_TARGET_HOST', '127.0.0.1')  # gps_bridge.py sends fixes here (the backend's IP)

# --- Logging ----------------------------------------------------------------
# RSU packets received (not the GPS bridge's): 0 = no line, 1 = size + first 24 bytes, 2 = every byte
DEBUG_HEX = _int('DEBUG_HEX', 1)
# every SDSM (several a second): 0 = only the listener's summary every 10 s,
# 1 = one line per SDSM (sensor position + object count), 2 = also one line per object
DEBUG_SDSM = _int('DEBUG_SDSM', 0)
DEBUG_HTTP = _bool('DEBUG_HTTP', False)        # print the web server's line for every HTTP request (Socket.IO polling: several a second)

# --- RSA distance filter ------------------------------------------------------
# An RSA is hidden when this car's GPS is farther from the hazard than the RSA's
# extent. With no GPS fix, or one older than EGO_FRESH_S, it is always shown.
RELEVANCE_FILTER = _bool('RELEVANCE_FILTER', True)
EGO_FRESH_S = _float('EGO_FRESH_S', 10)

# --- Collision prediction (SDSM objects vs this car) ------------------------
# off           = no prediction
# straight_line = straight-line prediction, no map (conflict.py)
# right_turn    = the lab's map-based algorithm (turn_conflict.py, needs lanelet2), right turns only
# both_turns    = the same, right and left turns (left = on a left-turn lanelet or in a dedicated left-turn lane)
# Pedestrian and, with COLLISION_V2V, vehicle warnings both follow this.
# Read again whenever an intersection's map is loaded.
MAP_MODES = ('right_turn', 'both_turns')
COLLISION_PREDICTION = _choice('COLLISION_PREDICTION', 'both_turns', ('off', 'straight_line') + MAP_MODES)
# map modes: the lab's algorithm, lane maps and per-site configs
COLLISION_ENGINE_DIR = os.path.abspath(_str('COLLISION_ENGINE_DIR', os.path.join(_ROOT, 'collision_engine')))
COLLISION_LOCATION = _str('COLLISION_LOCATION', 'auto')       # auto = nearest mapped intersection, or a map_files/ folder name
COLLISION_SITE_RADIUS_M = _float('COLLISION_SITE_RADIUS_M', 150)  # how close to an intersection's map origin counts as "at" it
COLLISION_SOURCE = _str('COLLISION_SOURCE', 'ouster')          # only this sensor's SDSM is used: ouster, derq or msight
COLLISION_EGO_MATCH_M = _float('COLLISION_EGO_MATCH_M', 5.0)   # SDSM vehicle within this of our GPS = this car
# ego = warn only when this car is the one turning right into a pedestrian
# all  = also warn ("NEARBY") when any other SDSM vehicle is; still needs this car's
#        GPS (or COLLISION_LOCATION) to know which intersection it is
COLLISION_SCOPE = _choice('COLLISION_SCOPE', 'ego', ('ego', 'all'))
# vehicle-to-vehicle: warn when another vehicle's predicted path crosses or
# merges with a turning vehicle's (vehicle_conflict.py)
COLLISION_V2V = _bool('COLLISION_V2V', True)
V2V_CROSS_GAP_S = _float('V2V_CROSS_GAP_S', 1.0)          # crossing: warn when one clears the crossing point less than this before the other gets there
V2V_MERGE_BRAKE_MS2 = _float('V2V_MERGE_BRAKE_MS2', 3.4)  # merging: warn when the one coming in second would have to brake harder than this (m/s^2)
# straight_line mode only
COLLISION_HORIZON_S = _float('COLLISION_HORIZON_S', 5.0)       # how far ahead to predict
COLLISION_DT_S = _float('COLLISION_DT_S', 0.1)                 # prediction time step
COLLISION_THRESHOLD_M = _float('COLLISION_THRESHOLD_M', 3.0)   # warn at or below this predicted separation
COLLISION_CONFIRM_FRAMES = _int('COLLISION_CONFIRM_FRAMES', 3)  # consecutive SDSM frames before warning
COLLISION_MIN_EGO_SPEED = _float('COLLISION_MIN_EGO_SPEED', 0.5)  # m/s; slower than this, GPS heading is unreliable
# all modes
COLLISION_EGO_MAX_AGE_S = _float('COLLISION_EGO_MAX_AGE_S', 1.0)  # no prediction with an older GPS fix
