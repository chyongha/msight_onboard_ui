"""
Vehicle-to-vehicle warnings: a turning vehicle against every other moving
vehicle (msight_onboard_ui; the lab's algorithm only checks pedestrians and cyclists).

The lab's predictor already gives each tracked vehicle its paths for the next
5 s as [(t, x, y), ...]: right_turn / left_turn / straight, each at a constant
max(speed, 4.5 m/s). Two corrections first (_prepared_paths):
  - the turning vehicle A, if it is speeding up (pulling away from the stop
    line), gets its paths re-timed for that acceleration, levelling off at
    TURN_SPEED_CAP_MS (_retimed); otherwise it is predicted too slow
  - the other vehicle B also gets its straight-on-in-lane path (the lab only
    predicts a right turn for a car in a straight-or-right lane), and its turn
    guesses end where it would have to turn harder than it could at its speed
    (more than MAX_SIDE_ACCEL_MS2 sideways, e.g. a right turn at 9 m/s) (_driveable_part)
Then for A and B, where their paths first meet:

  crossing  they meet at CROSS_MIN_ANGLE_DEG or more and go separate ways, e.g.
            A turns left across an oncoming through car. Each takes a moment to
            pass the point (its length plus the other's width, at its speed);
            warn when those moments overlap or are less than cross_gap_s apart.
  merge     they come from different lanes and end up in the same one, e.g.
            A turns right into the lane a through car is heading for (also when
            A's turn first cuts across B's line and joins its lane within
            MERGE_JOIN_M); warn when the one getting there second would have to
            brake harder than merge_brake_ms2 not to hit the one ahead, or they
            would be side by side there (_merge_braking).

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
  merge braking     for a merge, when the second one gets to the merge point:
                    room = how far the first is past it - half of each length,
                    closing = second's speed - first's; braking needed =
                    closing^2 / (2 x room) (DRAC, deceleration rate to avoid a
                    crash). 0 if the second is no faster: it just follows
  merge gap         |t_a - t_b|, how far apart in time they get there: shown on
                    the card, not what decides

Worked example (field case 1 at Main & State, test scenario v2v-merge):
Avalon pulls away from the red light turning right, predicted to reach the
eastbound exit lane at t_a = 2.8 s at about 5 m/s. A through car at 9 m/s is
predicted there at t_b = 3.3 s. At 3.3 s Avalon is only 0.5 s x 5 m/s = 2.5 m
past the point, less than the 4.75 m half-lengths need: side by side, so it
warns "possible collision in 2.8 s". Had the through car been 2 s behind,
the room would be 10 - 4.75 = 5.25 m and closing 4 m/s, braking 1.5 m/s^2:
easing off, no warning (limit 3.4).
"""
import math
from collections import deque
from dataclasses import dataclass, field

import numpy as np

from msight_base.behavior import BehaviorType
from msight_base.road_user import RoadUserCategory


CROSS_MIN_ANGLE_DEG = 30.0  # paths meeting at this angle or more cross, below it merge (the lab's VRU check uses 30 too)
MEET_M = 1.0                # centre lines this close have met (merging lanes join gradually)
SAME_LANE_M = 1.75          # half a lane: a vehicle this close to the other's path, going the same way, is in its lane
PASS_MARGIN_M = 0.5         # added to the space each vehicle needs to pass a crossing point
MERGE_CHECK_M = 3.0         # paths that stay in one lane this far past where they meet have merged
MERGE_JOIN_M = 10.0         # ... as long as the turning path joins the other's lane within this far past the meeting point
MAX_SIDE_ACCEL_MS2 = 5.0    # another car's turn needing more than this sideways (speed^2 x curvature) can't be made at its speed
CURVE_WINDOW_M = 3.0        # curvature is measured over this much path, so the small kinks where lanelets join don't count
TURN_DEG, TURN_WINDOW_M = 45.0, 15.0  # a turn: the heading changes this much within this far (a lane shift doesn't)
ACCEL_MIN_MS2 = 0.5         # a turning car speeding up faster than this gets its path re-timed (see _retimed)
ACCEL_MAX_MS2 = 2.5         # ... at most at this acceleration
TURN_SPEED_CAP_MS = 6.0     # ... levelling off at this speed (or its current speed, if faster)
ACCEL_WINDOW_S = 0.5        # acceleration = change of speed over this long (SpeedHistory)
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
    brake_ms2: float = None  # merge: braking the one behind needs (inf: side by side); None for a crossing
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


def _extended(path, metres):
    """The path carried on `metres` further, straight ahead in its last direction
    of travel at its last speed (plus 1 m more, so the added stretch is not the
    path's final segment, which _carry_on_together treats as its end)."""
    i = len(path) - 2
    dx, dy = _direction(path, i)
    if dx == dy == 0.0:
        return path
    t, x, y = path[-1]
    v = max(_speed_at(path, i), 0.5)
    more = [(t + m / v, x + dx * m, y + dy * m) for m in (metres, metres + 1.0)]
    return np.vstack((path, more))


