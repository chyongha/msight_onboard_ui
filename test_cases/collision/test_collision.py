"""
Collision test: one car and one pedestrian, made-up but encoded as real SDSM
plus this car's GPS, sent 10 times a second. Prints a per-second table and the
collision warning the UI raises, then PASS or FAIL.

Map-based scenarios (backend in COLLISION_PREDICTION=right_turn or both_turns; both_turns,
the default in deploy.env, for the left-turn ones),
at Plymouth Rd & Huron Pkwy, using that intersection's lane map:
    collision          car turns right onto Huron Pkwy as a pedestrian crosses there -> warning
    no-collision       same, but the pedestrian arrives 12 s after the car          -> no warning
    no-gps             same collision, but no GPS for this car                      -> no warning
    collision-scope-all  collision with COLLISION_SCOPE=all: still this car's (red)  -> warning
    nearby             you are stopped 35 m back; ANOTHER car turns into the pedestrian,
                       COLLISION_SCOPE=all                                          -> NEARBY warning
    nearby-scope-ego   same, with the default COLLISION_SCOPE=ego                   -> no warning
    left-turn          car in the dedicated left-turn lane turns left onto Huron Pkwy as a
                       pedestrian crosses there, both_turns                         -> warning
    left-turn-miss     left turn, but the pedestrian arrives 12 s after the car      -> no warning
    left-turn-off      same, with right_turn (right turns only)                     -> no warning

Mcity test facility (same backend settings), at its mcity_052_039 intersection:
    mcity-collision    car drives north and turns right as a pedestrian crosses there -> warning
    mcity-no-collision same, but the pedestrian crosses 12 s after the car         -> no warning
    mcity-left-turn    car drives east and turns left as a pedestrian crosses there,
                       both_turns                                                   -> warning
  (check_mcity.py runs the same test at every turn of every Mcity intersection)

Vehicle-to-vehicle at the same Mcity intersection, the 12/14 field-test cases
(COLLISION_V2V=1): Avalon waits at the stop line 2 s, then pulls away and turns;
its own SDSM detection is in the messages too, as from the real sensor:
    v2v-merge          case 1: right on red beside the van (in the left-turn pocket);
                       a through car on green heads for the same lane              -> vehicle warning
    v2v-merge-late     same, but the through car gets there 6 s after Avalon       -> no warning
    v2v-van-only       right on red beside the stopped van, no other car           -> no warning
    v2v-left-cross     case 3: left turn past the van waiting opposite; an oncoming
                       through car (middle lane) crosses Avalon's turn, both_turns -> vehicle warning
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

Main & State from every approach (same Avalon behaviour: waits 2 s, then turns), names say
where Avalon comes FROM; each -late twin has the other road user 6 s (car) or 8 s (pedestrian) later:
    v2v-from-north-left, v2v-from-south-left, v2v-from-west-left     left turn, an oncoming car crosses -> vehicle crossing
    v2v-from-north-right, v2v-from-west-right, v2v-from-east-right   right turn, a through car heads for
                                                                     the same lane                      -> vehicle merge
    v2v-next-lane-right, v2v-next-lane-left   a car beside Avalon goes straight in its own lane         -> no warning
    v2v-two-lane-exit  left turn into the 2-lane north road, a car goes straight into the outer lane:
                       Avalon may end in either lane                                                    -> vehicle merge
    vru-north-crosswalk, vru-west-crosswalk, vru-south-crosswalk-from-west,
    vru-east-crosswalk-left, vru-west-crosswalk-left, vru-north-crosswalk-left
                       a pedestrian on another crosswalk where Avalon turns in                          -> warning

Borderline cases (edge-*): just inside and just outside each limit, Avalon at a steady 6 m/s so the
backend's numbers come out as built; --check prints the backend's own gap or distance:
    edge-merge-ahead/behind-inside | -outside   0.2 s inside | outside where the merge braking reaches V2V_MERGE_BRAKE_MS2 -> warning | none
    edge-cross-after/before-inside | -outside   crossing gap 0.2 s under | over V2V_CROSS_GAP_S       -> warning | none
                                           (both limits are read from deploy.env, so the cases follow it)
    edge-vru-after/before-3.6 | -4.1       pedestrian 2 m reach (s between them) -> warning | none
    edge-vru-walk-1.1 | -0.8               "stopped" under 1.0 m/s      -> warning | none
    edge-block-2.0 | -2.6                  car beside the turn, 2.4 m band: in the way | not -> none | warning
  edge-cross-before-outside is a KNOWN issue: a brief "0.0 s" warning as the oncoming car drives off the point.

The supervisor's four field cases under short names (Avalon waits 2 s at the stop line, the van in place):
    case1 / case1-late     = v2v-merge / -late       right turn beside the van, a through car heads for the same lane
    case2 / case2-late     = van-vru-right / -late   right turn beside the van, a pedestrian crosses in front
    case3 / case3-late     = v2v-left-cross / -late  left turn past the van opposite, an oncoming car crosses
    case4 / case4-late     = van-vru-left / -late    left turn past the van opposite, a pedestrian crosses where it turns in
    caseN-just-warns / caseN-just-misses   0.1 s either side of where the warning flips (the other
                           car's true gap behind Avalon, or how long after Avalon the pedestrian gets
                           there); flip points in close_cases.json, from --calibrate     -> warning | none
    caseN-from-<north|south|east|west>     the same case driven from the other three approaches -> warning

Straight-line scenarios (backend in COLLISION_PREDICTION=straight_line), no map needed:
    straight-crossing  car drives north, pedestrian crosses in front                -> warning
    straight-miss      pedestrian walks 15 m to the side                            -> no warning
    straight-passed    car has just passed a standing pedestrian                    -> no warning
    straight-stopped   car is stopped while a pedestrian crosses                    -> no warning

    python test_cases/collision/test_collision.py                       # collision, sent to the running UI
    python test_cases/collision/test_collision.py no-collision
    python test_cases/collision/test_collision.py --check               # no UI needed: every scenario through
                                                                        # the backend code directly, PASS/FAIL each
    python test_cases/collision/test_collision.py --check --only edge-  # just the borderline cases
    python test_cases/collision/test_collision.py --check case1-just-warns -v 3   # one case, every frame
    python test_cases/collision/test_collision.py --calibrate           # re-find the close cases' flip points (~4 min)
    ./test_cases/run_each_case.sh case1-just-warns                      # play one case into the UI, see --help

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
# cases 3 and 4: the oncoming van waits for a gap INSIDE the intersection, this far
# along its own left-turn lanelet (where left-turners really wait), not at its stop line.
# Field approach: the van from the west on 30021 (11672 -> left -> north), at about (-6.7, 1.0).
OPPOSITE_VAN_F = 0.3
OPPOSITE_VAN_EAST = (30021, OPPOSITE_VAN_F)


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
    'collision': {'mode': 'map', 'expect_warning': True, 'gps': True, 'seconds': 14.0, 'pedestrian_delay_s': 0.0,
                  'about': 'car turns right as the pedestrian crosses there'},
    'no-collision': {'mode': 'map', 'expect_warning': False, 'gps': True, 'seconds': 14.0, 'pedestrian_delay_s': 12.0,
                     'about': 'pedestrian reaches the crosswalk 12 s after the car'},
    'no-gps': {'mode': 'map', 'expect_warning': False, 'gps': False, 'seconds': 14.0, 'pedestrian_delay_s': 0.0,
               'about': 'same collision, but no GPS for this car'},
    'collision-scope-all': {'mode': 'map', 'scope': 'all', 'expect_warning': True, 'gps': True, 'seconds': 14.0,
                            'pedestrian_delay_s': 0.0, 'about': 'same collision with COLLISION_SCOPE=all: still red (yours)'},
    'nearby': {'mode': 'map', 'scope': 'all', 'expect_warning': True, 'expect_type': 'NEARBY', 'gps': True,
               'ego_back_m': 35.0, 'seconds': 14.0, 'pedestrian_delay_s': 0.0,
               'about': 'you wait 35 m back; another car turns into the pedestrian'},
    'left-turn': {'mode': 'map', 'left_turn': True, 'expect_warning': True, 'expect_turn': 'left', 'gps': True,
                  'lanelets': LEFT_ROUTE_LANELETS, 'crosswalk_y': LEFT_CROSSWALK_Y, 'seconds': 16.0, 'pedestrian_delay_s': 0.0,
                  'about': 'car in the left-turn lane turns left as the pedestrian crosses there'},
    'left-turn-miss': {'mode': 'map', 'left_turn': True, 'expect_warning': False, 'gps': True,
                       'lanelets': LEFT_ROUTE_LANELETS, 'crosswalk_y': LEFT_CROSSWALK_Y, 'seconds': 16.0, 'pedestrian_delay_s': 12.0,
                       'about': 'left turn, but the pedestrian arrives 12 s after the car'},
    'left-turn-off': {'mode': 'map', 'left_turn': False, 'expect_warning': False, 'gps': True,
                      'lanelets': LEFT_ROUTE_LANELETS, 'crosswalk_y': LEFT_CROSSWALK_Y, 'seconds': 16.0, 'pedestrian_delay_s': 0.0,
                      'about': 'same, with COLLISION_PREDICTION=right_turn (right turns only)'},
    'nearby-scope-ego': {'mode': 'map', 'scope': 'ego', 'expect_warning': False, 'gps': True,
                         'ego_back_m': 35.0, 'seconds': 14.0, 'pedestrian_delay_s': 0.0,
                         'about': 'same, with the default COLLISION_SCOPE=ego'},
    'mcity-collision': {'mode': 'map', 'expect_warning': True, 'gps': True,
                        'mcity': {'map': MCITY_MAP, 'turn_lanelet': MCITY_RIGHT_TURN, 'pedestrian_delay_s': 0.0},
                        'about': 'Mcity: car drives north and turns right as a pedestrian crosses there'},
    'mcity-no-collision': {'mode': 'map', 'expect_warning': False, 'gps': True,
                           'mcity': {'map': MCITY_MAP, 'turn_lanelet': MCITY_RIGHT_TURN, 'pedestrian_delay_s': 12.0},
                           'about': 'Mcity: same right turn, but the pedestrian crosses 12 s after the car'},
    'mcity-left-turn': {'mode': 'map', 'left_turn': True, 'expect_warning': True, 'expect_turn': 'left', 'gps': True,
                        'mcity': {'map': MCITY_MAP, 'turn_lanelet': MCITY_LEFT_TURN, 'pedestrian_delay_s': 0.0},
                        'about': 'Mcity: car drives east and turns left as a pedestrian crosses there, COLLISION_PREDICTION=both_turns'},
    'v2v-merge': {'mode': 'map', 'expect_warning': True, 'expect_kind': 'merge', 'gps': True,
                  'v2v': {'ego': [5031, MCITY_RIGHT_TURN, 11611], 'other': [11735, 30128, 11611], 'other_delay_s': 0.0,
                          'van': (4998, 0.93)},
                  'about': 'Mcity case 1: Avalon turns right on red beside the van; a through car heads for the same lane'},
    'v2v-merge-late': {'mode': 'map', 'expect_warning': False, 'gps': True,
                       'v2v': {'ego': [5031, MCITY_RIGHT_TURN, 11611], 'other': [11735, 30128, 11611], 'other_delay_s': 6.0,
                               'van': (4998, 0.93)},
                       'about': 'same, but the through car gets there 6 s after Avalon'},
    'v2v-van-only': {'mode': 'map', 'expect_warning': False, 'gps': True,
                     'v2v': {'ego': [5031, MCITY_RIGHT_TURN, 11611], 'van': (4998, 0.93)},
                     'about': 'Avalon turns right on red beside the stopped van, no other car'},
    'v2v-left-cross': {'mode': 'map', 'left_turn': True, 'expect_warning': True, 'expect_kind': 'crossing',
                       'expect_turn': 'left', 'gps': True,
                       'v2v': {'ego': [1254, 30914, 4967], 'other': [11735, 30128, 11611], 'other_delay_s': 0.0,
                               'van': OPPOSITE_VAN_EAST},
                       'about': 'Mcity case 3: Avalon turns left past the waiting van; an oncoming through car crosses'},
    'v2v-left-cross-late': {'mode': 'map', 'left_turn': True, 'expect_warning': False, 'gps': True,
                            'v2v': {'ego': [1254, 30914, 4967], 'other': [11735, 30128, 11611], 'other_delay_s': 6.0,
                                    'van': OPPOSITE_VAN_EAST},
                            'about': 'same, but the oncoming car gets there 6 s after Avalon'},
    'v2v-straight': {'mode': 'map', 'left_turn': True, 'expect_warning': False, 'gps': True,
                     'v2v': {'ego': [1316, 31318, 7974], 'other': [11735, 30128, 11611], 'other_delay_s': 0.0},
                     'about': 'Avalon drives straight west as an oncoming car drives straight east'},
    'van-vru-right': {'warn_by_s': 3.5, 'mode': 'map', 'expect_warning': True, 'gps': True,
                      'v2v': {'ego': [5031, MCITY_RIGHT_TURN, 11611], 'van': (4998, 0.93), 'vru': {'y': MCITY_SOUTH_CROSSWALK_Y, 'delay_s': 0.0}},
                      'about': 'Mcity case 2: right on red beside the van (left-turn pocket); a pedestrian crosses east in front'},
    'van-vru-right-late': {'mode': 'map', 'expect_warning': False, 'gps': True,
                           'v2v': {'ego': [5031, MCITY_RIGHT_TURN, 11611], 'van': (4998, 0.93), 'vru': {'y': MCITY_SOUTH_CROSSWALK_Y, 'delay_s': 8.0}},
                           'about': 'same, but the pedestrian gets there 8 s after Avalon'},
    'van-vru-right-offlane': {'warn_by_s': 3.5, 'mode': 'map', 'expect_warning': True, 'gps': True,
                              'v2v': {'ego': [5031, MCITY_RIGHT_TURN, 11611], 'van': ('right_of_avalon', 3.5), 'vru': {'y': MCITY_SOUTH_CROSSWALK_Y, 'delay_s': 0.0}},
                              'about': 'same, with the van 3.5 m to Avalon\'s right where the map has no lane'},
    'van-vru-left': {'warn_by_s': 3.5, 'mode': 'map', 'left_turn': True, 'expect_warning': True, 'expect_turn': 'left', 'gps': True,
                     'v2v': {'ego': [1254, 30914, 4967], 'van': OPPOSITE_VAN_EAST, 'vru': {'y': MCITY_SOUTH_CROSSWALK_Y, 'delay_s': 0.0}},
                     'about': 'Mcity case 4: left turn past the van waiting opposite; a pedestrian crosses east where Avalon turns in'},
    'van-vru-left-late': {'mode': 'map', 'left_turn': True, 'expect_warning': False, 'gps': True,
                          'v2v': {'ego': [1254, 30914, 4967], 'van': OPPOSITE_VAN_EAST, 'vru': {'y': MCITY_SOUTH_CROSSWALK_Y, 'delay_s': 8.0}},
                          'about': 'same, but the pedestrian gets there 8 s after Avalon'},
    'queued-car-blocks': {'mode': 'map', 'expect_warning': False, 'gps': True, 'seconds': 4.0,
                          'v2v': {'ego': [5031, MCITY_RIGHT_TURN, 11611], 'queued': 8.0, 'vru': {'x': MCITY_EAST_CROSSWALK_X, 'delay_s': 0.0}},
                          'about': 'a car waits on Avalon\'s turn, between Avalon and a pedestrian (lab rule: it blocks, no warning)'},
    'queued-car-control': {'mode': 'map', 'expect_warning': True, 'gps': True, 'seconds': 4.0,
                           'v2v': {'ego': [5031, MCITY_RIGHT_TURN, 11611], 'vru': {'x': MCITY_EAST_CROSSWALK_X, 'delay_s': 0.0}},
                           'about': 'same without the waiting car: warns in the same 4 s'},
    'straight-crossing': {'mode': 'straight_line', 'expect_warning': True, 'gps': True, 'seconds': 6.0,
                          'car': _north_at_8ms(-30.0), 'pedestrian': _crossing_east(-6.0),
                          'about': 'car drives north, pedestrian crosses in front'},
    'straight-miss': {'mode': 'straight_line', 'expect_warning': False, 'gps': True, 'seconds': 6.0,
                      'car': _north_at_8ms(-30.0), 'pedestrian': _crossing_east(15.0),
                      'about': 'pedestrian walks 15 m to the side'},
    'straight-passed': {'mode': 'straight_line', 'expect_warning': False, 'gps': True, 'seconds': 6.0,
                        'car': _north_at_8ms(0.5), 'pedestrian': lambda t: (2.0, 0.0, 0.0, 0.0),
                        'about': 'car has just passed a standing pedestrian'},
    'straight-stopped': {'mode': 'straight_line', 'expect_warning': False, 'gps': True, 'seconds': 6.0,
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
EGO_RUN_UP_M = 30.0             # 'ego_speed' scenes: Avalon starts this far before the stop line
# the other car drives in along the lanes before its route, but never from further
# back than this: further up, the eastbound approach's predecessor chain loops back
# through Main & State itself (north road -> right turn -> west -> U-shaped 905 -> east).
# A car that has to be further back comes into the sensor's view here, when it gets here.
OTHER_MAX_RUN_UP_M = 30.0
# sizes the backend uses: Avalon from turn_conflict._EGO_*, every SDSM object 4.5 x 1.8 m (encode_ouster_sdsm)
EGO_SIZE, OBJECT_SIZE = (5.0, 2.0), (4.5, 1.8)
FOLLOW_GAP_S, FOLLOW_BRAKE = 1.5, 2.0  # the other car, once behind Avalon in its lane, brakes at up to this
                                       # (m/s2) to keep this time gap, like a driver; it doesn't if it can't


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


def _route(site_map, lanes, back_m=0.0):
    """_lane_route, and how many metres the run-up added in front."""
    pts, lens = _lane_route(site_map, lanes)
    if back_m <= 0.0:
        return pts, lens, 0.0
    short_length = lens[-1]
    pts, lens = _lane_route(site_map, lanes, back_m)
    return pts, lens, lens[-1] - short_length


def _dense(pts, lens, s_from=0.0, step=0.25):
    """[(s, x, y)] every `step` metres from s_from on: the route as a path whose
    'time' is distance, for vehicle_conflict._meeting."""
    import numpy as np
    out, s = [], s_from
    while s <= lens[-1]:
        x, y, _ = along(pts, lens, s)
        out.append((s, x, y))
        s += step
    return np.asarray(out)


def _pass_time(own_length, other_width, speed):
    """How long a vehicle covers a crossing point: vehicle_conflict.check_pair's formula."""
    from collision.vehicle_conflict import PASS_MARGIN_M
    return (own_length / 2 + other_width / 2 + PASS_MARGIN_M) / max(speed, 0.5)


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
    """Avalon (GPS + its own SDSM detection) waits at the stop line and turns
    (or, with 'ego_speed', drives through at that steady speed without
    stopping); another car comes through timed to reach the point where their
    paths meet together with Avalon (plus other_delay_s, or exactly 'gap_s'
    apart as the backend measures it), and/or a pedestrian crosses Avalon's
    turn; a van waits where the scenario puts it."""
    from lanelet2.core import BasicPoint3d
    from collision.turn_conflict import load_site
    from collision.vehicle_conflict import _meeting
    v = scenario['v2v']
    with contextlib.redirect_stdout(io.StringIO()):
        site_map, _, offset, rotate = load_site(MCITY_MAP, SENSOR)
    steady = v.get('ego_speed')
    ego_pts, ego_len, added = _route(site_map, v['ego'], EGO_RUN_UP_M + 5.0 if steady else 0.0)
    first_lane = [(p.x, p.y) for p in site_map.laneletLayer[v['ego'][0]].centerline]
    s_stop = added + sum(math.dist(a, b) for a, b in zip(first_lane, first_lane[1:])) - 1.0  # 1 m before the stop line
    if steady:
        s_start = max(0.0, s_stop - EGO_RUN_UP_M)
        ego_motion = lambda t: (s_start + steady * t, steady)
    else:
        ego_motion = lambda t: _ego_s(t, s_stop)

    def ego_reaches(s):
        """First time (0.01 s steps) Avalon is at distance s along its route."""
        return next(i / 100 for i in range(6000) if ego_motion(i / 100)[0] >= s)

    other, v['_designed'] = None, None
    other_speed = v.get('other_speed', OTHER_SPEED)
    if v.get('other'):
        pts, lens = _lane_route(site_map, v['other'])
        # where the two routes meet, worked out exactly as the backend does
        # (vehicle_conflict._meeting: a proper crossing, else Avalon's first point
        # within 1 m of the other's route), on Avalon's route past the stop line
        met = _meeting(_dense(ego_pts, ego_len, s_stop), _dense(pts, lens))
        if met is None:
            # they never meet (e.g. different lanes): time it to where they pass closest
            s_meet_ego, s_meet_other = min(
                ((math.dist((x, y), (ox, oy)), s, so) for (x, y), s in zip(ego_pts, ego_len) if s > s_stop
                 for (ox, oy), so in zip(pts, lens)))[1:]
        else:
            _, _, s_meet_ego, s_meet_other, _, _, _ = met
        t_ego = ego_reaches(s_meet_ego)
        if 'gap_s' in v:
            # arrive so that the backend's own gap comes out at exactly gap_s:
            # merge gap = difference of arrival times; crossing gap = that
            # minus the time each car covers the point (see vehicle_conflict.py)
            delay = v['gap_s']
            if v['kind'] == 'crossing':
                delay += (_pass_time(EGO_SIZE[0], OBJECT_SIZE[1], ego_motion(t_ego)[1])
                          + _pass_time(OBJECT_SIZE[0], EGO_SIZE[1], other_speed))
            if v.get('other_first'):
                delay = -delay
            v['_designed'] = v['gap_s']
        else:
            delay = v.get('other_delay_s', 0.0)
        t_meet = t_ego + delay
        # start it far enough back (along the lanes before) to arrive on time
        # (or, with 'other_from_lane', it appears at the start of its first lane
        # when it gets there, so the lane matcher can't put it in a lane it never takes)
        run_up = 0.0 if v.get('other_from_lane') else min(max(0.0, other_speed * t_meet - s_meet_other) + 5.0, OTHER_MAX_RUN_UP_M)
        pts, lens, added_o = _route(site_map, v['other'], run_up)
        other = (pts, lens, s_meet_other + added_o - other_speed * t_meet)   # its distance along the route at t=0
        v['_meet'] = (s_meet_ego, s_meet_other + added_o)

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
        ahead, side = v['queued'] if isinstance(v['queued'], tuple) else (v['queued'], 0.0)
        qx, qy, qh = along(ego_pts, ego_len, s_stop + ahead)   # side > 0: that far to Avalon's right
        parked.append((QUEUED_CAR_ID, qx + side * math.sin(qh), qy - side * math.cos(qh), qh))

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
        ped_speed = v['vru'].get('speed', PEDESTRIAN_SPEED)
        sign = v['vru'].get('dir', 1)   # -1: walks west (along y) or south (along x) instead
        t_cross = ego_reaches(s_cross) + v['vru']['delay_s']
        start = cross_at - sign * ped_speed * t_cross
        # where it is at t=0, which way it walks (radians from east), how fast
        if 'y' in v['vru']:
            vru = ((start, v['vru']['y']), 0.0 if sign > 0 else math.pi, ped_speed)
        else:
            vru = ((v['vru']['x'], start), math.pi / 2 if sign > 0 else -math.pi / 2, ped_speed)

    import numpy as np
    ego_dense = _dense(ego_pts, ego_len)          # (s, x, y) every 0.25 m: where the other car is along Avalon's route
    same_exit = bool(v.get('other')) and v['other'][-1] == v['ego'][-1]   # a merge: both end in the same lane
    half_lengths = EGO_SIZE[0] / 2 + OBJECT_SIZE[0] / 2
    o_s = o_v = None
    if other is not None:
        o_s, o_v = other[2], other_speed
    real = None                                   # what really happens at the merge point (see _real_merge)
    messages = []
    for step in range(int(scenario.get('seconds', 14.0) * RATE_HZ)):
        t = step / RATE_HZ
        s, speed = ego_motion(t)
        ex, ey, eh = along(ego_pts, ego_len, s)
        speed = speed if s < ego_len[-1] else 0.0
        objs = [(CAR_ID, 'vehicle', ex, ey, speed, eh)]   # Avalon as the sensor sees it
        for pid, px, py, ph in parked:
            objs.append((pid, 'vehicle', px, py, 0.0, ph))
        gap = math.inf
        if other is not None:
            pts, lens, _ = other
            so = o_s
            if 0.0 <= so <= lens[-1]:                     # in the sensor's view while on the map
                ox, oy, oh = along(pts, lens, so)
                objs.append((OTHER_CAR_ID, 'vehicle', ox, oy, o_v, oh))
                gap = math.hypot(ex - ox, ey - oy)
                # behind Avalon in its lane (within half a lane of its route, going its way, past the
                # merge point)? then follow it
                k = int(np.argmin(np.hypot(ego_dense[:, 1] - ox, ego_dense[:, 2] - oy)))
                k2 = min(k + 1, len(ego_dense) - 1)
                route_h = math.atan2(ego_dense[k2, 2] - ego_dense[max(k2 - 1, 0), 2], ego_dense[k2, 1] - ego_dense[max(k2 - 1, 0), 1])
                in_lane = math.hypot(ego_dense[k, 1] - ox, ego_dense[k, 2] - oy) <= 1.75 and \
                    abs(math.remainder(oh - route_h, math.tau)) < math.radians(30)
                past_merge = not v.get('_meet') or so >= v['_meet'][1]   # only once it is in Avalon's lane for real
                if in_lane and past_merge and ego_dense[k, 0] < s:
                    room = s - ego_dense[k, 0] - half_lengths
                    if o_v > speed and room < FOLLOW_GAP_S * o_v:
                        o_v = max(speed, o_v - FOLLOW_BRAKE / RATE_HZ)
                    if room < 2.0:              # never into Avalon (it stops dead where its test route ends)
                        o_v = min(o_v, speed)
            # the moment the second of the two gets to the merge point: how hard would it have to brake?
            if same_exit and real is None and v.get('_meet') and so >= v['_meet'][1] and s >= v['_meet'][0]:
                real = _real_merge(s - v['_meet'][0], so - v['_meet'][1], speed, o_v, half_lengths)
            o_s = so + o_v / RATE_HZ
        if vru is not None:
            (x0, y0), walk, ped_speed = vru
            px, py = x0 + ped_speed * t * math.cos(walk), y0 + ped_speed * t * math.sin(walk)
            objs.append((PEDESTRIAN_ID, 'vru', px, py, ped_speed, walk))
            gap = math.hypot(ex - px, ey - py)
        objects = []
        for obj_id, kind, x, y, spd, theta in objs:
            offset_x, offset_y = to_sdsm_offsets(x, y, offset, rotate)
            objects.append({'id': obj_id, 'type': kind, 'offset_x': offset_x, 'offset_y': offset_y,
                            'speed': spd, 'heading': compass(theta)})
        gps = site_map.origin_projector.reverse(BasicPoint3d(ex, ey, 0.0))
        hex_sdsm = encode_ouster_sdsm(step, START + datetime.timedelta(seconds=t), site_map, objects)
        messages.append((t, hex_sdsm, {'lat': gps.lat, 'lon': gps.lon} if scenario['gps'] else None, gap))
    v['_real'] = real
    return messages


