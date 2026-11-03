from pyv2xlib.SDSMEncoder import sdsm_encoder
from geopy import distance as geodistance
from datetime import datetime
from zoneinfo import ZoneInfo
import time
import math
import numpy as np
import socket
import argparse

NAN = 10000000000


class SDSMRoadUser:
    """One detected object entry for encode_sdsm().

    category values (see OBJ_CLASS_MAPPING):
        -1=unknown, 0=car, 1=truck, 2=bus, 3=trailer,
        4=motorbike/cycler, 5=pedestrian, 6=van, 7=pickup, 8/9=vehicle
    """

    def __init__(
        self,
        traj_id: int,
        x: float,                           # latitude  (degrees)
        y: float,                           # longitude (degrees)
        category: int = -1,
        confidence: float = 1.0,            # 0.0–1.0
        speed: float = None,                # m/s
        heading: float = None,              # degrees 0–360
        heading_confidence: float = None,   # degrees
        yaw_rate: float = None,             # rad/s
        conf_int_2sigma: float = None,      # position uncertainty (m)
        conf_int_vel_2sigma: float = None,  # speed uncertainty (m/s)
    ):
        self.traj_id = traj_id
        self.x = x
        self.y = y
        self.category = category
        self.confidence = confidence
        self.speed = speed
        self.heading = heading
        self.heading_confidence = heading_confidence
        self.yaw_rate = yaw_rate
        self.conf_int_2sigma = conf_int_2sigma
        self.conf_int_vel_2sigma = conf_int_vel_2sigma

    def __repr__(self):
        return (
            f"SDSMRoadUser(id={self.traj_id}, cat={self.category}, "
            f"x={self.x}, y={self.y}, speed={self.speed}, heading={self.heading})"
        )


class RoadUserListData:
    """Container passed to encode_road_user_list_to_sdsm()."""

    def __init__(self, road_user_list: list, capture_timestamp: float = None):
        self.road_user_list = road_user_list
        self.capture_timestamp = capture_timestamp


OBJ_CLASS_MAPPING = {
    -1: 'unknown',
    0: 'vehicle',
    1: 'vehicle',
    2: 'vehicle',
    3: 'vehicle',
    4: 'VRU',
    5: 'VRU',
    6: 'vehicle',
    7: 'vehicle',
    8: 'vehicle',
    9: 'vehicle',
}


def connect_to_rsu(host='35.0.1.77', port=1516):
    """Create a UDP socket connected to an RSU.

    Connecting a UDP socket fixes the default peer so payloads can be sent
    with sock.send(payload) instead of repeating (host, port) on every call.
    The address family (IPv4/IPv6) is detected automatically from host.
    Returns the connected socket; the caller is responsible for closing it.
    """
    family, _, _, _, sockaddr = socket.getaddrinfo(
        host, port, proto=socket.IPPROTO_UDP)[0]
    sock = socket.socket(family, socket.SOCK_DGRAM)
    sock.connect(sockaddr)
    print(f"[sdsm] connected to RSU {host}:{port}")
    return sock


def dydx_distance(lat1, lon1, lat2, lon2):
    dx = geodistance.geodesic([lat2, lon1], [lat1, lon1]).m * np.sign(lat2 - lat1)
    dy = geodistance.geodesic([lat2, lon2], [lat2, lon1]).m * np.sign(lon2 - lon1)
    return dx, dy


def get_offsetx(v, center):
    return dydx_distance(center[0], center[1], v.x, v.y)[0]  # north - same as the field sender, see alert_formatter._sdsm_objects


def get_offsety(v, center):
    return dydx_distance(center[0], center[1], v.x, v.y)[1]  # east


def get_posConfidence(v, raw=False):
    if v.conf_int_2sigma is None or v.conf_int_2sigma < 0:
        return 0
    pos_confidence_interval = np.sqrt(2) * v.conf_int_2sigma
    if raw:
        return pos_confidence_interval
    if pos_confidence_interval > 500:
        return 1
    elif pos_confidence_interval > 200:
        return 2
    elif pos_confidence_interval > 100:
        return 3
    elif pos_confidence_interval > 50:
        return 4
    elif pos_confidence_interval > 20:
        return 5
    elif pos_confidence_interval > 10:
        return 6
    elif pos_confidence_interval > 5:
        return 7
    elif pos_confidence_interval > 2:
        return 8
    elif pos_confidence_interval > 1:
        return 9
    elif pos_confidence_interval > 0.5:
        return 10
    elif pos_confidence_interval > 0.2:
        return 11
    elif pos_confidence_interval > 0.1:
        return 12
    elif pos_confidence_interval > 0.05:
        return 13
    elif pos_confidence_interval > 0.02:
        return 14
    elif pos_confidence_interval > 0:
        return 15
    else:
        return 0


