"""
Collision test: one car and one pedestrian, made-up but encoded as real SDSM
plus this car's GPS, sent 10 times a second. Prints a per-second table and the
collision warning the UI raises, then PASS or FAIL.

Right-turn scenarios (backend in COLLISION_MODE=right_turn, the default in deploy.env),
at Plymouth Rd & Huron Pkwy, using that intersection's lane map:
    collision          car turns right onto Huron Pkwy as a pedestrian crosses there -> warning
    no-collision       same, but the pedestrian arrives 12 s after the car          -> no warning
    no-gps             same collision, but no GPS for this car                      -> no warning
    collision-scope-all  collision with COLLISION_SCOPE=all: still this car's (red)  -> warning
    nearby             you are stopped 35 m back; ANOTHER car turns into the pedestrian,
                       COLLISION_SCOPE=all                                          -> NEARBY warning
    nearby-scope-ego   same, with the default COLLISION_SCOPE=ego                   -> no warning
    left-turn          car in the dedicated left-turn lane turns left onto Huron Pkwy as a
                       pedestrian crosses there, COLLISION_TURN=1                   -> warning
    left-turn-miss     left turn, but the pedestrian arrives 12 s after the car      -> no warning
    left-turn-off      same, with COLLISION_TURN=0 (right turns only)               -> no warning

Mcity test facility (same backend settings), at its mcity_052_039 intersection:
    mcity-collision    car drives north and turns right as a pedestrian crosses there -> warning
    mcity-no-collision same, but the pedestrian crosses 12 s after the car         -> no warning
    mcity-left-turn    car drives east and turns left as a pedestrian crosses there,
                       COLLISION_TURN=1                                             -> warning
  (check_mcity.py runs the same test at every turn of every Mcity intersection)

Vehicle-to-vehicle at the same Mcity intersection, the 12/14 field-test cases
(COLLISION_V2V=1): Avalon waits at the stop line 2 s, then pulls away and turns;
its own SDSM detection is in the messages too, as from the real sensor:
    v2v-merge          case 1: right on red beside the van (in the left-turn pocket);
                       a through car on green heads for the same lane              -> vehicle warning
    v2v-merge-late     same, but the through car gets there 6 s after Avalon       -> no warning
    v2v-van-only       right on red beside the stopped van, no other car           -> no warning
    v2v-left-cross     case 3: left turn past the van waiting opposite; an oncoming
                       through car (middle lane) crosses Avalon's turn, COLLISION_TURN=1 -> vehicle warning
    v2v-left-cross-late  same, but the oncoming car gets there 6 s after Avalon    -> no warning
    v2v-straight       Avalon straight west, an oncoming car straight east          -> no warning
  and pedestrians hidden by the van (cases 2 and 4), which must warn within 1.5 s of Avalon pulling away:
    van-vru-right      case 2: right on red beside the van; a pedestrian crosses east in front -> warning
    van-vru-right-late same, the pedestrian 8 s later                                -> no warning
    van-vru-right-offlane  case 2 with the van to Avalon's right, off any lane        -> warning
    van-vru-left       case 4: left turn past the van opposite; a pedestrian crosses where Avalon turns in -> warning
    van-vru-left-late  same, the pedestrian 8 s later                                -> no warning
    queued-car-blocks  a car waits on Avalon's turn between it and a pedestrian       -> no warning (it is in the way)
    queued-car-control same without that car                                          -> warning

Straight-line scenarios (backend in COLLISION_MODE=simple), no map needed:
    straight-crossing  car drives north, pedestrian crosses in front                -> warning
    straight-miss      pedestrian walks 15 m to the side                            -> no warning
    straight-passed    car has just passed a standing pedestrian                    -> no warning
    straight-stopped   car is stopped while a pedestrian crosses                    -> no warning

    python test_cases/collision/test_collision.py                       # collision, sent to the running UI
    python test_cases/collision/test_collision.py no-collision
    python test_cases/collision/test_collision.py --check               # no UI needed: every scenario through
                                                                        # the backend code directly, PASS/FAIL each

Right-turn scenarios need lanelet2 (the conda env in environment.yml).
"""
import argparse
import contextlib
import datetime
import io
import json
import math
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # test_cases/common.py

import common
from core import config

from v2x.decoder import decode_message

RATE_HZ = 10

# --------------------------------------------------------------------------- #
# Right-turn scene at Plymouth Rd & Huron Pkwy, in the map's local x/y meters
# --------------------------------------------------------------------------- #

LOCATION = 'huronPkwy_plymouth'
SENSOR = 'ouster'
SOURCE_ID = 'O081'                    # Ouster at site 81, like the real sensor there
ROUTE_LANELETS = [248, 629, 220]      # approach -> right turn -> Huron Pkwy (north)
LEFT_ROUTE_LANELETS = [257, 213, 734]  # dedicated left lane on Plymouth -> left turn -> Huron Pkwy (south)
LEFT_CROSSWALK_Y = -25.0              # map y where the pedestrian crosses Huron Pkwy, south side
CAR_ID, PEDESTRIAN_ID = 101, 202
CAR_SPEED, PEDESTRIAN_SPEED = 7.0, 1.4  # m/s
CROSSWALK_Y = 20.0                    # map y where the pedestrian crosses Huron Pkwy
CAR_START_X = 60.0                    # map x where the car starts on the approach
START = datetime.datetime(2026, 11, 23, 17, 0, 0, tzinfo=datetime.timezone.utc)

