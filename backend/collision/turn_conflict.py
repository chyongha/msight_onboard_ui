"""
Map-based collision prediction (COLLISION_PREDICTION=right_turn or both_turns): the part of the
backend that turns roadside sensor data into collision warnings.

What it does, in plain words
----------------------------
The roadside sensor sends SDSM messages about 10 times a second, each listing
the road users it sees (cars, pedestrians, cyclists) and where they are. For
every SDSM, process() below:

  1-5  keeps only SDSM from the configured sensor, at the mapped intersection
       this car is at, and puts the objects into map metres
  6    swaps this car's own detection for its GPS position (ID 0)
  7    hands everything to the lab's code (collision_engine/), which tracks each
       object over time (speed, heading), finds the lane it is in, decides if a
       vehicle is turning, and predicts where everyone will be for the next 5 s
  8    the lab's pedestrian check: a TURNING vehicle whose predicted path comes
       within 2 m of a MOVING pedestrian's, with the pedestrian walking toward
       it, crossing at an angle, and no other vehicle in between
  9-11 keeps the ones that would happen within 5 s and involve this car, and
       works out what the UI draws (the X where they meet, the warning circle)
  12   our vehicle check (vehicle_conflict.py): this car's predicted turn
       against other moving vehicles, a crossing or a merge too close in time

The result is a list of conflict dicts; udp_listener.py turns each into a UI
card (v2x/alert_formatter.py) and sends it to the browser as a 'warning'.

    SDSM hex -> parse -> merge -> insert ego -> StreamPreprocessor
             -> WarningEngine -> keep conflicts -> WarningSignalController
             -> vehicle_conflict -> keep conflicts -> VehicleConflictTracker

  - right turns always; left turns too with COLLISION_PREDICTION=both_turns (vehicles on a
    left-turn lanelet or in a dedicated left-turn lane)
  - this car's conflicts always ("CONFLICT"); other SDSM vehicles' too with
    COLLISION_SCOPE=all ("NEARBY")
  - vehicle-to-vehicle only while the vehicle is turning (this car, or with
    COLLISION_SCOPE=all another one): another vehicle crossing or merging with its turn
  - every number (5 m, 5 s, ...) comes from collision_engine/configs/general_configs.yaml
    or deploy.env; COLLISION_ALGORITHM.md lists them all

Differences from the lab's onboard_realtime_warning.py:
  - the intersection is picked automatically from the ego GPS (nearest mapped
    intersection), so one running backend covers every map in map_files/
  - the sensor system is read from each SDSM's sourceID, and only the
    configured one is used, since mixing systems would duplicate every object
  - ego comes from this UI's GPS feed instead of a BSM (the Kalman filter
    estimates its speed and heading from position), matched to the SDSM frame
    by time, and warnings stop when that GPS is stale

Needs lanelet2: pip on Linux (backend/requirements.txt), conda on macOS (environment.yml).
"""
import json
import math
import os
import queue
import sys
import threading
import time
from collections import deque

from core import config
from core.log import log
from v2x.decoder import CODEC_LOCK
from core.geometry import distance_m

if config.COLLISION_ENGINE_DIR not in sys.path:
    sys.path.insert(0, config.COLLISION_ENGINE_DIR)  # the bundled copy wins over any installed one

from lanelet2.core import BasicPoint3d, GPSPoint
from msight_base.behavior import BehaviorType
from msight_base.road_user import RoadUserCategory, RoadUserPoint

from warning.conflict import WarningEngine, WarningSignalController
from warning.conflict.conflict_detector import _path_intersection
from warning.defaults import EGO_TRAJ_ID
from warning.map.map import load_map
from warning.preprocessing import SdsmMerger, StreamPreprocessor, parse_sdsm_hex
from warning.utils import setup_configs

from collision.vehicle_conflict import _VRU as _VRU_CATEGORIES, SpeedHistory, VehicleConflictTracker, find_vehicle_conflicts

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
        # no lane map = right turns can't be predicted there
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
    # correction for how this sensor is mounted, so its objects line up with the map
    offset = tuple(prep.get('offset') or [0.0, 0.0])
    rotate = math.radians(float(prep.get('rotate_angle') or 0.0))
    return map_obj, cfg, offset, rotate