def _real_merge(ego_past, other_past, ego_speed, other_speed, half_lengths):
    """What really happens at a merge, the moment the second car reaches the
    merge point (both distances past it, both speeds): who is behind, the room
    left between them, and the braking it needs (closing^2 / (2 room), inf with
    no room). The same sum the backend does, on the real motion."""
    other_behind = other_past <= ego_past
    room = (ego_past - other_past if other_behind else other_past - ego_past) - half_lengths
    closing = (other_speed - ego_speed) if other_behind else (ego_speed - other_speed)
    brake = math.inf if room <= 0 else (closing * closing / (2 * room) if closing > 0 else 0.0)
    return {'behind': 'the other car' if other_behind else 'Avalon', 'room': room, 'closing': closing, 'brake': brake}

# --------------------------------------------------------------------------- #
# More of Main & State: every approach, not just from the south. Lanelets of
# collision_engine/map_files/mcity_052_039 (x east, y north, metres from the centre):
#   from the south  5031 straight-or-right lane, 4998 left-turn pocket
#   from the north  8389 straight-or-right (curb), 8374 straight-or-left (inner)
#   from the west   11767 right only (curb), 11735 straight (middle), 11672 left only
#   from the east   1316 straight-or-right (curb), 1254 left only
# Exits: east 11611 and south 4967 have one lane, north (8359, 38148) and west (7947, 7974) two.
# The crosswalks on the north and west legs are placed where they would be by
# symmetry with the measured south and east ones (approximate, fine for the test).
# --------------------------------------------------------------------------- #