def _ends_up_together(path_a, path_b, i_a):
    """True when A's path, within MERGE_JOIN_M past segment i_a, gets into B's
    lane going B's way and carries on there (_carry_on_together): a merge. A
    turn that is still tight (early in it, at low speed) cuts across B's line
    first and only joins B's lane a few metres later; that is still a merge.
    B's path stops at the 5 s horizon, for a fast car often right at the merge
    point, so here it is carried on straight past its end (see _extended)."""
    path_b = _extended(path_b, MERGE_JOIN_M + MERGE_CHECK_M)
    run, k = 0.0, i_a
    while k < len(path_a) - 1 and run <= MERGE_JOIN_M:
        d, _, j = _project(path_b, path_a[k + 1][1], path_a[k + 1][2])
        if d <= SAME_LANE_M and _angle_deg(_direction(path_a, k), _direction(path_b, j)) < CROSS_MIN_ANGLE_DEG \
                and _carry_on_together(path_a, path_b, k):
            return True
        run += math.dist(path_a[k][1:], path_a[k + 1][1:])
        k += 1
    return False


def _s_at(path, t):
    """Distance (m) travelled along the path by time t."""
    s = np.concatenate(([0.0], np.cumsum(np.hypot(np.diff(path[:, 1]), np.diff(path[:, 2])))))
    return float(np.interp(t, path[:, 0], s))


def _merge_braking(path_a, path_b, t_a, t_b, i_a, i_b, la, lb):
    """How hard (m/s^2) the one that gets to the merge point second has to brake
    so as not to run into the one ahead, as both are predicted (the usual DRAC:
    closing speed^2 / (2 x room)). When the follower gets there: room = how far
    the leader has gone past the point minus half of each car's length; closing
    = follower's speed - leader's. inf if there is no room (side by side at the
    merge), 0 if the follower is no faster (it is just following)."""
    if t_a <= t_b:
        lead, t_l, fol, t_f, i_f, l_lead, l_fol = path_a, t_a, path_b, t_b, i_b, la, lb
    else:
        lead, t_l, fol, t_f, i_f, l_lead, l_fol = path_b, t_b, path_a, t_a, i_a, lb, la
    room = _s_at(lead, t_f) - _s_at(lead, t_l) - (l_lead / 2 + l_fol / 2)
    if room <= 0.0:
        return math.inf
    k = int(np.clip(np.searchsorted(lead[:, 0], t_f) - 1, 0, len(lead) - 2))
    closing = _speed_at(fol, i_f) - _speed_at(lead, k)
    return closing * closing / (2.0 * room) if closing > 0.0 else 0.0


def _driveable_part(path):
    """The path up to where it TURNS harder than the car can at its speed, or
    the whole path if it never does; None if nothing is left. A turn: the path
    ends up going TURN_DEG or more away from where it started (a lane shift, a
    straight lane wiggling sideways where a turn pocket splits off, doesn't),
    and its heading changes that much within TURN_WINDOW_M around the spot. Too
    hard: speed^2 x curvature, the sideways acceleration, over
    MAX_SIDE_ACCEL_MS2 (curvature over CURVE_WINDOW_M). E.g. the right-turn
    guess for a car still doing 9 m/s at the stop line: an 11 m-radius turn at
    9 m/s is 7.4 m/s^2, nobody turns like that, so the guess ends where the turn
    would start. Not replaced by anything: where the car really goes then is
    its straight-in-lane path (ru.v2v_straight), if it has one."""
    d = np.diff(path[:, 1:], axis=0)
    seg = np.hypot(d[:, 0], d[:, 1])
    moving = np.flatnonzero(seg > 1e-3)                       # segment indices that go somewhere
    n = len(moving)
    if n < 2:
        return path
    d, seg_m, dt = d[moving], seg[moving], np.diff(path[:, 0])[moving]
    heading = np.unwrap(np.arctan2(d[:, 1], d[:, 0]))
    s = np.concatenate(([0.0], np.cumsum(seg_m)[:-1]))        # where each segment starts
    first, last = heading[s <= CURVE_WINDOW_M].mean(), heading[s >= s[-1] - CURVE_WINDOW_M].mean()
    if abs(last - first) < math.radians(TURN_DEG):
        return path                                           # no turn
    j = np.searchsorted(s, s + CURVE_WINDOW_M)                # CURVE_WINDOW_M ahead of each segment
    ok = np.flatnonzero(j < n)
    if not len(ok):
        return path
    jj = j[ok]
    speed = seg_m[ok] / np.maximum(dt[ok], 1e-6)
    side = speed ** 2 * np.abs(heading[jj] - heading[ok]) / (s[jj] - s[ok])
    lo = np.searchsorted(s, s[ok] - TURN_WINDOW_M / 2)
    hi = np.clip(np.searchsorted(s, s[ok] + TURN_WINDOW_M / 2, side='right') - 1, 0, n - 1)
    turning = np.abs(heading[hi] - heading[lo]) >= math.radians(TURN_DEG)
    bad = np.flatnonzero((side > MAX_SIDE_ACCEL_MS2) & turning)
    if not len(bad):
        return path
    k = int(moving[ok[bad[0]]])                               # the path segment where the too-sharp turn starts
    return path[:k + 1] if k >= 1 else None