def _predicted_path(ru, route_type):
    paths = (getattr(ru, 'predicted_paths', None) or []) if ru is not None else []
    # an object can have several predicted paths; take the one of this type
    return next((p.points for p in paths if p.route_type == route_type), None)


def _meeting_point(vehicle_path, vru_path):
    """Map x/y where two predicted [(t, x, y), ...] paths cross, using the
    algorithm's own helper; if they never cross exactly, the midpoint of
    their closest time-matched positions (the algorithm's own fallback)."""
    if not vehicle_path or not vru_path:
        return None
    crossing = _path_intersection(vehicle_path, vru_path)
    if crossing is not None:
        return crossing[0], crossing[1]
    # paths never cross: use the moment they are closest instead
    (_, vx, vy), (_, ux, uy) = min(
        zip(vehicle_path, vru_path),
        key=lambda pair: math.hypot(pair[0][1] - pair[1][1], pair[0][2] - pair[1][2]),
    )
    return (vx + ux) / 2, (vy + uy) / 2


class _Site:
    """One intersection's map plus its own tracking and warning state.

    A new _Site is made whenever this car arrives at a different mapped
    intersection (or the SDSM clock jumps), so tracking starts from zero there.
    All the lab's settings are read here from collision_engine/configs/
    (general_configs.yaml, plus per-intersection / per-sensor files if any);
    the numbers written below are only fallbacks for a missing key."""

    def __init__(self, name, source):
        self.name = name
        self.map, self.cfg, self.offset, self.rotate = load_site(name, source)
        # settings come from collision_engine/configs; the numbers below are only defaults
        w = self.cfg.get('warning', {})
        kf = self.cfg.get('kalman_filter', {})
        lane = self.cfg.get('lane_matching', {})
        motion = self.cfg.get('motion', {})
        road_user = self.cfg.get('road_user', {})
        history = self.cfg.get('trajectory_manager', {})
        # an object must be seen this many frames before it is trusted
        warmup = int(kf.get('warmup_frames', 5))
        sizes = {
            'vehicle_length': float(road_user.get('vehicle_length', 4.0)),
            'vehicle_width': float(road_user.get('vehicle_width', 1.5)),
            'vru_length': float(road_user.get('vru_length', 0.5)),
            'vru_width': float(road_user.get('vru_width', 0.5)),
        }
        # only warn about conflicts this many seconds away or less
        self.ttc_threshold = float(w.get('ttc_threshold', 5.0))
        # the algorithm, part 1: track objects, match lanes, predict paths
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
            predict_left_turns=config.COLLISION_PREDICTION == 'both_turns',
            **sizes,
        )
        # the algorithm, part 2: compare predicted paths and find conflicts
        self.engine = WarningEngine(
            map_obj=self.map,
            spatial_threshold=float(w.get('spatial_threshold', 3.0)),
            kf_warmup_frames=warmup,
            enable_vehicle_blocking=bool(w.get('enable_vehicle_blocking', True)),
            min_crossing_angle_deg=float(w.get('min_crossing_angle_deg', 30.0)),
            **sizes,
        )
        # joins SDSM messages from the same moment (Ouster splits one frame in two)
        self.merger = SdsmMerger(slot_tol=float(w.get('sdsm_merge_slot_tolerance_ms', 50.0)) / 1000.0)
        # remembers which car/VRU pairs are already warning
        self.state = WarningSignalController(message_style='onboard')
        # vehicle-to-vehicle: the same for car/car pairs
        self.v2v = VehicleConflictTracker(confirm_frames=2, hold_s=0.5)
        # each vehicle's recent speeds: how fast a turning car is speeding up
        self.speeds = SpeedHistory()
        self.vehicle_size = (sizes['vehicle_length'], sizes['vehicle_width'])
        self.last_sdsm_ts = None
        self.pending_frame = None

    def to_latlon(self, x, y):
        # map meters -> lat/lon, for drawing in the UI
        gps = self.map.origin_projector.reverse(BasicPoint3d(x, y, 0.0))
        return round(gps.lat, 7), round(gps.lon, 7)