# Mcity test facility: the 4-way intersection in the middle-west of the grid
# (collision_engine/map_files/mcity_052_039, made by scripts/make_mcity_maps.py)
MCITY_MAP = 'mcity_052_039'
MCITY_RIGHT_TURN = 30779   # northbound -> right turn -> eastbound
MCITY_LEFT_TURN = 30021    # eastbound -> left turn -> northbound
MCITY_SOUTH_CROSSWALK_Y = -16.5  # map y of the crosswalk across the south leg (from the aerial photo)
MCITY_EAST_CROSSWALK_X = 11.0    # map x of the crosswalk across the east leg


def car_route(site_map, lanelets=ROUTE_LANELETS):
    """The route's lane centerlines as one polyline, starting at CAR_START_X (both routes
    start westbound on Plymouth)."""
    points = []
    for lanelet_id in lanelets:
        for p in site_map.laneletLayer[lanelet_id].centerline:
            if not points or math.hypot(p.x - points[-1][0], p.y - points[-1][1]) > 1e-3:
                points.append((p.x, p.y))
    while len(points) > 2 and points[1][0] >= CAR_START_X:  # the approach runs west (x decreasing)
        points.pop(0)
    (x0, y0), (x1, y1) = points[0], points[1]
    if x0 > CAR_START_X > x1:
        f = (x0 - CAR_START_X) / (x0 - x1)
        points[0] = (CAR_START_X, y0 + f * (y1 - y0))
    lengths = [0.0]
    for a, b in zip(points, points[1:]):
        lengths.append(lengths[-1] + math.hypot(b[0] - a[0], b[1] - a[1]))
    return points, lengths


def along(points, lengths, s):
    """(x, y, heading rad from +x) at distance s along the polyline."""
    s = max(0.0, min(s, lengths[-1]))
    for i in range(len(points) - 1):
        if lengths[i + 1] >= s:
            seg = lengths[i + 1] - lengths[i]
            f = 0.0 if seg == 0 else (s - lengths[i]) / seg
            (ax, ay), (bx, by) = points[i], points[i + 1]
            return ax + f * (bx - ax), ay + f * (by - ay), math.atan2(by - ay, bx - ax)
    (ax, ay), (bx, by) = points[-2], points[-1]
    return bx, by, math.atan2(by - ay, bx - ax)


def where_route_reaches_y(points, lengths, y):
    for i in range(len(points) - 1):
        (ax, ay), (bx, by) = points[i], points[i + 1]
        if min(ay, by) < y <= max(ay, by) and ay != by:  # either direction (right turn goes north, left south)
            f = (y - ay) / (by - ay)
            return lengths[i] + f * (lengths[i + 1] - lengths[i]), ax + f * (bx - ax)
    raise ValueError(f'route never reaches y={y}')


def to_sdsm_offsets(x, y, offset, rotate):
    """Map x/y -> SDSM (offsetX, offsetY): the inverse of the parser, which reads
    offsetY as east and offsetX as north, then rotates by the sensor's configured angle."""
    c, s = math.cos(rotate), math.sin(rotate)
    east, north = c * x - s * y, s * x + c * y
    return round(north - offset[1], 2), round(east - offset[0], 2)


def compass(theta):
    return round((90.0 - math.degrees(theta)) % 360.0, 2)


def encode_ouster_sdsm(step, when, site_map, objects):
    """One SDSM from the Ouster at this site, refPos at the intersection's map origin."""
    from codec.SDSMEncoder import sdsm_encoder
    n = len(objects)
    return sdsm_encoder(
        msgCnt=step % 128, sourceID=SOURCE_ID, equipmentType='rsu',
        sDSMTimeStamp_year=when.year, sDSMTimeStamp_month=when.month, sDSMTimeStamp_day=when.day,
        sDSMTimeStamp_hour=when.hour, sDSMTimeStamp_minute=when.minute,
        sDSMTimeStamp_second=round(when.second + when.microsecond / 1e6, 3),
        refPos_lat=site_map.lat, refPos_long=site_map.lon, refPos_elevation=250.0,
        refPosXYConf_semiMajor=1.0, refPosXYConf_semiMinor=1.0, refPosXYConf_orientation=0.0,
        objects_N=n,
        objects_detObjCommon_objType=[o['type'] for o in objects],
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
        objects_detObjOptData_type=['Veh' if o['type'] == 'vehicle' else 'VRU' for o in objects],
        objects_detObjOptData_detVeh_size_width=[1.8] * n,
        objects_detObjOptData_detVeh_size_length=[4.5] * n,
        objects_detObjOptData_detVeh_lights=[b'0'] * n,
        objects_detObjOptData_detVeh_vehicleClass=[0] * n,
        objects_detObjOptData_detVRU_basicType=['aPEDESTRIAN'] * n,
        objects_detObjOptData_detVRU_radius=[40] * n,
    )