MCITY_NORTH_CROSSWALK_Y = 13.5
MCITY_WEST_CROSSWALK_X = -12.0
_LEFT = dict(left_turn=True, expect_turn='left')


def _v2v(ego, other, kind, about, late=False, **extra):
    """An Avalon turn (waits at the stop line 2 s, then pulls away) with another car meeting it."""
    s = {'mode': 'map', 'gps': True, 'expect_warning': not late, 'about': about,
         'v2v': dict({'ego': ego, 'other': other, 'other_delay_s': 6.0 if late else 0.0}, **extra.pop('v2v', {}))}
    if not late:
        s['expect_kind'] = kind
    s.update(extra)
    return s


def _vru(ego, crosswalk, about, late=False, **extra):
    """An Avalon turn with a pedestrian crossing where it turns in ({'x': ..} walks north, {'y': ..} east)."""
    return dict({'mode': 'map', 'gps': True, 'expect_warning': not late, 'about': about,
                 'v2v': {'ego': ego, 'vru': dict(crosswalk, delay_s=8.0 if late else 0.0)}}, **extra)


SOUTH_LEFT, NORTH_LEFT = [8374, 31096, 11611], [4998, 30547, 7947]          # left turns: from the north / south
EAST_LEFT, WEST_LEFT = [11672, 30021, 8359], [1254, 30914, 4967]            # from the west / east
SOUTH_RIGHT, EAST_RIGHT, WEST_RIGHT = [8389, 30995, 7974], [11767, 29890, 4967], [1316, 38421, 8359]
NORTHBOUND, SOUTHBOUND_INNER, SOUTHBOUND = [5031, 30410, 8359], [8374, 38583, 4967], [8389, 30269, 4967]
EASTBOUND, WESTBOUND_TO_INNER, WESTBOUND_TO_OUTER = [11735, 30128, 11611], [1316, 31451, 7947], [1316, 31318, 7974]

