"""
Spatiotemporal conflict detection.

Two modes are supported:

1. map-based (primary):  right-turn vehicle predicted paths vs VRU KF paths.
   Only right_turn paths of vehicles are checked, because that is the specific
   conflict scenario of interest (right-turning vehicle vs crossing pedestrian).

2. simple (legacy):  constant-velocity prediction, used when no map is loaded.
   See `detect_conflicts()` from the original design — kept for compatibility.
"""
import logging
import math
from dataclasses import dataclass
from typing import List, Optional, Tuple

_log = logging.getLogger(__name__)

from msight_base.road_user import RoadUserCategory, RoadUserPoint

from warning.preprocessing.predictor import predict_trajectory


# --------------------------------------------------------------------------- #
# Shared output type
# --------------------------------------------------------------------------- #

@dataclass
class ConflictPair:
    timestamp: float        # frame reference time (UTC unix)
    vehicle_id: int
    vru_id: int
    route_type: str         # 'right_turn' (map-based) or 'cv' (constant-velocity)
    time_to_conflict: float # seconds from now when minimum separation occurs
    min_distance: float     # metres
    vehicle_x: float        # current local x of vehicle
    vehicle_y: float
    vru_x: float            # current local x of VRU
    vru_y: float


# --------------------------------------------------------------------------- #
# Map-based conflict detection (KF trajectories)
# --------------------------------------------------------------------------- #

def _half_diag(length: float, width: float) -> float:
    """Half-diagonal of a bounding box — used as the object's effective radius."""
    return math.sqrt((length / 2) ** 2 + (width / 2) ** 2)


def _cross2d(ox: float, oy: float, ax: float, ay: float, bx: float, by: float) -> float:
    return (ax - ox) * (by - oy) - (ay - oy) * (bx - ox)


def _segments_cross(p1, p2, p3, p4) -> bool:
    """Return True if segment p1–p2 and segment p3–p4 properly intersect."""
    d1 = _cross2d(p3[0], p3[1], p4[0], p4[1], p1[0], p1[1])
    d2 = _cross2d(p3[0], p3[1], p4[0], p4[1], p2[0], p2[1])
    d3 = _cross2d(p1[0], p1[1], p2[0], p2[1], p3[0], p3[1])
    d4 = _cross2d(p1[0], p1[1], p2[0], p2[1], p4[0], p4[1])
    return (
        ((d1 > 0 and d2 < 0) or (d1 < 0 and d2 > 0)) and
        ((d3 > 0 and d4 < 0) or (d3 < 0 and d4 > 0))
    )


def _path_intersection(
    veh_pts: List[Tuple[float, float, float]],
    vru_pts: List[Tuple[float, float, float]],
) -> Optional[Tuple[float, float, float, float]]:
    """Return (x, y, t_vehicle, t_vru) of the first geometric intersection of
    the two path polylines.  t_vehicle and t_vru are the interpolated arrival
    times of each party at the crossing point.  Returns None if the paths never
    cross."""
    for i in range(len(veh_pts) - 1):
        t0_v, x0_v, y0_v = veh_pts[i]
        t1_v, x1_v, y1_v = veh_pts[i + 1]
        for j in range(len(vru_pts) - 1):
            t0_u, x0_u, y0_u = vru_pts[j]
            t1_u, x1_u, y1_u = vru_pts[j + 1]
            d1 = _cross2d(x0_u, y0_u, x1_u, y1_u, x0_v, y0_v)
            d2 = _cross2d(x0_u, y0_u, x1_u, y1_u, x1_v, y1_v)
            d3 = _cross2d(x0_v, y0_v, x1_v, y1_v, x0_u, y0_u)
            d4 = _cross2d(x0_v, y0_v, x1_v, y1_v, x1_u, y1_u)
            if (((d1 > 0 and d2 < 0) or (d1 < 0 and d2 > 0)) and
                    ((d3 > 0 and d4 < 0) or (d3 < 0 and d4 > 0))):
                s_v = d1 / (d1 - d2)   # fraction along vehicle segment
                s_u = d3 / (d3 - d4)   # fraction along VRU segment
                cx = x0_v + s_v * (x1_v - x0_v)
                cy = y0_v + s_v * (y1_v - y0_v)
                t_v = t0_v + s_v * (t1_v - t0_v)
                t_u = t0_u + s_u * (t1_u - t0_u)
                return (cx, cy, t_v, t_u)
    return None