def right_turn_messages(scenario):
    """[(t, SDSM hex, GPS {lat, lon} or None, car-pedestrian distance m), ...]"""
    from lanelet2.core import BasicPoint3d
    from collision.turn_conflict import load_site

    site_map, _, offset, rotate = load_site(LOCATION, SENSOR)
    points, lengths = car_route(site_map, scenario.get('lanelets', ROUTE_LANELETS))
    crosswalk_y = scenario.get('crosswalk_y', CROSSWALK_Y)
    s_cross, x_cross = where_route_reaches_y(points, lengths, crosswalk_y)
    # the pedestrian reaches the car's lane pedestrian_delay_s after the car does
    pedestrian_x0 = x_cross - PEDESTRIAN_SPEED * (s_cross / CAR_SPEED + scenario['pedestrian_delay_s'])

    messages = []
    for step in range(int(scenario['seconds'] * RATE_HZ)):
        t = step / RATE_HZ
        car_x, car_y, car_theta = along(points, lengths, CAR_SPEED * t)
        car_moving = CAR_SPEED * t < lengths[-1]
        ped_x, ped_y = pedestrian_x0 + PEDESTRIAN_SPEED * t, crosswalk_y
        objects = []
        for obj_id, kind, x, y, speed, theta in (
            (CAR_ID, 'vehicle', car_x, car_y, CAR_SPEED if car_moving else 0.0, car_theta),
            (PEDESTRIAN_ID, 'vru', ped_x, ped_y, PEDESTRIAN_SPEED, 0.0),  # walking east
        ):
            offset_x, offset_y = to_sdsm_offsets(x, y, offset, rotate)
            objects.append({'id': obj_id, 'type': kind, 'offset_x': offset_x, 'offset_y': offset_y,
                            'speed': speed, 'heading': compass(theta)})
        # this car's GPS: on the turning car, or (nearby scenarios) parked somewhere else
        gps_x, gps_y = (car_x, car_y) if 'ego_back_m' not in scenario else (points[0][0] + scenario['ego_back_m'], points[0][1])
        gps = site_map.origin_projector.reverse(BasicPoint3d(gps_x, gps_y, 0.0))
        hex_sdsm = encode_ouster_sdsm(step, START + datetime.timedelta(seconds=t), site_map, objects)
        fix = {'lat': gps.lat, 'lon': gps.lon} if scenario['gps'] else None
        messages.append((t, hex_sdsm, fix, math.hypot(car_x - ped_x, car_y - ped_y)))
    return messages


# --------------------------------------------------------------------------- #
# Straight-line scenes at the default test intersection (common.INTERSECTION_*)
# --------------------------------------------------------------------------- #

def straight_messages(scenario):
    """Car and pedestrian positions as (east, north) meters from the intersection."""
    messages = []
    for step in range(int(scenario['seconds'] * RATE_HZ)):
        t = step / RATE_HZ
        car = scenario['car'](t)
        ped_east, ped_north, ped_speed, ped_heading = scenario['pedestrian'](t)
        vru = {'id': 701, 'obj_type': 'vru', 'offset_x': ped_north, 'offset_y': ped_east,
               'speed': ped_speed, 'heading': ped_heading,
               'opt_type': 'VRU', 'basic_type': 'aPEDESTRIAN', 'vru_radius_cm': 40}
        lat, lon = common.offset_latlon(common.INTERSECTION_LAT, common.INTERSECTION_LON, car[0], car[1])
        fix = {'lat': lat, 'lon': lon} if scenario['gps'] else None
        messages.append((t, common.sdsm_hex(step, [vru]), fix,
                         math.hypot(car[0] - ped_east, car[1] - ped_north)))
    return messages


# --------------------------------------------------------------------------- #
# Scenarios
# --------------------------------------------------------------------------- #

def _north_at_8ms(start):
    return lambda t: (0.0, start + 8.0 * t)


def _crossing_east(east0):
    return lambda t: (east0 + 1.5 * t, 0.0, 1.5, 90.0)