LOCATION_SCENARIOS = {
    # left turns crossing an oncoming through car, from the other three approaches
    'v2v-from-north-left': _v2v(SOUTH_LEFT, NORTHBOUND, 'crossing', **_LEFT,
                                about='Avalon comes from the north and turns left (east); an oncoming northbound car crosses'),
    'v2v-from-north-left-late': _v2v(SOUTH_LEFT, NORTHBOUND, 'crossing', late=True, **_LEFT,
                                     about='same, the northbound car 6 s after Avalon'),
    'v2v-from-south-left': _v2v(NORTH_LEFT, SOUTHBOUND_INNER, 'crossing', **_LEFT, v2v={'other_from_lane': True},
                                about='Avalon in the left pocket from the south turns left (west); an oncoming southbound car (inner lane) crosses'),
    'v2v-from-south-left-late': _v2v(NORTH_LEFT, SOUTHBOUND_INNER, 'crossing', late=True, **_LEFT, v2v={'other_from_lane': True},
                                     about='same, the southbound car 6 s after Avalon'),
    'v2v-from-west-left': _v2v(EAST_LEFT, WESTBOUND_TO_INNER, 'crossing', **_LEFT,
                               about='Avalon comes from the west and turns left (north); an oncoming westbound car crosses'),
    'v2v-from-west-left-late': _v2v(EAST_LEFT, WESTBOUND_TO_INNER, 'crossing', late=True, **_LEFT,
                                    about='same, the westbound car 6 s after Avalon'),
    # right turns into the lane a through car is heading for
    'v2v-from-north-right': _v2v(SOUTH_RIGHT, WESTBOUND_TO_OUTER, 'merge',
                                 about='Avalon comes from the north and turns right (west); a westbound car heads for the same lane'),
    'v2v-from-north-right-late': _v2v(SOUTH_RIGHT, WESTBOUND_TO_OUTER, 'merge', late=True,
                                      about='same, the westbound car 6 s after Avalon'),
    'v2v-from-west-right': _v2v(EAST_RIGHT, SOUTHBOUND, 'merge',
                                about='Avalon comes from the west and turns right (south); a southbound car heads for the same lane'),
    'v2v-from-west-right-late': _v2v(EAST_RIGHT, SOUTHBOUND, 'merge', late=True,
                                     about='same, the southbound car 6 s after Avalon'),
    'v2v-from-east-right': _v2v(WEST_RIGHT, NORTHBOUND, 'merge', any_kind=True,   # two right-turn lanelets: see case1-merge 'east'
                                about='Avalon comes from the east and turns right (north); a northbound car heads for the same lane'),
    'v2v-from-east-right-late': _v2v(WEST_RIGHT, NORTHBOUND, 'merge', late=True,
                                     about='same, the northbound car 6 s after Avalon'),
    # a car in the next lane, at the very same time
    'v2v-next-lane-right': _v2v(EAST_RIGHT, EASTBOUND, None, late=True, v2v={'other_delay_s': 0.0},
                                about='Avalon turns right from the curb lane while the car beside it (middle lane) goes straight: different lanes'),
    'v2v-next-lane-left': _v2v(WEST_LEFT, WESTBOUND_TO_INNER, None, late=True, v2v={'other_delay_s': 0.0}, left_turn=True,
                               about='Avalon turns left while the car beside it (curb lane) goes straight: different lanes'),
    'v2v-two-lane-exit': _v2v(EAST_LEFT, [5031, 38280, 38148], 'merge', **_LEFT,
                              about='Avalon turns left into the 2-lane north road; a northbound car goes straight into the OUTER lane. '
                                    'Avalon may end in either lane, so it warns'),
    # pedestrians on the other crosswalks
    'vru-north-crosswalk': _vru(WEST_RIGHT, {'y': MCITY_NORTH_CROSSWALK_Y},
                                about='Avalon comes from the east and turns right; a pedestrian crosses the north road'),
    'vru-north-crosswalk-late': _vru(WEST_RIGHT, {'y': MCITY_NORTH_CROSSWALK_Y}, late=True,
                                     about='same, the pedestrian 8 s after Avalon'),
    'vru-west-crosswalk': _vru(SOUTH_RIGHT, {'x': MCITY_WEST_CROSSWALK_X},
                               about='Avalon comes from the north and turns right; a pedestrian crosses the west road'),
    'vru-west-crosswalk-late': _vru(SOUTH_RIGHT, {'x': MCITY_WEST_CROSSWALK_X}, late=True,
                                    about='same, the pedestrian 8 s after Avalon'),
    'vru-south-crosswalk-from-west': _vru(EAST_RIGHT, {'y': MCITY_SOUTH_CROSSWALK_Y},
                                          about='Avalon comes from the west and turns right; a pedestrian crosses the south road'),
    'vru-east-crosswalk-left': _vru(SOUTH_LEFT, {'x': MCITY_EAST_CROSSWALK_X}, **_LEFT,
                                    about='Avalon comes from the north and turns left; a pedestrian crosses the east road'),
    'vru-west-crosswalk-left': _vru(NORTH_LEFT, {'x': MCITY_WEST_CROSSWALK_X}, **_LEFT,
                                    about='Avalon turns left from the south pocket; a pedestrian crosses the west road'),
    'vru-north-crosswalk-left': _vru(EAST_LEFT, {'y': MCITY_NORTH_CROSSWALK_Y}, **_LEFT,
                                     about='Avalon comes from the west and turns left; a pedestrian crosses the north road'),
}

# --------------------------------------------------------------------------- #
# Borderline cases: just inside and just outside each limit. Avalon drives
# through at a steady 6 m/s (no stop), so its predicted path matches where it
# really goes and the backend's numbers come out as built. --check prints the
# backend's own number; for each "just outside" case it also reruns with the
# limit 1 s higher to prove the paths WERE compared and the gap really is just over.
# --------------------------------------------------------------------------- #

STEADY = {'ego_speed': 6.0}
# the V2V limits in deploy.env (the backend reads the same file); the borderline
# vehicle cases are built EDGE_MARGIN_S inside and outside them
CROSS_LIMIT_S, MERGE_BRAKE = config.V2V_CROSS_GAP_S, config.V2V_MERGE_BRAKE_MS2
EDGE_MARGIN_S = 0.2


def _merge_edge_gap(other_first):
    """For the borderline merges (Avalon steady at 6 m/s, the through car at
    OTHER_SPEED): the time gap at the merge point where the braking the second
    one needs (vehicle_conflict._merge_braking) is exactly MERGE_BRAKE.
    room = leader speed x gap - half lengths; braking = closing^2 / (2 room)."""
    ego_v = STEADY['ego_speed']
    lead_v, follow_v = (OTHER_SPEED, ego_v) if other_first else (ego_v, OTHER_SPEED)
    closing = max(0.0, follow_v - lead_v)
    room = closing * closing / (2.0 * MERGE_BRAKE)
    return (room + EGO_SIZE[0] / 2 + OBJECT_SIZE[0] / 2) / lead_v