def paths_cross(
    veh_pts: List[Tuple[float, float, float]],
    vru_pts: List[Tuple[float, float, float]],
) -> bool:
    """Return True if the vehicle and VRU predicted paths geometrically intersect."""
    veh_xy = [(x, y) for _, x, y in veh_pts]
    vru_xy = [(x, y) for _, x, y in vru_pts]
    for i in range(len(veh_xy) - 1):
        for j in range(len(vru_xy) - 1):
            if _segments_cross(veh_xy[i], veh_xy[i + 1], vru_xy[j], vru_xy[j + 1]):
                return True
    return False


def _heading_at(
    pts: List[Tuple[float, float, float]], t: float
) -> Tuple[float, float]:
    """Return the (dx, dy) direction of a trajectory at time t."""
    for i in range(len(pts) - 1):
        t0, x0, y0 = pts[i]
        t1, x1, y1 = pts[i + 1]
        if t0 <= t <= t1:
            return x1 - x0, y1 - y0
    if len(pts) >= 2:
        _, x0, y0 = pts[-2]
        _, x1, y1 = pts[-1]
        return x1 - x0, y1 - y0
    return 0.0, 0.0


def _headings_parallel(
    veh_dx: float,
    veh_dy: float,
    vru_vx: float,
    vru_vy: float,
    sin_threshold: float,
) -> bool:
    """
    Return True if the vehicle heading direction and the VRU velocity vector
    are roughly parallel (same or opposite direction).

    Uses the cross-product: |sin(angle)| = |cross| / (|veh| * |vru|).
    Returns False (not parallel) when either magnitude is negligible.
    """
    veh_mag = math.sqrt(veh_dx ** 2 + veh_dy ** 2)
    vru_mag = math.sqrt(vru_vx ** 2 + vru_vy ** 2)
    if veh_mag < 1e-6 or vru_mag < 1e-6:
        return False
    sin_angle = abs(veh_dx * vru_vy - veh_dy * vru_vx) / (veh_mag * vru_mag)
    return sin_angle < sin_threshold


def _blocked_by_vehicle(
    veh_pts: List[Tuple[float, float, float]],
    t_conflict: float,
    veh_id: int,
    veh_r: float,
    vehicle_positions: dict,
    vehicle_sizes: dict,
    blocking_lane_ids: Optional[set] = None,
    vehicle_lane_ids: Optional[dict] = None,
) -> Optional[int]:
    """
    Return the ID of the first vehicle that sits on veh_pts before t_conflict, or None.

    When blocking_lane_ids is provided, only vehicles whose lane_id is in that
    set (same lanelet or a successor of the turning vehicle) are considered.
    Vehicles on adjacent/parallel lanelets are ignored.
    """
    # msight_onboard_ui: a vehicle blocks only when it is ON the path ahead: its
    # centre within half the two vehicles' widths (+ BLOCK_MARGIN_M) of the path's
    # centre line. The lab used the two half-diagonals (about 5 m) as a radius,
    # so a van stopped in the next lane, 3.5 m to the side, "blocked" and the
    # pedestrian it hides from the driver got no warning (12/14 field-test case 2).
    # The lane filter below doesn't prevent that: the lane matcher often puts a
    # stopped vehicle in a neighbouring or turning lane.
    veh_w = vehicle_sizes[veh_id][1] if veh_id in vehicle_sizes else 2.0 * veh_r
    path = [(vx, vy) for t_v, vx, vy in veh_pts if t_v < t_conflict]
    for other_id, (ox, oy) in vehicle_positions.items():
        if other_id == veh_id:
            continue
        if blocking_lane_ids and vehicle_lane_ids is not None:
            other_lane = vehicle_lane_ids.get(other_id)
            if other_lane is not None and other_lane not in blocking_lane_ids:
                continue
        other_w = vehicle_sizes[other_id][1] if other_id in vehicle_sizes else 0.0
        blocking_thr = veh_w / 2 + other_w / 2 + BLOCK_MARGIN_M
        if _distance_to_polyline(ox, oy, path) <= blocking_thr:
            return other_id
    return None