SCENARIOS = {
    'collision': {'mode': 'right_turn', 'expect_warning': True, 'gps': True, 'seconds': 14.0, 'pedestrian_delay_s': 0.0,
                  'about': 'car turns right as the pedestrian crosses there'},
    'no-collision': {'mode': 'right_turn', 'expect_warning': False, 'gps': True, 'seconds': 14.0, 'pedestrian_delay_s': 12.0,
                     'about': 'pedestrian reaches the crosswalk 12 s after the car'},
    'no-gps': {'mode': 'right_turn', 'expect_warning': False, 'gps': False, 'seconds': 14.0, 'pedestrian_delay_s': 0.0,
               'about': 'same collision, but no GPS for this car'},
    'collision-scope-all': {'mode': 'right_turn', 'scope': 'all', 'expect_warning': True, 'gps': True, 'seconds': 14.0,
                            'pedestrian_delay_s': 0.0, 'about': 'same collision with COLLISION_SCOPE=all: still red (yours)'},
    'nearby': {'mode': 'right_turn', 'scope': 'all', 'expect_warning': True, 'expect_type': 'NEARBY', 'gps': True,
               'ego_back_m': 35.0, 'seconds': 14.0, 'pedestrian_delay_s': 0.0,
               'about': 'you wait 35 m back; another car turns into the pedestrian'},
    'left-turn': {'mode': 'right_turn', 'left_turn': True, 'expect_warning': True, 'expect_turn': 'left', 'gps': True,
                  'lanelets': LEFT_ROUTE_LANELETS, 'crosswalk_y': LEFT_CROSSWALK_Y, 'seconds': 16.0, 'pedestrian_delay_s': 0.0,
                  'about': 'car in the left-turn lane turns left as the pedestrian crosses there'},
    'left-turn-miss': {'mode': 'right_turn', 'left_turn': True, 'expect_warning': False, 'gps': True,
                       'lanelets': LEFT_ROUTE_LANELETS, 'crosswalk_y': LEFT_CROSSWALK_Y, 'seconds': 16.0, 'pedestrian_delay_s': 12.0,
                       'about': 'left turn, but the pedestrian arrives 12 s after the car'},
    'left-turn-off': {'mode': 'right_turn', 'left_turn': False, 'expect_warning': False, 'gps': True,
                      'lanelets': LEFT_ROUTE_LANELETS, 'crosswalk_y': LEFT_CROSSWALK_Y, 'seconds': 16.0, 'pedestrian_delay_s': 0.0,
                      'about': 'same, with COLLISION_TURN=0 (right turns only)'},
    'nearby-scope-ego': {'mode': 'right_turn', 'scope': 'ego', 'expect_warning': False, 'gps': True,
                         'ego_back_m': 35.0, 'seconds': 14.0, 'pedestrian_delay_s': 0.0,
                         'about': 'same, with the default COLLISION_SCOPE=ego'},
    'mcity-collision': {'mode': 'right_turn', 'expect_warning': True, 'gps': True,
                        'mcity': {'map': MCITY_MAP, 'turn_lanelet': MCITY_RIGHT_TURN, 'pedestrian_delay_s': 0.0},
                        'about': 'Mcity: car drives north and turns right as a pedestrian crosses there'},
    'mcity-no-collision': {'mode': 'right_turn', 'expect_warning': False, 'gps': True,
                           'mcity': {'map': MCITY_MAP, 'turn_lanelet': MCITY_RIGHT_TURN, 'pedestrian_delay_s': 12.0},
                           'about': 'Mcity: same right turn, but the pedestrian crosses 12 s after the car'},
    'mcity-left-turn': {'mode': 'right_turn', 'left_turn': True, 'expect_warning': True, 'expect_turn': 'left', 'gps': True,
                        'mcity': {'map': MCITY_MAP, 'turn_lanelet': MCITY_LEFT_TURN, 'pedestrian_delay_s': 0.0},
                        'about': 'Mcity: car drives east and turns left as a pedestrian crosses there, COLLISION_TURN=1'},
    'v2v-merge': {'mode': 'right_turn', 'expect_warning': True, 'expect_kind': 'merge', 'gps': True,
                  'v2v': {'ego': [5031, MCITY_RIGHT_TURN, 11611], 'other': [11735, 30128, 11611], 'other_delay_s': 0.0,
                          'van': (4998, 0.93)},
                  'about': 'Mcity case 1: Avalon turns right on red beside the van; a through car heads for the same lane'},
    'v2v-merge-late': {'mode': 'right_turn', 'expect_warning': False, 'gps': True,
                       'v2v': {'ego': [5031, MCITY_RIGHT_TURN, 11611], 'other': [11735, 30128, 11611], 'other_delay_s': 6.0,
                               'van': (4998, 0.93)},
                       'about': 'same, but the through car gets there 6 s after Avalon'},
    'v2v-van-only': {'mode': 'right_turn', 'expect_warning': False, 'gps': True,
                     'v2v': {'ego': [5031, MCITY_RIGHT_TURN, 11611], 'van': (4998, 0.93)},
                     'about': 'Avalon turns right on red beside the stopped van, no other car'},
    'v2v-left-cross': {'mode': 'right_turn', 'left_turn': True, 'expect_warning': True, 'expect_kind': 'crossing',
                       'expect_turn': 'left', 'gps': True,
                       'v2v': {'ego': [1254, 30914, 4967], 'other': [11735, 30128, 11611], 'other_delay_s': 0.0,
                               'van': (11672, 0.95)},
                       'about': 'Mcity case 3: Avalon turns left past the waiting van; an oncoming through car crosses'},
    'v2v-left-cross-late': {'mode': 'right_turn', 'left_turn': True, 'expect_warning': False, 'gps': True,
                            'v2v': {'ego': [1254, 30914, 4967], 'other': [11735, 30128, 11611], 'other_delay_s': 6.0,
                                    'van': (11672, 0.95)},
                            'about': 'same, but the oncoming car gets there 6 s after Avalon'},
    'v2v-straight': {'mode': 'right_turn', 'left_turn': True, 'expect_warning': False, 'gps': True,
                     'v2v': {'ego': [1316, 31318, 7974], 'other': [11735, 30128, 11611], 'other_delay_s': 0.0},
                     'about': 'Avalon drives straight west as an oncoming car drives straight east'},
    'van-vru-right': {'warn_by_s': 3.5, 'mode': 'right_turn', 'expect_warning': True, 'gps': True,
                      'v2v': {'ego': [5031, MCITY_RIGHT_TURN, 11611], 'van': (4998, 0.93), 'vru': {'y': MCITY_SOUTH_CROSSWALK_Y, 'delay_s': 0.0}},
                      'about': 'Mcity case 2: right on red beside the van (left-turn pocket); a pedestrian crosses east in front'},
    'van-vru-right-late': {'mode': 'right_turn', 'expect_warning': False, 'gps': True,
                           'v2v': {'ego': [5031, MCITY_RIGHT_TURN, 11611], 'van': (4998, 0.93), 'vru': {'y': MCITY_SOUTH_CROSSWALK_Y, 'delay_s': 8.0}},
                           'about': 'same, but the pedestrian gets there 8 s after Avalon'},
    'van-vru-right-offlane': {'warn_by_s': 3.5, 'mode': 'right_turn', 'expect_warning': True, 'gps': True,
                              'v2v': {'ego': [5031, MCITY_RIGHT_TURN, 11611], 'van': ('right_of_avalon', 3.5), 'vru': {'y': MCITY_SOUTH_CROSSWALK_Y, 'delay_s': 0.0}},
                              'about': 'same, with the van 3.5 m to Avalon\'s right where the map has no lane'},
    'van-vru-left': {'warn_by_s': 3.5, 'mode': 'right_turn', 'left_turn': True, 'expect_warning': True, 'expect_turn': 'left', 'gps': True,
                     'v2v': {'ego': [1254, 30914, 4967], 'van': (11672, 0.95), 'vru': {'y': MCITY_SOUTH_CROSSWALK_Y, 'delay_s': 0.0}},
                     'about': 'Mcity case 4: left turn past the van waiting opposite; a pedestrian crosses east where Avalon turns in'},
    'van-vru-left-late': {'mode': 'right_turn', 'left_turn': True, 'expect_warning': False, 'gps': True,
                          'v2v': {'ego': [1254, 30914, 4967], 'van': (11672, 0.95), 'vru': {'y': MCITY_SOUTH_CROSSWALK_Y, 'delay_s': 8.0}},
                          'about': 'same, but the pedestrian gets there 8 s after Avalon'},
    'queued-car-blocks': {'mode': 'right_turn', 'expect_warning': False, 'gps': True, 'seconds': 4.0,
                          'v2v': {'ego': [5031, MCITY_RIGHT_TURN, 11611], 'queued': 8.0, 'vru': {'x': MCITY_EAST_CROSSWALK_X, 'delay_s': 0.0}},
                          'about': 'a car waits on Avalon\'s turn, between Avalon and a pedestrian (lab rule: it blocks, no warning)'},
    'queued-car-control': {'mode': 'right_turn', 'expect_warning': True, 'gps': True, 'seconds': 4.0,
                           'v2v': {'ego': [5031, MCITY_RIGHT_TURN, 11611], 'vru': {'x': MCITY_EAST_CROSSWALK_X, 'delay_s': 0.0}},
                           'about': 'same without the waiting car: warns in the same 4 s'},
    'straight-crossing': {'mode': 'simple', 'expect_warning': True, 'gps': True, 'seconds': 6.0,
                          'car': _north_at_8ms(-30.0), 'pedestrian': _crossing_east(-6.0),
                          'about': 'car drives north, pedestrian crosses in front'},
    'straight-miss': {'mode': 'simple', 'expect_warning': False, 'gps': True, 'seconds': 6.0,
                      'car': _north_at_8ms(-30.0), 'pedestrian': _crossing_east(15.0),
                      'about': 'pedestrian walks 15 m to the side'},
    'straight-passed': {'mode': 'simple', 'expect_warning': False, 'gps': True, 'seconds': 6.0,
                        'car': _north_at_8ms(0.5), 'pedestrian': lambda t: (2.0, 0.0, 0.0, 0.0),
                        'about': 'car has just passed a standing pedestrian'},
    'straight-stopped': {'mode': 'simple', 'expect_warning': False, 'gps': True, 'seconds': 6.0,
                         'car': lambda t: (0.0, -5.0), 'pedestrian': _crossing_east(-6.0),
                         'about': 'car is stopped while a pedestrian crosses'},
}