def _edge(ego, other, kind, side, about, other_first=False, **extra):
    limit = CROSS_LIMIT_S if kind == 'crossing' else round(_merge_edge_gap(other_first), 2)
    gap = round(limit + (-EDGE_MARGIN_S if side == 'inside' else EDGE_MARGIN_S), 2)
    about = about.format(gap=gap, limit=limit)
    s = {'mode': 'map', 'gps': True, 'expect_warning': gap < limit, 'about': about, 'seconds': 14.0,
         'v2v': dict(STEADY, ego=ego, other=other, kind=kind, gap_s=gap, other_first=other_first, other_from_lane=True)}
    if gap < limit:
        s['expect_kind'] = kind
    s.update(extra)
    return s


def _edge_vru(about, expect, vru, seconds=16.0, ego=None, steady=True, **extra):
    v = {'ego': ego or [5031, MCITY_RIGHT_TURN, 11611], 'vru': vru}
    if steady:
        v.update(STEADY)
    return dict({'mode': 'map', 'gps': True, 'expect_warning': expect, 'about': about, 'seconds': seconds, 'v2v': v}, **extra)


EDGE_SCENARIOS = {
    # merge braking (V2V_MERGE_BRAKE_MS2), as a time gap: Avalon's right turn from the south at a steady
    # 6 m/s, a through car from the west at 9 m/s. Through car behind: it has to brake harder than
    # the limit under about 1.0 s; ahead (Avalon comes in behind, slower): only when side by side, under 0.53 s
    'edge-merge-ahead-inside': _edge([5031, MCITY_RIGHT_TURN, 11611], EASTBOUND, 'merge', 'inside', other_first=True,
                                     about='merge: the through car gets to the merge point {gap} s AHEAD of Avalon (side by side under {limit} s)'),
    'edge-merge-ahead-outside': _edge([5031, MCITY_RIGHT_TURN, 11611], EASTBOUND, 'merge', 'outside', other_first=True,
                                      about='merge: {gap} s ahead (side by side under {limit} s)'),
    'edge-merge-behind-inside': _edge([5031, MCITY_RIGHT_TURN, 11611], EASTBOUND, 'merge', 'inside',
                                      about='merge: the through car gets there {gap} s BEHIND Avalon (it must brake hard under {limit} s)'),
    'edge-merge-behind-outside': _edge([5031, MCITY_RIGHT_TURN, 11611], EASTBOUND, 'merge', 'outside',
                                       about='merge: {gap} s behind (hard braking under {limit} s)'),
    # crossing gap (V2V_CROSS_GAP_S): Avalon's left turn from the east, an oncoming car from the west
    'edge-cross-after-inside': _edge(WEST_LEFT, EASTBOUND, 'crossing', 'inside', **_LEFT,
                                     about='crossing: the oncoming car arrives {gap} s after Avalon has cleared the point (limit {limit})'),
    'edge-cross-after-outside': _edge(WEST_LEFT, EASTBOUND, 'crossing', 'outside', left_turn=True,
                                      about='crossing: {gap} s after Avalon has cleared it (limit {limit})'),
    'edge-cross-before-inside': _edge(WEST_LEFT, EASTBOUND, 'crossing', 'inside', other_first=True, **_LEFT,
                                      about='crossing: the oncoming car clears the point {gap} s before Avalon gets there (limit {limit})'),
    'edge-cross-before-outside': _edge(WEST_LEFT, EASTBOUND, 'crossing', 'outside', other_first=True, left_turn=True,
                                       about='crossing: it clears the point {gap} s before Avalon gets there (limit {limit})',
                                       known_issue='no warning while the car approaches, but as it drives over the point '
                                                   'its arrival time is cut at 0, so the gap reads up to ~0.4 s less and a '
                                                   '"0.0 s" warning flashes after it has gone'),
    # pedestrian reach, 2 m edge to edge (spatial_threshold): Avalon's right turn from the south, a pedestrian on the east crosswalk
    'edge-vru-after-3.6': _edge_vru('pedestrian reaches Avalon\'s path 3.6 s after Avalon: still predicted within 2 m', True,
                                    {'x': MCITY_EAST_CROSSWALK_X, 'delay_s': 3.6}, expect_distance_m=(1.0, 2.0)),
    'edge-vru-after-4.1': _edge_vru('pedestrian 4.1 s after Avalon: over 2 m away when Avalon passes', False,
                                    {'x': MCITY_EAST_CROSSWALK_X, 'delay_s': 4.1}),
    'edge-vru-before-3.6': _edge_vru('pedestrian crosses Avalon\'s path 3.6 s before Avalon gets there: still within 2 m', True,
                                     {'x': MCITY_EAST_CROSSWALK_X, 'delay_s': -3.6}, expect_distance_m=(1.0, 2.0)),
    'edge-vru-before-4.1': _edge_vru('pedestrian 4.1 s before Avalon: over 2 m away', False,
                                     {'x': MCITY_EAST_CROSSWALK_X, 'delay_s': -4.1}),
    # stopped, under 1.0 m/s (stopped_speed): field case 2 without the van, the pedestrian walking slowly
    'edge-vru-walk-1.1': _edge_vru('a pedestrian walks across at 1.1 m/s, just over "stopped" (1.0)', True,
                                   {'y': MCITY_SOUTH_CROSSWALK_Y, 'delay_s': 0.0, 'speed': 1.1}, seconds=14.0, steady=False),
    'edge-vru-walk-0.8': _edge_vru('a pedestrian creeps across at 0.8 m/s: counts as standing, never checked', False,
                                   {'y': MCITY_SOUTH_CROSSWALK_Y, 'delay_s': 0.0, 'speed': 0.8}, seconds=14.0, steady=False),
    # blocking: a car stopped on Avalon's turn within 2.4 m (half widths + 0.5 m) of its path hides the pedestrian from the check
    'edge-block-2.0': _edge_vru('a car waits 2.0 m to the side of Avalon\'s turn, between it and a pedestrian: in the way (2.4 m band)', False,
                                {'x': MCITY_EAST_CROSSWALK_X, 'delay_s': 0.0}, seconds=4.0, steady=False),
    'edge-block-2.6': _edge_vru('the same car 2.6 m to the side: not in the way, so it warns', True,
                                {'x': MCITY_EAST_CROSSWALK_X, 'delay_s': 0.0}, seconds=4.0, steady=False),
}
EDGE_SCENARIOS['edge-block-2.0']['v2v']['queued'] = (8.0, 2.0)
EDGE_SCENARIOS['edge-block-2.6']['v2v']['queued'] = (8.0, 2.6)
SCENARIOS.update(LOCATION_SCENARIOS)
SCENARIOS.update(EDGE_SCENARIOS)


# --------------------------------------------------------------------------- #
# The supervisor's four field cases from all four approaches of Main & State,
# each with the van where it waits in the field case, and each with a pair of
# CLOSE cases on either side of where the backend's decision flips:
#   caseN-<what>-from-<approach>               the plain case                    -> warning
#   caseN-<what>-from-<approach>-just-warns    CLOSE_DELTA_S on the warning side -> warning
#   caseN-<what>-from-<approach>-just-misses   CLOSE_DELTA_S on the safe side    -> none
# Avalon waits at the stop line 2 s and pulls away, as in the field. What moves:
#   vehicles     the true gap: how far apart (s) the two really are at the meeting
#                point, Avalon first (merge gap / crossing gap, vehicle_conflict.py)
#   pedestrians  how many seconds after Avalon the pedestrian reaches Avalon's path
# The flip points are found by sweeping the backend (test_collision.py --calibrate)
# and stored in close_cases.json with the V2V limits they were found with: with
# other limits in deploy.env the vehicle close cases are skipped until you recalibrate.
# --------------------------------------------------------------------------- #

CLOSE_DELTA_S = 0.1
CLOSE_FILE = Path(__file__).with_name('close_cases.json')
_SOUTH_CW, _NORTH_CW = MCITY_SOUTH_CROSSWALK_Y, MCITY_NORTH_CROSSWALK_Y
_EAST_CW, _WEST_CW = MCITY_EAST_CROSSWALK_X, MCITY_WEST_CROSSWALK_X