def _retimed(path, speed_now, accel):
    """The turning car's path with the same shape but timed for a car speeding
    up: the lab predicts a constant max(speed, 4.5 m/s) for all 5 s, so a car
    pulling away from the stop line is predicted too slow. Here it speeds up at
    `accel` (at most ACCEL_MAX_MS2) until max(speed_now, TURN_SPEED_CAP_MS), and
    is never later anywhere than the lab's own timing; carried on straight at
    that speed to the end of the 5 s if it now runs out of path sooner.
    Unchanged if it isn't speeding up (under ACCEL_MIN_MS2) or is at the cap."""
    cap = max(speed_now, TURN_SPEED_CAP_MS)
    if accel < ACCEL_MIN_MS2 or speed_now >= cap or len(path) < 2:
        return path
    a = min(accel, ACCEL_MAX_MS2)
    s = np.concatenate(([0.0], np.cumsum(np.hypot(np.diff(path[:, 1]), np.diff(path[:, 2])))))
    t_cap = (cap - speed_now) / a
    s_cap = speed_now * t_cap + 0.5 * a * t_cap * t_cap
    t_accel = np.where(s <= s_cap,
                       (np.sqrt(speed_now * speed_now + 2.0 * a * np.minimum(s, s_cap)) - speed_now) / a,
                       t_cap + (s - s_cap) / cap)
    out = np.column_stack((np.minimum(t_accel, path[:, 0]), path[:, 1], path[:, 2]))
    horizon = path[-1, 0]
    if out[-1, 0] < horizon - 1e-6:
        out = _extended(out, cap * (horizon - out[-1, 0]))
    return out


class SpeedHistory:
    """Each vehicle's speeds over the last ACCEL_WINDOW_S, for how fast it is
    speeding up. One per intersection (turn_conflict._Site.speeds)."""

    def __init__(self, window_s=ACCEL_WINDOW_S):
        self._window = window_s
        self._seen = {}   # traj_id -> deque of (time, speed)

    def update(self, objects, now):
        """{traj_id: acceleration m/s^2} for vehicles seen for (most of) the window."""
        accels, alive = {}, set()
        for ru in objects:
            if ru.category in _VRU:
                continue
            speed = ru.speed or 0.0
            history = self._seen.setdefault(ru.traj_id, deque())
            history.append((now, speed))
            alive.add(ru.traj_id)
            while len(history) > 1 and now - history[1][0] >= self._window:
                history.popleft()                     # keep the newest sample at least a window old
            t0, v0 = history[0]
            if now - t0 >= 0.8 * self._window:
                accels[ru.traj_id] = (speed - v0) / (now - t0)
        for k in [k for k in self._seen if k not in alive]:
            del self._seen[k]
        return accels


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


def _box(pts):
    return pts[:, 1].min(), pts[:, 2].min(), pts[:, 1].max(), pts[:, 2].max()


def _prepared_paths(ru, accel=None):
    """(turn paths as the turning vehicle, all paths as the other vehicle) for one
    vehicle; each entry (route_type, points, bounding box).
    As the turning vehicle: its turn paths, re-timed for its acceleration (_retimed).
    As the other vehicle: its paths plus its straight-on-in-lane path if there is
    one (ru.v2v_straight, see turn_conflict._vehicle_conflicts), each cut where it
    turns harder than the car could at its speed (_driveable_part)."""
    turns = []
    for route_type, pts, _ in _paths(ru, TURNS):
        if accel is not None:
            pts = _retimed(pts, ru.speed or 0.0, accel)
        turns.append((route_type, pts, _box(pts)))
    candidates = _paths(ru, _ALL_PATHS) + [
        (p.route_type, np.asarray(p.points, dtype=float), None)
        for p in getattr(ru, 'v2v_straight', None) or [] if p.points and len(p.points) >= 2]
    others = []
    for route_type, pts, _ in candidates:
        pts = _driveable_part(pts)
        if pts is not None:
            others.append((route_type, pts, _box(pts)))
    return turns, others