def mcity_messages(scenario):
    """The same made-up turn as check_mcity.py, at one Mcity intersection."""
    from check_mcity import messages
    from collision.turn_conflict import load_site
    m = scenario['mcity']
    with contextlib.redirect_stdout(io.StringIO()):
        site_map, _, offset, rotate = load_site(m['map'], SENSOR)
    return [(t, hex_sdsm, fix if scenario['gps'] else None, distance)
            for t, hex_sdsm, fix, distance in messages(site_map, offset, rotate, m['turn_lanelet'], m['pedestrian_delay_s'])]


# --------------------------------------------------------------------------- #
# Vehicle-to-vehicle scenes at Mcity's Main & State (the 12/14 field test)
# --------------------------------------------------------------------------- #

OTHER_CAR_ID, VAN_ID, QUEUED_CAR_ID = 303, 404, 505
OTHER_SPEED = 9.0               # m/s, about 20 mph: the through car on green
EGO_ACCEL, EGO_TOP_SPEED = 2.0, 6.0  # Avalon pulling away from the stop line
EGO_WAIT_S = 2.0                # Avalon waits at the stop line this long first


def _lane_route(site_map, lanes, back_m=0.0):
    """Centre line through these lanelets, starting back_m earlier along their predecessors."""
    from check_mcity import chain
    before = chain(site_map, lanes[0], site_map.get_predecessors, back_m)[::-1] if back_m else []
    points = []
    for lid in before + lanes:
        for p in site_map.laneletLayer[lid].centerline:
            if not points or math.hypot(p.x - points[-1][0], p.y - points[-1][1]) > 1e-3:
                points.append((p.x, p.y))
    lengths = [0.0]
    for a, b in zip(points, points[1:]):
        lengths.append(lengths[-1] + math.hypot(b[0] - a[0], b[1] - a[1]))
    return points, lengths