# what each case is, and per approach (where Avalon comes FROM): its route, the
# other car's or the pedestrian's, and where the van waits (lane, fraction along it)
FIELD_FAMILIES = {
    'case1-merge': {
        'about': 'Avalon waits beside the van and turns right; a through car heads for the same lane',
        'kind': 'merge', 'left_turn': False,
        'from': {
            'south': dict(ego=[5031, MCITY_RIGHT_TURN, 11611], other=EASTBOUND, van=(4998, 0.93)),
            'north': dict(ego=SOUTH_RIGHT, other=WESTBOUND_TO_OUTER, van=(8374, 0.93)),
            'west': dict(ego=EAST_RIGHT, other=SOUTHBOUND, van=(11735, 0.93)),
            # the right turn from the east has two lanelets (38421 / 31185, into either north lane) starting at
            # the same point; if the matcher picks the other one, the path's straight tail crosses the northbound car's
            'east': dict(ego=WEST_RIGHT, other=NORTHBOUND, van=(1254, 0.93), two_exits=True),
        }},
    'case2-vru-right': {
        'about': 'Avalon waits beside the van and turns right; a pedestrian crosses in front, coming from behind the van',
        'kind': 'pedestrian', 'left_turn': False,
        'from': {
            'south': dict(ego=[5031, MCITY_RIGHT_TURN, 11611], van=(4998, 0.93), vru={'y': _SOUTH_CW, 'dir': 1}),
            'north': dict(ego=SOUTH_RIGHT, van=(8374, 0.93), vru={'y': _NORTH_CW, 'dir': -1}),
            'west': dict(ego=EAST_RIGHT, van=(11735, 0.93), vru={'x': _WEST_CW, 'dir': -1}),
            'east': dict(ego=WEST_RIGHT, van=(1254, 0.93), vru={'x': _EAST_CW, 'dir': 1}),
        }},
    'case3-left-cross': {
        'about': 'Avalon turns left past the van waiting opposite; an oncoming through car crosses its turn',
        'kind': 'crossing', 'left_turn': True,
        'from': {
            # only the field approach (from the east) has an oncoming lane that is
            # straight only. From the other three, the oncoming car's lane is straight
            # OR right, so the backend also checks it turning right into the road Avalon
            # turns into (and from the south and west Avalon may end in either of two
            # lanes): it warns about those possible paths too, as a merge or a crossing
            # further down the road, so it flips well past the 1 s crossing limit.
            'east': dict(ego=WEST_LEFT, other=EASTBOUND, van=(30021, OPPOSITE_VAN_F)),
            'north': dict(ego=SOUTH_LEFT, other=NORTHBOUND, van=(30547, OPPOSITE_VAN_F), may_turn_right=True),
            'south': dict(ego=NORTH_LEFT, other=SOUTHBOUND, van=(31096, OPPOSITE_VAN_F), may_turn_right=True),
            'west': dict(ego=EAST_LEFT, other=WESTBOUND_TO_INNER, van=(30914, OPPOSITE_VAN_F), may_turn_right=True),
        }},
    'case4-vru-left': {
        'about': 'Avalon turns left past the van waiting opposite; a pedestrian crosses the road it turns into',
        'kind': 'pedestrian', 'left_turn': True,
        'from': {
            'east': dict(ego=WEST_LEFT, van=(30021, OPPOSITE_VAN_F), vru={'y': _SOUTH_CW, 'dir': 1}),
            'north': dict(ego=SOUTH_LEFT, van=(30547, OPPOSITE_VAN_F), vru={'x': _EAST_CW, 'dir': 1}),
            'south': dict(ego=NORTH_LEFT, van=(31096, OPPOSITE_VAN_F), vru={'x': _WEST_CW, 'dir': 1}),
            'west': dict(ego=EAST_LEFT, van=(30914, OPPOSITE_VAN_F), vru={'y': _NORTH_CW, 'dir': 1}),
        }},
}


def field_scenario(family, approach, value=None):
    """One field-case scenario. value None: the plain case (they meet at the same
    time); else the true gap (vehicles) or the pedestrian's delay after Avalon."""
    fam = FIELD_FAMILIES[family]
    spec = fam['from'][approach]
    kind = spec.get('kind', fam['kind'])
    v = {'ego': spec['ego'], 'van': spec['van']}
    if fam['kind'] == 'pedestrian':
        v['vru'] = dict(spec['vru'], delay_s=0.0 if value is None else value)
    elif value is None:
        v.update(other=spec['other'], other_delay_s=0.0)
    else:
        # it drives in from upstream, as a real car would be seen coming (not popping up at the lane start)
        v.update(other=spec['other'], kind=kind, gap_s=value)
    scenario = {'mode': 'map', 'gps': True, 'expect_warning': True, 'seconds': 16.0, 'v2v': v,
                'family': family, 'approach': approach}
    if fam['left_turn']:
        scenario.update(left_turn=True, expect_turn='left')
    if kind != 'pedestrian':
        scenario['expect_kind'] = kind
    if spec.get('may_turn_right') or spec.get('two_exits'):
        scenario['any_kind'] = True   # merge or crossing, depending on which possible path is closest
    return scenario


def _load_close_points():
    try:
        return json.loads(CLOSE_FILE.read_text())
    except (OSError, ValueError):
        return {}


# the approach each case is driven from in the field, and its existing scenarios
FIELD_APPROACH = {'case1-merge': 'south', 'case2-vru-right': 'south', 'case3-left-cross': 'east', 'case4-vru-left': 'east'}
FIELD_NAMES = {'case1': 'v2v-merge', 'case2': 'van-vru-right', 'case3': 'v2v-left-cross', 'case4': 'van-vru-left'}


def _close_scenarios():
    """caseN / caseN-late (the field cases under short names), caseN-just-warns /
    caseN-just-misses (on the field approach) and caseN-from-<other approach>."""
    stored = _load_close_points()
    limits_now = {'cross': CROSS_LIMIT_S, 'merge_brake': MERGE_BRAKE}
    out = {}
    for family, fam in FIELD_FAMILIES.items():
        short = family.split('-')[0]
        field_name = FIELD_NAMES[short]
        out[short] = dict(SCENARIOS[field_name], alias_of=field_name)
        out[f'{short}-late'] = dict(SCENARIOS[f'{field_name}-late'], alias_of=f'{field_name}-late')
        vehicle = fam['kind'] != 'pedestrian'
        approach = FIELD_APPROACH[family]
        flip = stored.get('flips', {}).get(f'{family}-from-{approach}')
        skip = None
        if flip is None:
            skip = 'no flip point in close_cases.json: run test_collision.py --calibrate'
        elif vehicle and stored.get('limits') != limits_now:
            skip = (f'close_cases.json was calibrated with V2V limits {stored.get("limits")}, deploy.env has '
                    f'{limits_now}: run test_collision.py --calibrate')
        for side, sign in (('just-warns', -1), ('just-misses', 1)):
            value = None if flip is None else round(flip + sign * CLOSE_DELTA_S, 2)
            scn = field_scenario(family, approach, value if value is not None else 0.0)
            scn['expect_warning'] = sign < 0
            if sign > 0:
                scn.pop('expect_kind', None)
            scn['close'] = {'flip': flip, 'value': value, 'vehicle': vehicle}
            if vehicle:
                scn['any_kind'] = True   # the other car may still be in lanes that turn: merge or crossing
            if skip:
                scn['skip'] = skip
            if value is None:
                detail = '(not calibrated)'
            elif vehicle:
                detail = f'the other car really {value:.2f} s behind Avalon (the warning flips at {flip:.2f})'
            else:
                detail = f'the pedestrian reaches the path {value:.2f} s after Avalon (the warning flips at {flip:.2f})'
            out[f'{short}-{side}'] = dict(scn, about=f'{fam["about"]}; {detail}')
        for other in fam['from']:
            if other == approach:
                continue
            note = ' (its lane may also turn right into Avalon\'s road)' if fam['from'][other].get('may_turn_right') else ''
            out[f'{short}-from-{other}'] = dict(field_scenario(family, other),
                                                about=f'from the {other}: {fam["about"]}{note}, at the same moment')
    return out


SCENARIOS.update(_close_scenarios())


def build_messages(scenario):
    if 'v2v' in scenario:
        return v2v_messages(scenario)
    if 'mcity' in scenario:
        return mcity_messages(scenario)
    return right_turn_messages(scenario) if scenario['mode'] == 'map' else straight_messages(scenario)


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


def send(name, verbose=2):
    """Play a scenario into the running UI. verbose 0: PASS/FAIL only; 1: what it is,
    what to expect, what the UI raised; 2: + a line per second; 3: + every frame, with
    (for vehicles) the backend's gap each frame, worked out here with the limits raised."""
    scenario = SCENARIOS[name]
    if 'skip' in scenario:
        print(f'SKIP  {name}: {scenario["skip"]}')
        return None
    say = print if verbose >= 1 else (lambda *a, **k: None)
    needed, have = prediction_for(scenario), config.COLLISION_PREDICTION
    # both_turns also covers right turns, except for a case that is about left turns being off
    if not (have == needed or (needed == 'right_turn' and have == 'both_turns' and 'left_turn' not in scenario)):
        print(f'Note: this scenario needs the backend started with COLLISION_PREDICTION={needed}; '
              f'deploy.env says {have}.\n')
    if 'scope' in scenario and scenario['scope'] != config.COLLISION_SCOPE:
        print(f'Note: this scenario needs the backend started with COLLISION_SCOPE={scenario["scope"]}; '
              f'deploy.env says {config.COLLISION_SCOPE}.\n')
    messages = build_messages(scenario)
    estimates = {}
    if verbose >= 3 and 'other' in scenario.get('v2v', {}):
        config.COLLISION_SCOPE = 'ego'
        config.COLLISION_PREDICTION = needed if have not in config.MAP_MODES else have
        estimates = {round(t, 1): [c for c in cs if c.get('kind') == 'vehicle']
                     for t, cs in _raised_limits_trace(scenario, messages)}
    client, received = listen_to_backend()

    say(f'Scenario "{name}": {scenario["about"]}')
    say(f'Expect: {"a collision warning in the UI" if scenario["expect_warning"] else "no warning"}' + ('\n' if verbose >= 2 else ''))
    to_other = 'v2v' in scenario and 'other' in scenario['v2v'] and 'vru' not in scenario['v2v']
    if verbose >= 2:
        print(f'{"time":>6}  {"car to other car" if to_other else "car to pedestrian":>17}  {"what the UI shows":<56}'
              + (f'backend\'s numbers (limits opened up; * = would warn: crossing gap {CROSS_LIMIT_S} s, merge braking {MERGE_BRAKE} m/s2)'
                 if estimates else ''))

    start = time.time()
    shown = 0
    for t, hex_sdsm, fix, distance in messages:
        time.sleep(max(0.0, start + t - time.time()))
        if fix is not None:
            common.send_ego(fix['lat'], fix['lon'])
        common.send_hex(hex_sdsm, 'SDSM', common.SDSM_TARGET, quiet=True)
        every_second = round(t * RATE_HZ) % RATE_HZ == 0
        if verbose >= 3 or (verbose == 2 and every_second):
            new = received['warnings'][shown:]
            shown = len(received['warnings'])
            ui = f'WARNING: {new[-1][1]["headline"]}' if new else '-'
            dist = f'{distance:15.1f} m' if math.isfinite(distance) else f'{"not in view":>17}'
            line = f'{t:5.1f}s  {dist}  {ui:<56}'
            est = estimates.get(round(t, 1))
            if est:
                c = min(est, key=_margin)
                line += f'{c["conflict"]} in {c["time_to_conflict"]:.1f} s, {_numbers(c)}' + (' *' if _margin(c) <= 0 else '')
            print(line.rstrip())
    time.sleep(1.0)  # let the last warnings arrive
    client.disconnect()

    expect_type = scenario.get('expect_type', 'CONFLICT')
    warned = bool(received['warnings'])
    say()
    if warned:
        first_t = received['warnings'][0][0] - start
        first = received['warnings'][0][1]
        say(f'UI raised a {first["type"]} warning, first at t={first_t:.1f}s: "{first["text"]}"')
        if first.get('events'):
            say('  card says: ' + ' | '.join(first['events']))
        if first['type'] != expect_type:
            print(f'FAIL: expected a {expect_type} warning' + (f'  ({name})' if verbose == 0 else ''))
            return False
    elif received['sdsm'] == 0:
        print('The backend received none of the SDSM. Check that the UDP ports match deploy.env.')
    else:
        say('UI raised no collision warning.')
        if scenario['expect_warning']:
            say(f'If you expected one, check the backend started with COLLISION_PREDICTION={prediction_for(scenario)}\n'
                f'and printed the matching "[collision] ..." line at startup.')
    ok = warned == scenario['expect_warning']
    print(f'{"PASS" if ok else "FAIL"}: expected {"a warning" if scenario["expect_warning"] else "no warning"}'
          + (f'  ({name})' if verbose == 0 else ''))
    return ok