def check_pair(a, b, sizes, ttc_s, cross_gap_s, merge_brake_ms2, paths=None):
    """Most urgent VehicleConflict between turning vehicle `a` and vehicle `b`, or None.
    sizes: {id: (length, width)}; paths: {id: _prepared_paths(...)}, if already made."""
    la, wa = sizes[a.traj_id]
    lb, wb = sizes[b.traj_id]
    turns_a = paths[a.traj_id][0] if paths else _prepared_paths(a)[0]
    all_b = paths[b.traj_id][1] if paths else _prepared_paths(b)[1]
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
            # 4. only if it happens soon enough: the first one gets there within ttc_s
            ttc = min(t_a, t_b)           # time to conflict
            if ttc > ttc_s:
                continue
            # 5. crossing or merge? A crossing meets at an angle and the cars go
            #    separate ways; anything that ends up in one lane is a merge
            brake = None
            if angle >= CROSS_MIN_ANGLE_DEG and not _ends_up_together(path_a, path_b, i_a):
                # crossing: each car occupies the point for a moment (t +- pass),
                # pass = time to cover half its length + half the other's width +
                # PASS_MARGIN_M at its speed there (never below 0.5 m/s);
                # gap = time between one leaving and the other arriving, 0 if they overlap
                pass_a = (la / 2 + wb / 2 + PASS_MARGIN_M) / max(_speed_at(path_a, i_a), 0.5)
                pass_b = (lb / 2 + wa / 2 + PASS_MARGIN_M) / max(_speed_at(path_b, i_b), 0.5)
                gap = max(0.0, max(t_a - pass_a, t_b - pass_b) - min(t_a + pass_a, t_b + pass_b))
                kind, warn = 'crossing', gap <= cross_gap_s
            else:
                # merge: a conflict when the one coming in second would have to
                # brake harder than merge_brake_ms2 (or can't, side by side);
                # gap (how far apart in time they get there) is only shown
                gap = abs(t_a - t_b)
                brake = _merge_braking(path_a, path_b, t_a, t_b, i_a, i_b, la, lb)
                kind, warn = 'merge', brake > merge_brake_ms2
            if not warn:
                continue
            # 6. of all path combinations, keep the one that happens soonest
            if best is None or ttc < best.time_to_conflict:
                best = VehicleConflict(
                    vehicle_id=a.traj_id, other_id=b.traj_id, kind=kind, route_type=route_type,
                    time_to_conflict=round(ttc, 2), gap_s=round(gap, 2), point=(x, y),
                    vehicle_xy=(a.x, a.y), other_xy=(b.x, b.y),
                    brake_ms2=None if brake is None else (brake if math.isinf(brake) else round(brake, 2)),
                )
    return best


def find_vehicle_conflicts(objects, ttc_s, cross_gap_s, merge_brake_ms2, default_size=(4.0, 1.5),
                           turning_ids=None, accels=None):
    """Every turning, moving vehicle (only these IDs, if given) against every
    other moving vehicle, one conflict per pair at most (the one where the
    turning vehicle is checked first, by ID, when both are turning).

    objects          this frame's tracked road users from the lab's preprocessor
                     (turn_conflict.py step 7), each with .predicted_paths and .movement
    ttc_s            only conflicts the first car reaches within this (ttc_threshold, 5 s)
    cross_gap_s      V2V_CROSS_GAP_S;  merge_brake_ms2  V2V_MERGE_BRAKE_MS2
    default_size     (length, width) for a vehicle the sensor gave no size for
    turning_ids      with COLLISION_SCOPE=ego just {this car's ID}: only its turn is checked
    accels           {traj_id: m/s^2} from SpeedHistory: turning vehicles speeding up
                     get their paths re-timed (_retimed)

    Returns the conflicts found in THIS frame; VehicleConflictTracker decides
    which of them become warnings."""
    # pedestrians/cyclists are the lab's check; stopped vehicles have no path to compare
    moving = [ru for ru in objects
              if ru.category not in _VRU and getattr(ru, 'movement', None) != BehaviorType.STOP
              and getattr(ru, 'predicted_paths', None)]
    sizes = {ru.traj_id: (ru.length or default_size[0], ru.width or default_size[1]) for ru in moving}
    accels = accels or {}
    paths = {ru.traj_id: _prepared_paths(ru, accels.get(ru.traj_id)) for ru in moving}
    found, seen = [], set()
    for a in sorted(moving, key=lambda ru: ru.traj_id):
        if not paths[a.traj_id][0] or (turning_ids is not None and a.traj_id not in turning_ids):
            continue
        for b in moving:
            pair = frozenset((a.traj_id, b.traj_id))
            if b is a or pair in seen:
                continue
            c = check_pair(a, b, sizes, ttc_s, cross_gap_s, merge_brake_ms2, paths)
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
