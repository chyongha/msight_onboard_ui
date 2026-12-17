"""
Accuracy check against the lab: runs every recorded drive in data/ through the
backend's right-turn detector (no UDP, no UI needed) and compares, drive by
drive, whether it warned with the lab's own offline results (msight_warning_app).
It prints one line per drive and how many agree (90 of 90 when last run).

    python test_cases/collision/check_against_lab.py                 # all
    python test_cases/collision/check_against_lab.py --intersection huron_plymouth
    python test_cases/collision/check_against_lab.py --ego rtk       # real RTK GPS instead of BSM

With --ego bsm (default) the car's position comes from the same BSM the lab
used, so results should closely match; --ego rtk shows the effect of using a
GPS feed instead. Run in the collision conda env (environment.yml).
"""
import argparse
import contextlib
import io
import os
import sys

from recorded_data import SCENARIOS_DIR, ego_fixes, lab_results, lab_warning_times, map_name, read_sdsm_log, sdsm_path

from core import config

config.COLLISION_LOCATION = 'auto'  # the point is to check intersection selection too
# compare like with like, whatever deploy.env says: the lab's results are this
# car's own right-turn warnings about pedestrians
config.COLLISION_V2V = False
config.COLLISION_SCOPE = 'ego'
config.COLLISION_PREDICTION = 'right_turn'

from v2x.decoder import decode_message
from collision.turn_conflict import TurnConflictDetector


def run_scenario(scenario_dir, sensor, ego_kind):
    """Frame timestamps where the backend raised a warning, and the intersection it chose."""
    events = sorted([(ts, 'sdsm', h) for ts, h in read_sdsm_log(sdsm_path(scenario_dir, sensor))] +
                    [(ts, 'ego', (lat, lon)) for ts, lat, lon in ego_fixes(scenario_dir, ego_kind)],
                    key=lambda e: e[0])
    with contextlib.redirect_stdout(io.StringIO()):  # the formatter prints every frame
        detector = TurnConflictDetector(source=sensor)
        warned, sites = [], set()
        for ts, kind, payload in events:
            if kind == 'ego':
                detector.update_ego({'lat': payload[0], 'lon': payload[1]}, now=ts)
                continue
            try:
                _, frame = decode_message(payload.encode('ascii'))
            except Exception:
                continue
            frame['occurred_at'] = ts
            conflicts, _ = detector.process(payload, frame, received_at=ts)
            if detector._site is not None:
                sites.add(detector._site.name)
            if conflicts:
                warned.append(detector.last_frame_time)
    return warned, sites


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--intersection', nargs='+')
    p.add_argument('--sensor', nargs='+', default=['ouster', 'derq', 'msight'])
    p.add_argument('--ego', default='bsm', choices=['bsm', 'rtk'])
    args = p.parse_args()

    jobs = [j for j in lab_results()
            if (not args.intersection or j[1] in args.intersection) and j[2] in args.sensor]
    print(f'{len(jobs)} scenario/sensor runs, ego from {args.ego}\n')
    print(f'{"scenario/sensor":<52} {"lab":>8} {"ui":>8} {"first warning":>28}')

    agree = 0
    for scenario_dir, intersection, sensor, frames_csv in jobs:
        lab = lab_warning_times(frames_csv)
        ui, sites = run_scenario(scenario_dir, sensor, args.ego)
        label = f'{os.path.relpath(scenario_dir, SCENARIOS_DIR)}/{sensor}'
        first = (f'ui {ui[0] - lab[0]:+.1f}s vs lab' if lab and ui
                 else 'neither warned' if not lab and not ui else 'only lab warned' if lab else 'only ui warned')
        same = bool(lab) == bool(ui)
        agree += same
        flag = '' if same else '  <-- differs'
        if sites != {map_name(intersection)}:
            flag += f'  [intersection chosen: {",".join(sorted(sites)) or "none"}]'
        print(f'{label:<52} {len(lab):>5} fr {len(ui):>5} fr {first:>28}{flag}')

    print(f'\nWarned / didn\'t warn agrees in {agree} of {len(jobs)} runs')


if __name__ == '__main__':
    main()
