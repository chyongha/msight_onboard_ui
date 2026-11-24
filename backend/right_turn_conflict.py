"""
Map-based right-turn vs VRU collision prediction.

Runs the lab's algorithm (copied from msight_warning_app into collision_engine/),
following its warning/onboard_realtime_warning.py:

    SDSM hex -> parse -> merge -> insert ego -> StreamPreprocessor
             -> WarningEngine -> keep ego conflicts -> WarningSignalController

Differences from that script:
  - the intersection is picked automatically from the ego GPS (nearest mapped
    intersection), so one running backend covers every map in map_files/
  - the sensor system is read from each SDSM's sourceID, and only the
    configured one is used, since mixing systems would duplicate every object
  - ego comes from this UI's GPS feed instead of a BSM (the Kalman filter
    estimates its speed and heading from position), matched to the SDSM frame
    by time, and warnings stop when that GPS is stale

Needs lanelet2: see environment.yml.
"""
import json
import math
import os
import queue
import sys
import threading
import time
from collections import deque

import config
from geometry import distance_m

if config.COLLISION_ENGINE_DIR not in sys.path:
    sys.path.insert(0, config.COLLISION_ENGINE_DIR)  # the bundled copy wins over any installed one

from lanelet2.core import BasicPoint3d, GPSPoint
from msight_base.road_user import RoadUserCategory, RoadUserPoint

from warning.conflict import WarningEngine, WarningSignalController
from warning.defaults import EGO_TRAJ_ID
from warning.map.map import load_map
from warning.preprocessing import SdsmMerger, StreamPreprocessor, parse_sdsm_hex
from warning.utils import setup_configs

_EGO_HISTORY_S = 3.0
_EGO_LENGTH_M, _EGO_WIDTH_M = 5.0, 2.0  # same as parse_bsm_hex
_SDSM_ID_ZERO_ALIAS = 65536  # outside SDSM's 0-65535, so it can't clash with a real ID
_RESET_BACKWARD_S = 1.0      # an SDSM clock jump this far back restarts tracking
_RESET_GAP_S = 5.0           # so does a gap this long
_QUEUE_SIZE = 32

# first letter of the SDSM sourceID -> sensor system (O081 = Ouster at site 81)
_SOURCE_BY_PREFIX = {'o': 'ouster', 'm': 'msight', 'd': 'derq'}


def source_of(source_id) -> str | None:
    if not isinstance(source_id, str) or not source_id:
        return None
    return _SOURCE_BY_PREFIX.get(source_id[0].lower())


def mapped_intersections(app_dir=None) -> dict:
    """{map_files folder: (origin lat, origin lon)} for every intersection with a lanelet2 map."""
    root = os.path.join(app_dir or config.COLLISION_ENGINE_DIR, 'map_files')
    sites = {}
    for name in sorted(os.listdir(root)):
        folder = os.path.join(root, name)
        if not os.path.isfile(os.path.join(folder, 'lanelet2.osm')):
            continue
        try:
            with open(os.path.join(folder, 'configs.json')) as f:
                origin = json.load(f)['origin']
            sites[name] = (float(origin['lat']), float(origin['lon']))
        except (OSError, KeyError, ValueError):
            continue
    return sites


def load_site(location, source, app_dir=None):
    """(map, merged config, offset, rotation in radians) for one intersection and sensor."""
    app_dir = app_dir or config.COLLISION_ENGINE_DIR
    map_dir = os.path.join(app_dir, 'map_files', location)
    if not os.path.isfile(os.path.join(map_dir, 'lanelet2.osm')):
        raise FileNotFoundError(f'no lanelet2 map for {location!r} in {map_dir}')
    map_obj = load_map(map_dir)
    cfg = setup_configs(os.path.join(app_dir, 'configs'), location, source)
    prep = cfg.get('trajectory_preprocessing', {})
    offset = tuple(prep.get('offset') or [0.0, 0.0])
    rotate = math.radians(float(prep.get('rotate_angle') or 0.0))
    return map_obj, cfg, offset, rotate


