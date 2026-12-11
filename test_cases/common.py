"""
Shared helpers for the test scripts. Not a test itself - nothing to run here.

Every test sends real, encoded messages over UDP to the running backend, the
same way the RSU and the GPS bridge do, so the backend and UI can be checked
without real hardware. Ports come from deploy.env (through backend/core/config.py).

  ICA_SCENARIOS / send_ica()    ICA messages (vehicle events)
  RSA_SCENARIOS / send_rsa()    RSA messages (road hazards)
  send_sdsm()                   SDSM messages (objects a roadside sensor sees)
  send_ego()                    this car's GPS position
  use_binary()                  send raw bytes instead of hex text, like a real RSU
"""
import json
import os
import socket
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'backend'))

from core import config
from codec import SDSMEncoder as _sdsm_encoder_module
from codec.ICAEncoder import ica_encoder
from codec.RSAEncoder import rsa_encoder
from codec.SDSMEncoder import sdsm_encoder
from codec.itis_codes import ITIS
from core.geometry import offset_latlon

_sdsm_encoder_module.print = lambda *args, **kwargs: None  # the encoder prints every message

sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
HOST = os.environ.get('MOCK_TARGET_HOST', '127.0.0.1')  # where the backend runs
ICA_TARGET = (HOST, config.UDP_ICA_PORT)
RSA_TARGET = (HOST, config.UDP_RSA_PORT)
SDSM_TARGET = (HOST, config.UDP_SDSM_PORT)
EGO_TARGET = (HOST, config.EGO_UDP_PORT)

# where the made-up ICA/RSA/SDSM events happen (also the map's default center)
INTERSECTION_LAT = 42.2975
INTERSECTION_LON = -83.7042

_binary = False


def use_binary(on: bool = True):
    """Send raw bytes instead of hex text. The backend accepts both; a real RSU sends bytes."""
    global _binary
    _binary = on


def add_common_args(parser):
    """--binary for every J2735 test script."""
    parser.add_argument('--binary', action='store_true', help='send raw bytes like a real RSU (default: hex text)')


def send_hex(hex_str: str, label: str, target, quiet: bool = False):
    payload = bytes.fromhex(hex_str) if _binary else hex_str.encode('ascii')
    sock.sendto(payload, target)
    if not quiet:
        print(f'  sent {label}')


# --------------------------------------------------------------------------- #
# ICA - one vehicle's event at the intersection
# --------------------------------------------------------------------------- #

# name -> what the vehicle reports. eventFlag bits: 0 hazard lights, 1 stop-line
# violation, 3 stability control, 4 traction loss, 7 hard braking, 10 flat tire,
# 11 disabled vehicle, 12 airbag, 13 jackknife
ICA_SCENARIOS = {
    'stop-line': {'about': 'stop-line violation', 'source_id': 'CSL1', 'eventFlag_value': 2,
                  'brakes_traction': 'unavailable', 'brakes_abs': 'engaged', 'brakes_scs': 'off',
                  'speed': 25.0, 'heading': 45.0, 'steering': 10.0, 'accel_long': -10.8, 'accel_lat': -7.8, 'accel_yaw': 5.0},
    'hard-braking': {'about': 'hard braking', 'source_id': 'CHB1', 'eventFlag_value': 128,
                     'brakes_traction': 'on', 'brakes_abs': 'engaged', 'brakes_scs': 'engaged',
                     'speed': 25.0, 'heading': 45.0, 'steering': 10.0, 'accel_long': -15.0, 'accel_lat': -2.0, 'accel_yaw': 5.0},
    'hazard-stop-braking': {'about': 'hazard lights + stop sign violation + hard braking', 'source_id': 'CAR1', 'eventFlag_value': 131,
                            'brakes_traction': 'engaged', 'brakes_abs': 'engaged', 'brakes_scs': 'off',
                            'speed': 12.0, 'heading': 15.0, 'steering': 15.0, 'accel_long': -6.0, 'accel_lat': 0.5, 'accel_yaw': 2.0},
    'hazard-lights': {'about': 'hazard lights only (caution)', 'source_id': 'CAR2', 'eventFlag_value': 1,
                      'brakes_traction': 'off', 'brakes_abs': 'off', 'brakes_scs': 'off',
                      'speed': 8.0, 'heading': 15.0, 'steering': 1.0, 'accel_long': -0.5, 'accel_lat': 0.0, 'accel_yaw': 0.0},
    'loss-of-control': {'about': 'stability control + traction loss', 'source_id': 'CAR3', 'eventFlag_value': 24,
                        'brakes_traction': 'engaged', 'brakes_abs': 'off', 'brakes_scs': 'engaged',
                        'speed': 15.0, 'heading': 15.0, 'steering': -25.0, 'accel_long': -2.0, 'accel_lat': 5.0, 'accel_yaw': 35.0},
    'disabled': {'about': 'flat tire, disabled vehicle', 'source_id': 'CAR4', 'eventFlag_value': 3072,
                 'brakes_traction': 'off', 'brakes_abs': 'off', 'brakes_scs': 'off',
                 'speed': 0.5, 'heading': 95.0, 'steering': 0.0, 'accel_long': 0.0, 'accel_lat': 0.0, 'accel_yaw': 0.0},
    'crash': {'about': 'airbag deployed, jackknife, hard braking', 'source_id': 'CAR5', 'eventFlag_value': 12416,
              'brakes_traction': 'engaged', 'brakes_abs': 'engaged', 'brakes_scs': 'engaged',
              'speed': 0.2, 'heading': 200.0, 'steering': 30.0, 'accel_long': -8.0, 'accel_lat': 6.0, 'accel_yaw': 45.0},
}