def _ego_s(t, s_stop):
    """Avalon's distance along its route: waits at s_stop, then pulls away."""
    u = t - EGO_WAIT_S
    if u <= 0:
        return s_stop, 0.0
    t_top = EGO_TOP_SPEED / EGO_ACCEL
    if u < t_top:
        return s_stop + EGO_ACCEL * u * u / 2, EGO_ACCEL * u
    return s_stop + EGO_ACCEL * t_top * t_top / 2 + EGO_TOP_SPEED * (u - t_top), EGO_TOP_SPEED


def v2v_messages(scenario):
    """Avalon (GPS + its own SDSM detection) waits at the stop line and turns;
    another car comes through on green timed to reach the point where their
    paths meet together with Avalon (plus other_delay_s), and/or a pedestrian
    crosses Avalon's turn; a van waits where the scenario puts it."""
    from lanelet2.core import BasicPoint3d
    from collision.turn_conflict import load_site
    v = scenario['v2v']
    with contextlib.redirect_stdout(io.StringIO()):
        site_map, _, offset, rotate = load_site(MCITY_MAP, SENSOR)
    ego_pts, ego_len = _lane_route(site_map, v['ego'])
    s_stop = ego_len[len(site_map.laneletLayer[v['ego'][0]].centerline) - 1] - 1.0  # 1 m before the stop line

    other = None
    if v.get('other'):
        pts, lens = _lane_route(site_map, v['other'])
        # where the two routes meet: Avalon's first point (past the stop line)
        # within 1 m of the other's route; if they never do, where they pass closest
        closest = None
        for (x, y), s in zip(ego_pts, ego_len):
            if s <= s_stop:
                continue
            d, s_o = min((math.hypot(x - ox, y - oy), so) for (ox, oy), so in zip(pts, lens))
            if closest is None or d < closest[0]:
                closest = (d, s, s_o)
            if d <= 1.0:
                closest = (d, s, s_o)
                break
        _, s_meet_ego, s_meet_other = closest
        t_meet = next(i / RATE_HZ for i in range(600) if _ego_s(i / RATE_HZ, s_stop)[0] >= s_meet_ego) + v['other_delay_s']
        # start it far enough back (along the lanes before) to arrive on time
        short_length = lens[-1]
        pts, lens = _lane_route(site_map, v['other'], max(0.0, OTHER_SPEED * t_meet - s_meet_other) + 5.0)
        s_meet_other += lens[-1] - short_length   # the extended route is longer by what was added in front
        other = (pts, lens, s_meet_other - OTHER_SPEED * t_meet)   # its distance along the route at t=0

    parked = []   # stopped vehicles: (id, x, y, heading)
    if v.get('van'):
        lane, f = v['van']
        if lane == 'right_of_avalon':   # f metres to Avalon's right where it waits, off any lane
            sx, sy, sh = along(ego_pts, ego_len, s_stop)
            parked.append((VAN_ID, sx + f * math.sin(sh), sy - f * math.cos(sh), sh))
        else:
            vp, vl = _lane_route(site_map, [lane])
            parked.append((VAN_ID,) + along(vp, vl, f * vl[-1]))
    if v.get('queued'):             # a car stopped on Avalon's route, this far past the stop line
        parked.append((QUEUED_CAR_ID,) + along(ego_pts, ego_len, s_stop + v['queued']))

    vru = None
    if v.get('vru'):
        # a pedestrian crossing Avalon's route, reaching it when Avalon does plus
        # its delay: walking east along map y = 'y' (the south crosswalk), or
        # north along map x = 'x' (the east crosswalk)
        rest = [(p, s) for p, s in zip(ego_pts, ego_len) if s >= s_stop]
        pts_r, lens_r = [p for p, _ in rest], [s for _, s in rest]
        if 'y' in v['vru']:
            s_cross, cross_at = where_route_reaches_y(pts_r, lens_r, v['vru']['y'])
        else:
            s_cross, cross_at = where_route_reaches_y([(y, x) for x, y in pts_r], lens_r, v['vru']['x'])
        t_cross = next(i / RATE_HZ for i in range(600) if _ego_s(i / RATE_HZ, s_stop)[0] >= s_cross) + v['vru']['delay_s']
        start = cross_at - PEDESTRIAN_SPEED * t_cross
        # where it is at t=0, and which way it walks (radians from east)
        vru = ((start, v['vru']['y']), 0.0) if 'y' in v['vru'] else ((v['vru']['x'], start), math.pi / 2)

    messages = []
    for step in range(int(scenario.get('seconds', 14.0) * RATE_HZ)):
        t = step / RATE_HZ
        s, speed = _ego_s(t, s_stop)
        ex, ey, eh = along(ego_pts, ego_len, s)
        objs = [(CAR_ID, 'vehicle', ex, ey, speed if s < ego_len[-1] else 0.0, eh)]   # Avalon as the sensor sees it
        for pid, px, py, ph in parked:
            objs.append((pid, 'vehicle', px, py, 0.0, ph))
        gap = math.inf
        if other is not None:
            pts, lens, s0 = other
            so = s0 + OTHER_SPEED * t
            if 0.0 <= so <= lens[-1]:                     # in the sensor's view while on the map
                ox, oy, oh = along(pts, lens, so)
                objs.append((OTHER_CAR_ID, 'vehicle', ox, oy, OTHER_SPEED, oh))
                gap = math.hypot(ex - ox, ey - oy)
        if vru is not None:
            (x0, y0), walk = vru
            px, py = x0 + PEDESTRIAN_SPEED * t * math.cos(walk), y0 + PEDESTRIAN_SPEED * t * math.sin(walk)
            objs.append((PEDESTRIAN_ID, 'vru', px, py, PEDESTRIAN_SPEED, walk))
            gap = math.hypot(ex - px, ey - py)
        objects = []
        for obj_id, kind, x, y, spd, theta in objs:
            offset_x, offset_y = to_sdsm_offsets(x, y, offset, rotate)
            objects.append({'id': obj_id, 'type': kind, 'offset_x': offset_x, 'offset_y': offset_y,
                            'speed': spd, 'heading': compass(theta)})
        gps = site_map.origin_projector.reverse(BasicPoint3d(ex, ey, 0.0))
        hex_sdsm = encode_ouster_sdsm(step, START + datetime.timedelta(seconds=t), site_map, objects)
        messages.append((t, hex_sdsm, {'lat': gps.lat, 'lon': gps.lon} if scenario['gps'] else None, gap))
    return messages


