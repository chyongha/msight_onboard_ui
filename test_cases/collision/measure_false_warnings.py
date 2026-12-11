"""
False-warning measurement: runs every recorded drive through the backend's
collision detector (no UDP, no UI) and judges each warning against what really
happened, using the RTK GPS of BOTH the test car (rtk_veh.csv) and the staged
pedestrian (rtk_vru.csv).

    python test_cases/collision/measure_false_warnings.py                    # all runs (~10 min)
    python test_cases/collision/measure_false_warnings.py --intersection huron_plymouth
    python test_cases/collision/measure_false_warnings.py --sensor ouster --csv /tmp/fw.csv
    python test_cases/collision/measure_false_warnings.py --scope all        # also count NEARBY warnings

Ground truth (same method and constants as the lab's analysis/07_warning_analysis.py
and 03_analyze.py, copied here so the UI stays standalone):
  - the pedestrian "starts crossing" at the first moment, within 50 m of the
    intersection, after which they keep moving above 0.8 m/s for 5 s
  - the real conflict point is where the two real RTK paths cross; each party's
    arrival time there gives the PET (post-encroachment time, the gap between them)
  - a run is a REAL conflict when the paths cross with PET <= --pet seconds (default 5 s,
    the usual upper bound for a potential conflict; under ~1.5 s is a serious one)

Each frame where the UI shows a warning is put in one bucket:
  valid             staged pedestrian, real conflict, after they started crossing, before both passed
  before_crossing   pedestrian hadn't started crossing yet (the lab ignores these too)
  after_passing     both had already passed the conflict point
  not_a_conflict    the real paths never crossed, or PET > --pet (they never came close in time)
  other_pedestrian  about someone other than the RTK pedestrian: no ground truth, not judged
Run results: hit (real conflict, warned validly), miss (real conflict, no valid
warning), false_alarm (no real conflict but warned), quiet (no conflict, no warning).
"""
import argparse
import sys

# print each line as soon as it's ready, even into a pipe or an IDE's output panel
sys.stdout.reconfigure(line_buffering=True)
print('Loading the collision engine (lanelet2 maps)... this run takes about 10 minutes for all runs.')
import contextlib
import csv
import io
import math
import os
import statistics
import sys

from recorded_data import SCENARIOS_DIR, ego_fixes, lab_results, read_sdsm_log, sdsm_path

from core import config

config.COLLISION_LOCATION = 'auto'
config.COLLISION_V2V = False  # pedestrian warnings only (vehicle-to-vehicle is checked by test_collision.py)

from v2x.decoder import decode_message
from collision.turn_conflict import TurnConflictDetector

# intersection centres for the 50 m "in the crossing area" check (lab: analysis/constant.py)
REF_POINTS = {
    'huron_plymouth': (42.302593, -83.704383),
    'glen_huron': (42.28136667, -83.73555556),
    'arbordale_stadium': (42.27033076, -83.77385314),
    'maple_miller': (42.29504444, -83.78091667),
    'fuller_huron': (42.277605, -83.698910),
    'hubbard_huron': (42.29538075197623, -83.7049081118367),
    'fuller_maiden': (42.28624167, -83.73251389),
    'fuller_glen': (42.28537222, -83.73543889),
    'main_stadium': (42.26418333, -83.75022222),
    'maple_mapleVillage': (42.28324543215579, -83.78044025479343),
    'pauline_stadium': (42.26815556, -83.77122222),
    'fuller_glazier': (42.28727222, -83.71186389),
    'fuller_fullerCt': (42.283761, -83.711010),
}
ROI_RADIUS_M = 50.0
CROSSING_WINDOW_S = 5.0
CROSSING_SPEED = 0.8
# a warned VRU within this of the RTK pedestrian is the staged pedestrian. Same as the
# lab's trajectory-matching limit (DIS_TH in 03_analyze.py): sensor position error plus
# latency put detections 3-8 m off at times, and no warned VRU was ever farther than 15 m
SAME_PEDESTRIAN_M = 10.0
BUCKETS = ['valid', 'before_crossing', 'after_passing', 'not_a_conflict', 'other_pedestrian']


