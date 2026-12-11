"""
Straight-line collision prediction: this vehicle (ego) vs detected VRUs.

Adapted from detect_conflicts() in msight_warning_app/warning/conflict/
conflict_detector.py. It needs no map, Kalman filter, or lanelet2, so it is a
baseline rather than the full right-turn algorithm: both parties are assumed
to keep their current speed and heading, so a turn is only anticipated once
the vehicle's heading has actually changed.

Inputs:
  - ego lat/lon fixes (speed and heading are derived from consecutive fixes)
  - formatted SDSM frames (alert_formatter.format_sdsm)

A conflict is reported when the predicted separation drops to the threshold
for several SDSM frames in a row, so one noisy detection can't raise a warning.
"""
import math
import threading
import time
from collections import deque

from core import config
from core.geometry import meters_per_deg_lat, meters_per_deg_lon

_EGO_HISTORY_S = 2.0      # how much GPS history to keep
_EGO_BASELINE_S = 0.4     # minimum time between the two fixes used for velocity
_SPEED_UNAVAILABLE = 163.82  # J2735 "unavailable" speed (8191 * 0.02 m/s)


def predict_path(x, y, speed, heading_deg, horizon_s, dt_s):
    """[(t, x, y), ...] at constant velocity. Heading is compass degrees (0=N, 90=E)."""
    heading = math.radians(heading_deg)
    # split speed into east (vx) and north (vy) parts
    vx = speed * math.sin(heading)
    vy = speed * math.cos(heading)
    steps = round(horizon_s / dt_s) + 1
    # position at each time step = start + velocity * time
    return [(i * dt_s, x + vx * i * dt_s, y + vy * i * dt_s) for i in range(steps)]


def closest_approach(path_a, path_b):
    """(time, distance) of the smallest time-matched separation of two paths."""
    best_t, best_d = 0.0, math.inf
    # zip pairs points with the same time, so this asks "how far apart at second t?",
    # not just whether the two lines cross
    for (t, ax, ay), (_, bx, by) in zip(path_a, path_b):
        d = math.hypot(ax - bx, ay - by)
        if d < best_d:
            best_t, best_d = t, d
    return best_t, best_d