def build_messages(scenario):
    if 'v2v' in scenario:
        return v2v_messages(scenario)
    if 'mcity' in scenario:
        return mcity_messages(scenario)
    return right_turn_messages(scenario) if scenario['mode'] == 'right_turn' else straight_messages(scenario)


# --------------------------------------------------------------------------- #
# Default: send to the running UI and show what it does
# --------------------------------------------------------------------------- #

def listen_to_backend():
    """Socket.IO connection to the backend, collecting the collision warnings it sends the UI."""
    import socketio
    host = '127.0.0.1' if config.HOST in ('0.0.0.0', '') else config.HOST
    url = f'http://{host}:{config.PORT}'
    received = {'sdsm': 0, 'warnings': []}
    client = socketio.Client()
    client.on('sdsm', lambda data: received.__setitem__('sdsm', received['sdsm'] + 1))
    client.on('warning', lambda data: data.get('type') in ('CONFLICT', 'NEARBY') and received['warnings'].append((time.time(), data)))
    try:
        client.connect(url, wait_timeout=3)
    except Exception:
        sys.exit(f'Can\'t reach the backend at {url}. Start the UI first (./scripts/run_all.sh).')
    return client, received


def send(name):
    scenario = SCENARIOS[name]
    if scenario['mode'] != config.COLLISION_MODE:
        print(f'Note: this scenario needs the backend in COLLISION_MODE={scenario["mode"]}; '
              f'deploy.env says {config.COLLISION_MODE}.\n')
    if scenario.get('left_turn') and not config.COLLISION_TURN:
        print('Note: this scenario needs the backend started with COLLISION_TURN=1.\n')
    if 'scope' in scenario and scenario['scope'] != config.COLLISION_SCOPE:
        print(f'Note: this scenario needs the backend started with COLLISION_SCOPE={scenario["scope"]}; '
              f'deploy.env says {config.COLLISION_SCOPE}.\n')
    messages = build_messages(scenario)
    client, received = listen_to_backend()

    print(f'Scenario "{name}": {scenario["about"]}')
    print(f'Expect: {"a collision warning in the UI" if scenario["expect_warning"] else "no warning"}\n')
    to_other = 'v2v' in scenario and 'other' in scenario['v2v'] and 'vru' not in scenario['v2v']
    print(f'{"time":>5}  {"car to other car" if to_other else "car to pedestrian":>17}  what the UI shows')

    start = time.time()
    shown = 0
    for t, hex_sdsm, fix, distance in messages:
        time.sleep(max(0.0, start + t - time.time()))
        if fix is not None:
            common.send_ego(fix['lat'], fix['lon'])
        common.send_hex(hex_sdsm, 'SDSM', common.SDSM_TARGET, quiet=True)
        if round(t * RATE_HZ) % RATE_HZ == 0:  # one line per second
            new = received['warnings'][shown:]
            shown = len(received['warnings'])
            ui = f'WARNING: {new[-1][1]["headline"]}' if new else '-'
            print(f'{t:4.0f}s  {distance:15.1f} m  {ui}')
    time.sleep(1.0)  # let the last warnings arrive
    client.disconnect()

    expect_type = scenario.get('expect_type', 'CONFLICT')
    warned = bool(received['warnings'])
    print()
    if warned:
        first_t = received['warnings'][0][0] - start
        first = received['warnings'][0][1]
        print(f'UI raised a {first["type"]} warning, first at t={first_t:.1f}s: "{first["text"]}"')
        if first['type'] != expect_type:
            print(f'FAIL: expected a {expect_type} warning')
            return False
    elif received['sdsm'] == 0:
        print('The backend received none of the SDSM. Check that the UDP ports match deploy.env.')
    else:
        print('UI raised no collision warning.')
        if scenario['expect_warning']:
            print(f'If you expected one, check the backend started with COLLISION_MODE={scenario["mode"]}\n'
                  f'and printed the matching "[collision] ..." line at startup.')
    ok = warned == scenario['expect_warning']
    print(f'{"PASS" if ok else "FAIL"}: expected {"a warning" if scenario["expect_warning"] else "no warning"}')
    return ok