def get_speed(v, raw=False):
    if v.speed is not None:
        if np.isnan(v.speed) or v.speed < 0:
            return NAN
        elif raw:
            return v.speed
        return v.speed * 50
    else:
        return NAN


def get_speedconfidence(v, raw=False):
    if v.conf_int_vel_2sigma is None or v.conf_int_vel_2sigma < 0:
        return 0
    speed_confidence_interval = np.sqrt(2) * v.conf_int_vel_2sigma
    if raw:
        return speed_confidence_interval
    if speed_confidence_interval > 100:
        return 1
    elif speed_confidence_interval > 10:
        return 2
    elif speed_confidence_interval > 5:
        return 3
    elif speed_confidence_interval > 1:
        return 4
    elif speed_confidence_interval > 0.1:
        return 5
    elif speed_confidence_interval > 0.05:
        return 6
    elif speed_confidence_interval > 0:
        return 7
    else:
        return 0


def get_heading(v):
    if v.heading is not None:
        return int(v.heading) % 360
    else:
        return NAN


def get_headingconfidence(v):
    if v.heading_confidence is not None:
        return int(v.heading_confidence) % 360
    else:
        return NAN


def get_yaw_rate(v):
    if v.yaw_rate is not None:
        return v.yaw_rate
    else:
        return NAN


def encode_sdsm(name, vehicle_list, map_center, msgCnt=1, timestamp: float = None):
    tz = ZoneInfo('UTC')
    # if timestamp is not None:
    #     now = datetime.fromtimestamp(timestamp, tz=tz)
    # else:
    now = datetime.now(tz)

    center = map_center
    sourceID = name
    equipmentType = 'rsu'
    objects_N = len(vehicle_list)
    sDSMTimeStamp_year = now.year
    sDSMTimeStamp_month = now.month
    sDSMTimeStamp_day = now.day
    sDSMTimeStamp_hour = now.hour
    sDSMTimeStamp_minute = now.minute
    sDSMTimeStamp_second = now.second + now.microsecond / 1000000
    sDSMTimeStamp_offset = 0
    refPos_lat = center[0]
    refPos_long = center[1]
    refPos_elevation = 0
    refPosXYConf_semiMajor = 12.7
    refPosXYConf_semiMinor = 12.7
    refPosXYConf_orientation = 0
    refPosElConf = 0

    objects_detObjCommon_objType = [OBJ_CLASS_MAPPING[int(v.category)] if v.category is not None else 'unknown' for v in vehicle_list]
    objects_detObjCommon_objTypeCfd = [int(v.confidence * 100) for v in vehicle_list]
    objects_detObjCommon_objectID = [int(v.traj_id) % 65535 for v in vehicle_list]
    objects_detObjCommon_measurementTime = [-1 for v in vehicle_list]
    objects_detObjCommon_timeConfidence = [NAN for v in vehicle_list]
    objects_detObjCommon_pos_offsetX = [get_offsetx(v, center) for v in vehicle_list]
    objects_detObjCommon_pos_offsetY = [get_offsety(v, center) for v in vehicle_list]
    objects_detObjCommon_pos_offsetZ = [0 for v in vehicle_list]
    objects_detObjCommon_posConfidence_pos = [get_posConfidence(v, raw=True) for v in vehicle_list]
    objects_detObjCommon_posConfidence_elevation = [0 for v in vehicle_list]
    objects_detObjCommon_speed = [get_speed(v, raw=True) for v in vehicle_list]
    objects_detObjCommon_speedConfidence = [get_speedconfidence(v, raw=True) for v in vehicle_list]
    objects_detObjCommon_speedZ = [NAN for v in vehicle_list]
    objects_detObjCommon_speedConfidenceZ = [0 for v in vehicle_list]
    objects_detObjCommon_heading = [get_heading(v) for v in vehicle_list]
    objects_detObjCommon_headingConf = [get_headingconfidence(v) for v in vehicle_list]
    objects_detObjCommon_accel4way_lat = [NAN for v in vehicle_list]
    objects_detObjCommon_accel4way_long = [NAN for v in vehicle_list]
    objects_detObjCommon_accel4way_vert = [NAN for v in vehicle_list]
    objects_detObjCommon_accel4way_yaw = [get_yaw_rate(v) for v in vehicle_list]
    objects_detObjCommon_accCfdX = [0 for v in vehicle_list]
    objects_detObjCommon_accCfdY = [0 for v in vehicle_list]
    objects_detObjCommon_accCfdZ = [0 for v in vehicle_list]
    objects_detObjCommon_accCfdYaw = [0 for v in vehicle_list]

    return sdsm_encoder(
        msgCnt=msgCnt,
        sourceID=sourceID,
        equipmentType=equipmentType,
        objects_N=objects_N,
        sDSMTimeStamp_year=sDSMTimeStamp_year,
        sDSMTimeStamp_month=sDSMTimeStamp_month,
        sDSMTimeStamp_day=sDSMTimeStamp_day,
        sDSMTimeStamp_hour=sDSMTimeStamp_hour,
        sDSMTimeStamp_minute=sDSMTimeStamp_minute,
        sDSMTimeStamp_second=sDSMTimeStamp_second,
        sDSMTimeStamp_offset=sDSMTimeStamp_offset,
        refPos_lat=refPos_lat,
        refPos_long=refPos_long,
        refPosXYConf_semiMajor=refPosXYConf_semiMajor,
        refPosXYConf_semiMinor=refPosXYConf_semiMinor,
        refPosXYConf_orientation=refPosXYConf_orientation,
        objects_detObjCommon_objType=objects_detObjCommon_objType,
        objects_detObjCommon_objTypeCfd=objects_detObjCommon_objTypeCfd,
        objects_detObjCommon_objectID=objects_detObjCommon_objectID,
        objects_detObjCommon_measurementTime=objects_detObjCommon_measurementTime,
        objects_detObjCommon_timeConfidence=objects_detObjCommon_timeConfidence,
        objects_detObjCommon_pos_offsetX=objects_detObjCommon_pos_offsetX,
        objects_detObjCommon_pos_offsetY=objects_detObjCommon_pos_offsetY,
        objects_detObjCommon_posConfidence_pos=objects_detObjCommon_posConfidence_pos,
        objects_detObjCommon_posConfidence_elevation=objects_detObjCommon_posConfidence_elevation,
        objects_detObjCommon_speed=objects_detObjCommon_speed,
        objects_detObjCommon_speedConfidence=objects_detObjCommon_speedConfidence,
        objects_detObjCommon_heading=objects_detObjCommon_heading,
        objects_detObjCommon_headingConf=objects_detObjCommon_headingConf,
    ), {}