# --------------------------------------------------------------------------- #
# --check: no UI, run the backend's code directly
# --------------------------------------------------------------------------- #

def prediction_for(scenario):
    """The COLLISION_PREDICTION a scenario is built for."""
    if scenario['mode'] == 'straight_line':
        return 'straight_line'
    return 'both_turns' if scenario.get('left_turn') else 'right_turn'


def make_detector(mode):
    if mode == 'map':
        config.COLLISION_LOCATION = 'auto'  # find the intersection from GPS, as in the car
        from collision.turn_conflict import TurnConflictDetector
        with contextlib.redirect_stdout(io.StringIO()):
            return TurnConflictDetector(source=SENSOR)
    from collision.conflict import ConflictDetector
    return ConflictDetector()


def _trace(scenario, messages, stop_at_first=False):
    """Run the messages through a fresh detector: [(t, warnings that frame), ...]."""
    start = START.timestamp()
    detector = make_detector(scenario['mode'])
    frames = []
    for t, hex_sdsm, fix, _ in messages:
        now = start + t
        if fix is not None:
            detector.update_ego(fix, now=now)
        with contextlib.redirect_stdout(io.StringIO()):  # the SDSM formatter prints every frame
            _, frame = decode_message(hex_sdsm.encode('ascii'))
            if scenario['mode'] == 'map':
                conflicts, _ = detector.process(hex_sdsm, frame, received_at=now)
            else:
                conflicts = detector.process_sdsm(frame, now=now)
        frames.append((t, conflicts))
        if conflicts and stop_at_first:
            break
    return frames


def _first_warning(scenario, messages):
    """(t, conflict dict) of the first warning, or None."""
    return next(((t, cs[0]) for t, cs in _trace(scenario, messages, stop_at_first=True) if cs), None)


def _raised_limits_trace(scenario, messages):
    """The vehicle check's numbers every frame, with the V2V limits opened up
    (any crossing gap, any merge braking) so it is always reported."""
    saved = config.V2V_CROSS_GAP_S, config.V2V_MERGE_BRAKE_MS2
    config.V2V_CROSS_GAP_S, config.V2V_MERGE_BRAKE_MS2 = 99.0, -1.0
    try:
        return _trace(scenario, messages)
    finally:
        config.V2V_CROSS_GAP_S, config.V2V_MERGE_BRAKE_MS2 = saved


def _describe(c):
    if c is None:
        return '-'
    if c.get('kind') == 'vehicle':
        return f'{c["conflict"]}: in {c["time_to_conflict"]:.1f} s, {_numbers(c)}'
    return f'pedestrian: in {c["time_to_conflict"]:.1f} s, within {c["min_distance"]:.1f} m'


def _print_table(scenario, messages, frames, every_frame):
    """Verbose output: what happens over time and what the backend makes of it."""
    vehicle = scenario.get('expect_kind') is not None or 'other' in scenario.get('v2v', {})
    raised = {}
    if every_frame and 'other' in scenario.get('v2v', {}):
        raised = {round(t, 1): cs for t, cs in _raised_limits_trace(scenario, messages)}
    real = {round(t, 1): cs for t, cs in frames}
    head = 'car to other car' if vehicle and 'vru' not in scenario.get('v2v', {}) else 'car to pedestrian'
    print(f'      {"time":>6}  {head:>17}  warning sent to the UI' +
          (f'{"":<26}backend\'s numbers every frame (limits opened up; * = would warn: '
           f'crossing gap {CROSS_LIMIT_S} s, merge braking {MERGE_BRAKE} m/s2)' if raised else ''))
    for t, _, _, distance in messages:
        key = round(t, 1)
        if not every_frame and round(t * RATE_HZ) % RATE_HZ:
            continue
        warning = _describe(real[key][0]) if real.get(key) else '-'
        shown = f'{distance:15.1f} m' if math.isfinite(distance) else f'{"not in view":>17}'
        line = f'      {t:5.1f}s  {shown}  {warning:<48}'
        if raised:
            est = [c for c in raised.get(key, []) if c.get('kind') == 'vehicle']
            if est:
                c = min(est, key=_margin)
                line += f'{c["conflict"]} in {c["time_to_conflict"]:.1f} s, {_numbers(c)}' + (' *' if _margin(c) <= 0 else '')
        print(line.rstrip())


def _label(c):
    details = ([f'vehicle {c["conflict"]}'] if c.get('kind') == 'vehicle' else []) + (['left turn'] if c.get('turn') == 'left' else [])
    return ('CONFLICT' if c.get('involves_you', True) else 'NEARBY') + (f' ({", ".join(details)})' if details else '')


GAP_TOLERANCE_S = 0.2   # borderline cases: the backend's gap must come out this close to the designed one


def check(name, verbose=1):
    """verbose 0: one word per case; 1: what happened; 2: + a line per second; 3: + every frame."""
    scenario = SCENARIOS[name]
    if 'skip' in scenario:
        print(f'SKIP  {name:<24} {scenario["skip"]}')
        return None
    config.COLLISION_SCOPE = scenario.get('scope', 'ego')  # read by the detector on every frame
    config.COLLISION_PREDICTION = prediction_for(scenario)  # read when the intersection is loaded
    config.COLLISION_V2V = True
    config.V2V_CROSS_GAP_S, config.V2V_MERGE_BRAKE_MS2 = CROSS_LIMIT_S, MERGE_BRAKE  # what the borderline cases are built around
    try:
        messages = build_messages(scenario)
        found = _first_warning(scenario, messages)
    except ImportError as e:
        print(f'SKIP  {name:<24} needs lanelet2 ({e})')
        return None
    designed = None if 'close' in scenario else scenario.get('v2v', {}).get('_designed')
    first = None if found is None else (found[0], found[1]['time_to_conflict'], _label(found[1]), found[1].get('gap_s'), found[1])
    ok = (first is not None) == scenario['expect_warning']
    details = ([f'vehicle {scenario["expect_kind"]}'] if 'expect_kind' in scenario else []) + \
              (['left turn'] if scenario.get('expect_turn') == 'left' else [])
    expected_kind = scenario.get('expect_type', 'CONFLICT') + (f' ({", ".join(details)})' if details else '')
    notes = []
    if scenario.get('any_kind'):
        expected_kind = expected_kind.replace('vehicle merge', 'vehicle ?').replace('vehicle crossing', 'vehicle ?')
    shown_kind = None if first is None else first[2]
    if shown_kind and scenario.get('any_kind'):
        shown_kind = shown_kind.replace('vehicle merge', 'vehicle ?').replace('vehicle crossing', 'vehicle ?')
    if first is not None and scenario['expect_warning'] and shown_kind != expected_kind:
        ok = False
        notes.append(f'expected {expected_kind}')
    # field-test cases: the warning has to come in time, not at the last moment
    if first is not None and 'warn_by_s' in scenario and first[0] > scenario['warn_by_s']:
        ok = False
        notes.append(f'too late, expected by t={scenario["warn_by_s"]:.1f}s')
    got = f'{first[2]} warning at t={first[0]:.1f}s ({first[1]:.1f} s before the collision)' if first else 'no warning'
    distance = found[1].get('min_distance') if found is not None and found[1].get('kind') != 'vehicle' else None
    if distance is not None:
        got += f', predicted to pass within {distance:.1f} m'
        lo_hi = scenario.get('expect_distance_m')
        if lo_hi and not lo_hi[0] <= distance <= lo_hi[1]:
            ok = False
            notes.append(f'expected {lo_hi[0]}-{lo_hi[1]} m: not the borderline it was built to be')
    if designed is not None:
        if first is not None:
            # borderline warning: the backend's gap has to be the designed one
            got += f', gap {first[3]:.2f} s (built as {designed:.2f})'
            if abs(first[3] - designed) > GAP_TOLERANCE_S:
                ok = False
                notes.append('gap off by more than 0.2 s')
        elif ok:
            # borderline miss: prove it was missed because it is just past the limit,
            # not because the paths were never compared: same drive, limit opened up
            # (crossing gap 1 s higher; merge: any braking warns)
            crossing = scenario['v2v']['kind'] == 'crossing'
            limit, opened = ('V2V_CROSS_GAP_S', config.V2V_CROSS_GAP_S + 1.0) if crossing else ('V2V_MERGE_BRAKE_MS2', -1.0)
            saved = getattr(config, limit)
            setattr(config, limit, opened)
            control = _first_warning(scenario, messages)
            setattr(config, limit, saved)
            if control is None or abs(control[1].get('gap_s', 99) - designed) > GAP_TOLERANCE_S:
                ok = False
                notes.append(f'with {limit} opened up it should warn with gap {designed:.2f}, '
                             f'got {"no warning" if control is None else "gap %.2f" % control[1]["gap_s"]}')
            else:
                got += (f'; the backend\'s gap is {control[1]["gap_s"]:.2f} s (built as {designed:.2f})'
                        + (', just over the limit' if crossing else f', {_numbers(control[1])}: under the limit'))
    if 'close' in scenario:
        got += _close_report(scenario, messages, first)
    if notes:
        got += ' - ' + '; '.join(notes)
    if 'known_issue' in scenario:
        if not ok:
            # a known weakness of the algorithm, written down in the scenario: reported, not failed
            print(f'KNOWN {name:<24} {scenario["about"]}: {got}\n      known issue: {scenario["known_issue"]}')
            return 'known'
        got += ' (the known issue no longer happens: remove known_issue)'
    if verbose == 0:
        print(f'{"PASS" if ok else "FAIL"}  {name}')
    else:
        print(f'{"PASS" if ok else "FAIL"}  {name:<24} {scenario["about"]}: {got}')
    if verbose >= 2:
        _print_table(scenario, messages, _trace(scenario, messages), every_frame=verbose >= 3)
    return ok


