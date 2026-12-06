"""
Map-based trajectory predictor.

For each vehicle track the predictor finds its current lanelet, then builds
predicted paths by following the lanelet centerlines:

  right_turn  — approach lane(s) → turning lanelet → departure lane
  straight    — current lane → intersection straight lane → departure lane

The vehicle's KF-estimated speed determines how far along the route it travels
in each time step.  Multiple paths are returned when both movements are possible
from the current lanelet (e.g. a shared approach lane).

For VRUs no map-based prediction is applied; constant-velocity (handled in the
warning generator) is sufficient.
"""
import math
from collections import deque
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple


@dataclass
class PredictedPath:
    route_type: str                          # 'right_turn' or 'straight'
    points: List[Tuple[float, float, float]] # (t_seconds, local_x, local_y)


# --------------------------------------------------------------------------- #
# Polyline geometry helpers
# --------------------------------------------------------------------------- #

def _cum_lengths(pts: List[Tuple[float, float]]) -> List[float]:
    s = [0.0]
    for i in range(1, len(pts)):
        dx = pts[i][0] - pts[i - 1][0]
        dy = pts[i][1] - pts[i - 1][1]
        s.append(s[-1] + math.sqrt(dx * dx + dy * dy))
    return s


def _interp_at_s(
    pts: List[Tuple[float, float]],
    cum: List[float],
    s_target: float,
) -> Tuple[float, float]:
    """Interpolate (x, y) on polyline at arc-length s_target."""
    if s_target <= cum[0]:
        return pts[0]
    if s_target >= cum[-1]:
        # Extrapolate linearly beyond the last segment
        if len(pts) >= 2:
            dx = pts[-1][0] - pts[-2][0]
            dy = pts[-1][1] - pts[-2][1]
            seg = cum[-1] - cum[-2]
            if seg > 1e-6:
                over = s_target - cum[-1]
                return (pts[-1][0] + dx / seg * over,
                        pts[-1][1] + dy / seg * over)
        return pts[-1]
    for i in range(1, len(cum)):
        if cum[i] >= s_target:
            alpha = (s_target - cum[i - 1]) / max(cum[i] - cum[i - 1], 1e-9)
            x = pts[i - 1][0] + alpha * (pts[i][0] - pts[i - 1][0])
            y = pts[i - 1][1] + alpha * (pts[i][1] - pts[i - 1][1])
            return x, y
    return pts[-1]


def _heading_diff(a: float, b: float) -> float:
    """Absolute angular difference in [0, π]."""
    return abs(math.atan2(math.sin(a - b), math.cos(a - b)))


def _project_onto_polyline(
    qx: float, qy: float,
    pts: List[Tuple[float, float]],
    cum: List[float],
) -> float:
    """Return arc-length of the closest point on the polyline to (qx, qy)."""
    best_s, best_dist2 = 0.0, math.inf
    for i in range(1, len(pts)):
        px, py = pts[i - 1]
        nx, ny = pts[i]
        dx, dy = nx - px, ny - py
        seg2 = dx * dx + dy * dy
        if seg2 < 1e-12:
            continue
        t = max(0.0, min(1.0, ((qx - px) * dx + (qy - py) * dy) / seg2))
        cx, cy = px + t * dx, py + t * dy
        d2 = (qx - cx) ** 2 + (qy - cy) ** 2
        if d2 < best_dist2:
            best_dist2 = d2
            best_s = cum[i - 1] + t * (cum[i] - cum[i - 1])
    return best_s