def encode_road_user_list_to_sdsm(road_user_list_data, timestamp=None, source_id="M081",
                                  map_center=(42.300626, -83.698637),
                                  msg_cnt_state=None, max_obj_list_length=20):
    if msg_cnt_state is None:
        msg_cnt_state = [0]
    objs = road_user_list_data.road_user_list
    if not objs:
        return []
    sub_lists = [objs[i:i + max_obj_list_length]
                 for i in range(0, len(objs), max_obj_list_length)]
    msg_cnt_state[0] = (msg_cnt_state[0] + 1) % 128
    msg_cnt = msg_cnt_state[0]
    if timestamp is None:
        timestamp = time.time()

    encoded = []
    for sub in sub_lists:
        try:
            hex_data, info = encode_sdsm(source_id, sub, map_center,
                                         msgCnt=msg_cnt, timestamp=timestamp)
        except Exception as e:
            print(f"[sdsm] encode failed at ts={timestamp} (msgCnt={msg_cnt}): {e}")
            continue
        encoded.append((hex_data, info))

    print(f"\n[sdsm] encoding timestamp: {timestamp:.6f} "
          f"({datetime.fromtimestamp(timestamp, tz=ZoneInfo('America/Detroit')).strftime('%Y-%m-%d %H:%M:%S.%f')})\n")

    return encoded


def bearing(lat1, lon1, lat2, lon2):
    """Initial great-circle heading from point 1 to point 2 (deg, 0=N, CW)."""
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dlon = math.radians(lon2 - lon1)
    x = math.sin(dlon) * math.cos(phi2)
    y = (math.cos(phi1) * math.sin(phi2)
         - math.sin(phi1) * math.cos(phi2) * math.cos(dlon))
    return (math.degrees(math.atan2(x, y)) + 360.0) % 360.0


def build_trajectory(waypoints, step_m):
    """Resample the polyline through waypoints at fixed spacing (metres).

    Returns a list of (lat, lon, heading_deg). Consecutive points are
    ~step_m apart along the path, so replaying them at a fixed interval
    reproduces a constant ground speed of step_m / interval.
    """
    pts = []
    for (lat1, lon1), (lat2, lon2) in zip(waypoints, waypoints[1:]):
        seg_len = geodistance.geodesic((lat1, lon1), (lat2, lon2)).m
        if seg_len == 0:
            continue
        hdg = bearing(lat1, lon1, lat2, lon2)
        n = max(1, int(round(seg_len / step_m)))
        for k in range(n):
            frac = k / n
            pts.append((lat1 + (lat2 - lat1) * frac,
                        lon1 + (lon2 - lon1) * frac,
                        hdg))
    # Final waypoint, keeping the last segment's heading.
    pts.append((waypoints[-1][0], waypoints[-1][1],
                bearing(*waypoints[-2], *waypoints[-1])))
    return pts