def send_ica(name: str, msg_cnt: int = 0, quiet: bool = False):
    s = ICA_SCENARIOS[name]
    hex_ica = ica_encoder(
        msgCnt=msg_cnt % 128, sourceID='RSU1',
        partOne_exists=True,
        partOne_msgCnt=msg_cnt % 128, partOne_sourceID=s['source_id'], partOne_secMark=12000,
        partOne_lat=INTERSECTION_LAT, partOne_long=INTERSECTION_LON, partOne_elev=250.0,
        partOnePosAcc_semiMajor=1.0, partOnePosAcc_semiMinor=1.0, partOnePosAcc_orientation=0.0,
        partOne_transmission='forwardGears', partOne_speed=s['speed'], partOne_heading=s['heading'],
        partOne_angle=s['steering'], partOne_accelSet_long=s['accel_long'], partOne_accelSet_lat=s['accel_lat'],
        partOne_accelSet_vert=0.0, partOne_accelSet_yaw=s['accel_yaw'],
        partOne_brakes_wheelBrakes=0, partOne_brakes_traction=s['brakes_traction'],
        partOne_brakes_abs=s['brakes_abs'], partOne_brakes_scs=s['brakes_scs'],
        partOne_brakes_brakeBoost='off', partOne_brakes_auxBrakes='off',
        partOne_size_width=180, partOne_size_length=450,
        # the vehicle's last 2 s of path, ending at the intersection
        path_exists=True, path_crumbData_N=5,
        path_crumbData_latOffset=[-0.00014, -0.00011, -0.00008, -0.00004, -0.00001],
        path_crumbData_lonOffset=[-0.00004, -0.00003, -0.00002, -0.00001, -0.000003],
        path_crumbData_elevationOffset=[0.0] * 5, path_crumbData_timeOffset=[2.0, 1.5, 1.0, 0.5, 0.1],
        intersectionID_id=1, laneNumber_type='approach', laneNumber_value=1,
        eventFlag_value=s['eventFlag_value'],
    )
    send_hex(hex_ica, f'ICA {name} ({s["about"]})', ICA_TARGET, quiet)


# --------------------------------------------------------------------------- #
# RSA - a road hazard at the intersection
# --------------------------------------------------------------------------- #

