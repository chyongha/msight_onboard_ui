"""
Multi-object Kalman filter tracker backed by a TrajectoryManager.

Since SDSM sensors assign persistent object IDs within each session, we use
the SDSM objectID (stored as RoadUserPoint.traj_id) directly as the track key
— no Hungarian matching needed.  The Kalman filter smooths positions and
estimates velocity; raw SDSM speed is unreliable (163.82 m/s = unavailable).

Input positions are expected in map-local coordinates (metres from map centre),
as produced by sdsm_parser.stream_sdsm_file.

State vector: [x, y, vx, vy]  (map-local coords)
Observation:  [x, y]          (position only)

Each update cycle publishes the active tracks as RoadUserPoint objects into
self.tm (a TrajectoryManager).  Callers may mutate the returned objects
(heading override, poly_box, pred_trajectory) in-place; those changes are
automatically visible through self.tm since it holds the same references.
"""
import math
from dataclasses import dataclass
from typing import Dict, List, Optional

import numpy as np

from msight_base.road_user import RoadUserPoint, RoadUserCategory
from msight_base.trajectory import TrajectoryManager


def _patched_delete_earliest_frame(self):
    # msight_base bug: duplicate timestamps cause timestamp_to_frame_map to be
    # overwritten by the later frame, so the earlier frame's deletion removes
    # the entry that belongs to the later frame → KeyError on the later deletion.
    # Fix: only remove the map entry when it still points to this frame.
    if not self.frames:
        raise ValueError("No frames to delete")
    step = self.frames[0].step
    for obj in self.frames[0].objects:
        if obj.traj is not None:
            obj.traj.remove_object(step)
    ts = self.frames[0].timestamp
    if ts is not None:
        if self.timestamp_to_frame_map.get(ts) is self.frames[0]:
            del self.timestamp_to_frame_map[ts]
        self.timestamps.remove(ts)
    del self.step_to_frame_map[step]
    self.steps.remove(step)
    for traj in self.trajectories:
        if len(traj.objects) == 0:
            self.remove_traj(traj)
    self.frames.pop(0)


TrajectoryManager.delete_earliest_frame = _patched_delete_earliest_frame


@dataclass
class _KFData:
    """Internal per-track Kalman state — not part of the public API."""
    category: RoadUserCategory
    state: np.ndarray        # [x, y, vx, vy] in map-local coords (m, m/s)
    cov: np.ndarray          # 4×4 covariance matrix
    last_timestamp: float
    missed_frames: int = 0
    age: int = 0
    length: Optional[float] = None
    width: Optional[float] = None
    heading_deg: Optional[float] = None  # SDSM/BSM heading, deg CW from North


def _normalize_heading_deg(raw_heading: Optional[float]) -> Optional[float]:
    if raw_heading is None:
        return None
    return float(raw_heading) % 360.0


# --------------------------------------------------------------------------- #
# Kalman filter matrices (static parts)
# --------------------------------------------------------------------------- #
_H = np.array([[1, 0, 0, 0],
               [0, 1, 0, 0]], dtype=float)

_P0 = np.diag([1.0, 1.0, 9.0, 9.0])


def _make_F(dt: float) -> np.ndarray:
    return np.array([
        [1, 0, dt, 0],
        [0, 1, 0, dt],
        [0, 0, 1,  0],
        [0, 0, 0,  1],
    ], dtype=float)


def _make_Q(dt: float, acc_var: float) -> np.ndarray:
    """Discrete white-noise acceleration model."""
    dt2, dt3, dt4 = dt ** 2, dt ** 3, dt ** 4
    return np.array([
        [dt4 / 4, 0,       dt3 / 2, 0      ],
        [0,       dt4 / 4, 0,       dt3 / 2],
        [dt3 / 2, 0,       dt2,     0      ],
        [0,       dt3 / 2, 0,       dt2    ],
    ], dtype=float) * acc_var