if __name__ == "__main__":
    # A single vehicle driving the polyline through these waypoints at a
    # constant 15 mph. The path is resampled so that each SDSM (sent at
    # 10 Hz) advances the vehicle by speed * dt along the route; playback
    # loops back to the start when the end is reached.
    WAYPOINTS = [
        (42.301272, -83.698665),
        (42.301098, -83.698674),
        (42.300981, -83.698668),
        (42.300922, -83.698639),
        (42.300898, -83.698588),
        (42.300893, -83.698528),
        (42.300894, -83.698243),
    ]

    # Shift every point east (+ lon), using each point's own latitude.
    EAST_M = 2.0
    WAYPOINTS = [
        (lat, lon + EAST_M / (111320.0 * math.cos(math.radians(lat))))
        for lat, lon in WAYPOINTS
    ]

    SPEED_MPH = 10.0
    SPEED_MPS = SPEED_MPH * 0.44704          # 6.7056 m/s
    INTERVAL = 0.1                           # 10 Hz
    STEP_M = SPEED_MPS * INTERVAL            # metres advanced per message

    # Reference point for the SDSM (RSU location).
    CENTER = (42.300626, -83.698637)

    trajectory = build_trajectory(WAYPOINTS, STEP_M)
    print(f"[sdsm] trajectory: {len(trajectory)} points, "
          f"{STEP_M:.3f} m/step at {SPEED_MPH} mph / {1/INTERVAL:.0f} Hz")

    # Known RSUs: name -> (host, port). Select at runtime with --rsu.
    RSU_TARGETS = {
        'ipv4': ('35.0.1.77', 1516),
        'ipv6': ('2001:48A8:68FA:10AA:CF:51::a1', 1516), 
    }
    HEADER_FILE = 'sdsm_header.txt'

    parser = argparse.ArgumentParser(description="Encode and send SDSM to an RSU.")
    parser.add_argument('--rsu', choices=RSU_TARGETS.keys(), default='ipv4',
                        help="Which RSU to send to (default: ipv4).")
    args = parser.parse_args()

    rsu_host, rsu_port = RSU_TARGETS[args.rsu]

    with open(HEADER_FILE, 'r') as f:
        header = f.read()

    msg_cnt_state = [0]

    with connect_to_rsu(rsu_host, rsu_port) as sock:
        idx = 0
        while True:
            loop_start = time.time()

            lat, lon, hdg = trajectory[idx]
            vehicle = SDSMRoadUser(
                traj_id=1,
                x=lat,
                y=lon,
                category=0,
                confidence=0.93,
                speed=SPEED_MPS,
                heading=hdg,
                heading_confidence=5.0,
                conf_int_2sigma=0.8,
                conf_int_vel_2sigma=0.3,
            )
            data = RoadUserListData(
                road_user_list=[vehicle],
                capture_timestamp=loop_start,
            )
            print(f"[sdsm] point {idx + 1}/{len(trajectory)}: "
                  f"({lat:.6f}, {lon:.6f}) heading={hdg:.1f}")

            encoded = encode_road_user_list_to_sdsm(
                data, timestamp=loop_start, map_center=CENTER,
                msg_cnt_state=msg_cnt_state
            )

            for i, (hex_data, info) in enumerate(encoded):
                print(f"[sdsm] chunk {i + 1}/{len(encoded)} hex: {hex_data}")
                ifm_message = header + hex_data
                payload = ifm_message.encode()
                try:
                    sent = sock.send(payload)
                    sent_ok = sent == len(payload)
                except OSError as e:
                    sent_ok = False
                    print(f"[sdsm] send FAILED chunk {i + 1}/{len(encoded)} "
                          f"-> {rsu_host}:{rsu_port}: {e}")
                else:
                    status = "OK" if sent_ok else "PARTIAL"
                    print(f"[sdsm] sent chunk {i + 1}/{len(encoded)} [{status}]: "
                          f"{sent}/{len(payload)} bytes -> {rsu_host}:{rsu_port}")

            idx = (idx + 1) % len(trajectory)

            elapsed = time.time() - loop_start
            # time.sleep(max(0.0, INTERVAL - elapsed))
            time.sleep(INTERVAL)