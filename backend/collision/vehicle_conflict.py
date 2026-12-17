"""
Vehicle-to-vehicle warnings: a turning vehicle against every other moving
vehicle (msight_onboard_ui; the lab's algorithm only checks pedestrians and cyclists).

The lab's predictor already gives each tracked vehicle its paths for the next
5 s as [(t, x, y), ...]: right_turn / left_turn / straight. For a turning
vehicle A and another moving vehicle B, where their paths first meet:

  crossing  they meet at CROSS_MIN_ANGLE_DEG or more and go separate ways, e.g.
            A turns left across an oncoming through car. Each takes a moment to
            pass the point (its length plus the other's width, at its speed);
            warn when those moments overlap or are less than cross_gap_s apart.
  merge     they come from different lanes and end up in the same one, e.g.
            A turns right into the lane a through car is heading for; warn when
            they reach the merge point less than merge_headway_s apart.

Either way only when the first of them gets there within ttc_s. Not checked:
vehicles already in the same lane (one following the other), and stopped ones
(they have no predicted path, e.g. a van waiting to turn left).

Words used below
----------------
  path              a vehicle's predicted positions for the next 5 s, one every
                    0.1 s: [(t, x, y), ...] in map metres, made by the lab's
                    trajectory_predictor.py (turn_conflict.py step 7)
  meeting point     where the two paths first meet (see _meeting)
  t_a, t_b          when A and B reach the meeting point, read off their paths
  time to conflict  min(t_a, t_b): when the first of them gets there (shown on the card)
  crossing gap      for a crossing, each car OCCUPIES the meeting point for a
                    moment, from (t - pass) to (t + pass), where pass = time to
                    cover half its length + half the other's width + 0.5 m. The gap
                    is the time between one car leaving and the other arriving;
                    0 when those moments overlap (they would be there together)
  merge headway     for a merge, how far apart in time they reach the merge
                    point: |t_a - t_b| (the usual "following distance" in seconds)

Worked example (field case 1 at Main & State, test scenario v2v-merge):
Avalon pulls away from the red light turning right; its path reaches the start
of the eastbound exit lane at about t_a = 2.8 s. A through car at 9 m/s is
predicted there at about t_b = 3.3 s. The paths end up in the same lane, so it
is a merge; |2.8 - 3.3| = 0.5 s < V2V_MERGE_HEADWAY_S (2.0 s) and 2.8 s < 5 s,
so it warns "possible collision in 2.8 s". Had the through car been 6 s behind,
the headway would be over 2.0 s and nothing would show.
"""
import math
from dataclasses import dataclass, field

import numpy as np

from msight_base.behavior import BehaviorType
from msight_base.road_user import RoadUserCategory


CROSS_MIN_ANGLE_DEG = 30.0  # paths meeting at this angle or more cross, below it merge (the lab's VRU check uses 30 too)
MEET_M = 1.0                # centre lines this close have met (merging lanes join gradually)
SAME_LANE_M = 1.75          # half a lane: a vehicle this close to the other's path, going the same way, is in its lane
PASS_MARGIN_M = 0.5         # added to the space each vehicle needs to pass a crossing point
MERGE_CHECK_M = 3.0         # paths that stay in one lane this far past where they meet have merged
TURNS = ('right_turn', 'left_turn')
_ALL_PATHS = TURNS + ('straight', 'constant_velocity')
_VRU = {RoadUserCategory.PEDESTRIAN, RoadUserCategory.BICYCLE, RoadUserCategory.UNKNOWN}  # as WarningEngine


@dataclass
class VehicleConflict:
    vehicle_id: int          # the turning vehicle
    other_id: int            # the vehicle crossing or merging with its turn
    kind: str                # 'crossing' or 'merge'
    route_type: str          # the turning vehicle's path: 'right_turn' / 'left_turn'
    time_to_conflict: float  # s until the first of them reaches the meeting point
    gap_s: float             # s between them there (crossing: after the first has passed)
    point: tuple             # (x, y) meeting point, map metres
    vehicle_xy: tuple        # current positions
    other_xy: tuple
    key: tuple = field(init=False)

    def __post_init__(self):
        self.key = (self.vehicle_id, self.other_id)


# --------------------------------------------------------------------------- #
# geometry on paths: n x 3 numpy arrays of (t, x, y)
# --------------------------------------------------------------------------- #