class TurnConflictDetector:
    def __init__(self, location=None, source=None):
        self.source = source or config.COLLISION_SOURCE
        fixed = location or config.COLLISION_LOCATION
        # 'auto' = choose the intersection from GPS
        self.fixed_location = None if fixed == 'auto' else fixed
        self.intersections = mapped_intersections()
        if self.fixed_location and self.fixed_location not in self.intersections:
            raise FileNotFoundError(f'no lanelet2 map for {self.fixed_location!r}')

        self._ego_lock = threading.Lock()   # GPS arrives on a different thread
        self._parse_lock = CODEC_LOCK       # the SDSM decoder object is shared with the UDP listeners (decoder.py)
        self._site_lock = threading.RLock()  # the site can change from two threads
        self._fixes = deque()               # (received_at, lat, lon)
        self._queue = queue.Queue(maxsize=_QUEUE_SIZE)
        self._on_conflicts = None
        self._site = None                   # active _Site, or None away from mapped intersections
        self.last_frame_time = None         # time of the frame the latest result belongs to
        self._display_headings = {}         # object id -> tracked compass heading, see smooth_headings()
        self._sources_seen = set()          # SDSM source IDs already reported, see _note_source()
        if self.fixed_location:
            self._switch_to(self.fixed_location)

        where = self.fixed_location or f'auto, {len(self.intersections)} mapped intersections'
        log(f'[collision] {config.COLLISION_PREDICTION} mode: {where}, sensor {self.source}')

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
            # forget GPS positions older than the history window
            while now - self._fixes[0][0] > _EGO_HISTORY_S:
                self._fixes.popleft()

    def start(self, on_conflicts):
        """Run prediction on its own thread so it can't delay the SDSM feed."""
        self._on_conflicts = on_conflicts
        threading.Thread(target=self._worker, daemon=True).start()

    def submit(self, hex_str: str, frame: dict):
        # called by the SDSM listener: just queue it, _worker does the slow part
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
            # waits here until the next SDSM is queued
            hex_str, frame, received_at = self._queue.get()
            try:
                conflicts, conflict_frame = self.process(hex_str, frame, received_at)
                # every frame, even with none, so the listener can tell when a warning has ended
                self._on_conflicts(conflicts, conflict_frame)
            except Exception as e:
                log(f'[collision] prediction failed: {e!r}')

    # ------------------------------------------------------------------ #
    # Which intersection
    # ------------------------------------------------------------------ #

    def _nearest_intersection(self):
        """Mapped intersection the car is at, from its latest GPS fix."""
        with self._ego_lock:
            latest = self._fixes[-1] if self._fixes else None
        if latest is None:
            return None
        # distance from the car to every mapped intersection, keep the smallest
        name, dist = min(
            ((n, distance_m(latest[1], latest[2], lat, lon)) for n, (lat, lon) in self.intersections.items()),
            key=lambda item: item[1],
        )
        return name if dist <= config.COLLISION_SITE_RADIUS_M else None

    def _switch_to(self, name, restart=False):
        with self._site_lock:
            # still at the same intersection: keep its tracking state
            if not restart and self._site is not None and self._site.name == name:
                return self._site
            # not near any mapped intersection: prediction pauses
            if name is None:
                if self._site is not None:
                    log(f'[collision] left {self._site.name}')
                self._site = None
                return None
            # new intersection: load its map and start tracking from zero
            site = _Site(name, self.source)
            if not restart:
                log(f'[collision] at {name} ({site.map.name}), {len(site.map.right_turn_routes)} right-turn routes')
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
        # sensor sent a real position: nothing to fix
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

    @staticmethod
    def _warning_circle(site, conflict):
        """msight_warning_app's warning range (realtime_plot.py): a circle centered
        halfway between the vehicle and the VRU, as wide as the gap between them."""
        mid_x = (conflict.vehicle_x + conflict.vru_x) / 2.0
        mid_y = (conflict.vehicle_y + conflict.vru_y) / 2.0
        lat, lon = site.to_latlon(mid_x, mid_y)
        radius = math.hypot(conflict.vehicle_x - conflict.vru_x, conflict.vehicle_y - conflict.vru_y)
        return {'lat': lat, 'lon': lon, 'radius_m': round(radius, 2)}

    @staticmethod
    def _tracked_headings(tracked, site):
        """Compass heading per object where the tracker's is better than the
        sensor's: moving objects (direction of travel) and vehicles snapped to
        a lane (the lane's direction, which the preprocessor uses for stopped
        vehicles). A stopped object off any lane keeps the sensor's heading."""
        stopped_speed = float(site.cfg.get('motion', {}).get('stopped_speed', 0.5))
        headings = {}
        for ru in tracked:
            if ru.traj_id in (EGO_TRAJ_ID, _SDSM_ID_ZERO_ALIAS):
                continue
            on_lane = ru.category != RoadUserCategory.PEDESTRIAN and getattr(ru, 'map_info', None) is not None
            if ru.speed >= stopped_speed or on_lane:
                # tracker heading: radians from east, counterclockwise -> compass degrees
                headings[ru.traj_id] = round((90.0 - math.degrees(ru.heading)) % 360, 1)
        return headings

    def smooth_headings(self, frame: dict):
        """Roadside sensors' heading for a stopped vehicle jumps around (Ouster's
        moves a median 31 degrees between messages), so show the tracker's
        instead, the same way msight_warning_app's own map does."""
        headings = self._display_headings
        for obj in frame.get('objects', []):
            heading = headings.get(obj.get('id'))
            if heading is not None:
                obj['heading_deg'] = heading

    def _ego_at(self, site, timestamp: float):
        """Newest fix at or before the frame time, if it's recent enough."""
        with self._ego_lock:
            # newest to oldest: first GPS fix not newer than this SDSM frame
            fix = next((f for f in reversed(self._fixes) if f[0] <= timestamp), None)
        # GPS lost or too old: no ego, so no warnings
        if fix is None or timestamp - fix[0] > config.COLLISION_EGO_MAX_AGE_S:
            return None
        # lat/lon -> map meters
        point = site.map.origin_projector.forward(GPSPoint(fix[1], fix[2]))
        # speed/heading stay 0: the Kalman filter works them out from the positions
        return RoadUserPoint(
            traj_id=EGO_TRAJ_ID, x=point.x, y=point.y, speed=0.0, heading=0.0,
            category=RoadUserCategory.SEDAN, length=_EGO_LENGTH_M, width=_EGO_WIDTH_M,
        )

    @staticmethod
    def _substitute_ego(objects, ego):
        """Replace ego's own SDSM detection (the nearest vehicle) with the GPS position.
        Known limit: in a frame where the sensor misses this car, a car within
        COLLISION_EGO_MATCH_M (e.g. a van stopped beside it) is dropped instead for
        that frame; the tracker carries it over. Stricter rules (a side limit,
        remembering other cars' IDs) were tried and broke recorded drives, where
        the car's detection is often metres from its GPS."""
        result = list(objects)
        # vehicles only, so a pedestrian close to the car is never removed by mistake
        vehicles = [o for o in result if o.category != RoadUserCategory.PEDESTRIAN]
        if vehicles:
            nearest = min(vehicles, key=lambda o: math.hypot(o.x - ego.x, o.y - ego.y))
            # close enough to be this car seen by the sensor: drop it, GPS takes its place
            if math.hypot(nearest.x - ego.x, nearest.y - ego.y) <= config.COLLISION_EGO_MATCH_M:
                result.remove(nearest)
        # GPS is added even when no SDSM vehicle matched
        result.append(ego)
        return result

    def _note_source(self, source_id, used):
        """Say once per SDSM source ID whether collision prediction uses it, so
        SDSM that shows on the map but is never used for warnings is not silent."""
        if source_id in self._sources_seen:
            return
        self._sources_seen.add(source_id)
        if used:
            log(f'[collision] using SDSM from source {source_id!r} ({self.source})')
        else:
            system = source_of(source_id)
            log(f'[collision] SDSM from source {source_id!r} ({system or "unknown sensor system"}) is shown '
                  f'on the map but NOT used for collision warnings: COLLISION_SOURCE={self.source}. '
                  f'Only source IDs starting with O (ouster), M (msight) or D (derq) can be used.')

    def _from_other_intersection(self, site, frame):
        """Ignore SDSM whose sensor position is clearly at a different intersection."""
        lat, lon = frame.get('lat'), frame.get('lon')
        if not isinstance(lat, (int, float)) or not isinstance(lon, (int, float)) or (lat == 0 and lon == 0):
            return False
        return distance_m(lat, lon, site.map.lat, site.map.lon) > 2 * config.COLLISION_SITE_RADIUS_M

    def process(self, hex_str: str, frame: dict, received_at: float | None = None):
        """
        Runs the whole algorithm on one SDSM message.

        hex_str     the raw SDSM (the lab's parser decodes it again, in map metres)
        frame       the same SDSM already decoded for the UI (source ID, lat/lon, objects)
        received_at when it arrived (time.time() if not given)

        Returns (conflicts, the UI frame they belong to). conflicts is a list of
        dicts, one per active warning, 'kind' = 'vru' (pedestrian/cyclist) or
        'vehicle'. Most messages return [] (nothing to warn about, or a step below
        stopped early). Because step 5 waits for the next time slot before
        processing one, the frame returned is the PREVIOUS SDSM, the one the
        conflicts were computed from.
        """
        received_at = time.time() if received_at is None else received_at
        # 1. ignore other sensors and other intersections
        if source_of(frame.get('source_id')) != self.source:
            self._note_source(frame.get('source_id'), used=False)
            return [], frame
        self._note_source(frame.get('source_id'), used=True)
        site = self._current_site()
        if site is None or self._from_other_intersection(site, frame):
            return [], frame

        # 2. decode into objects with positions in map meters
        parsed = self._parse(site, hex_str, received_at)
        if parsed is None:
            return [], frame
        file_ts, sdsm_ts, objects, _ = parsed
        if not objects:
            return [], frame

        # 3. check the SDSM clock: restart after a jump or long gap, skip late packets
        if site.last_sdsm_ts is not None:
            if sdsm_ts < site.last_sdsm_ts - _RESET_BACKWARD_S or sdsm_ts > site.last_sdsm_ts + _RESET_GAP_S:
                site = self._switch_to(site.name, restart=True)  # restart tracking from scratch
            elif sdsm_ts < site.last_sdsm_ts:
                return [], frame  # late packet
        site.last_sdsm_ts = sdsm_ts

        # 4. ID 0 is reserved for this car, so rename a sensor object that uses it
        for obj in objects:
            if obj.traj_id == EGO_TRAJ_ID:
                obj.traj_id = _SDSM_ID_ZERO_ALIAS

        # 5. merge messages that belong to the same moment
        # the merger returns the *previous* time slot once a new one starts
        merged = site.merger.push(file_ts, sdsm_ts, objects)
        previous_frame, site.pending_frame = site.pending_frame, frame
        if merged is None:
            return [], frame
        self.last_frame_time = merged.timestamp

        # 6. replace this car's SDSM detection with its GPS position.
        #    The sensor sees this car too; without this it would be two objects
        #    (the GPS one and the sensor's), and the sensor's copy would sit on
        #    this car's own path. No recent GPS (COLLISION_EGO_MAX_AGE_S) means
        #    ego is None: nothing below can warn THIS car.
        ego = self._ego_at(site, merged.timestamp)
        if ego is not None:
            merged.objects = self._substitute_ego(merged.objects, ego)

        # 7. the lab's preprocessor (collision_engine/warning/preprocessing/), per object:
        #    - Kalman filter: smoothed position, speed and heading over time; an
        #      object is only used after warmup_frames (5) frames
        #    - lane matching: which lanelet of the map it is in
        #    - movement: STOP below stopped_speed (1.0 m/s, vehicles AND pedestrians),
        #      RIGHT_TURN / LEFT_TURN from the lane it is in, else lane keeping
        #    - prediction: obj.predicted_paths, [(t, x, y), ...] every 0.1 s for 5 s;
        #      vehicles along their lane route at max(speed, 4.5 m/s), pedestrians in a
        #      straight line at their current velocity
        tracked = site.preprocessor.process(merged)
        self._display_headings = self._tracked_headings(tracked, site)

        # 8. the lab's pedestrian check (warning/conflict/warning_generator.py and
        #    conflict_detector.py): every moving vehicle with a turn path vs every
        #    moving pedestrian, not only this car. A pair is a conflict when their
        #    predicted positions come within spatial_threshold (2 m), the pedestrian
        #    walks toward the crossing point, they cross at >= 30 degrees, and no other
        #    vehicle is on the vehicle's path in between. Each ConflictPair carries the
        #    time to conflict (when the first of the two reaches the crossing point).
        all_conflicts = site.engine.process(tracked, merged.timestamp)

        # 9. keep conflicts that are soon enough (ttc_threshold, 5 s), and where the
        #    vehicle is this car (or, with COLLISION_SCOPE=all, any vehicle)
        keep_others = config.COLLISION_SCOPE == 'all'
        kept = [
            c for c in all_conflicts
            if c.time_to_conflict <= site.ttc_threshold
            and ((c.vehicle_id == EGO_TRAJ_ID and ego is not None) or (keep_others and c.vehicle_id != EGO_TRAJ_ID))
        ]
        # 10. work out which warnings are new (is_new: the listener logs one line
        #     when a warning starts, not every frame)
        snapshot = site.state.update(kept)
        conflicts = []
        by_id = {o.traj_id: o for o in tracked}
        # 11. collect what the UI needs to draw each warning
        for c in snapshot.active_conflicts:
            ru = by_id.get(c.vru_id)
            vehicle_ru = by_id.get(c.vehicle_id)
            lat, lon = site.to_latlon(c.vru_x, c.vru_y)
            vehicle_lat, vehicle_lon = site.to_latlon(c.vehicle_x, c.vehicle_y)
            # the X on the map, from that vehicle's own predicted turn (right or
            # left); if there is no path to use, put it on the VRU
            meet = _meeting_point(_predicted_path(vehicle_ru, c.route_type),
                                  _predicted_path(ru, 'constant_velocity')) or (c.vru_x, c.vru_y)
            meet_lat, meet_lon = site.to_latlon(*meet)
            conflicts.append({
                'kind': 'vru',
                'involves_you': c.vehicle_id == EGO_TRAJ_ID,
                'turn': 'left' if c.route_type == 'left_turn' else 'right',
                'vehicle': {
                    # undo step 4, so the UI gets the ID the sensor sent; this car is None
                    'id': None if c.vehicle_id == EGO_TRAJ_ID else (0 if c.vehicle_id == _SDSM_ID_ZERO_ALIAS else c.vehicle_id),
                    'lat': vehicle_lat,
                    'lon': vehicle_lon,
                },
                'vru': {
                    # undo step 4, so the UI gets the ID the sensor sent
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
                'conflict_point': {'lat': meet_lat, 'lon': meet_lon},
                'warning_circle': self._warning_circle(site, c),
            })
        # 12. vehicle-to-vehicle (ours, vehicle_conflict.py): this car's predicted turn
        #     vs every other moving vehicle's predicted path, using the same paths
        #     step 7 made (the turning car's re-timed if it is speeding up, the other
        #     car's left out where it couldn't drive them at its speed). Warns on a
        #     crossing whose two passing moments are under V2V_CROSS_GAP_S apart, or a
        #     merge into one lane where the one coming in second would have to brake
        #     harder than V2V_MERGE_BRAKE_MS2, either within 5 s.
        if config.COLLISION_V2V:
            conflicts += self._vehicle_conflicts(site, tracked, by_id, ego, keep_others, merged.timestamp)
        return conflicts, previous_frame or frame

    @staticmethod
    def _add_straight_paths(site, tracked, skip=None):
        """For the vehicle check only: a vehicle classified as turning right just
        because its lane allows it (every car in a straight-or-right lane is, so the
        lab's predictor only gives it the right turn) may as well be going straight:
        its straight-on-in-lane path, from the lab's predictor told it is not slowing
        down, goes in ru.v2v_straight (vehicle_conflict._prepared_paths uses it)."""
        pre = site.preprocessor
        predictor = getattr(pre, '_traj_predictor', None)
        if predictor is None:
            return
        for ru in tracked:
            ru.v2v_straight = None
            if (ru.traj_id == skip or ru.category in _VRU_CATEGORIES or ru.map_info is None
                    or getattr(ru, 'movement', None) != BehaviorType.RIGHT_TURN or ru.speed < pre._stopped_speed):
                continue
            paths = predictor.predict_for_vehicle(
                ru.x, ru.y, ru.speed, ru.map_info.lane_id, pre._horizon, pre._dt,
                kf_vel_x=ru.sensor_data.get('vel_x', 0.0), kf_vel_y=ru.sensor_data.get('vel_y', 0.0),
                is_decelerating=False)
            ru.v2v_straight = [p for p in paths if p.route_type == 'straight']

    def _vehicle_conflicts(self, site, tracked, by_id, ego, keep_others, timestamp):
        """Turning vehicles vs other moving vehicles (vehicle_conflict.py), for the
        UI in the same shape as the VRU conflicts, with 'kind': 'vehicle'."""
        # with COLLISION_SCOPE=ego only this car's turn is checked (much less work)
        accels = site.speeds.update(tracked, timestamp)
        self._add_straight_paths(site, tracked, skip=None if keep_others else EGO_TRAJ_ID)
        found = find_vehicle_conflicts(tracked, site.ttc_threshold, config.V2V_CROSS_GAP_S,
                                       config.V2V_MERGE_BRAKE_MS2, site.vehicle_size,
                                       turning_ids=None if keep_others else {EGO_TRAJ_ID},
                                       accels=accels)
        # this car only as the turning vehicle, and only with its GPS; with
        # COLLISION_SCOPE=all also pairs of other vehicles
        found = [c for c in found
                 if (c.vehicle_id == EGO_TRAJ_ID and ego is not None)
                 or (keep_others and EGO_TRAJ_ID not in (c.vehicle_id, c.other_id))]
        active, new_keys = site.v2v.update(found, timestamp)

        def sensor_id(traj_id):
            # undo step 4, so the UI gets the ID the sensor sent; this car is None
            return None if traj_id == EGO_TRAJ_ID else (0 if traj_id == _SDSM_ID_ZERO_ALIAS else traj_id)

        out = []
        for c in active:
            other = by_id.get(c.other_id)
            (vx, vy), (ox, oy) = c.vehicle_xy, c.other_xy
            vehicle_lat, vehicle_lon = site.to_latlon(vx, vy)
            other_lat, other_lon = site.to_latlon(ox, oy)
            point_lat, point_lon = site.to_latlon(*c.point)
            circle_lat, circle_lon = site.to_latlon((vx + ox) / 2, (vy + oy) / 2)
            out.append({
                'kind': 'vehicle',
                'involves_you': c.vehicle_id == EGO_TRAJ_ID,
                'turn': 'left' if c.route_type == 'left_turn' else 'right',
                'conflict': c.kind,              # 'crossing' or 'merge'
                'vehicle': {'id': sensor_id(c.vehicle_id), 'lat': vehicle_lat, 'lon': vehicle_lon},
                'other': {
                    'id': sensor_id(c.other_id),
                    'lat': other_lat,
                    'lon': other_lon,
                    'speed': round(other.speed, 2) if other is not None else 0.0,
                    'heading_deg': round((90.0 - math.degrees(other.heading)) % 360, 1) if other is not None else 0.0,
                },
                'time_to_conflict': c.time_to_conflict,
                'gap_s': c.gap_s,
                # merge only: braking the one coming in second needs, or side by side (no room to brake into)
                'brake_ms2': None if c.brake_ms2 is None or math.isinf(c.brake_ms2) else c.brake_ms2,
                'side_by_side': c.brake_ms2 is not None and math.isinf(c.brake_ms2),
                'is_new': c.key in new_keys,
                'intersection': site.name,
                'conflict_point': {'lat': point_lat, 'lon': point_lon},
                'warning_circle': {'lat': circle_lat, 'lon': circle_lon,
                                   'radius_m': round(math.hypot(vx - ox, vy - oy), 2)},
            })
        return out