# --------------------------------------------------------------------------- #
# Ground truth from RTK (lab method)
# --------------------------------------------------------------------------- #

def read_rtk(path):
    rows = []
    with open(path) as f:
        for r in csv.DictReader(f):
            try:
                rows.append((float(r['UTC Timestamp']), float(r['lat']), float(r['lon'])))
            except (KeyError, ValueError):
                continue
    rows.sort()
    dedup = []
    for r in rows:
        if not dedup or r[0] > dedup[-1][0]:
            dedup.append(r)
    return dedup


def to_xy(lat, lon, ref_lat):
    return lon * 111000.0 * math.cos(math.radians(ref_lat)), lat * 111000.0


def track(rows, ref_lat):
    """{'t', 'x', 'y', 'speed', 'cum'} with speed from a +-5 sample window, like the lab."""
    t = [r[0] for r in rows]
    xy = [to_xy(r[1], r[2], ref_lat) for r in rows]
    x, y = [p[0] for p in xy], [p[1] for p in xy]
    n = len(t)
    speed = []
    for i in range(n):
        lo, hi = max(0, i - 5), min(n - 1, i + 5)
        dt = t[hi] - t[lo]
        speed.append(math.hypot(x[hi] - x[lo], y[hi] - y[lo]) / dt if dt > 0 else 0.0)
    cum = [0.0]
    for i in range(1, n):
        cum.append(cum[-1] + math.hypot(x[i] - x[i - 1], y[i] - y[i - 1]))
    return {'t': t, 'x': x, 'y': y, 'speed': speed, 'cum': cum}


def interp(t, ts, vs):
    if t <= ts[0]:
        return vs[0]
    if t >= ts[-1]:
        return vs[-1]
    lo, hi = 0, len(ts) - 1
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if ts[mid] <= t:
            lo = mid
        else:
            hi = mid
    f = (t - ts[lo]) / (ts[hi] - ts[lo]) if ts[hi] > ts[lo] else 0.0
    return vs[lo] + f * (vs[hi] - vs[lo])


def crossing_start(ped, ref, ref_lat):
    """Lab's find_crossing_start: fresh transition into >= 5 s of motion above 0.8 m/s inside the ROI."""
    cx, cy = to_xy(ref[0], ref[1], ref_lat)
    n = len(ped['t'])
    for i in range(n):
        if math.hypot(ped['x'][i] - cx, ped['y'][i] - cy) > ROI_RADIUS_M:
            continue
        if i > 0 and ped['speed'][i - 1] > CROSSING_SPEED:
            continue
        end = ped['t'][i] + CROSSING_WINDOW_S
        if ped['t'][-1] < end:
            continue
        j = i
        ok = True
        while j < n and ped['t'][j] <= end:
            if ped['speed'][j] <= CROSSING_SPEED:
                ok = False
                break
            j += 1
        if ok:
            return ped['t'][i]
    return None


def _cross(ox, oy, ax, ay, bx, by):
    return (ax - ox) * (by - oy) - (ay - oy) * (bx - ox)


def conflict_point(car, ped):
    """(t_car, t_ped, x, y): when each reaches the first point where the real paths cross, or None."""
    for i in range(len(car['t']) - 1):
        for j in range(len(ped['t']) - 1):
            x0v, y0v, x1v, y1v = car['x'][i], car['y'][i], car['x'][i + 1], car['y'][i + 1]
            x0u, y0u, x1u, y1u = ped['x'][j], ped['y'][j], ped['x'][j + 1], ped['y'][j + 1]
            d1 = _cross(x0u, y0u, x1u, y1u, x0v, y0v)
            d2 = _cross(x0u, y0u, x1u, y1u, x1v, y1v)
            d3 = _cross(x0v, y0v, x1v, y1v, x0u, y0u)
            d4 = _cross(x0v, y0v, x1v, y1v, x1u, y1u)
            if ((d1 > 0) != (d2 > 0)) and ((d3 > 0) != (d4 > 0)) and d1 != d2 and d3 != d4:
                s_v, s_u = d1 / (d1 - d2), d3 / (d3 - d4)
                return (car['t'][i] + s_v * (car['t'][i + 1] - car['t'][i]),
                        ped['t'][j] + s_u * (ped['t'][j + 1] - ped['t'][j]),
                        x0v + s_v * (x1v - x0v), y0v + s_v * (y1v - y0v))
    return None


