"""
Deployment configuration - every value can be overridden with an env var
"""
import os


def _load_deploy_env():
    """
    fill in the values from deploy.env 
    """
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'deploy.env')
    if not os.path.isfile(path):
        return
    with open(path) as f:
        for line in f:
            line = line.split('#', 1)[0].strip()  
            if '=' not in line:
                continue
            key, value = (part.strip() for part in line.split('=', 1))
            os.environ.setdefault(key, value)


_load_deploy_env()

HOST = os.environ.get('BACKEND_HOST', '127.0.0.1') # if frontend and backend run on different server, change 127.0.0.1 to 0.0.0.0
PORT = int(os.environ.get('BACKEND_PORT', '5000'))

# ica, rsa, sdsm, gps
UDP_ICA_PORT = int(os.environ.get('UDP_ICA_PORT', '4000'))
UDP_RSA_PORT = int(os.environ.get('UDP_RSA_PORT', '4001'))
UDP_SDSM_PORT = int(os.environ.get('UDP_SDSM_PORT', '4002'))
EGO_UDP_PORT = int(os.environ.get('EGO_UDP_PORT', '4003'))

# Origin(s) allowed to open a Socket.IO connection. 
# '*' is fine for local dev (frontend + backend on the same machine, different ports)
# if runs somewhere with untrusted network access, set this to the real frontend's origin
FRONTEND_ORIGIN = os.environ.get('FRONTEND_ORIGIN', '*')

#  print the first bytes (hex) of every received packet 
DEBUG_HEX = os.environ.get('DEBUG_HEX', '0') == '1'

# RSA alerts carry an `extent` (how far from the hazard they apply). When on,
# an RSA is dropped if this vehicle's latest GPS fix is farther than that
# from the hazard. No fix / a stale fix -> always shown (fail open).
RELEVANCE_FILTER = os.environ.get('RELEVANCE_FILTER', '1') == '1'
EGO_FRESH_S = float(os.environ.get('EGO_FRESH_S', '10'))  # a GPS fix older than this counts as "no fix"

# Straight-line ego vs VRU collision prediction from SDSM (see conflict.py)
COLLISION_PREDICTION = os.environ.get('COLLISION_PREDICTION', '1') == '1'
# simple = straight-line (conflict.py), right_turn = map-based (right_turn_conflict.py, needs environment.yml)
COLLISION_MODE = os.environ.get('COLLISION_MODE', 'simple')  # right_turn needs the conda env in environment.yml
# algorithm code, lane maps, and per-site configs, copied from the lab's msight_warning_app
COLLISION_ENGINE_DIR = os.path.abspath(os.environ.get(
    'COLLISION_ENGINE_DIR',
    os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'collision_engine'),
))
# auto = nearest mapped intersection to the car's GPS; or a folder name in map_files/ to pin one
COLLISION_LOCATION = os.environ.get('COLLISION_LOCATION', 'auto')
COLLISION_SITE_RADIUS_M = float(os.environ.get('COLLISION_SITE_RADIUS_M', '150'))  # "at an intersection" = within this of its map origin
# only SDSM from this sensor system is used: ouster, derq, or msight (sourceID starts with O / D / M)
COLLISION_SOURCE = os.environ.get('COLLISION_SOURCE', 'ouster')
COLLISION_EGO_MATCH_M = float(os.environ.get('COLLISION_EGO_MATCH_M', '5.0'))  # max GPS-to-SDSM distance to identify ego
COLLISION_HORIZON_S = float(os.environ.get('COLLISION_HORIZON_S', '5.0'))  # how far ahead to predict
COLLISION_DT_S = float(os.environ.get('COLLISION_DT_S', '0.1'))  # prediction time step
COLLISION_THRESHOLD_M = float(os.environ.get('COLLISION_THRESHOLD_M', '3.0'))  # warn at or below this predicted separation
COLLISION_CONFIRM_FRAMES = int(os.environ.get('COLLISION_CONFIRM_FRAMES', '3'))  # consecutive SDSM frames before warning
COLLISION_EGO_MAX_AGE_S = float(os.environ.get('COLLISION_EGO_MAX_AGE_S', '1.0'))  # no prediction with an older GPS fix
COLLISION_MIN_EGO_SPEED = float(os.environ.get('COLLISION_MIN_EGO_SPEED', '0.5'))  # m/s, below this GPS heading is unreliable