BLOCK_MARGIN_M = 0.5   # msight_onboard_ui, see _blocked_by_vehicle


def _distance_to_polyline(x, y, points):
    """msight_onboard_ui: shortest distance from (x, y) to the polyline (inf if empty)."""
    if not points:
        return math.inf
    if len(points) == 1:
        return math.hypot(x - points[0][0], y - points[0][1])
    best = math.inf
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        dx, dy = x1 - x0, y1 - y0
        seg = dx * dx + dy * dy
        f = 0.0 if seg == 0 else max(0.0, min(1.0, ((x - x0) * dx + (y - y0) * dy) / seg))
        best = min(best, math.hypot(x0 + f * dx - x, y0 + f * dy - y))
    return best


def detect_rt_conflicts(
    rt_vehicle_trajs: List[Tuple[int, str, List[Tuple[float, float, float]], set]],
    vru_trajs: List[Tuple[int, List[Tuple[float, float, float]], float, float]],
    vehicle_positions: dict,          # obj_id → (local_x, local_y)  — ALL vehicles
    vru_positions: dict,              # obj_id → (local_x, local_y)
    timestamp: float,
    spatial_threshold: float = 3.0,
    enable_vehicle_blocking: bool = True,
    vehicle_sizes: dict = None,       # obj_id → (length, width)
    vru_sizes: dict = None,           # obj_id → (length, width)
    min_crossing_angle_deg: float = 30.0,
    vehicle_lane_ids: dict = None,    # obj_id → lane_id
) -> List[ConflictPair]:
    """
    Check right-turn vehicle predicted paths against VRU predicted paths.

    Parameters
    ----------
    rt_vehicle_trajs:
        List of (vehicle_id, route_type, [(t, x, y), ...], blocking_lane_ids)
        where blocking_lane_ids is the set of lanelets (current + successors)
        that a blocker must be on to suppress a warning.
    vru_trajs:
        List of (vru_id, [(t, x, y), ...], vel_x, vel_y) — KF prediction and
        velocity.  Only moving VRUs (movement != STOP) should be included;
        filtering is done in WarningEngine before this call.
    vehicle_positions:
        Current positions of ALL tracked vehicles (keyed by obj_id).  Used
        both for ConflictPair output and to suppress warnings when another
        vehicle lies between the right-turning vehicle and the VRU.
    vru_positions:
        Current positions of VRUs keyed by obj_id.
    vehicle_lane_ids:
        Current lane_id of each vehicle, used alongside blocking_lane_ids to
        filter out vehicles on adjacent/parallel lanelets from blocking checks.
    """
    vehicle_sizes  = vehicle_sizes or {}
    vru_sizes      = vru_sizes     or {}
    parallel_sin   = math.sin(math.radians(min_crossing_angle_deg))

    conflicts: List[ConflictPair] = []
    for veh_id, rtype, veh_pts, blocking_lane_ids in rt_vehicle_trajs:
        vx0, vy0 = vehicle_positions.get(veh_id, (0.0, 0.0))
        veh_r = _half_diag(*vehicle_sizes[veh_id]) if veh_id in vehicle_sizes else 0.0

        for vru_id, vru_pts, vru_vx, vru_vy in vru_trajs:
            ux0, uy0 = vru_positions.get(vru_id, (0.0, 0.0))
            vru_r = _half_diag(*vru_sizes[vru_id]) if vru_id in vru_sizes else 0.0

            # Minimum future spatiotemporal separation (vehicle@t vs VRU@t).
            min_dist = math.inf
            for (t_v, vx, vy), (_, ux, uy) in zip(veh_pts, vru_pts):
                d_center = math.sqrt((vx - ux) ** 2 + (vy - uy) ** 2)
                d = max(0.0, d_center - veh_r - vru_r)
                if d < min_dist:
                    min_dist = d

            # Warn when the minimum future separation is within the threshold.
            if min_dist <= spatial_threshold:
                # Find the geometric intersection of the two path polylines.
                # This gives both the conflict point (for the VRU direction check)
                # and the vehicle time at that point (for the heading check),
                # both independent of bounding-box size.
                cross = _path_intersection(veh_pts, vru_pts)
                if cross is not None:
                    cx, cy, t_v, t_u = cross
                    t_conflict = min(t_v, t_u)   # whoever arrives first
                    to_conflict_x = cx - ux0
                    to_conflict_y = cy - uy0
                else:
                    # Paths don't cross geometrically — use midpoint of closest
                    # time-matched pair as a fallback conflict zone.
                    best_cx = best_cy = 0.0
                    best_d  = math.inf
                    t_v = 0.0
                    t_conflict = 0.0
                    for (tv, vx, vy), (tu, ux, uy) in zip(veh_pts, vru_pts):
                        d = math.sqrt((vx - ux) ** 2 + (vy - uy) ** 2)
                        if d < best_d:
                            best_d  = d
                            best_cx = (vx + ux) / 2
                            best_cy = (vy + uy) / 2
                            t_v = tv
                            t_conflict = min(tv, tu)
                    to_conflict_x = best_cx - ux0
                    to_conflict_y = best_cy - uy0

                if vru_vx * to_conflict_x + vru_vy * to_conflict_y < 0:
                    continue
                veh_dx, veh_dy = _heading_at(veh_pts, t_v)
                if _headings_parallel(veh_dx, veh_dy, vru_vx, vru_vy, parallel_sin):
                    continue
                if enable_vehicle_blocking:
                    blocker = _blocked_by_vehicle(
                        veh_pts, t_v, veh_id, veh_r, vehicle_positions, vehicle_sizes,
                        blocking_lane_ids=blocking_lane_ids,
                        vehicle_lane_ids=vehicle_lane_ids,
                    )
                    if blocker is not None:
                        _log.debug(
                            "veh=%d vru=%d blocked by veh=%d t=%.2f",
                            veh_id, vru_id, blocker, t_conflict,
                        )
                        continue
                conflicts.append(ConflictPair(
                    timestamp=timestamp,
                    vehicle_id=veh_id, vru_id=vru_id, route_type=rtype,
                    time_to_conflict=t_conflict, min_distance=min_dist,
                    vehicle_x=vx0, vehicle_y=vy0, vru_x=ux0, vru_y=uy0,
                ))
    return conflicts