def _project_many(path, points):
    """For each (x, y) in `points` (k x 2 array): distance to the closest point of
    `path` (n x 3 array of t, x, y), the time there, and that segment's index.
    All at once with numpy: these loops are most of the work in busy traffic."""
    a, d = path[:-1, 1:], path[1:, 1:] - path[:-1, 1:]           # segment starts and directions
    seg = (d * d).sum(1)
    w = points[:, None, :] - a[None, :, :]                       # k x segments x 2
    f = np.clip(np.divide((w * d[None]).sum(2), seg, out=np.zeros((len(points), len(seg))), where=seg > 0), 0.0, 1.0)
    dist = np.hypot(*(a[None] + f[..., None] * d[None] - points[:, None, :]).transpose(2, 0, 1))
    j = dist.argmin(1)                                           # first closest segment, as a loop would find
    k = np.arange(len(points))
    t = path[j, 0] + f[k, j] * (path[j + 1, 0] - path[j, 0])
    return dist[k, j], t, j


def _project(path, x, y):
    """(distance, t, segment index) of the closest point of `path` to (x, y)."""
    dist, t, j = _project_many(path, np.array([[x, y]]))
    return float(dist[0]), float(t[0]), int(j[0])


def _first_crossing(path_a, path_b):
    """(x, y, t_a, t_b, segment of A, segment of B) where the two polylines first
    properly cross (first along A), or None. Same maths as the lab's
    _path_intersection (conflict_detector.py), for all segment pairs at once."""
    a0, a1 = path_a[:-1, None, 1:], path_a[1:, None, 1:]
    b0, b1 = path_b[None, :-1, 1:], path_b[None, 1:, 1:]

    def cross(o, p, q):
        return (p[..., 0] - o[..., 0]) * (q[..., 1] - o[..., 1]) - (p[..., 1] - o[..., 1]) * (q[..., 0] - o[..., 0])

    d1, d2 = cross(b0, b1, a0), cross(b0, b1, a1)
    d3, d4 = cross(a0, a1, b0), cross(a0, a1, b1)
    hit = (((d1 > 0) & (d2 < 0)) | ((d1 < 0) & (d2 > 0))) & (((d3 > 0) & (d4 < 0)) | ((d3 < 0) & (d4 > 0)))
    if not hit.any():
        return None
    i, j = np.argwhere(hit)[0]                                   # row-major: first along A, then along B
    s_a = d1[i, j] / (d1[i, j] - d2[i, j])
    s_b = d3[i, j] / (d3[i, j] - d4[i, j])
    x = path_a[i, 1] + s_a * (path_a[i + 1, 1] - path_a[i, 1])
    y = path_a[i, 2] + s_a * (path_a[i + 1, 2] - path_a[i, 2])
    t_a = path_a[i, 0] + s_a * (path_a[i + 1, 0] - path_a[i, 0])
    t_b = path_b[j, 0] + s_b * (path_b[j + 1, 0] - path_b[j, 0])
    return float(x), float(y), float(t_a), float(t_b), int(i), int(j)


def _direction(path, i):
    """Unit direction of travel along segment i (the nearest moving one)."""
    for j in list(range(i, len(path) - 1)) + list(range(i - 1, -1, -1)):
        dx, dy = path[j + 1][1] - path[j][1], path[j + 1][2] - path[j][2]
        n = math.hypot(dx, dy)
        if n > 1e-6:
            return dx / n, dy / n
    return 0.0, 0.0


def _angle_deg(u, v):
    return math.degrees(math.acos(max(-1.0, min(1.0, u[0] * v[0] + u[1] * v[1]))))


def _speed_at(path, i):
    """m/s along segment i."""
    i = max(0, min(i, len(path) - 2))
    (t0, x0, y0), (t1, x1, y1) = path[i], path[i + 1]
    return math.hypot(x1 - x0, y1 - y0) / max(t1 - t0, 1e-6)


def _in_lane_of(path_a, path_b):
    """True when B's current position is on A's path, heading the same way:
    B is in A's lane (ahead or behind), so it isn't a crossing or a merge."""
    d, _, i = _project(path_a, path_b[0][1], path_b[0][2])
    return d <= SAME_LANE_M and _angle_deg(_direction(path_a, i), _direction(path_b, 0)) < CROSS_MIN_ANGLE_DEG


