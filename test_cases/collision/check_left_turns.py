"""
Left-turn check on real data: runs the lab's staged left-turn drives
(data/left_turn/, 37 Ouster runs at mapped intersections) through the backend's
collision detector with COLLISION_PREDICTION=both_turns and checks the left-turn PATH
PREDICTION against where the test car really went (its RTK GPS). No UI needed.

    python test_cases/collision/check_left_turns.py
    python test_cases/collision/check_left_turns.py --intersection huron_plymouth

Only frames where the car REALLY turns within the next 3 s are used (its RTK
heading changes by more than 30 degrees and it is moving faster than 2 m/s).
For those it reports:
  - coverage: how many had a left-turn path (the ones a pedestrian warning can come from)
  - error: predicted position 1, 2 and 3 s ahead vs the RTK position at that time
  - collision warnings for this car (counted, not judged: no pedestrian RTK in these runs)

Note: with COLLISION_PREDICTION=right_turn the car gets the SAME path geometry (the lane's
only way forward is the turn); it is just labelled "straight" and never checked
against pedestrians. So the left-turn option changes what is checked, not the path.
"""
import argparse
import sys

# print each line as soon as it's ready, even into a pipe or an IDE's output panel
sys.stdout.reconfigure(line_buffering=True)
print('Loading the collision engine (lanelet2 maps)... this run takes 2-3 minutes.')
import contextlib
import io
import math
import os
import statistics

from recorded_data import DATA_DIR, ego_fixes, read_sdsm_log, sdsm_path

from core import config

config.COLLISION_LOCATION = 'auto'
config.COLLISION_V2V = False  # pedestrian warnings only (vehicle-to-vehicle is checked by test_collision.py)

from v2x.decoder import decode_message
from core.geometry import distance_m
from collision import turn_conflict
from collision.turn_conflict import EGO_TRAJ_ID, TurnConflictDetector
from warning.preprocessing import preprocessor as _pp

LEFT_DIR = os.path.join(DATA_DIR, 'left_turn')
HORIZONS_S = (1.0, 2.0, 3.0)

# capture what the preprocessor predicts each frame (script only; the engine is unchanged)
_captured = {}
_original_process = _pp.StreamPreprocessor.process


def _capturing_process(self, frame):
    objects = _original_process(self, frame)
    _captured['objects'], _captured['t'] = objects, frame.timestamp
    return objects


_pp.StreamPreprocessor.process = _capturing_process


def runs(intersections=None):
    found = []
    for root, _, files in os.walk(LEFT_DIR):
        if 'sdsm_3434_ouster.txt' in files:
            inter = os.path.relpath(root, LEFT_DIR).split(os.sep)[0]
            if not intersections or inter in intersections:
                found.append(root)
    return sorted(found)


def interp_fix(fixes, t):
    """RTK (lat, lon) at time t, or None outside the recording."""
    if not fixes or t < fixes[0][0] or t > fixes[-1][0]:
        return None
    for (t0, a0, b0), (t1, a1, b1) in zip(fixes, fixes[1:]):
        if t0 <= t <= t1:
            f = (t - t0) / (t1 - t0) if t1 > t0 else 0.0
            return a0 + f * (a1 - a0), b0 + f * (b1 - b0)
    return None


def turning_soon(fixes, t, horizon=3.0, min_turn_deg=30.0, min_speed=2.0):
    """True if, per RTK, the car is moving and its heading changes by more than
    min_turn_deg between t and t + horizon (it really turns in the next 3 s)."""
    def heading_speed(ta, tb):
        a, b = interp_fix(fixes, ta), interp_fix(fixes, tb)
        if a is None or b is None:
            return None, 0.0
        d = distance_m(a[0], a[1], b[0], b[1])
        h = math.atan2((b[1] - a[1]) * math.cos(math.radians(a[0])), b[0] - a[0])
        return h, d / (tb - ta)
    h0, v0 = heading_speed(t, t + 0.5)
    h1, _ = heading_speed(t + horizon - 0.5, t + horizon)
    if h0 is None or h1 is None or v0 < min_speed:
        return False
    return abs(math.degrees(math.atan2(math.sin(h1 - h0), math.cos(h1 - h0)))) > min_turn_deg


