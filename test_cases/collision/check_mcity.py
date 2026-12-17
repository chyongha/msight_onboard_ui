"""
Check the Mcity maps (collision_engine/map_files/mcity_*, made by
scripts/make_mcity_maps.py) with the backend's real collision code. No UI needed.

For every tagged turn at every Mcity intersection it makes up a drive: this car
comes 35 m up the approach lane at 7 m/s and turns, while a pedestrian
walks across the road the car turns into, timed to meet it 4 m after the turn.
Each turn is run twice:
  - meet:  the pedestrian arrives with the car       -> expect a warning
  - late:  the pedestrian arrives 12 s after the car  -> expect none

    python test_cases/collision/check_mcity.py              # right and left turns
    python test_cases/collision/check_mcity.py --right-only
    python test_cases/collision/check_mcity.py --map mcity_052_039

The intersection is picked from GPS exactly as in the car (COLLISION_LOCATION=auto),
so this also checks that the right Mcity map is chosen near each turn. Needs
lanelet2 (the conda env in environment.yml on macOS).
"""
import argparse
import contextlib
import io
import math
import os
import sys

sys.stdout.reconfigure(line_buffering=True)

from test_collision import (CAR_ID, PEDESTRIAN_ID, RATE_HZ, START, along, compass, encode_ouster_sdsm,
                            to_sdsm_offsets)

from core import config
from v2x.decoder import decode_message

CAR_SPEED, PEDESTRIAN_SPEED = 7.0, 1.4
APPROACH_M, DEPART_M = 35.0, 25.0
MEET_AFTER_TURN_M = 4.0
KERB_M = 6.0                 # the pedestrian waits this far to the right of the car's lane


def chain(site_map, start, step, metres):
    """Follow lanes back (step=get_predecessors) or forward (get_successors) for `metres`."""
    lanes, done, lid = [], 0.0, start
    while done < metres:
        nxt = step(lid)
        if not nxt:
            break
        lid = nxt[0]
        lanes.append(lid)
        done += _length(site_map, lid)
    return lanes


def _length(site_map, lid):
    c = [(p.x, p.y) for p in site_map.laneletLayer[lid].centerline]
    return sum(math.dist(a, b) for a, b in zip(c, c[1:]))


def route_polyline(site_map, turning):
    before = chain(site_map, turning, site_map.get_predecessors, APPROACH_M)[::-1]
    after = chain(site_map, turning, site_map.get_successors, DEPART_M)
    points, turn_end_s = [], None
    for lid in before + [turning] + after:
        for p in site_map.laneletLayer[lid].centerline:
            if not points or math.dist((p.x, p.y), points[-1]) > 1e-3:
                points.append((p.x, p.y))
        if lid == turning:
            turn_end_s = len(points) - 1
    lengths = [0.0]
    for a, b in zip(points, points[1:]):
        lengths.append(lengths[-1] + math.dist(a, b))
    # start the car APPROACH_M before the turn
    turn_start = lengths[turn_end_s] - _length(site_map, turning)
    return points, lengths, max(0.0, turn_start - APPROACH_M), lengths[turn_end_s]