# heading: which travel directions the alert applies to (HeadingSlice bitmask);
# 0x8181 lights N, SSE, S, NNW and 0x0808 lights E and W
RSA_SCENARIOS = {
    'pedestrian-accident': {'about': 'accident involving a pedestrian (critical)', 'typeEvent': 'accident-involving-a-pedestrian',
                            'description': ['reduce-your-speed', 'crosswalks', 'minor-accident', 'reckless-driver'],
                            'priority': 6, 'speed': 6.0, 'direction': 200.0, 'extent': 'useFor100meters', 'heading': 0x8181},
    'runaway-vehicle': {'about': 'multi-vehicle accident, runaway vehicle (critical)', 'typeEvent': 'multi-vehicle-accident',
                        'description': ['runaway-vehicles', 'intersection', 'cross-traffic', 'cross-intersection-with-care'],
                        'priority': 6, 'speed': 45.0, 'direction': 90.0, 'extent': 'useFor500meters', 'heading': 0x8181},
    'wet-pavement': {'about': 'wet pavement ahead (caution)', 'typeEvent': 'wet-pavement',
                     'description': ['reduce-your-speed', 'drive-with-extreme-caution'],
                     'priority': 3, 'speed': 11.0, 'direction': 80.0, 'extent': 'useFor1000meters'},
    'debris': {'about': 'debris on roadway (info)', 'typeEvent': 'debris-on-roadway',
               'description': ['approach-with-care'],
               'priority': 1, 'speed': 13.0, 'direction': 300.0},
    'black-ice': {'about': 'black ice ahead (critical)', 'typeEvent': 'black-ice',
                  'description': ['reduce-your-speed', 'drive-with-extreme-caution'],
                  'priority': 5, 'speed': 9.0, 'direction': 350.0, 'extent': 'useFor500meters', 'heading': 0x0808},
    'vehicle-fire': {'about': 'vehicle on fire (critical)', 'typeEvent': 'vehicle-on-fire',
                     'description': ['reduce-your-speed', 'approach-with-care'],
                     'priority': 6, 'speed': 14.0, 'direction': 120.0, 'extent': 'useInstantlyOnly'},
}


def send_rsa(name: str, msg_cnt: int = 0, quiet: bool = False):
    s = RSA_SCENARIOS[name]
    hex_rsa = rsa_encoder(
        msgCnt=msg_cnt % 128,
        typeEvent=ITIS[s['typeEvent']],
        description=[ITIS[d] for d in s['description']],
        priority=s['priority'],
        position_exists=True,
        position_lat=INTERSECTION_LAT, position_long=INTERSECTION_LON,
        position_heading=s['direction'],
        position_speed_transmission='forwardGears',
        position_speed_velocity=s['speed'],
        extent=s.get('extent'),    # left out of the message when not set
        heading=s.get('heading'),
    )
    send_hex(hex_rsa, f'RSA {name} ({s["about"]})', RSA_TARGET, quiet)


# --------------------------------------------------------------------------- #
# SDSM - objects a roadside sensor detects
# --------------------------------------------------------------------------- #

def sdsm_hex(msg_cnt: int, objects: list) -> str:
    """
    objects: [{id, obj_type, offset_x, offset_y, speed, heading, opt_type, ...}]
    offset_x is meters north and offset_y meters east of the intersection.
    opt_type 'Veh' takes size_width/size_length/lights/vehicle_class,
    'VRU' takes basic_type/vru_radius_cm, 'Obst' takes obst_width/obst_length.
    """
    n = len(objects)
    return sdsm_encoder(
        msgCnt=msg_cnt % 128,
        sourceID='RSU1',
        equipmentType='rsu',
        sDSMTimeStamp_month=9, sDSMTimeStamp_day=17,
        sDSMTimeStamp_hour=12, sDSMTimeStamp_minute=0, sDSMTimeStamp_second=0.0,
        refPos_lat=INTERSECTION_LAT, refPos_long=INTERSECTION_LON, refPos_elevation=250.0,
        refPosXYConf_semiMajor=1.0, refPosXYConf_semiMinor=1.0, refPosXYConf_orientation=0.0,
        objects_N=n,
        objects_detObjCommon_objType=[o['obj_type'] for o in objects],
        objects_detObjCommon_objTypeCfd=[90] * n,
        objects_detObjCommon_objectID=[o['id'] for o in objects],
        objects_detObjCommon_measurementTime=[0.0] * n,
        objects_detObjCommon_timeConfidence=[0.01] * n,
        objects_detObjCommon_pos_offsetX=[o['offset_x'] for o in objects],
        objects_detObjCommon_pos_offsetY=[o['offset_y'] for o in objects],
        objects_detObjCommon_posConfidence_pos=[1.0] * n,
        objects_detObjCommon_posConfidence_elevation=[1.0] * n,
        objects_detObjCommon_speed=[o['speed'] for o in objects],
        objects_detObjCommon_speedConfidence=[95] * n,
        objects_detObjCommon_heading=[o['heading'] for o in objects],
        objects_detObjCommon_headingConf=[2.0] * n,
        objects_detObjOptData_type=[o['opt_type'] for o in objects],
        objects_detObjOptData_detVeh_size_width=[o.get('size_width', 1.8) for o in objects],
        objects_detObjOptData_detVeh_size_length=[o.get('size_length', 4.0) for o in objects],
        objects_detObjOptData_detVeh_lights=[o.get('lights', b'0') for o in objects],
        objects_detObjOptData_detVeh_vehicleClass=[o.get('vehicle_class', 0) for o in objects],
        objects_detObjOptData_detVRU_basicType=[o.get('basic_type', 'unavailable') for o in objects],
        objects_detObjOptData_detVRU_radius=[o.get('vru_radius_cm', 0) for o in objects],
        objects_detObjOptData_detObst_obstSize_width=[o.get('obst_width', 0.5) for o in objects],
        objects_detObjOptData_detObst_obstSize_length=[o.get('obst_length', 0.5) for o in objects],
        # required by the ASN.1 schema whenever an obstacle is present
        objects_detObjOptData_detObst_obstSizeConfidence_widthConfidence=[0.1] * n,
        objects_detObjOptData_detObst_obstSizeConfidence_lengthConfidence=[0.1] * n,
    )