# --------------------------------------------------------------------------- #
# --check: no UI, run the backend's code directly
# --------------------------------------------------------------------------- #

def make_detector(mode):
    if mode == 'right_turn':
        config.COLLISION_LOCATION = 'auto'  # find the intersection from GPS, as in the car
        from collision.turn_conflict import TurnConflictDetector
        with contextlib.redirect_stdout(io.StringIO()):
            return TurnConflictDetector(source=SENSOR)
    from collision.conflict import ConflictDetector
    return ConflictDetector()


def check(name):
    scenario = SCENARIOS[name]
    start = START.timestamp()
    config.COLLISION_SCOPE = scenario.get('scope', 'ego')  # read by the detector on every frame
    config.COLLISION_TURN = scenario.get('left_turn', False)  # read when the intersection is loaded
    config.COLLISION_V2V = True
    try:
        detector = make_detector(scenario['mode'])
        messages = build_messages(scenario)
    except ImportError as e:
        print(f'SKIP  {name:<20} needs lanelet2 ({e})')
        return None
    first = None
    for t, hex_sdsm, fix, _ in messages:
        now = start + t
        if fix is not None:
            detector.update_ego(fix, now=now)
        with contextlib.redirect_stdout(io.StringIO()):  # the SDSM formatter prints every frame
            _, frame = decode_message(hex_sdsm.encode('ascii'))
            if scenario['mode'] == 'right_turn':
                conflicts, _ = detector.process(hex_sdsm, frame, received_at=now)
            else:
                conflicts = detector.process_sdsm(frame, now=now)
        if conflicts and first is None:
            c = conflicts[0]
            details = ([f'vehicle {c["conflict"]}'] if c.get('kind') == 'vehicle' else []) + (['left turn'] if c.get('turn') == 'left' else [])
            kind = ('CONFLICT' if c.get('involves_you', True) else 'NEARBY') + (f' ({", ".join(details)})' if details else '')
            first = (t, c['time_to_conflict'], kind)
    ok = (first is not None) == scenario['expect_warning']
    details = ([f'vehicle {scenario["expect_kind"]}'] if 'expect_kind' in scenario else []) + \
              (['left turn'] if scenario.get('expect_turn') == 'left' else [])
    expected_kind = scenario.get('expect_type', 'CONFLICT') + (f' ({", ".join(details)})' if details else '')
    if first is not None and first[2] != expected_kind:
        ok = False
    # field-test cases: the warning has to come in time, not at the last moment
    late = first is not None and 'warn_by_s' in scenario and first[0] > scenario['warn_by_s']
    if late:
        ok = False
    got = f'{first[2]} warning at t={first[0]:.1f}s ({first[1]:.1f} s before the collision)' if first else 'no warning'
    if late:
        got += f' - too late, expected by t={scenario["warn_by_s"]:.1f}s'
    print(f'{"PASS" if ok else "FAIL"}  {name:<20} {scenario["about"]}: {got}')
    return ok


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('scenario', nargs='?', default='collision', choices=list(SCENARIOS))
    p.add_argument('--check', action='store_true', help='no UI: run every scenario through the backend code')
    args = p.parse_args()
    if args.check:
        results = [r for r in (check(name) for name in SCENARIOS) if r is not None]
        print(f'\n{sum(results)} of {len(results)} passed')
        sys.exit(0 if all(results) else 1)
    sys.exit(0 if send(args.scenario) else 1)


if __name__ == '__main__':
    main()