def _close_report(scenario, messages, first):
    """For a close case: how close the backend's numbers came to its limit."""
    close = scenario['close']
    if not close['vehicle']:
        moving = [d for t, _, _, d in messages if t > EGO_WAIT_S]
        return f'; they really get {min(moving):.1f} m apart (centre to centre)'
    really = _really(scenario)
    if first is not None:
        return f', backend {_numbers(first[4])}' + really
    per_frame = []   # each frame's estimate closest to its own limit
    for _, cs in _raised_limits_trace(scenario, messages):
        est = [c for c in cs if c.get('kind') == 'vehicle']
        if est:
            per_frame.append(min(est, key=_margin))
    if not per_frame:
        return ('; the backend never compared the two: vehicle checks only run while Avalon is turning, '
                'and the other car was not close enough before Avalon finished the turn')
    closest = min(per_frame, key=_margin)
    under = sum(_margin(c) <= 0 for c in per_frame)
    limit = f'limit {CROSS_LIMIT_S} s' if closest['conflict'] == 'crossing' else f'limit {MERGE_BRAKE} m/s2'
    return (f'; closest the backend got: {closest["conflict"]} {_numbers(closest)} ({limit})'
            + (f', over its limit in {under} separate frame(s), never 2 in a row (a warning needs 2)' if under else '')
            + really)


def _really(scenario):
    """For a merge: what really happened when the second car reached the merge point."""
    r = scenario.get('v2v', {}).get('_real')
    if not r:
        return ''
    if math.isinf(r['brake']):
        return f'. REALLY: side by side at the merge ({r["behind"]} has no room behind the other)'
    return (f'. REALLY: as {r["behind"]} gets to the merge point it is {r["room"]:.1f} m behind, closing at '
            f'{r["closing"]:.1f} m/s: it needs {r["brake"]:.1f} m/s2 of braking (limit {MERGE_BRAKE})')


def _brake(c):
    """Merge: braking the one coming in second needs (inf when side by side)."""
    return math.inf if c.get('side_by_side') else (c.get('brake_ms2') or 0.0)


def _margin(c):
    """How far a vehicle conflict is from its limit: <= 0 means it warns.
    Crossing: gap - V2V_CROSS_GAP_S (s); merge: V2V_MERGE_BRAKE_MS2 - braking needed (m/s2)."""
    return c['gap_s'] - CROSS_LIMIT_S if c['conflict'] == 'crossing' else MERGE_BRAKE - _brake(c)


def _numbers(c):
    """The number that decides, in words: crossing gap, or merge braking."""
    if c['conflict'] == 'crossing':
        return f'gap {c["gap_s"]:.2f} s'
    if c.get('side_by_side'):
        return f'side by side ({c["gap_s"]:.2f} s apart)'
    return f'brake {_brake(c):.1f} m/s2 ({c["gap_s"]:.2f} s apart)'


def calibrate(families=None):
    """Find where each field case's decision flips (true gap or pedestrian delay)
    and write close_cases.json."""
    def warns(family, approach, value):
        scn = field_scenario(family, approach, value)
        config.COLLISION_SCOPE = 'ego'
        config.COLLISION_PREDICTION = prediction_for(scn)
        config.COLLISION_V2V = True
        config.V2V_CROSS_GAP_S, config.V2V_MERGE_BRAKE_MS2 = CROSS_LIMIT_S, MERGE_BRAKE
        return _first_warning(scn, build_messages(scn)) is not None

    stored = _load_close_points()
    flips = {k: v for k, v in stored.get('flips', {}).items() if any(k == f'{f}-from-{a}' for f, a in FIELD_APPROACH.items())} \
        if stored.get('limits') == {'cross': CROSS_LIMIT_S, 'merge_brake': MERGE_BRAKE} else {}
    for family, fam in FIELD_FAMILIES.items():
        if families and not any(family.startswith(f) for f in families):
            continue
        # vehicles: past ~6 s the other car's run-up gets so long that its test route
        # winds back through the intersection, so the sweep stops there
        step, top = (0.25, 6.0) if fam['kind'] != 'pedestrian' else (0.5, 12.0)
        for approach in [FIELD_APPROACH[family]]:
            name = f'{family}-from-{approach}'
            # coarse sweep up from 0 to the first value that no longer warns
            values = [round(i * step, 2) for i in range(int(top / step) + 1)]
            results = [(v, warns(family, approach, v)) for v in values]
            first_miss = next((v for v, w in results if not w), None)
            if first_miss is None or first_miss == 0.0:
                print(f'{name:<28} no flip between 0 and {top} s: {"always warns" if first_miss is None else "never warns"}')
                continue
            lo, hi = round(first_miss - step, 2), first_miss
            while hi - lo > 0.02:   # bisect to 0.02 s
                mid = round((lo + hi) / 2, 3)
                lo, hi = (mid, hi) if warns(family, approach, mid) else (lo, mid)
            flip = round((lo + hi) / 2, 2)
            mixed = any(w for v, w in results if v > hi)
            ok_pair = warns(family, approach, round(flip - CLOSE_DELTA_S, 2)) and not warns(family, approach, round(flip + CLOSE_DELTA_S, 2))
            flips[name] = flip
            print(f'{name:<28} flips at {flip:.2f} s' + ('' if ok_pair else '  (the pair around it does not split cleanly)')
                  + ('  (warns again further out: not a clean edge)' if mixed else ''))
    CLOSE_FILE.write_text(json.dumps({'limits': {'cross': CROSS_LIMIT_S, 'merge_brake': MERGE_BRAKE}, 'delta_s': CLOSE_DELTA_S,
                                      'flips': dict(sorted(flips.items()))}, indent=2) + '\n')
    print(f'wrote {CLOSE_FILE}')


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('scenario', nargs='?', choices=list(SCENARIOS))
    p.add_argument('--check', action='store_true', help='no UI: run every scenario (or just the one named) through the backend code')
    p.add_argument('--only', metavar='PREFIX', help='with --check: only scenarios whose name starts with this, e.g. edge- or vru-')
    p.add_argument('-v', '--verbose', type=int, choices=range(4),
                   help='0 = PASS/FAIL only, 1 = what happened (default with --check), 2 = + a line per second '
                        '(default when sending to the UI), 3 = + every frame')
    p.add_argument('--list', action='store_true', help='print every scenario name')
    p.add_argument('--calibrate', nargs='*', metavar='FAMILY',
                   help='find the close cases\' flip points (all, or e.g. case1 case3) and write close_cases.json')
    args = p.parse_args()
    if args.list:
        print('\n'.join(SCENARIOS))
        return
    if args.calibrate is not None:
        calibrate(args.calibrate)
        return
    if args.check:
        if args.scenario:
            names = [args.scenario]
        else:
            names = [n for n in SCENARIOS if (args.only is None or n.startswith(args.only)) and 'alias_of' not in SCENARIOS[n]]
        outcome = [check(name, 1 if args.verbose is None else args.verbose) for name in names]
        results = [r for r in outcome if r in (True, False)]
        known = outcome.count('known')
        if len(names) > 1:
            skipped = outcome.count(None)
            print(f'\n{sum(results)} of {len(results)} passed' + (f', {known} known issue(s) (KNOWN above)' if known else '')
                  + (f', {skipped} skipped' if skipped else ''))
        sys.exit(0 if all(results) else 1)
    result = send(args.scenario or 'collision', 2 if args.verbose is None else args.verbose)
    sys.exit(0 if result is not False else 1)


if __name__ == '__main__':
    main()