def _carry_on_together(path_a, path_b, i_a):
    """True when, past segment i_a, A's path stays in B's lane for MERGE_CHECK_M
    while B's path still goes on: the two end up in one lane (a merge), even if
    A cut across B's line on the way in."""
    run, k = 0.0, i_a + 1
    while k < len(path_a) - 1 and run < MERGE_CHECK_M:
        run += math.dist(path_a[k][1:], path_a[k + 1][1:])
        k += 1
    if run < MERGE_CHECK_M:
        return False                     # A's path ends too soon to tell
    dist, _, seg_b = _project_many(path_b, path_a[i_a + 1:k + 1, 1:])
    # False if A leaves B's lane, or B's path ends first
    return bool((dist <= SAME_LANE_M).all() and (seg_b < len(path_b) - 2).all())


def _meeting(path_a, path_b):
    """(x, y, t_a, t_b, i_a, i_b, angle) where B's path first meets A's, or None.
    A proper crossing of the two polylines if there is one, else the first
    point of A within MEET_M of B's path (lanes merging)."""
    crossing = _first_crossing(path_a, path_b)
    if crossing is not None:
        x, y, t_a, t_b, i_a, i_b = crossing
    else:
        dist, t_bs, seg_bs = _project_many(path_b, path_a[1:, 1:])   # [1:]: where A is now doesn't count
        near = np.flatnonzero(dist <= MEET_M)
        if not len(near):
            return None
        n = int(near[0])
        k = n + 1
        x, y, t_a, i_a = float(path_a[k, 1]), float(path_a[k, 2]), float(path_a[k, 0]), max(0, k - 1)
        t_b, i_b = float(t_bs[n]), int(seg_bs[n])
    angle = _angle_deg(_direction(path_a, i_a), _direction(path_b, i_b))
    return x, y, t_a, t_b, i_a, i_b, angle


def _paths(ru, types):
    """[(route_type, points, bounding box (x0, y0, x1, y1))] of the vehicle's predicted paths of these types."""
    out = []
    for p in getattr(ru, 'predicted_paths', None) or []:
        if p.route_type in types and p.points and len(p.points) >= 2:
            pts = np.asarray(p.points, dtype=float)
            out.append((p.route_type, pts, (pts[:, 1].min(), pts[:, 2].min(), pts[:, 1].max(), pts[:, 2].max())))
    return out


def _apart(box_a, box_b, margin):
    """True when the two boxes are more than `margin` apart: the paths can't meet."""
    return (box_a[0] - margin > box_b[2] or box_b[0] - margin > box_a[2] or
            box_a[1] - margin > box_b[3] or box_b[1] - margin > box_a[3])


def check_pair(a, b, sizes, ttc_s, cross_gap_s, merge_headway_s, paths=None):
    """Most urgent VehicleConflict between turning vehicle `a` and vehicle `b`, or None.
    sizes: {id: (length, width)}; paths: {id: (turn paths, all paths)} from _paths, if already made."""
    la, wa = sizes[a.traj_id]
    lb, wb = sizes[b.traj_id]
    turns_a = paths[a.traj_id][0] if paths else _paths(a, TURNS)
    all_b = paths[b.traj_id][1] if paths else _paths(b, _ALL_PATHS)
    best = None
    # A may have more than one turn path (e.g. a left turn that can end in either
    # of two lanes) and B several paths; check every combination, keep the soonest
    for route_type, path_a, box_a in turns_a:
        for _, path_b, box_b in all_b:
            # 1. quick reject: the paths' bounding boxes are more than half a lane
            #    apart, so they can never meet (most pairs, e.g. other legs of the
            #    intersection, stop here cheaply)
            if _apart(box_a, box_b, SAME_LANE_M):
                continue
            # 2. already in the same lane, one behind the other: that's following,
            #    not a crossing or a merge, so not this check's business
            if _in_lane_of(path_a, path_b) or _in_lane_of(path_b, path_a):
                continue
            # 3. where do the paths meet, and when does each car get there?
            met = _meeting(path_a, path_b)
            if met is None:
                continue                  # they never come within 1 m in the next 5 s
            x, y, t_a, t_b, i_a, i_b, angle = met
            # 4. crossing or merge? A crossing meets at an angle and the cars go
            #    separate ways; anything that ends up in one lane is a merge
            if angle >= CROSS_MIN_ANGLE_DEG and not _carry_on_together(path_a, path_b, i_a):
                # crossing: each car occupies the point for a moment (t +- pass),
                # pass = time to cover half its length + half the other's width +
                # PASS_MARGIN_M at its speed there (never below 0.5 m/s);
                # gap = time between one leaving and the other arriving, 0 if they overlap
                pass_a = (la / 2 + wb / 2 + PASS_MARGIN_M) / max(_speed_at(path_a, i_a), 0.5)
                pass_b = (lb / 2 + wa / 2 + PASS_MARGIN_M) / max(_speed_at(path_b, i_b), 0.5)
                gap = max(0.0, max(t_a - pass_a, t_b - pass_b) - min(t_a + pass_a, t_b + pass_b))
                kind, limit = 'crossing', cross_gap_s
            else:
                # merge: how far apart in time they reach the merge point
                gap = abs(t_a - t_b)
                kind, limit = 'merge', merge_headway_s
            # 5. warn only if they are too close in time AND it happens soon enough
            ttc = min(t_a, t_b)           # time to conflict: the first one gets there
            if gap > limit or ttc > ttc_s:
                continue
            # 6. of all path combinations, keep the one that happens soonest
            if best is None or ttc < best.time_to_conflict:
                best = VehicleConflict(
                    vehicle_id=a.traj_id, other_id=b.traj_id, kind=kind, route_type=route_type,
                    time_to_conflict=round(ttc, 2), gap_s=round(gap, 2), point=(x, y),
                    vehicle_xy=(a.x, a.y), other_xy=(b.x, b.y),
                )
    return best


