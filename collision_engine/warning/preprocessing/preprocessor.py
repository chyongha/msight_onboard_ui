"""
StreamPreprocessor — real-time SDSM preprocessing pipeline.

Runs four stages in order for each incoming Frame:

  1. KalmanFilter     — smooth position / velocity, maintain TrajectoryManager
  2. OnlineMapMatcher — assign obj.map_info.lane_id via incremental HMM
  3. MovementClassifier — assign obj.movement (BehaviorType)
  4. TrajectoryPredictor — assign obj.predicted_paths + obj.pred_trajectory

After process() returns, all enriched RoadUserPoint objects are stored in
self.tm (TrajectoryManager) and can be read by downstream consumers such as
WarningEngine.

Usage (real-time)
-----------------
    preprocessor = StreamPreprocessor(map_obj=map_obj, ...)
    engine       = WarningEngine(...)

    for frame in sdsm_stream:
        objects  = preprocessor.process(frame)
        warnings = engine.process(objects, frame.timestamp)

Usage (batch / offline)
-----------------------
    preprocessor = StreamPreprocessor(map_obj=map_obj, tm_max_frames=None)
    for frame in stream_sdsm_file(path, map_obj):
        preprocessor.process(frame)

    engine = WarningEngine(...)
    all_conflicts = engine.process_tm(preprocessor.tm)
"""
import math
from typing import List, Optional

from msight_base.road_user import RoadUserPoint, RoadUserCategory
from msight_base.trajectory import TrajectoryManager

from .kalman_filter import KalmanTracker
from .map_matcher import OnlineMapMatcher
from .movement_classifier import MovementClassifier
from .trajectory_predictor import LaneCenterlinePredictor, PredictedPath

_VRU_CATEGORIES = {RoadUserCategory.PEDESTRIAN, RoadUserCategory.BICYCLE, RoadUserCategory.UNKNOWN}


def _make_poly_box(cx, cy, heading_rad, length, width):
    cos_h, sin_h = math.cos(heading_rad), math.sin(heading_rad)
    hl, hw = length / 2, width / 2
    return [
        (cx + dx * cos_h - dy * sin_h, cy + dx * sin_h + dy * cos_h)
        for dx, dy in [(hl, -hw), (hl, hw), (-hl, hw), (-hl, -hw)]
    ]