class _Site:
    """One intersection's map plus its own tracking and warning state."""

    def __init__(self, name, source):
        self.name = name
        self.map, self.cfg, self.offset, self.rotate = load_site(name, source)
        w = self.cfg.get('warning', {})
        kf = self.cfg.get('kalman_filter', {})
        lane = self.cfg.get('lane_matching', {})
        motion = self.cfg.get('motion', {})
        road_user = self.cfg.get('road_user', {})
        history = self.cfg.get('trajectory_manager', {})
        warmup = int(kf.get('warmup_frames', 5))
        sizes = {
            'vehicle_length': float(road_user.get('vehicle_length', 4.0)),
            'vehicle_width': float(road_user.get('vehicle_width', 1.5)),
            'vru_length': float(road_user.get('vru_length', 0.5)),
            'vru_width': float(road_user.get('vru_width', 0.5)),
        }
        self.ttc_threshold = float(w.get('ttc_threshold', 5.0))
        self.preprocessor = StreamPreprocessor(
            map_obj=self.map,
            kf_max_missed_frames=int(kf.get('max_missed_frames', 15)),
            kf_r_std=float(kf.get('r_std', 0.5)),
            kf_acc_std=float(kf.get('acc_std', 1.0)),
            tm_max_frames=int(history.get('max_frames', 300)),
            lp_max_snap_dist=float(lane.get('max_snap_dist', 8.0)),
            lp_heading_tolerance_deg=float(lane.get('heading_tolerance_deg', 90.0)),
            lp_chain_depth=int(lane.get('chain_depth', 10)),
            lp_turning_speed_threshold=float(lane.get('turning_speed_threshold', 5.0)),
            lp_min_pred_speed=float(lane.get('min_pred_speed', 4.5)),
            stopped_speed=float(motion.get('stopped_speed', 0.5)),
            prediction_horizon=float(w.get('prediction_time_horizon', 5.0)),
            prediction_dt=float(w.get('dt', 0.1)),
            kf_warmup_frames=warmup,
            build_pred_trajectory=False,
            **sizes,
        )
        self.engine = WarningEngine(
            map_obj=self.map,
            spatial_threshold=float(w.get('spatial_threshold', 3.0)),
            kf_warmup_frames=warmup,
            enable_vehicle_blocking=bool(w.get('enable_vehicle_blocking', True)),
            min_crossing_angle_deg=float(w.get('min_crossing_angle_deg', 30.0)),
            **sizes,
        )
        self.merger = SdsmMerger(slot_tol=float(w.get('sdsm_merge_slot_tolerance_ms', 50.0)) / 1000.0)
        self.state = WarningSignalController(message_style='onboard')
        self.last_sdsm_ts = None
        self.pending_frame = None

    def to_latlon(self, x, y):
        gps = self.map.origin_projector.reverse(BasicPoint3d(x, y, 0.0))
        return round(gps.lat, 7), round(gps.lon, 7)