def messages(site_map, offset, rotate, turning, delay_s):
    points, lengths, s0, turn_end = route_polyline(site_map, turning)
    s_meet = min(turn_end + MEET_AFTER_TURN_M, lengths[-1])
    mx, my, mh = along(points, lengths, s_meet)
    t_meet = (s_meet - s0) / CAR_SPEED
    # pedestrian waits at the kerb KERB_M to the car's right, then walks across
    # the car's lane, arriving at t_meet + delay
    cross = mh + math.pi / 2                       # walking direction: right side -> left side
    px0, py0 = mx - KERB_M * math.cos(cross), my - KERB_M * math.sin(cross)
    t_go = t_meet + delay_s - KERB_M / PEDESTRIAN_SPEED
    out = []
    seconds = (lengths[-1] - s0) / CAR_SPEED   # stop when the car reaches the end of the route
    from lanelet2.core import BasicPoint3d
    for step in range(int(seconds * RATE_HZ)):
        t = step / RATE_HZ
        s = s0 + CAR_SPEED * t
        cx, cy, ch = along(points, lengths, s)
        moving = s < lengths[-1]
        walked = PEDESTRIAN_SPEED * max(0.0, t - t_go)
        px, py = px0 + walked * math.cos(cross), py0 + walked * math.sin(cross)
        objects = []
        for oid, kind, x, y, speed, theta in ((CAR_ID, 'vehicle', cx, cy, CAR_SPEED if moving else 0.0, ch),
                                              (PEDESTRIAN_ID, 'vru', px, py, PEDESTRIAN_SPEED if t >= t_go else 0.0, cross)):
            ox, oy = to_sdsm_offsets(x, y, offset, rotate)
            objects.append({'id': oid, 'type': kind, 'offset_x': ox, 'offset_y': oy, 'speed': speed,
                            'heading': compass(theta)})
        gps = site_map.origin_projector.reverse(BasicPoint3d(cx, cy, 0.0))
        out.append((t, encode_ouster_sdsm(step, START + __import__('datetime').timedelta(seconds=t), site_map, objects),
                    {'lat': gps.lat, 'lon': gps.lon}, math.hypot(cx - px, cy - py)))
    return out


def run(msgs):
    from collision.turn_conflict import TurnConflictDetector
    with contextlib.redirect_stdout(io.StringIO()):
        det = TurnConflictDetector(source='ouster')
    start = START.timestamp()
    first, sites = None, []
    for t, hex_sdsm, fix, _ in msgs:
        now = start + t
        det.update_ego(fix, now=now)
        with contextlib.redirect_stdout(io.StringIO()):
            _, frame = decode_message(hex_sdsm.encode('ascii'))
            conflicts, _ = det.process(hex_sdsm, frame, received_at=now)
        if det._site is not None and (not sites or sites[-1] != det._site.name):
            sites.append(det._site.name)
        mine = [c for c in conflicts if c.get('involves_you')]
        if mine and first is None:
            first = (t, mine[0]['time_to_conflict'], mine[0].get('turn'))
    return first, sites


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--map', nargs='+', help='only these mcity_* folders')
    p.add_argument('--right-only', action='store_true')
    args = p.parse_args()

    config.COLLISION_LOCATION = 'auto'
    config.COLLISION_SCOPE = 'ego'
    config.COLLISION_PREDICTION = 'right_turn' if args.right_only else 'both_turns'
    from collision.turn_conflict import load_site
    names = sorted(d for d in os.listdir(os.path.join(config.COLLISION_ENGINE_DIR, 'map_files'))
                   if d.startswith('mcity_') and os.path.isdir(os.path.join(config.COLLISION_ENGINE_DIR, 'map_files', d)))
    if args.map:
        names = [n for n in names if n in args.map]

    passed = total = 0
    for name in names:
        with contextlib.redirect_stdout(io.StringIO()):
            site_map, _, offset, rotate = load_site(name, 'ouster')
        routes = [('right', r) for r in site_map.right_turn_routes]
        if not args.right_only:
            routes += [('left', r) for r in site_map.left_turn_routes]
        print(f'{name}: {len(site_map.right_turn_routes)} right, {len(site_map.left_turn_routes)} left turn routes')
        for kind, route in routes:
            turning = route['turning_lanelet']
            for label, delay, expect in (('meet', 0.0, True), ('late', 12.0, False)):
                first, sites = run(messages(site_map, offset, rotate, turning, delay))
                ok = (first is not None) == expect and (first is None or first[2] == kind)
                passed += ok
                total += 1
                got = (f'{first[2]}-turn warning at t={first[0]:.1f}s ({first[1]:.1f} s ahead)' if first else 'no warning')
                where = '' if sites == [name] else f'  [maps used: {" -> ".join(sites) or "none"}]'
                print(f'  {"PASS" if ok else "FAIL"}  {kind:<5} lane {turning:<6} {label}: {got}{where}')
    print(f'\n{passed} of {total} passed')
    sys.exit(0 if passed == total else 1)


if __name__ == '__main__':
    main()
