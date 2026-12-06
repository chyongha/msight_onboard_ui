"""
Per-timestamp movement classification for tracked road users.

Assigns obj.movement (BehaviorType) using KF-estimated speed and the
lanelet assigned by OnlineMapMatcher (obj.map_info.lane_id).

Vehicle classification priority:
  1. STOP          — speed < stopped_speed
  2. RIGHT_TURN    — on a right-turn turning lanelet
  3. LEFT_TURN     — on a left-turn turning lanelet
  4. RIGHT_TURN    — on a right-turn-only approach lanelet (all successors turn right)
  5. RIGHT_TURN    — on a mixed approach lanelet (right turn allowed; always assume intent)
  6. LANE_KEEPING  — all other moving vehicles

VRU classification:
  STOP             — speed < stopped_speed
  CONSTANT         — otherwise
"""
from typing import List, Optional, Set

from msight_base.behavior import BehaviorType
from msight_base.road_user import RoadUserPoint, RoadUserCategory

_VRU_CATEGORIES = {RoadUserCategory.PEDESTRIAN, RoadUserCategory.BICYCLE, RoadUserCategory.UNKNOWN}


class MovementClassifier:
    """
    Stateless per-frame movement classifier.

    Parameters
    ----------
    map_obj:
        Loaded Map object.  If None, vehicles default to LANE_KEEPING.
    stopped_speed:
        Speed threshold (m/s) below which a road user is classified as STOP.
    """

    def __init__(self, map_obj=None, stopped_speed: float = 0.5, classify_left_turns: bool = False):
        self._stopped_speed = stopped_speed
        # msight_onboard_ui: also label vehicles in a dedicated left-turn lane LEFT_TURN
        self._classify_left = classify_left_turns
        self._lt_only_approach: Set[int] = set()

        self._rt_turning_lids: Set[int] = set()
        self._lt_turning_lids: Set[int] = set()
        self._rt_only_approach: Set[int] = set()  # all successors are right-turn turning lids
        self._rt_mixed_approach: Set[int] = set() # right-turn allowed, but also other movements

        if map_obj is not None:
            self._build_lane_sets(map_obj)

    # ------------------------------------------------------------------ #
    # Public API
    # ------------------------------------------------------------------ #

    def classify(self, objects: List[RoadUserPoint]) -> List[RoadUserPoint]:
        """Set obj.movement on every object in-place and return the list."""
        for obj in objects:
            obj.movement = self._classify_one(obj)
        return objects

    # ------------------------------------------------------------------ #
    # Internal
    # ------------------------------------------------------------------ #

    def _build_lane_sets(self, map_obj) -> None:
        # Turning lanelets from map attributes
        for ll in map_obj.laneletLayer:
            td = ll.attributes['turn_direction'] if 'turn_direction' in ll.attributes else ''
            if td == 'right':
                self._rt_turning_lids.add(ll.id)
            elif td == 'left':
                self._lt_turning_lids.add(ll.id)

        # msight_onboard_ui: dedicated left-turn approach lanes (every successor turns left)
        for route in getattr(map_obj, 'left_turn_routes', []):
            for lid in route['approach_lanelets']:
                succs = set(map_obj.get_successors(lid))
                if succs and all(s in self._lt_turning_lids for s in succs):
                    self._lt_only_approach.add(lid)

        # Approach lanelets from right_turn_routes
        for route in getattr(map_obj, 'right_turn_routes', []):
            rt_lid = route['turning_lanelet']
            for lid in route['approach_lanelets']:
                succs = set(map_obj.get_successors(lid))
                if succs and all(s in self._rt_turning_lids for s in succs):
                    self._rt_only_approach.add(lid)
                elif rt_lid in succs:
                    self._rt_mixed_approach.add(lid)

    def _classify_one(self, obj: RoadUserPoint) -> BehaviorType:
        if obj.speed < self._stopped_speed:
            return BehaviorType.STOP

        if obj.category in _VRU_CATEGORIES:
            return BehaviorType.CONSTANT

        lid: Optional[int] = obj.map_info.lane_id if obj.map_info is not None else None

        if lid is not None:
            if lid in self._rt_turning_lids:
                return BehaviorType.RIGHT_TURN
            if lid in self._lt_turning_lids:
                return BehaviorType.LEFT_TURN
            if self._classify_left and lid in self._lt_only_approach:
                return BehaviorType.LEFT_TURN
            if lid in self._rt_only_approach:
                return BehaviorType.RIGHT_TURN
            if lid in self._rt_mixed_approach:
                return BehaviorType.RIGHT_TURN

        return BehaviorType.LANE_KEEPING