# --------------------------------------------------------------------------- #
# Legacy constant-velocity conflict detection (no map required)
# --------------------------------------------------------------------------- #

def detect_conflicts(
    objects: List[RoadUserPoint],
    timestamp: float,
    spatial_threshold: float = 3.0,
    horizon: float = 5.0,
    dt: float = 0.5,
) -> List[ConflictPair]:
    """
    Constant-velocity conflict detection on a list of RoadUserPoints.
    Kept for backwards compatibility and map-free operation.
    """
    vehicles = [o for o in objects if o.category == RoadUserCategory.SEDAN]
    vrus     = [o for o in objects if o.category != RoadUserCategory.SEDAN]

    conflicts: List[ConflictPair] = []
    for veh in vehicles:
        veh_traj = predict_trajectory(veh, horizon, dt)
        for vru in vrus:
            vru_traj = predict_trajectory(vru, horizon, dt)
            min_dist, t_conflict = math.inf, 0.0
            for (t, vx, vy), (_, ux, uy) in zip(veh_traj, vru_traj):
                d = math.sqrt((vx - ux) ** 2 + (vy - uy) ** 2)
                if d < min_dist:
                    min_dist = d
                    t_conflict = t
            if min_dist <= spatial_threshold:
                conflicts.append(ConflictPair(
                    timestamp=timestamp,
                    vehicle_id=veh.traj_id,
                    vru_id=vru.traj_id,
                    route_type="cv",
                    time_to_conflict=t_conflict,
                    min_distance=min_dist,
                    vehicle_x=veh.x,
                    vehicle_y=veh.y,
                    vru_x=vru.x,
                    vru_y=vru.y,
                ))
    return conflicts
