"""
Warning signal generation — stateful conflict detection pipeline.

WarningEngine expects RoadUserPoint objects that have already been enriched
by StreamPreprocessor (warning/preprocessing/preprocessor.py):

    obj.predicted_paths  : List[PredictedPath]  — pre-computed future paths
    obj.movement         : BehaviorType          — per-timestamp movement state
    obj.map_info         : MapInfo | None        — matched lanelet
    obj.sensor_data['kf_age']  : int             — Kalman filter age (frames)
    obj.sensor_data['vel_x/y'] : float           — KF velocity components

Usage (real-time)
-----------------
    preprocessor = StreamPreprocessor(map_obj=map_obj, ...)
    engine       = WarningEngine(...)

    for frame in sdsm_stream:
        objects  = preprocessor.process(frame)
        warnings = engine.process(objects, frame.timestamp)

Usage (batch)
-------------
    preprocessor = StreamPreprocessor(map_obj=map_obj, tm_max_frames=None)
    for frame in stream_sdsm_file(path, map_obj):
        preprocessor.process(frame)

    engine = WarningEngine(...)
    all_conflicts = engine.process_tm(preprocessor.tm)

Batch convenience wrapper
--------------------------
    conflicts, tm = generate_warnings("sdsm_log.txt", map_obj=map_obj)
"""
import math
from typing import Dict, List, Optional, Tuple

from msight_base.behavior import BehaviorType
from msight_base.road_user import RoadUserPoint, RoadUserCategory
from msight_base.trajectory import TrajectoryManager

from .conflict_detector import ConflictPair, detect_rt_conflicts, detect_conflicts


# --------------------------------------------------------------------------- #
# WarningEngine
# --------------------------------------------------------------------------- #