class RightTurnConflictDetector:
    def __init__(self, location=None, source=None):
        self.source = source or config.COLLISION_SOURCE
        fixed = location or config.COLLISION_LOCATION
        self.fixed_location = None if fixed == 'auto' else fixed
        self.intersections = mapped_intersections()
        if self.fixed_location and self.fixed_location not in self.intersections:
            raise FileNotFoundError(f'no lanelet2 map for {self.fixed_location!r}')

        self._ego_lock = threading.Lock()   # GPS arrives on a different thread
        self._parse_lock = threading.Lock()  # the SDSM decoder object is shared
        self._site_lock = threading.RLock()  # the site can change from two threads
        self._fixes = deque()               # (received_at, lat, lon)
        self._queue = queue.Queue(maxsize=_QUEUE_SIZE)
        self._on_conflicts = None
        self._site = None                   # active _Site, or None away from mapped intersections
        self.last_frame_time = None         # time of the frame the latest result belongs to
        if self.fixed_location:
            self._switch_to(self.fixed_location)

        where = self.fixed_location or f'auto, {len(self.intersections)} mapped intersections'
        print(f'[collision] right-turn mode: {where}, sensor {self.source}')

    # ------------------------------------------------------------------ #
    # Inputs
    # ------------------------------------------------------------------ #

    def update_ego(self, fix: dict, now: float | None = None):
        lat, lon = fix.get('lat'), fix.get('lon')
        if not isinstance(lat, (int, float)) or not isinstance(lon, (int, float)):
            return
        now = time.time() if now is None else now
        with self._ego_lock:
            self._fixes.append((now, lat, lon))
            while now - self._fixes[0][0] > _EGO_HISTORY_S:
                self._fixes.popleft()

    def start(self, on_conflicts):
        """Run prediction on its own thread so it can't delay the SDSM feed."""
        self._on_conflicts = on_conflicts
        threading.Thread(target=self._worker, daemon=True).start()

    def submit(self, hex_str: str, frame: dict):
        item = (hex_str, frame, time.time())
        try:
            self._queue.put_nowait(item)
        except queue.Full:
            try:
                self._queue.get_nowait()  # prediction fell behind: drop the oldest
            except queue.Empty:
                pass
            self._queue.put_nowait(item)

    def _worker(self):
        while True:
            hex_str, frame, received_at = self._queue.get()
            try:
                conflicts, conflict_frame = self.process(hex_str, frame, received_at)
                if conflicts:
                    self._on_conflicts(conflicts, conflict_frame)
            except Exception as e:
                print(f'[collision] prediction failed: {e!r}')

    # ------------------------------------------------------------------ #
    # Which intersection
    # ------------------------------------------------------------------ #

    def _nearest_intersection(self):
        """Mapped intersection the car is at, from its latest GPS fix."""
        with self._ego_lock:
            latest = self._fixes[-1] if self._fixes else None
        if latest is None:
            return None
        name, dist = min(
            ((n, distance_m(latest[1], latest[2], lat, lon)) for n, (lat, lon) in self.intersections.items()),
            key=lambda item: item[1],
        )
        return name if dist <= config.COLLISION_SITE_RADIUS_M else None

    def _switch_to(self, name, restart=False):
        with self._site_lock:
            if not restart and self._site is not None and self._site.name == name:
                return self._site
            if name is None:
                if self._site is not None:
                    print(f'[collision] left {self._site.name}')
                self._site = None
                return None
            site = _Site(name, self.source)
            if not restart:
                print(f'[collision] at {name} ({site.map.name}), {len(site.map.right_turn_routes)} right-turn routes')
            self._site = site
            return site

    def _current_site(self):
        return self._switch_to(self.fixed_location or self._nearest_intersection())

    # ------------------------------------------------------------------ #
    # One SDSM message
    # ------------------------------------------------------------------ #

    def _parse(self, site, hex_str, received_at):
        with self._parse_lock:
            return parse_sdsm_hex(received_at, hex_str, site.map, site.offset, site.rotate)

    def fill_missing_positions(self, hex_str: str, frame: dict):
        """
        Some sensors (e.g. Ouster) send refPos 0,0, meaning the map origin. Place
        the UI's markers the same way the algorithm does so the two agree.
        """
        if frame.get('lat') != 0 or frame.get('lon') != 0:
            return
        site = self._current_site()
        if site is None:
            return
        parsed = self._parse(site, hex_str, time.time())
        if parsed is None:
            return
        by_id = {o.traj_id: o for o in parsed[2]}
        for obj in frame.get('objects', []):
            located = by_id.get(obj.get('id'))
            if located is not None:
                obj['lat'], obj['lon'] = site.to_latlon(located.x, located.y)
        frame['lat'], frame['lon'] = site.map.lat, site.map.lon

    def _ego_at(self, site, timestamp: float):
        """Newest fix at or before the frame time, if it's recent enough."""
        with self._ego_lock:
            fix = next((f for f in reversed(self._fixes) if f[0] <= timestamp), None)
        if fix is None or timestamp - fix[0] > config.COLLISION_EGO_MAX_AGE_S:
            return None
        point = site.map.origin_projector.forward(GPSPoint(fix[1], fix[2]))
        return RoadUserPoint(
            traj_id=EGO_TRAJ_ID, x=point.x, y=point.y, speed=0.0, heading=0.0,
            category=RoadUserCategory.SEDAN, length=_EGO_LENGTH_M, width=_EGO_WIDTH_M,
        )

    @staticmethod
    def _substitute_ego(objects, ego):
        """Replace ego's own SDSM detection (the nearest vehicle) with the GPS position."""
        result = list(objects)
        vehicles = [o for o in result if o.category != RoadUserCategory.PEDESTRIAN]
        if vehicles:
            nearest = min(vehicles, key=lambda o: math.hypot(o.x - ego.x, o.y - ego.y))
            if math.hypot(nearest.x - ego.x, nearest.y - ego.y) <= config.COLLISION_EGO_MATCH_M:
                result.remove(nearest)
        result.append(ego)
        return result

    def _from_other_intersection(self, site, frame):
        """Ignore SDSM whose sensor position is clearly at a different intersection."""
        lat, lon = frame.get('lat'), frame.get('lon')
        if not isinstance(lat, (int, float)) or not isinstance(lon, (int, float)) or (lat == 0 and lon == 0):
            return False
        return distance_m(lat, lon, site.map.lat, site.map.lon) > 2 * config.COLLISION_SITE_RADIUS_M

    def process(self, hex_str: str, frame: dict, received_at: float | None = None):
        """Returns (conflicts, the UI frame they belong to)."""
        received_at = time.time() if received_at is None else received_at
        if source_of(frame.get('source_id')) != self.source:
            return [], frame
        site = self._current_site()
        if site is None or self._from_other_intersection(site, frame):
            return [], frame

        parsed = self._parse(site, hex_str, received_at)
        if parsed is None:
            return [], frame
        file_ts, sdsm_ts, objects, _ = parsed
        if not objects:
            return [], frame

        if site.last_sdsm_ts is not None:
            if sdsm_ts < site.last_sdsm_ts - _RESET_BACKWARD_S or sdsm_ts > site.last_sdsm_ts + _RESET_GAP_S:
                site = self._switch_to(site.name, restart=True)  # restart tracking from scratch
            elif sdsm_ts < site.last_sdsm_ts:
                return [], frame  # late packet
        site.last_sdsm_ts = sdsm_ts

        for obj in objects:
            if obj.traj_id == EGO_TRAJ_ID:
                obj.traj_id = _SDSM_ID_ZERO_ALIAS

        # the merger returns the *previous* time slot once a new one starts
        merged = site.merger.push(file_ts, sdsm_ts, objects)
        previous_frame, site.pending_frame = site.pending_frame, frame
        if merged is None:
            return [], frame
        self.last_frame_time = merged.timestamp

        ego = self._ego_at(site, merged.timestamp)
        if ego is not None:
            merged.objects = self._substitute_ego(merged.objects, ego)
        tracked = site.preprocessor.process(merged)
        all_conflicts = site.engine.process(tracked, merged.timestamp)

        ego_conflicts = [] if ego is None else [
            c for c in all_conflicts
            if c.vehicle_id == EGO_TRAJ_ID and c.time_to_conflict <= site.ttc_threshold
        ]
        snapshot = site.state.update(ego_conflicts)
        conflicts = []
        for c in snapshot.active_conflicts:
            ru = next((o for o in tracked if o.traj_id == c.vru_id), None)
            lat, lon = site.to_latlon(c.vru_x, c.vru_y)
            conflicts.append({
                'vru': {
                    'id': 0 if c.vru_id == _SDSM_ID_ZERO_ALIAS else c.vru_id,
                    'lat': lat,
                    'lon': lon,
                    'speed': round(ru.speed, 2) if ru is not None else 0.0,
                    'heading_deg': round((90.0 - math.degrees(ru.heading)) % 360, 1) if ru is not None else 0.0,
                },
                'time_to_conflict': c.time_to_conflict,
                'min_distance': c.min_distance,
                'is_new': (c.vehicle_id, c.vru_id) in snapshot.new_keys,
                'intersection': site.name,
            })
        return conflicts, previous_frame or frame