class StreamPreprocessor:
    """
    Stateful preprocessing pipeline for streaming road-user data.

    Parameters
    ----------
    map_obj:
        Loaded Map object.  If None, map matching, movement classification,
        and map-based trajectory prediction are skipped.
    kf_max_missed_frames:
        Frames before a track is dropped from the Kalman filter.
    kf_r_std, kf_acc_std:
        Kalman filter measurement noise and process noise std devs.
    tm_max_frames:
        Rolling window size of the TrajectoryManager (None = keep all).
    mm_candidate_num, mm_search_radius_veh, mm_search_radius_vru, mm_beam_width,
    mm_speed_turning_threshold:
        OnlineMapMatcher hyperparameters.
    lp_*:
        LaneCenterlinePredictor hyperparameters.
    stopped_speed:
        Speed (m/s) below which a road user is classified as STOP.
    prediction_horizon, prediction_dt:
        Time horizon and sampling interval for trajectory prediction.
    kf_warmup_frames:
        Minimum kf_age before a track participates in prediction.
    vehicle_length, vehicle_width, vru_length, vru_width:
        Default bounding-box sizes when obj.length / obj.width are None.
    """

    def __init__(
        self,
        map_obj=None,
        kf_max_missed_frames: int = 15,
        kf_r_std: float = 0.5,
        kf_acc_std: float = 1.0,
        tm_max_frames: Optional[int] = 300,
        mm_candidate_num: int = 5,
        mm_search_radius_veh: float = 5.0,
        mm_search_radius_vru: float = 1.0,
        mm_beam_width: int = 5,
        mm_speed_turning_threshold: float = 6.0,
        lp_max_snap_dist: float = 8.0,
        lp_heading_tolerance_deg: float = 90.0,
        lp_chain_depth: int = 10,
        lp_turning_speed_threshold: float = 5.0,
        lp_min_pred_speed: float = 4.5,
        stopped_speed: float = 0.5,
        prediction_horizon: float = 5.0,
        prediction_dt: float = 0.1,
        kf_warmup_frames: int = 5,
        vehicle_length: float = 4.0,
        vehicle_width: float = 1.5,
        vru_length: float = 0.5,
        vru_width: float = 0.5,
        build_pred_trajectory: bool = True,
        predict_left_turns: bool = False,
    ):
        self._map = map_obj
        self._stopped_speed = stopped_speed
        self._horizon = prediction_horizon
        self._dt = prediction_dt
        self._kf_warmup = kf_warmup_frames
        self._veh_dims = (vehicle_length, vehicle_width)
        self._vru_dims = (vru_length, vru_width)
        self._build_pred_trajectory = build_pred_trajectory

        self._kf = KalmanTracker(
            max_missed_frames=kf_max_missed_frames,
            r_std=kf_r_std,
            acc_std=kf_acc_std,
            tm_max_frames=tm_max_frames,
        )

        self._map_matcher: Optional[OnlineMapMatcher] = (
            OnlineMapMatcher(
                map_obj,
                candidate_num=mm_candidate_num,
                search_radius_veh=mm_search_radius_veh,
                search_radius_vru=mm_search_radius_vru,
                beam_width=mm_beam_width,
                speed_turning_threshold=mm_speed_turning_threshold,
            ) if map_obj is not None else None
        )

        self._movement_clf = MovementClassifier(
            map_obj=map_obj,
            stopped_speed=stopped_speed,
            classify_left_turns=predict_left_turns,  # msight_onboard_ui
        )

        self._traj_predictor: Optional[LaneCenterlinePredictor] = (
            LaneCenterlinePredictor(
                map_obj,
                max_snap_dist=lp_max_snap_dist,
                heading_tolerance_deg=lp_heading_tolerance_deg,
                chain_depth=lp_chain_depth,
                turning_speed_threshold=lp_turning_speed_threshold,
                min_pred_speed=lp_min_pred_speed,
                predict_left_turns=predict_left_turns,  # msight_onboard_ui
            ) if map_obj is not None else None
        )

    # ------------------------------------------------------------------ #
    # Public API
    # ------------------------------------------------------------------ #

    @property
    def tm(self) -> TrajectoryManager:
        """The TrajectoryManager holding all KF-tracked, enriched objects."""
        return self._kf.tm

    def process(self, frame) -> List[RoadUserPoint]:
        """
        Run all preprocessing stages for one SDSM frame.

        Returns the list of active RoadUserPoint objects for this frame,
        each enriched with map_info, movement, predicted_paths, poly_box,
        and pred_trajectory.  The same objects are stored in self.tm.
        """
        objects = self._kf.update(frame.objects, frame.timestamp)

        if self._map_matcher is not None:
            self._map_matcher.update(objects)

        self._movement_clf.classify(objects)
        self._enrich(objects, frame.timestamp)

        return objects

    # ------------------------------------------------------------------ #
    # Internal: heading override, poly_box, trajectory prediction
    # ------------------------------------------------------------------ #

    def _enrich(self, objects: List[RoadUserPoint], timestamp: float) -> None:
        from msight_base.behavior import BehaviorType

        for ru in objects:
            warmed_up = ru.sensor_data.get('kf_age', 0) >= self._kf_warmup
            is_vru = ru.category in _VRU_CATEGORIES
            vel_x = ru.sensor_data.get('vel_x', 0.0)
            vel_y = ru.sensor_data.get('vel_y', 0.0)
            lid = ru.map_info.lane_id if ru.map_info is not None else None
            movement = getattr(ru, 'movement', None)

            # Heading override: use lanelet direction for stopped/cold vehicles
            if not is_vru and self._traj_predictor is not None and lid is not None:
                if not warmed_up or ru.speed < self._stopped_speed:
                    h = self._traj_predictor.lanelet_heading_at(ru.x, ru.y, lid)
                    if h is not None:
                        ru.heading = h

            # Oriented bounding box
            default_l, default_w = self._vru_dims if is_vru else self._veh_dims
            length = ru.length if ru.length is not None else default_l
            width  = ru.width  if ru.width  is not None else default_w
            ru.poly_box = _make_poly_box(ru.x, ru.y, ru.heading, length, width)

            # Trajectory prediction
            if not warmed_up:
                ru.predicted_paths = []
                continue

            if is_vru:
                ru.predicted_paths = [self._cv_path(ru, vel_x, vel_y, 'constant_velocity')]
            else:
                is_rt = (movement == BehaviorType.RIGHT_TURN)
                if lid is not None and self._traj_predictor is not None and ru.speed >= self._stopped_speed:
                    paths = self._traj_predictor.predict_for_vehicle(
                        ru.x, ru.y, ru.speed, lid,
                        self._horizon, self._dt,
                        kf_vel_x=vel_x, kf_vel_y=vel_y,
                        is_decelerating=is_rt,
                    )
                    ru.predicted_paths = paths if paths else [self._cv_path(ru, vel_x, vel_y, 'straight')]
                else:
                    ru.predicted_paths = [self._cv_path(ru, vel_x, vel_y, 'straight')]

            # pred_trajectory: offline visualization only — skip in real-time to avoid GC pressure
            if self._build_pred_trajectory and ru.predicted_paths:
                vis_pts = ru.predicted_paths[0].points
                ru.pred_trajectory = [[
                    RoadUserPoint(x=px, y=py, traj_id=ru.traj_id, timestamp=timestamp + t)
                    for t, px, py in vis_pts
                ]]

    def _cv_path(
        self, ru: RoadUserPoint, vel_x: float, vel_y: float, route_type: str
    ) -> PredictedPath:
        n = round(self._horizon / self._dt) + 1
        pts = [
            (i * self._dt, ru.x + vel_x * i * self._dt, ru.y + vel_y * i * self._dt)
            for i in range(n)
        ]
        return PredictedPath(route_type=route_type, points=pts)