class WarningEngine:
    """
    Stateful conflict detector.  Consumes pre-enriched RoadUserPoint objects
    from StreamPreprocessor and returns conflict warnings.

    Parameters
    ----------
    map_obj:
        Loaded Map object.  If None, falls back to constant-velocity conflict
        detection on all vehicle–VRU pairs (no map required).
    spatial_threshold:
        Maximum predicted separation (m) to flag a conflict.
    kf_warmup_frames:
        Minimum kf_age a track must have before entering conflict detection.
    stopped_speed:
        Speed (m/s) below which a vehicle is not added to the right-turn set.
    vru_moving_speed:
        Minimum VRU speed (m/s) required to flag a conflict.
    vehicle_length, vehicle_width, vru_length, vru_width:
        Default bounding-box sizes when obj.length / obj.width are None.
    enable_vehicle_blocking:
        When True, suppress warnings where another vehicle blocks the path.
    """

    def __init__(
        self,
        map_obj=None,
        spatial_threshold: float = 3.0,
        kf_warmup_frames: int = 5,
        vehicle_length: float = 4.0,
        vehicle_width: float = 1.5,
        vru_length: float = 0.5,
        vru_width: float = 0.5,
        enable_vehicle_blocking: bool = True,
        min_crossing_angle_deg: float = 30.0,
    ):
        self._map_obj = map_obj
        self.spatial_threshold = spatial_threshold
        self._kf_warmup = kf_warmup_frames
        self._enable_vehicle_blocking = enable_vehicle_blocking
        self._min_crossing_angle_deg = min_crossing_angle_deg
        self._veh_dims = (vehicle_length, vehicle_width)
        self._vru_dims = (vru_length, vru_width)

        # Persistent warnings: keyed by (vehicle_id, vru_id)
        self._active_warnings: Dict[Tuple[int, int], ConflictPair] = {}

    # ------------------------------------------------------------------ #
    # Public API
    # ------------------------------------------------------------------ #

    def process(
        self,
        objects: List[RoadUserPoint],
        timestamp: float,
    ) -> List[ConflictPair]:
        """
        Process one frame of preprocessed objects and return active conflicts.

        objects must carry predicted_paths, movement, and kf_age / vel_x / vel_y
        in sensor_data (set by StreamPreprocessor).
        """
        # veh_rt_trajs items: (veh_id, route_type, pts, blocking_lane_ids)
        # vru_trajs   items: (vru_id, cv_pts, vel_x, vel_y)
        veh_rt_trajs:    List[Tuple[int, str, List, set]]       = []
        vru_trajs:       List[Tuple[int, List, float, float]]   = []
        veh_positions:   Dict[int, Tuple[float, float]]         = {}
        vru_positions:   Dict[int, Tuple[float, float]]         = {}
        veh_sizes:       Dict[int, Tuple[float, float]]         = {}
        vru_sizes:       Dict[int, Tuple[float, float]]         = {}
        vehicle_lane_ids: Dict[int, int]                        = {}

        for ru in objects:
            warmed_up = ru.sensor_data.get('kf_age', 0) >= self._kf_warmup
            is_vru = ru.category in {RoadUserCategory.PEDESTRIAN,
                                     RoadUserCategory.BICYCLE,
                                     RoadUserCategory.UNKNOWN}
            predicted_paths = getattr(ru, 'predicted_paths', None) or []

            if is_vru:
                if warmed_up:
                    movement = getattr(ru, 'movement', None)
                    if movement == BehaviorType.STOP:
                        continue
                    cv_pts = next(
                        (p.points for p in predicted_paths if p.route_type == 'constant_velocity'),
                        None,
                    )
                    if cv_pts:
                        vel_x = ru.sensor_data.get('vel_x', 0.0)
                        vel_y = ru.sensor_data.get('vel_y', 0.0)
                        vru_trajs.append((ru.traj_id, cv_pts, vel_x, vel_y))
                    vru_positions[ru.traj_id] = (ru.x, ru.y)
                    vru_sizes[ru.traj_id] = (
                        ru.length if ru.length is not None else self._vru_dims[0],
                        ru.width  if ru.width  is not None else self._vru_dims[1],
                    )
            else:
                if warmed_up:
                    lane_id = ru.map_info.lane_id if ru.map_info is not None else None
                    if lane_id is not None:
                        vehicle_lane_ids[ru.traj_id] = lane_id
                    movement = getattr(ru, 'movement', None)
                    if movement != BehaviorType.STOP:
                        # msight_onboard_ui: left-turn paths too (only produced when the
                        # predictor's predict_left_turns option is on); the conflict
                        # check itself works on any turning path
                        for rtype in ('right_turn', 'left_turn'):
                            rt_pts = next(
                                (p.points for p in predicted_paths if p.route_type == rtype),
                                None,
                            )
                            if not rt_pts:
                                continue
                            # Blocking candidates must be on the same lane or a successor
                            blocking_lane_ids: set = set()
                            if lane_id is not None and self._map_obj is not None:
                                blocking_lane_ids.add(lane_id)
                                for s in self._map_obj.get_successors(lane_id):
                                    blocking_lane_ids.add(s)
                            veh_rt_trajs.append((ru.traj_id, rtype, rt_pts, blocking_lane_ids))
                    veh_positions[ru.traj_id] = (ru.x, ru.y)
                    veh_sizes[ru.traj_id] = (
                        ru.length if ru.length is not None else self._veh_dims[0],
                        ru.width  if ru.width  is not None else self._veh_dims[1],
                    )

        # Conflict detection
        if veh_rt_trajs and vru_trajs:
            new_conflicts = detect_rt_conflicts(
                veh_rt_trajs, vru_trajs,
                veh_positions, vru_positions,
                timestamp=timestamp,
                spatial_threshold=self.spatial_threshold,
                enable_vehicle_blocking=self._enable_vehicle_blocking,
                vehicle_sizes=veh_sizes,
                vru_sizes=vru_sizes,
                min_crossing_angle_deg=self._min_crossing_angle_deg,
                vehicle_lane_ids=vehicle_lane_ids,
            )
        elif self._map_obj is None:
            new_conflicts = detect_conflicts(objects, timestamp, self.spatial_threshold)
        else:
            new_conflicts = []

        # Update persistent warnings
        veh_traj_map = {vid: pts for vid, _, pts, _ in veh_rt_trajs}

        for c in new_conflicts:
            self._active_warnings[(c.vehicle_id, c.vru_id)] = c

        new_conflict_keys = {(c.vehicle_id, c.vru_id) for c in new_conflicts}
        for key in list(self._active_warnings):
            if key in new_conflict_keys:
                continue
            vid, uid = key
            v_pts = veh_traj_map.get(vid)
            u_pos = vru_positions.get(uid)
            if v_pts is None or u_pos is None:
                del self._active_warnings[key]
                continue
            ux, uy = u_pos
            path_dist = min(
                math.sqrt((vx - ux) ** 2 + (vy - uy) ** 2)
                for _, vx, vy in v_pts
            )
            veh_r = math.sqrt(sum((d / 2) ** 2 for d in veh_sizes.get(vid, self._veh_dims)))
            vru_r = math.sqrt(sum((d / 2) ** 2 for d in vru_sizes.get(uid, self._vru_dims)))
            adjusted = max(0.0, path_dist - veh_r - vru_r)
            if adjusted > self.spatial_threshold:
                del self._active_warnings[key]
            else:
                c = self._active_warnings[key]
                vx0, vy0 = veh_positions.get(vid, (c.vehicle_x, c.vehicle_y))
                self._active_warnings[key] = ConflictPair(
                    timestamp=timestamp,
                    vehicle_id=vid, vru_id=uid,
                    route_type=c.route_type,
                    time_to_conflict=c.time_to_conflict,
                    min_distance=adjusted,
                    vehicle_x=vx0, vehicle_y=vy0,
                    vru_x=ux, vru_y=uy,
                )

        return list(self._active_warnings.values())

    def process_tm(self, tm: TrajectoryManager) -> List[ConflictPair]:
        """Process all frames in a pre-built TrajectoryManager."""
        all_conflicts: List[ConflictPair] = []
        for step in tm.steps:
            frame = tm.step_to_frame_map[step]
            all_conflicts.extend(self.process(list(frame.objects), frame.timestamp))
        return all_conflicts


