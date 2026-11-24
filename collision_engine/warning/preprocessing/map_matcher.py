"""
Online (streaming) HMM map matcher.

Maintains a per-track beam of (lanelet_id → log_prob) states and advances
the HMM forward pass incrementally on each frame.  This avoids the need for
a complete trajectory before assigning lanelets, making it suitable for
real-time use.

Each call to update() sets obj.map_info on every active RoadUserPoint.
"""
import math
from typing import Dict, List, Optional, Set, Tuple

import numpy as np

from msight_base.map import MapInfo, LaneSide
from msight_base.road_user import RoadUserPoint, RoadUserCategory

try:
    from lanelet2.core import BasicPoint2d
    from lanelet2.geometry import findNearest, distance as ll2_distance
    _LANELET2_AVAILABLE = True
except ImportError:
    _LANELET2_AVAILABLE = False


_VRU_CATEGORIES = {RoadUserCategory.PEDESTRIAN, RoadUserCategory.BICYCLE, RoadUserCategory.UNKNOWN}


class OnlineMapMatcher:
    """
    Incremental HMM map matcher for streaming road-user tracks.

    Parameters
    ----------
    map_obj:
        Loaded Map object with a laneletLayer.
    candidate_num:
        Number of nearest lanelets to consider at each step.
    search_radius_veh:
        Max snap distance for vehicles (metres).
    search_radius_vru:
        Max snap distance for VRUs (metres).
    beam_width:
        Number of top states kept per track (beam pruning).
    """

    def __init__(
        self,
        map_obj,
        candidate_num: int = 5,
        search_radius_veh: float = 5.0,
        search_radius_vru: float = 1.0,
        beam_width: int = 5,
        speed_turning_threshold: float = 6.0,
    ):
        self._map = map_obj
        self._candidate_num = candidate_num
        self._radius_veh = search_radius_veh
        self._radius_vru = search_radius_vru
        self._beam_width = beam_width
        self._speed_turning_threshold = speed_turning_threshold

        self._crosswalk_lids: Set[int] = {
            ll.id for ll in map_obj.laneletLayer
            if 'subtype' in ll.attributes and ll.attributes['subtype'] == 'crosswalk'
        }

        # Turning lanelets — used for speed-based lane disambiguation.
        # At branching points (approach → turning vs. straight), a low-speed vehicle
        # is more likely to be turning; heading is unreliable at low speed.
        self._turning_lids: Set[int] = {
            ll.id for ll in map_obj.laneletLayer
            if 'turn_direction' in ll.attributes and ll.attributes['turn_direction'] in ('right', 'left')
        }

        # per-track beam: traj_id → {lanelet_id: log_prob}
        self._beams: Dict[int, Dict[int, float]] = {}

        # successor / neighbor caches to speed up transition lookup
        self._succ_cache: Dict[int, Set[int]] = {}
        self._left_cache: Dict[int, Set[int]] = {}
        self._right_cache: Dict[int, Set[int]] = {}

    # ------------------------------------------------------------------ #
    # Public API
    # ------------------------------------------------------------------ #

    def update(self, objects: List[RoadUserPoint]) -> None:
        """
        Run one HMM forward step for each object and set obj.map_info.
        Dead tracks (no longer in objects) have their beam pruned.
        """
        if not _LANELET2_AVAILABLE:
            return

        active_ids = {obj.traj_id for obj in objects}
        for tid in list(self._beams):
            if tid not in active_ids:
                del self._beams[tid]

        for obj in objects:
            self._update_one(obj)

    # ------------------------------------------------------------------ #
    # Internal
    # ------------------------------------------------------------------ #

    def _update_one(self, obj: RoadUserPoint) -> None:
        is_vru = obj.category in _VRU_CATEGORIES
        radius = self._radius_vru if is_vru else self._radius_veh

        point = BasicPoint2d(obj.x, obj.y)
        raw = findNearest(self._map.laneletLayer, point, self._candidate_num)

        candidates: List[Tuple[float, int]] = []
        for dist, ll in raw:
            if dist > radius:
                continue
            if not is_vru and ll.id in self._crosswalk_lids:
                continue
            candidates.append((dist, ll.id))

        if not candidates:
            return

        prev_beam = self._beams.get(obj.traj_id)
        next_beam: Dict[int, float] = {}

        speed = getattr(obj, 'speed', None)
        for dist, curr_id in candidates:
            log_emission = self._log_emission(dist, radius)

            # Speed-based affinity: at low speed prefer turning lanelets over
            # straight ones.  Heading is unreliable at low speed so we use
            # speed as the tiebreaker at branching points.
            if not is_vru and speed is not None:
                is_turning = curr_id in self._turning_lids
                if speed < self._speed_turning_threshold and is_turning:
                    log_emission += math.log(3.0)

            if prev_beam is None:
                next_beam[curr_id] = log_emission
            else:
                best = max(
                    prev_log + math.log(self._transition(prev_id, curr_id) + 1e-20) + log_emission
                    for prev_id, prev_log in prev_beam.items()
                )
                next_beam[curr_id] = best

        # beam pruning
        if len(next_beam) > self._beam_width:
            top = sorted(next_beam.items(), key=lambda x: x[1], reverse=True)
            next_beam = dict(top[:self._beam_width])

        self._beams[obj.traj_id] = next_beam

        best_lid = max(next_beam, key=next_beam.__getitem__)
        best_dist = next((d for d, lid in candidates if lid == best_lid), 0.0)

        obj.map_info = MapInfo(
            lane_id=best_lid,
            lane_point_idx=-1,
            dis_to_lane_center=float(best_dist),
            side=LaneSide.UNKNOWN,
            related_lane_id=[],
            related_route=[],
            nearest_next_lane_point_idx=None,
        )

    def _log_emission(self, dist: float, radius: float) -> float:
        sigma = max(radius / 2.0, 0.1)
        return -0.5 * (dist / sigma) ** 2

    def _transition(self, prev_id: int, curr_id: int) -> float:
        if prev_id == curr_id:
            return 0.6
        if curr_id in self._get_successors(prev_id):
            return 0.3
        if curr_id in self._get_left(prev_id) or curr_id in self._get_right(prev_id):
            return 0.09
        return 0.01

    def _get_successors(self, lid: int) -> Set[int]:
        if lid not in self._succ_cache:
            self._succ_cache[lid] = set(self._map.get_successors(lid))
        return self._succ_cache[lid]

    def _get_left(self, lid: int) -> Set[int]:
        if lid not in self._left_cache:
            self._left_cache[lid] = set(self._map.get_left_neighbors(lid))
        return self._left_cache[lid]

    def _get_right(self, lid: int) -> Set[int]:
        if lid not in self._right_cache:
            self._right_cache[lid] = set(self._map.get_right_neighbors(lid))
        return self._right_cache[lid]