def _walk_polyline(
    pts: List[Tuple[float, float]],
    cum: List[float],
    start_s: float,
    speed: float,
    horizon: float,
    dt: float,
    cv_vel_x: float = 0.0,
    cv_vel_y: float = 0.0,
) -> List[Tuple[float, float, float]]:
    """
    Sample (t, x, y) walking along the polyline at `speed` m/s.
    Once the arc-length exceeds the polyline end, switch to constant-velocity
    extrapolation using (cv_vel_x, cv_vel_y) from the last on-map point.
    """
    n_steps = round(horizon / dt) + 1
    map_end = cum[-1]
    result = []
    last_map_x = last_map_y = last_map_t = None
    for i in range(n_steps):
        t = i * dt
        s = start_s + speed * t
        if s <= map_end:
            x, y = _interp_at_s(pts, cum, s)
            last_map_x, last_map_y, last_map_t = x, y, t
            result.append((t, x, y))
        else:
            # CV tail: extrapolate from the last on-map point
            if last_map_x is None:
                last_map_x, last_map_y, last_map_t = pts[-1][0], pts[-1][1], 0.0
            dt_over = t - last_map_t
            result.append((t, last_map_x + cv_vel_x * dt_over,
                               last_map_y + cv_vel_y * dt_over))
    return result


# --------------------------------------------------------------------------- #
# LaneCenterlinePredictor
# --------------------------------------------------------------------------- #