# --------------------------------------------------------------------------- #
# Batch convenience wrapper
# --------------------------------------------------------------------------- #

def generate_warnings(
    sdsm_filepath: str,
    map_obj=None,
    spatial_threshold: float = 3.0,
    horizon: float = 5.0,
    dt: float = 0.1,
    kf_max_missed: int = 15,
    kf_r_std: float = 0.5,
    kf_acc_std: float = 1.0,
    tm_max_frames: Optional[int] = None,
    sdsm_offset: Tuple[float, float] = (0.0, 0.0),
    sdsm_rotate_angle_deg: float = 0.0,
    kf_warmup_frames: int = 5,
    stopped_speed: float = 0.5,
    assume_rt_on_rt_allowed_lane: bool = True,  # kept for API compat; always True now
    verbose: bool = True,
) -> Tuple[List[ConflictPair], TrajectoryManager]:
    """
    Process an entire SDSM log file and return all conflict pairs.

    Phase 1 — preprocessing: KF smoothing, map matching, movement
              classification, and trajectory prediction via StreamPreprocessor.
    Phase 2 — conflict detection: WarningEngine iterates the TrajectoryManager.
    """
    from warning.preprocessing import StreamPreprocessor
    from warning.preprocessing.sdsm_parser import stream_sdsm_file

    if verbose:
        print(f"[1/2] Preprocessing {sdsm_filepath} ...")

    preprocessor = StreamPreprocessor(
        map_obj=map_obj,
        kf_max_missed_frames=kf_max_missed,
        kf_r_std=kf_r_std,
        kf_acc_std=kf_acc_std,
        tm_max_frames=tm_max_frames,
        stopped_speed=stopped_speed,
        prediction_horizon=horizon,
        prediction_dt=dt,
        kf_warmup_frames=kf_warmup_frames,
    )

    n_frames = 0
    for frame in stream_sdsm_file(
        sdsm_filepath, map_obj,
        offset=sdsm_offset,
        rotate_angle_deg=sdsm_rotate_angle_deg,
    ):
        preprocessor.process(frame)
        n_frames += 1

    if verbose:
        print(f"[2/2] Generating warnings over {n_frames} frames ...")

    engine = WarningEngine(
        map_obj=map_obj,
        spatial_threshold=spatial_threshold,
        kf_warmup_frames=kf_warmup_frames,
    )
    all_conflicts = engine.process_tm(preprocessor.tm)

    if verbose:
        n_rt = sum(1 for c in all_conflicts if c.route_type == "right_turn")
        print(f"Done.  {n_frames} frames, {len(all_conflicts)} conflict pairs "
              f"({n_rt} right-turn, {len(all_conflicts) - n_rt} CV fallback).")

    return all_conflicts, preprocessor.tm