def find_vehicle_conflicts(objects, ttc_s, cross_gap_s, merge_headway_s, default_size=(4.0, 1.5),
                           turning_ids=None):
    """Every turning, moving vehicle (only these IDs, if given) against every
    other moving vehicle, one conflict per pair at most (the one where the
    turning vehicle is checked first, by ID, when both are turning).

    objects       this frame's tracked road users from the lab's preprocessor
                  (turn_conflict.py step 7), each with .predicted_paths and .movement
    ttc_s         only conflicts the first car reaches within this (ttc_threshold, 5 s)
    cross_gap_s   V2V_CROSS_GAP_S;  merge_headway_s  V2V_MERGE_HEADWAY_S
    default_size  (length, width) for a vehicle the sensor gave no size for
    turning_ids   with COLLISION_SCOPE=ego just {this car's ID}: only its turn is checked

    Returns the conflicts found in THIS frame; VehicleConflictTracker decides
    which of them become warnings."""
    # pedestrians/cyclists are the lab's check; stopped vehicles have no path to compare
    moving = [ru for ru in objects
              if ru.category not in _VRU and getattr(ru, 'movement', None) != BehaviorType.STOP
              and getattr(ru, 'predicted_paths', None)]
    sizes = {ru.traj_id: (ru.length or default_size[0], ru.width or default_size[1]) for ru in moving}
    paths = {}
    for ru in moving:
        everything = _paths(ru, _ALL_PATHS)
        paths[ru.traj_id] = ([p for p in everything if p[0] in TURNS], everything)
    found, seen = [], set()
    for a in sorted(moving, key=lambda ru: ru.traj_id):
        if not paths[a.traj_id][0] or (turning_ids is not None and a.traj_id not in turning_ids):
            continue
        for b in moving:
            pair = frozenset((a.traj_id, b.traj_id))
            if b is a or pair in seen:
                continue
            c = check_pair(a, b, sizes, ttc_s, cross_gap_s, merge_headway_s, paths)
            if c is not None:
                found.append(c)
                seen.add(pair)
    return found


class VehicleConflictTracker:
    """Per-frame findings -> warnings: on once found confirm_frames frames in a
    row (one noisy frame doesn't warn), kept for hold_s after the last time it
    was found (one missed frame doesn't clear it).

    One per intersection (turn_conflict._Site.v2v), created with
    confirm_frames=2, hold_s=0.5 there; change those numbers in _Site.__init__.
    A pair is identified by (turning vehicle ID, other vehicle ID)."""

    def __init__(self, confirm_frames=2, hold_s=0.5):
        self._confirm, self._hold = confirm_frames, hold_s
        self._streak = {}   # key -> frames in a row it was found
        self._active = {}   # key -> (conflict, time last found)

    def update(self, found, now):
        """(active conflicts, keys that just became active)"""
        new = set()
        for c in found:
            self._streak[c.key] = self._streak.get(c.key, 0) + 1
            if self._streak[c.key] >= self._confirm:
                if c.key not in self._active:
                    new.add(c.key)
                self._active[c.key] = (c, now)
        keys = {c.key for c in found}
        for k in [k for k in self._streak if k not in keys]:
            del self._streak[k]
        for k in [k for k, (_, seen) in self._active.items() if now - seen > self._hold]:
            del self._active[k]
        return [c for c, _ in self._active.values()], new
