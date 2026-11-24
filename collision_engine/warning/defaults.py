"""
Shared default values for all warning entry-point scripts.

Import only what each script needs; nothing here has side-effects.
"""

# ---------------------------------------------------------------------------
# Retention / pruning
# ---------------------------------------------------------------------------
DEFAULT_RETENTION_SECONDS    = 24 * 3600
DEFAULT_PRUNE_INTERVAL_SECONDS = 300.0

# ---------------------------------------------------------------------------
# Sensor sources
# ---------------------------------------------------------------------------
KNOWN_SOURCES = ['derq', 'msight', 'ouster']


def source_name_from_id(source_id: str) -> str:
    """Map sourceID first char to a known source name, falling back to full sourceID."""
    c = source_id.lower()[0] if source_id else ''
    for name in KNOWN_SOURCES:
        if name[0] == c:
            return name
    return source_id


# ---------------------------------------------------------------------------
# Onboard ego vehicle
# ---------------------------------------------------------------------------
EGO_TRAJ_ID = 0

# ---------------------------------------------------------------------------
# Onboard UDP ports
# ---------------------------------------------------------------------------
SUB_SDSM_PORT     = 3434
SUB_BSM_PORT      = 3432
SUB_SPAT_PORT     = 3433
PUB_OBJ_LIST_PORT = 13435
PUB_APP_OUT_PORT  = 13436
PUB_SPAT_PORT     = 13433

# ---------------------------------------------------------------------------
# SQS
# ---------------------------------------------------------------------------
SDSM_DEFAULT_QUEUE_URL = "https://sqs.us-east-2.amazonaws.com/162092913718/warning-demo.fifo"
SPAT_DEFAULT_QUEUE_URL = "https://sqs.us-east-2.amazonaws.com/162092913718/MSight-spat-sns-fifo-test.fifo"

# ---------------------------------------------------------------------------
# Conflict log pruning
# ---------------------------------------------------------------------------
import re as _re
CONFLICT_TS_RE = _re.compile(r"\bt=([0-9]+(?:\.[0-9]+)?)")

# ---------------------------------------------------------------------------
# Common CLI defaults
# ---------------------------------------------------------------------------
DEFAULT_HOST                  = "localhost"
DEFAULT_CONFIGS_DIR           = "configs"
DEFAULT_SOURCE                = "ouster"
DEFAULT_REGION                = "us-east-2"
DEFAULT_VIZ_HOST              = "0.0.0.0"
DEFAULT_VIZ_PORT              = 5001
DEFAULT_MONITOR_PLOT_INTERVAL = 10.0
DEFAULT_MONITOR_WINDOW        = 600.0

# ---------------------------------------------------------------------------
# Intersection name and ID in MAP and SPAT messages
# ---------------------------------------------------------------------------
INTERSECTION_NAME_ID_MAP = {
    "arbordale_stadium": {
        "name": "ARB-FED-STAD",
        "id": 1092,
    },
    "dexter_maple": {
        "name": "MAPL-MILL",
        "id": 1041,
    },
    "fuller_fullerCt": {
        "name": "FULL-FULLCT",
        "id": 1173,
    },
    "fuller_glazier": {
        "name": "FULL-GLAZ",
        "id": 1172,
    },
    "fuller_glen": {
        "name": "FULL-GLEN",
        "id": 1127,
    },
    "fuller_huronPkwy": {
        "name": "HURPKWY-FULL-GED",
        "id": 1094,
    },
    "fuller_maiden": {
        "name": "FULL-MAIDLN",
        "id": 1126,
    },
    "glen_huronPkwy": {
        "name": "GLEN-HURON",
        "id": 1084,
    },
    "green_plymouth": {
        "name": "GREEN-PLY",
        "id": None,
    },
    "hubbard_huronPkwy": {
        "name": "HUB-HURPKWY",
        "id": 1102,
    },
    "huronPkwy_plymouth": {
        "name": "HURPKWY-PLY",
        "id": 1081,
    },
    "main_stadium": {
        "name": "MAIN-STAD",
        "id": 1132,
    },
    "maple_maplevillage": {
        "name": "MAPL-MAPVILL",
        "id": 1162,
    },
    "maple_miller": {
        "name": "MAPL-MILLER",
        "id": 1093,
    },
    "pauline_stadium": {
        "name": "PAUL-STAD",
        "id": 1065,
    }
}