class ConflictDetector:
    def __init__(
        self,
        horizon_s=None,
        dt_s=None,
        threshold_m=None,
        confirm_frames=None,
        ego_max_age_s=None,
        min_ego_speed=None,
    ):
        self.horizon_s = config.COLLISION_HORIZON_S if horizon_s is None else horizon_s
        self.dt_s = config.COLLISION_DT_S if dt_s is None else dt_s
        self.threshold_m = config.COLLISION_THRESHOLD_M if threshold_m is None else threshold_m
        self.confirm_frames = config.COLLISION_CONFIRM_FRAMES if confirm_frames is None else confirm_frames
        self.ego_max_age_s = config.COLLISION_EGO_MAX_AGE_S if ego_max_age_s is None else ego_max_age_s
        self.min_ego_speed = config.COLLISION_MIN_EGO_SPEED if min_ego_speed is None else min_ego_speed

        self._lock = threading.Lock()  # ego and SDSM arrive on different listener threads
        self._fixes = deque()          # (received_at, lat, lon)
        self._streaks = {}             # vru id -> consecutive frames in conflict

    def update_ego(self, fix: dict, now: float | None = None):
        lat, lon = fix.get('lat'), fix.get('lon')
        if not isinstance(lat, (int, float)) or not isinstance(lon, (int, float)):
            return
        now = time.time() if now is None else now
        with self._lock:
            self._fixes.append((now, lat, lon))
            # forget GPS positions older than the history window
            while now - self._fixes[0][0] > _EGO_HISTORY_S:
                self._fixes.popleft()

    def _ego_state(self, now: float):
        """(lat, lon, speed, heading_deg), or None without a fresh pair of fixes."""
        if not self._fixes:
            return None
        latest_t, lat, lon = self._fixes[-1]
        # GPS lost or too old: don't guess where the car is
        if now - latest_t > self.ego_max_age_s:
            return None
        # newest to oldest: first fix far enough back in time to measure movement against
        for t, old_lat, old_lon in reversed(self._fixes):
            elapsed = latest_t - t
            if elapsed >= _EGO_BASELINE_S:
                # how far the car moved, in meters east and north
                east = (lon - old_lon) * meters_per_deg_lon(lat)
                north = (lat - old_lat) * meters_per_deg_lat(lat)
                speed = math.hypot(east, north) / elapsed
                # atan2(east, north), not (y, x), because compass 0 is north and 90 is east
                heading = math.degrees(math.atan2(east, north)) % 360
                return lat, lon, speed, heading
        return None

    def process_sdsm(self, frame: dict, now: float | None = None) -> list:
        """
        Returns the confirmed conflicts in this frame:
        [{vru, time_to_conflict, min_distance, is_new}, ...]
        """
        now = time.time() if now is None else now
        with self._lock:
            ego = self._ego_state(now)
            # no usable GPS, or the car is (almost) stopped: no prediction
            if ego is None or ego[2] < self.min_ego_speed:
                self._streaks = {}  # heading is meaningless when stopped
                return []

            ego_lat, ego_lon, ego_speed, ego_heading = ego
            # work in meters with this car at (0, 0), x = east, y = north
            m_lat, m_lon = meters_per_deg_lat(ego_lat), meters_per_deg_lon(ego_lat)
            ego_path = predict_path(0.0, 0.0, ego_speed, ego_heading, self.horizon_s, self.dt_s)

            streaks, conflicts = {}, []
            for obj in frame.get('objects', []):
                vru_id = obj.get('id')
                # only pedestrians/cyclists; other vehicles are never checked
                if obj.get('category') != 'vru' or vru_id is None:
                    continue

                speed = obj.get('speed') or 0.0
                # sensor sent "speed unknown" (Ouster does): treated as standing still
                if speed >= _SPEED_UNAVAILABLE:
                    speed = 0.0
                # VRU position relative to this car, in meters
                x = (obj['lon'] - ego_lon) * m_lon
                y = (obj['lat'] - ego_lat) * m_lat
                path = predict_path(x, y, speed, obj.get('heading_deg') or 0.0, self.horizon_s, self.dt_s)
                # when they will be closest (t) and how close (distance, center to center)
                t, distance = closest_approach(ego_path, path)
                # index of that moment in both paths
                step = round(t / self.dt_s)

                # t == 0 means they are already at their closest and separating
                if t <= 0 or distance > self.threshold_m:
                    continue

                # count frames in a row; warn only once it reaches confirm_frames
                streak = self._streaks.get(vru_id, 0) + 1
                streaks[vru_id] = streak
                if streak >= self.confirm_frames:
                    # predicted collision point (the X on the map): midpoint at the closest moment
                    meet_x = (ego_path[step][1] + path[step][1]) / 2  # meters east of ego
                    meet_y = (ego_path[step][2] + path[step][2]) / 2  # meters north of ego
                    conflicts.append({
                        'vru': obj,
                        'time_to_conflict': t,
                        'min_distance': distance,
                        # true only on the first warning, so it is logged once
                        'is_new': streak == self.confirm_frames,
                        'conflict_point': {'lat': round(ego_lat + meet_y / m_lat, 7),
                                           'lon': round(ego_lon + meet_x / m_lon, 7)},
                        # same as msight_warning_app's warning range: centered between
                        # this car (0, 0) and the VRU, as wide as the gap between them
                        'warning_circle': {'lat': round(ego_lat + y / 2 / m_lat, 7),
                                           'lon': round(ego_lon + x / 2 / m_lon, 7),
                                           'radius_m': round(math.hypot(x, y), 2)},
                    })

            # VRUs not in conflict this frame are missing here, so their count restarts at 0
            self._streaks = streaks
            return conflicts