class LaneCenterlinePredictor:
    """
    Builds and caches lane centerlines from a loaded Map object, then
    generates predicted paths for vehicles given their KF-estimated state.

    Coordinates are the same local frame used by the Map (metres from the
    intersection origin) and the KalmanTracker.
    """

    def __init__(
        self,
        map_obj,
        max_snap_dist: float = 8.0,
        heading_tolerance_deg: float = 90.0,
        chain_depth: int = 10,
        turning_speed_threshold: float = 5.0,
        min_pred_speed: float = 4.5,
        predict_left_turns: bool = False,
    ):
        self._map = map_obj
        # msight_onboard_ui: optional left-turn paths (see predict_for_vehicle)
        self._predict_left = predict_left_turns
        self._MAX_SNAP_DIST = max_snap_dist
        self._HEADING_TOLERANCE = math.radians(heading_tolerance_deg)
        self._CHAIN_DEPTH = chain_depth
        self._TURNING_SPEED_THRESHOLD = turning_speed_threshold
        self._MIN_PRED_SPEED = min_pred_speed

        # Crosswalk lanelet IDs — excluded from vehicle lane matching
        self._crosswalk_lids: set = {
            ll.id for ll in map_obj.laneletLayer
            if ll.attributes["subtype"] == "crosswalk"
        }

        # Build centerline cache: lanelet_id → [(x, y), ...]  (no crosswalks)
        self._cl: Dict[int, List[Tuple[float, float]]] = {}
        for ll in map_obj.laneletLayer:
            if ll.id not in self._crosswalk_lids:
                self._cl[ll.id] = [(pt.x, pt.y) for pt in ll.centerline]

        # Flat list of (x, y, lanelet_id) for nearest-lanelet search
        self._all_pts: List[Tuple[float, float, int]] = [
            (x, y, lid)
            for lid, pts in self._cl.items()
            for x, y in pts
        ]

        # Index: approach lanelet_id → right_turn_routes that include it
        self._rt_by_approach: Dict[int, List[dict]] = {}
        self._turning_lids: set = set()
        self._approach_lids: set = set()   # precomputed from right_turn_routes
        for route in map_obj.right_turn_routes:
            for lid in route["approach_lanelets"]:
                self._rt_by_approach.setdefault(lid, []).append(route)
                self._approach_lids.add(lid)
            tid = route["turning_lanelet"]
            self._rt_by_approach.setdefault(tid, []).append(route)
            self._turning_lids.add(tid)

        # msight_onboard_ui: the same index for left_turn_routes. Left paths are
        # only predicted where the turn is certain: on the turning lanelet itself,
        # or on an approach lanelet whose every successor is a left-turn lanelet
        # (a dedicated left-turn lane; 53 of the 56 such lanes across the 15 maps).
        self._lt_by_approach: Dict[int, List[dict]] = {}
        self._lt_turning_lids: set = set()
        for route in getattr(map_obj, "left_turn_routes", []):
            for lid in route["approach_lanelets"]:
                self._lt_by_approach.setdefault(lid, []).append(route)
            tid = route["turning_lanelet"]
            self._lt_by_approach.setdefault(tid, []).append(route)
            self._lt_turning_lids.add(tid)

    # ------------------------------------------------------------------ #
    # Public API
    # ------------------------------------------------------------------ #

    def match_lanelet(
        self,
        local_x: float,
        local_y: float,
        kf_heading: Optional[float] = None,
        kf_speed: Optional[float] = None,
    ) -> Tuple[int, float]:
        """
        Match a position to the nearest lanelet.  Returns (lanelet_id, snap_dist).

        kf_heading (CCW from East, rad) filters out lanes travelling in the
        opposite direction when the vehicle is moving.  Omit for stopped vehicles.
        kf_speed (m/s) enables a low-speed tiebreaker that prefers a turning
        lanelet when the vehicle is in the overlap area of a turn and through lane.
        """
        return self._nearest_lanelet(local_x, local_y, kf_heading, kf_speed)

    def is_right_turn_only(self, lanelet_id: int) -> bool:
        """Return True if the lanelet leads exclusively to right-turn movements.

        True when the lanelet is itself a right-turn turning lanelet, or when
        every successor lanelet is a right-turn turning lanelet (dedicated lane).
        A mixed lane (right + straight/left successors) returns False.
        """
        if lanelet_id in self._turning_lids:
            return True
        succs = self._map.get_successors(lanelet_id)
        if not succs:
            return False
        return all(s in self._turning_lids for s in succs)

    def is_left_turn_certain(self, lanelet_id: int) -> bool:
        """msight_onboard_ui: True on a left-turn lanelet, or a lane leading only into one."""
        if lanelet_id in self._lt_turning_lids:
            return True
        succs = self._map.get_successors(lanelet_id)
        return bool(succs) and all(s in self._lt_turning_lids for s in succs)

    def lanelet_heading_at(self, local_x: float, local_y: float, lanelet_id: int) -> Optional[float]:
        """
        Return the pre-computed lanelet heading (CCW from East, radians) at
        the position projected onto the given lanelet centerline.
        """
        pts = self._cl.get(lanelet_id, [])
        if len(pts) < 2:
            return None
        cum = _cum_lengths(pts)
        s = _project_onto_polyline(local_x, local_y, pts, cum)
        return self._seg_heading(lanelet_id, pts, cum, s)

    def predict_for_vehicle(
        self,
        local_x: float,
        local_y: float,
        kf_speed: float,
        lanelet_id: int,
        horizon: float = 5.0,
        dt: float = 0.1,
        kf_vel_x: float = 0.0,
        kf_vel_y: float = 0.0,
        is_decelerating: bool = False,
    ) -> List[PredictedPath]:
        """
        Return predicted paths for a vehicle pre-matched to `lanelet_id`.

        For approach lanelets that allow both right-turn and through movements,
        the predicted direction is resolved here:
          - decelerating → right-turn path only (turn intent inferred)
          - not decelerating → straight path only

        For right-turn-only lanelets both a right-turn and straight path are
        returned (straight acts as the CV fallback in the visualiser).
        For all other lanelets the normal both-paths logic applies.

        Once the prediction extends past the end of the mapped polyline,
        constant-velocity (kf_vel_x, kf_vel_y) is used for the remainder.
        """
        speed = max(abs(kf_speed), self._MIN_PRED_SPEED)
        paths: List[PredictedPath] = []

        # msight_onboard_ui: a vehicle that can only be turning left gets its
        # left-turn path(s) and nothing else
        if self._predict_left and self.is_left_turn_certain(lanelet_id):
            for route in self._lt_by_approach.get(lanelet_id, []):
                polyline = self._rt_polyline(lanelet_id, route)  # same chain logic works for either turn
                if len(polyline) < 2:
                    continue
                cum = _cum_lengths(polyline)
                start_s = _project_onto_polyline(local_x, local_y, polyline, cum)
                pts = _walk_polyline(polyline, cum, start_s, speed, horizon, dt, kf_vel_x, kf_vel_y)
                paths.append(PredictedPath(route_type="left_turn", points=pts))
            if paths:
                return paths

        is_approach = lanelet_id in self._approach_lids
        rt_only = self.is_right_turn_only(lanelet_id)

        if is_approach and not rt_only:
            # Approach lanelet with mixed maneuvers (right + through/left): commit based on deceleration.
            if is_decelerating:
                for route in self._rt_by_approach[lanelet_id]:
                    polyline = self._rt_polyline(lanelet_id, route)
                    if len(polyline) < 2:
                        continue
                    cum = _cum_lengths(polyline)
                    start_s = _project_onto_polyline(local_x, local_y, polyline, cum)
                    pts = _walk_polyline(polyline, cum, start_s, speed, horizon, dt,
                                        kf_vel_x, kf_vel_y)
                    paths.append(PredictedPath(route_type="right_turn", points=pts))
            else:
                st_chain = self._straight_chain(lanelet_id)
                polyline = self._build_polyline(st_chain)
                if len(polyline) >= 2:
                    cum = _cum_lengths(polyline)
                    start_s = _project_onto_polyline(local_x, local_y, polyline, cum)
                    pts = _walk_polyline(polyline, cum, start_s, speed, horizon, dt,
                                        kf_vel_x, kf_vel_y)
                    paths.append(PredictedPath(route_type="straight", points=pts))
            return paths

        # Right-turn-only lane or non-approach lanelet: return all applicable paths.
        for route in self._rt_by_approach.get(lanelet_id, []):
            polyline = self._rt_polyline(lanelet_id, route)
            if len(polyline) < 2:
                continue
            cum = _cum_lengths(polyline)
            start_s = _project_onto_polyline(local_x, local_y, polyline, cum)
            pts = _walk_polyline(polyline, cum, start_s, speed, horizon, dt,
                                 kf_vel_x, kf_vel_y)
            paths.append(PredictedPath(route_type="right_turn", points=pts))

        st_chain = self._straight_chain(lanelet_id)
        polyline = self._build_polyline(st_chain)
        if len(polyline) >= 2:
            cum = _cum_lengths(polyline)
            start_s = _project_onto_polyline(local_x, local_y, polyline, cum)
            pts = _walk_polyline(polyline, cum, start_s, speed, horizon, dt,
                                 kf_vel_x, kf_vel_y)
            paths.append(PredictedPath(route_type="straight", points=pts))

        return paths

    # ------------------------------------------------------------------ #
    # Internal: nearest lanelet
    # ------------------------------------------------------------------ #

    def _nearest_lanelet(
        self, x: float, y: float,
        kf_heading: Optional[float] = None,
        kf_speed: Optional[float] = None,
    ) -> Tuple[int, float]:
        """
        Lane matching in three steps, with a turning-lanelet tiebreaker:
          1. Compute perpendicular distance from (x, y) to every lanelet
             centerline polyline; keep candidates within _MAX_SNAP_DIST.
          2. If kf_heading is given, filter to candidates within _HEADING_TOLERANCE.
          3. Return the closest candidate.
          4. Tiebreaker: if the matched lanelet is not a turning lanelet and
             kf_speed is below _TURNING_SPEED_THRESHOLD, prefer the closest
             turning lanelet among the candidates (overlap area of turn and
             through lane).
        Falls back to the nearest raw centerline point when no candidate
        passes the distance threshold.
        """
        candidates = []  # (perp_dist, lid, pts, cum, s)
        for lid, pts in self._cl.items():
            if len(pts) < 2:
                continue
            cum = _cum_lengths(pts)
            s = _project_onto_polyline(x, y, pts, cum)
            cx, cy = _interp_at_s(pts, cum, s)
            dist = math.sqrt((x - cx) ** 2 + (y - cy) ** 2)
            if dist <= self._MAX_SNAP_DIST:
                candidates.append((dist, lid, pts, cum, s))

        if not candidates:
            best_lid, best_d2 = -1, math.inf
            for px, py, lid in self._all_pts:
                d2 = (x - px) ** 2 + (y - py) ** 2
                if d2 < best_d2:
                    best_d2, best_lid = d2, lid
            return best_lid, math.sqrt(best_d2)

        if kf_heading is not None:
            heading_ok = [
                (dist, lid) for dist, lid, pts, cum, s in candidates
                if (h := self._seg_heading(lid, pts, cum, s)) is None
                or _heading_diff(kf_heading, h) < self._HEADING_TOLERANCE
            ]
            pool = heading_ok if heading_ok else [(d, lid) for d, lid, *_ in candidates]
        else:
            pool = [(d, lid) for d, lid, *_ in candidates]

        pool.sort(key=lambda c: c[0])
        result_dist, result_lid = pool[0]

        # Tiebreaker: in the overlap area of a right-turn and through lane,
        # a slow vehicle is more likely turning — prefer the turning lanelet.
        if (kf_speed is not None
                and kf_speed < self._TURNING_SPEED_THRESHOLD
                and result_lid not in self._turning_lids):
            for dist, lid in pool:
                if lid in self._turning_lids:
                    return lid, dist

        return result_lid, result_dist

    def _seg_heading(
        self, lid: int, pts: List[Tuple[float, float]],
        cum: List[float], s: float
    ) -> Optional[float]:
        """Return the stored lanelet heading (CCW from East, rad) at arc-length s."""
        ll = self._map.laneletLayer[lid]
        if 'heading' not in ll.attributes:
            return None
        headings = [float(h) for h in ll.attributes['heading'].split(',')]
        if not headings:
            return None
        for i in range(1, len(cum)):
            if cum[i] >= s or i == len(cum) - 1:
                return headings[min(i - 1, len(headings) - 1)]
        return headings[-1]

    # ------------------------------------------------------------------ #
    # Internal: route building
    # ------------------------------------------------------------------ #

    def _build_polyline(self, lanelet_ids: List[int]) -> List[Tuple[float, float]]:
        """Concatenate centerlines of a lanelet chain into one polyline."""
        pts: List[Tuple[float, float]] = []
        for lid in lanelet_ids:
            cl = self._cl.get(lid, [])
            if not cl:
                continue
            # Skip duplicate junction point
            if pts and abs(pts[-1][0] - cl[0][0]) < 0.1 and abs(pts[-1][1] - cl[0][1]) < 0.1:
                pts.extend(cl[1:])
            else:
                pts.extend(cl)
        return pts

    def _rt_polyline(self, current_lid: int, route: dict) -> List[Tuple[float, float]]:
        """Build right-turn polyline: current lanelet → turning → first departure."""
        turning_lid = route["turning_lanelet"]
        dep_lids = route["departure_lanelets"][:1]

        if current_lid == turning_lid:
            chain = [turning_lid] + dep_lids
        else:
            # BFS from current lanelet to turning lanelet
            chain = self._bfs_chain(current_lid, turning_lid)
            if chain is None:
                chain = [current_lid, turning_lid]
            chain = chain + dep_lids

        return self._build_polyline(chain)

    def _bfs_chain(
        self, start: int, end: int, max_depth: int = 0
    ) -> Optional[List[int]]:
        """BFS: shortest lanelet chain from `start` to `end` via successors."""
        if max_depth == 0:
            max_depth = self._CHAIN_DEPTH
        q: deque = deque([[start]])
        visited = {start}
        while q:
            path = q.popleft()
            if len(path) > max_depth:
                continue
            for succ in self._map.get_successors(path[-1]):
                if succ in visited:
                    continue
                new_path = path + [succ]
                if succ == end:
                    return new_path
                visited.add(succ)
                q.append(new_path)
        return None

    def _straight_chain(self, start_lid: int, max_len: int = 0) -> List[int]:
        """
        Follow successors from `start_lid`, preferring non-turning lanelets,
        to build a straight-ahead route.
        """
        if max_len == 0:
            max_len = self._CHAIN_DEPTH
        chain = [start_lid]
        current = start_lid
        visited = {start_lid}
        for _ in range(max_len - 1):
            succs = self._map.get_successors(current)
            if not succs:
                break
            # Prefer lanelets without a left/right turn_direction attribute
            straight = [
                s for s in succs
                if s not in visited
                and (
                    "turn_direction" not in self._map.laneletLayer[s].attributes
                    or self._map.laneletLayer[s].attributes["turn_direction"]
                    not in ("left", "right")
                )
            ]
            candidates = straight if straight else [s for s in succs if s not in visited]
            if not candidates:
                break
            nxt = candidates[0]
            chain.append(nxt)
            visited.add(nxt)
            current = nxt
        return chain