def gt_ttc(t, car, ped, point):
    """Lab's TTC at time t: whoever reaches the real conflict point sooner, at their current speed."""
    if point is None:
        return None
    t_car, t_ped = point[0], point[1]
    out = []
    for trk, t_at in ((car, t_car), (ped, t_ped)):
        if not (trk['t'][0] <= t <= trk['t'][-1]):
            return None
        remaining = interp(t_at, trk['t'], trk['cum']) - interp(t, trk['t'], trk['cum'])
        speed = interp(t, trk['t'], trk['speed'])
        if remaining < 0 or speed < 0.1:
            return None
        out.append(remaining / speed)
    return min(out)


# --------------------------------------------------------------------------- #
# One run
# --------------------------------------------------------------------------- #

def judge_run(scenario_dir, intersection, sensor, ego_kind, pet_max):
    car_rows = read_rtk(os.path.join(scenario_dir, 'rtk_veh.csv'))
    ped_path = os.path.join(scenario_dir, 'rtk_vru.csv')
    if len(car_rows) < 2 or not os.path.exists(ped_path):
        return None
    ped_rows = read_rtk(ped_path)
    if len(ped_rows) < 2:
        return None
    ref = REF_POINTS.get(intersection, (car_rows[0][1], car_rows[0][2]))
    ref_lat = ref[0]
    car, ped = track(car_rows, ref_lat), track(ped_rows, ref_lat)
    t_start = crossing_start(ped, ref, ref_lat)
    point = conflict_point(car, ped)
    pet = abs(point[0] - point[1]) if point else None
    real = pet is not None and pet <= pet_max

    events = sorted([(ts, 'sdsm', h) for ts, h in read_sdsm_log(sdsm_path(scenario_dir, sensor))] +
                    [(ts, 'ego', (a, b)) for ts, a, b in ego_fixes(scenario_dir, ego_kind)], key=lambda e: e[0])
    buckets = dict.fromkeys(BUCKETS, 0)
    nearby_frames = 0
    first_valid = None
    with contextlib.redirect_stdout(io.StringIO()):
        det = TurnConflictDetector(source=sensor)
        for ts, kind, payload in events:
            if kind == 'ego':
                det.update_ego({'lat': payload[0], 'lon': payload[1]}, now=ts)
                continue
            try:
                _, frame = decode_message(payload.encode('ascii'))
            except Exception:
                continue
            frame['occurred_at'] = ts
            conflicts, _ = det.process(payload, frame, received_at=ts)
            if not conflicts:
                continue
            mine = [c for c in conflicts if c.get('involves_you', True)]
            nearby_frames += len(mine) < len(conflicts)
            if not mine:
                continue
            t = det.last_frame_time
            px, py = interp(t, ped['t'], ped['x']), interp(t, ped['t'], ped['y'])
            staged = ped['t'][0] - 1 <= t <= ped['t'][-1] + 1 and any(
                math.hypot(to_xy(c['vru']['lat'], c['vru']['lon'], ref_lat)[0] - px,
                           to_xy(c['vru']['lat'], c['vru']['lon'], ref_lat)[1] - py) <= SAME_PEDESTRIAN_M
                for c in mine)
            if not staged:
                bucket = 'other_pedestrian'
            elif t_start is not None and t < t_start:
                bucket = 'before_crossing'
            elif point is not None and t > max(point[0], point[1]):
                bucket = 'after_passing'
            elif not real:
                bucket = 'not_a_conflict'
            else:
                bucket = 'valid'
                if first_valid is None:
                    first_valid = t
            buckets[bucket] += 1
    return {'t_start': t_start, 'pet': pet, 'real': real, 'first_valid': first_valid,
            'lead': gt_ttc(first_valid, car, ped, point) if first_valid else None,
            'nearby_frames': nearby_frames, 'buckets': buckets}


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--intersection', nargs='+')
    p.add_argument('--sensor', nargs='+', default=['ouster', 'derq', 'msight'])
    p.add_argument('--ego', default='bsm', choices=['bsm', 'rtk'], help='car position the detector gets (bsm = what the lab used)')
    p.add_argument('--scope', default='ego', choices=['ego', 'all'])
    p.add_argument('--pet', type=float, default=5.0, help='PET (s) at or below which a run is a real (potential) conflict; 5 s is the usual upper bound')
    p.add_argument('--csv', help='also write one row per run here')
    args = p.parse_args()
    config.COLLISION_SCOPE = args.scope

    jobs = [j for j in lab_results()
            if (not args.intersection or j[1] in args.intersection) and j[2] in args.sensor]
    print(f'{len(jobs)} runs, ego from {args.ego}, real conflict = paths cross with PET <= {args.pet:g} s\n')
    head = f'{"run/sensor":<50} {"PET":>5} {"result":<11} {"lead":>5} ' + ' '.join(f'{b[:9]:>9}' for b in BUCKETS)
    print(head)
    rows = []
    for scenario_dir, intersection, sensor, _ in jobs:
        r = judge_run(scenario_dir, intersection, sensor, args.ego, args.pet)
        label = f'{os.path.relpath(scenario_dir, SCENARIOS_DIR)}/{sensor}'
        if r is None:
            print(f'{label:<50} (no RTK for the car or pedestrian, skipped)')
            continue
        b = r['buckets']
        judged_false = b['before_crossing'] + b['after_passing'] + b['not_a_conflict']
        if r['real']:
            result = 'hit' if b['valid'] else 'MISS'
        else:
            result = 'FALSE ALARM' if judged_false else 'quiet'
        pet = f'{r["pet"]:.1f}' if r['pet'] is not None else '-'
        lead = f'{r["lead"]:.1f}' if r['lead'] is not None else '-'
        print(f'{label:<50} {pet:>5} {result:<11} {lead:>5} ' + ' '.join(f'{b[k]:>9}' for k in BUCKETS)
              + (f'   +{r["nearby_frames"]} nearby' if args.scope == 'all' and r['nearby_frames'] else ''))
        rows.append({'run': label, 'sensor': sensor, 'pet_s': r['pet'], 'real_conflict': r['real'], 'result': result,
                     'lead_s': r['lead'], 'nearby_frames': r['nearby_frames'], **b})

    if not rows:
        return
    total = {k: sum(r[k] for r in rows) for k in BUCKETS}
    judged = sum(total[k] for k in BUCKETS if k != 'other_pedestrian')
    false_frames = total['before_crossing'] + total['after_passing'] + total['not_a_conflict']
    res = {k: sum(r['result'] == k for r in rows) for k in ('hit', 'MISS', 'FALSE ALARM', 'quiet')}
    leads = [r['lead_s'] for r in rows if r['lead_s'] is not None]
    print(f"\nRuns: {res['hit']} hit, {res['MISS']} missed, {res['FALSE ALARM']} false alarm, {res['quiet']} quiet "
          f"({sum(r['real_conflict'] for r in rows)} of {len(rows)} were real conflicts)")
    print(f'Warning frames about the RTK pedestrian: {judged}; '
          f'false {false_frames} ({100 * false_frames / judged if judged else 0:.0f}%): '
          f"{total['before_crossing']} before crossing, {total['after_passing']} after passing, "
          f"{total['not_a_conflict']} not a conflict")
    print(f"Warning frames about other pedestrians (not judged): {total['other_pedestrian']}")
    if leads:
        print(f'Lead time at the first valid warning (real TTC): median {statistics.median(leads):.1f} s, '
              f'min {min(leads):.1f} s, max {max(leads):.1f} s')
    if args.scope == 'all':
        print(f"Frames with a NEARBY warning (other vehicles, not judged): {sum(r['nearby_frames'] for r in rows)}")
    if args.csv:
        with open(args.csv, 'w', newline='') as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
        print(f'wrote {args.csv}')


if __name__ == '__main__':
    main()