def send_sdsm(msg_cnt: int, objects: list, label: str, quiet: bool = False):
    send_hex(sdsm_hex(msg_cnt, objects), f'SDSM ({label})', SDSM_TARGET, quiet)


def moving_sdsm_objects(t: float) -> list:
    """2 vehicles and 1 pedestrian moving through the intersection, t seconds in."""
    return [
        {'id': 501, 'obj_type': 'vehicle', 'offset_x': 30.0 - (t * 5.0 % 80.0), 'offset_y': 5.0,
         'speed': 8.0, 'heading': 180.0, 'opt_type': 'Veh', 'size_width': 1.8, 'size_length': 4.5},   # heading south
        {'id': 502, 'obj_type': 'vehicle', 'offset_x': -5.0, 'offset_y': -20.0 + (t * 4.0 % 60.0),
         'speed': 6.0, 'heading': 90.0, 'opt_type': 'Veh', 'size_width': 1.8, 'size_length': 4.5},    # heading east
        {'id': 503, 'obj_type': 'vru', 'offset_x': 0.0, 'offset_y': -8.0 + (t * 1.0 % 16.0),
         'speed': 1.2, 'heading': 90.0, 'opt_type': 'VRU', 'basic_type': 'aPEDESTRIAN', 'vru_radius_cm': 40},
    ]


# --------------------------------------------------------------------------- #
# GPS - this car's own position, as gps_bridge.py sends it
# --------------------------------------------------------------------------- #

def send_ego(lat: float, lon: float):
    sock.sendto(json.dumps({'lat': lat, 'lon': lon, 'timestamp': time.time()}).encode('utf-8'), EGO_TARGET)


def moving_ego_position(t: float):
    """(lat, lon) driving back and forth along the road 10 m south of the intersection."""
    east = 20.0 * (t % 8.0 - 4.0) / 4.0  # -20 m to +20 m, then jumps back
    return offset_latlon(INTERSECTION_LAT, INTERSECTION_LON, east, -10.0)


# --------------------------------------------------------------------------- #
# Background streams for tests that run several feeds at once
# --------------------------------------------------------------------------- #

stop = threading.Event()


def sdsm_stream(period_s: float = 0.5):
    """Moving SDSM scene until stop is set."""
    t, cnt = 0.0, 0
    while not stop.is_set():
        send_sdsm(cnt, moving_sdsm_objects(t), 'moving scene', quiet=True)
        cnt += 1
        t += period_s
        stop.wait(period_s)


def ego_stream(period_s: float = 0.5):
    """Moving GPS until stop is set."""
    t = 0.0
    while not stop.is_set():
        send_ego(*moving_ego_position(t))
        t += period_s
        stop.wait(period_s)


def start_background(*streams):
    for fn in streams:
        threading.Thread(target=fn, daemon=True).start()


def wait(seconds=None):
    """Sleep for seconds (None = until Ctrl+C), then stop the background streams."""
    try:
        stop.wait(seconds)
    except KeyboardInterrupt:
        pass
    stop.set()