# --------------------------------------------------------------------------- #
# Tracker
# --------------------------------------------------------------------------- #
class KalmanTracker:
    """
    Multi-object tracker backed by per-object Kalman filters.

    Expects input positions in map-local coordinates (metres from map centre),
    as produced by sdsm_parser.stream_sdsm_file with a map_obj provided.

    Each call to update() produces RoadUserPoint objects with KF-smoothed
    position and velocity, and adds them as a new frame to self.tm.
    Callers can mutate the returned objects in-place (heading override,
    poly_box, pred_trajectory) — changes are reflected in self.tm.

    RoadUserPoint.sensor_data keys set by this tracker:
        vel_x       : float  — KF velocity x component (m/s)
        vel_y       : float  — KF velocity y component (m/s)
        kf_age      : int    — frames successfully observed
        kf_tracked  : True
        heading_deg : float | None — SDSM/BSM heading, deg CW from North

    Parameters
    ----------
    max_missed_frames:
        Delete a track after this many consecutive unobserved frames.
    r_std:
        Position measurement noise std dev (metres).  Lidar ≈ 0.3–0.5 m.
    acc_std:
        Process noise — expected acceleration std dev (m/s²).
    tm_max_frames:
        Maximum frames kept in the TrajectoryManager (oldest are evicted).
    """

    def __init__(
        self,
        max_missed_frames: int = 15,
        r_std: float = 0.5,
        acc_std: float = 1.0,
        tm_max_frames: int = 300,
    ):
        self._max_missed = max_missed_frames
        self._R = np.eye(2) * r_std ** 2
        self._acc_var = acc_std ** 2
        self._tracks: Dict[int, _KFData] = {}
        self.tm = TrajectoryManager(max_frames=tm_max_frames)
        self._step = 0

    # ------------------------------------------------------------------ #
    # Public API
    # ------------------------------------------------------------------ #
    def update(
        self,
        detections: List[RoadUserPoint],
        timestamp: float,
    ) -> List[RoadUserPoint]:
        """
        One tracking cycle:
          1. Predict all existing tracks forward to `timestamp`.
          2. Update tracks matched by SDSM objectID (traj_id).
          3. Create new tracks for unseen IDs.
          4. Increment missed counter for absent tracks; delete stale ones.
          5. Build RoadUserPoint objects from KF state and add to self.tm.

        Returns the list of RoadUserPoint objects for the current frame.
        """
        seen_ids = {det.traj_id for det in detections}

        # --- Predict all existing tracks to current timestamp ---
        for kf in self._tracks.values():
            dt = max(timestamp - kf.last_timestamp, 1e-3)
            self._kf_predict(kf, dt)
            kf.last_timestamp = timestamp

        # --- Update / create ---
        for det in detections:
            if det.traj_id in self._tracks:
                kf = self._tracks[det.traj_id]
                self._kf_update(kf, det.x, det.y)
                kf.missed_frames = 0
                kf.last_timestamp = timestamp
                kf.category = det.category
                kf.age += 1
                self._update_heading(kf, getattr(det, "heading", None))
                if det.length is not None:
                    kf.length = det.length
                if det.width is not None:
                    kf.width = det.width
            else:
                self._tracks[det.traj_id] = self._init_track(
                    det.category, det.x, det.y, timestamp,
                    det.length, det.width, getattr(det, "heading", None),
                )

        # --- Handle missing tracks ---
        stale = []
        for obj_id, kf in self._tracks.items():
            if obj_id not in seen_ids:
                kf.age += 1
                kf.missed_frames += 1
                if kf.missed_frames > self._max_missed:
                    stale.append(obj_id)
        for obj_id in stale:
            del self._tracks[obj_id]

        # --- Build RoadUserPoint objects and publish to TM ---
        active: List[RoadUserPoint] = []
        for obj_id, kf in self._tracks.items():
            active.append(self._build_ru(obj_id, kf, timestamp))

        for ru in active:
            self.tm.add_object(ru, traj_id=ru.traj_id, step=self._step,
                               timestamp=timestamp)
        self._step += 1

        return active

    def active_tracks(self) -> List[RoadUserPoint]:
        if not self.tm.frames:
            return []
        return list(self.tm.last_frame.objects)

    # ------------------------------------------------------------------ #
    # Internal helpers
    # ------------------------------------------------------------------ #
    def _init_track(
        self,
        category: RoadUserCategory,
        x: float, y: float, ts: float,
        length: Optional[float] = None,
        width: Optional[float] = None,
        heading: Optional[float] = None,
    ) -> _KFData:
        return _KFData(
            category=category,
            state=np.array([x, y, 0.0, 0.0], dtype=float),
            cov=_P0.copy(),
            last_timestamp=ts,
            length=length,
            width=width,
            heading_deg=_normalize_heading_deg(heading),
        )

    def _update_heading(self, kf: _KFData, raw_heading: Optional[float]) -> None:
        meas = _normalize_heading_deg(raw_heading)
        if meas is not None:
            kf.heading_deg = meas

    def _kf_predict(self, kf: _KFData, dt: float) -> None:
        F = _make_F(dt)
        Q = _make_Q(dt, self._acc_var)
        kf.state = F @ kf.state
        kf.cov = F @ kf.cov @ F.T + Q

    def _kf_update(self, kf: _KFData, meas_x: float, meas_y: float) -> None:
        z = np.array([meas_x, meas_y])
        innov = z - _H @ kf.state
        S = _H @ kf.cov @ _H.T + self._R
        K = kf.cov @ _H.T @ np.linalg.inv(S)
        kf.state = kf.state + K @ innov
        kf.cov = (np.eye(4) - K @ _H) @ kf.cov

    def _build_ru(self, obj_id: int, kf: _KFData, timestamp: float) -> RoadUserPoint:
        vx, vy = float(kf.state[2]), float(kf.state[3])
        speed = math.sqrt(vx ** 2 + vy ** 2)
        return RoadUserPoint(
            x=float(kf.state[0]),
            y=float(kf.state[1]),
            speed=speed,
            heading=math.atan2(vy, vx),
            category=kf.category,
            length=kf.length,
            width=kf.width,
            confidence=1.0,
            traj_id=obj_id,
            timestamp=timestamp,
            sensor_data={
                'vel_x': vx,
                'vel_y': vy,
                'kf_age': kf.age,
                'kf_tracked': True,
                'heading_deg': kf.heading_deg,
            },
        )