def run_one(scenario_dir, left_on, route_type='left_turn'):
    config.COLLISION_PREDICTION = 'both_turns' if left_on else 'right_turn'
    rtk = ego_fixes(scenario_dir, 'rtk')
    events = sorted([(ts, 'sdsm', h) for ts, h in read_sdsm_log(sdsm_path(scenario_dir, 'ouster'))] +
                    [(ts, 'ego', (a, b)) for ts, a, b in ego_fixes(scenario_dir, 'bsm')], key=lambda e: e[0])
    errors = {h: [] for h in HORIZONS_S}
    turning_frames = left_frames = 0
    warn_frames = 0
    with contextlib.redirect_stdout(io.StringIO()):
        det = TurnConflictDetector(source='ouster')
        for ts, kind, payload in events:
            if kind == 'ego':
                det.update_ego({'lat': payload[0], 'lon': payload[1]}, now=ts)
                continue
            try:
                _, frame = decode_message(payload.encode('ascii'))
            except Exception:
                continue
            frame['occurred_at'] = ts
            _captured.clear()
            conflicts, _ = det.process(payload, frame, received_at=ts)
            warn_frames += any(c.get('involves_you', True) for c in conflicts)
            if 'objects' not in _captured or det._site is None:
                continue
            ego = next((o for o in _captured['objects'] if o.traj_id == EGO_TRAJ_ID), None)
            paths = getattr(ego, 'predicted_paths', None) or []
            if not paths:
                continue
            t0 = _captured['t']
            if not turning_soon(rtk, t0):
                continue
            turning_frames += 1
            path = next((p for p in paths if p.route_type == route_type), None)
            left_frames += path is not None
            path = path or paths[0]
            for h in HORIZONS_S:
                actual = interp_fix(rtk, t0 + h)
                pred = next(((x, y) for t, x, y in path.points if abs(t - h) < 1e-6), None)
                if actual is None or pred is None:
                    continue
                lat, lon = det._site.to_latlon(*pred)
                errors[h].append(distance_m(lat, lon, actual[0], actual[1]))
    return errors, turning_frames, left_frames, warn_frames


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--intersection', nargs='+')
    args = p.parse_args()
    found = runs(args.intersection)
    print(f'{len(found)} left-turn runs (Ouster), COLLISION_PREDICTION=both_turns\n')
    print(f'{"run":<46} {"turning frames with a left path":>32} {"error at 1 / 2 / 3 s":>22} {"warnings":>9}')
    all_err = {h: [] for h in HORIZONS_S}
    totals = {'turning': 0, 'left': 0, 'warn': 0, 'runs_left': 0}
    for d in found:
        errs, turning, left, warn = run_one(d, True)
        for h in HORIZONS_S:
            all_err[h] += errs[h]
        totals['turning'] += turning
        totals['left'] += left
        totals['warn'] += warn
        totals['runs_left'] += left > 0
        med = ' / '.join(f'{statistics.median(errs[h]):4.1f}' if errs[h] else '   -' for h in HORIZONS_S)
        cover = f'{left} of {turning}' if turning else 'car never turned (moving)'
        print(f'{os.path.relpath(d, LEFT_DIR):<46} {cover:>32} {med:>20} m {warn:>9}')

    print()
    if totals['turning']:
        print(f"Turning frames with a left-turn path: {totals['left']} of {totals['turning']}"
              f" ({100 * totals['left'] / totals['turning']:.0f}%); runs with one at all: {totals['runs_left']} of {len(found)}")
    print('Predicted position error vs RTK while turning, median: ' +
          ', '.join(f'{statistics.median(all_err[h]):.1f} m at {h:.0f} s' for h in HORIZONS_S if all_err[h]))
    print(f"Frames with a collision warning for this car: {totals['warn']} (counted, not judged)")


if __name__ == '__main__':
    main()
