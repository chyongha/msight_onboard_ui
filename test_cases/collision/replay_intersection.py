"""
Replay a real recorded drive at one intersection: sends that drive's recorded
SDSM plus the test car's recorded GPS to the running backend, in real time, so
you can watch it on the map (and see whether a collision warning appears).

    python test_cases/collision/replay_intersection.py --list
    python test_cases/collision/replay_intersection.py huron_plymouth/clear_day_2026-04-02/vru_1
    python test_cases/collision/replay_intersection.py huron_plymouth/clear_day_2026-04-02/vru_1 --sensor derq
    python test_cases/collision/replay_intersection.py huron_plymouth/clear_day_2026-04-02/vru_1 --speed 2
    python test_cases/collision/replay_intersection.py glen_huron/clear_day_2026-04-12/left_turn_1   # a left turn

  --sensor  which roadside sensor's SDSM to send: ouster (default), derq or msight
  --ego     the car's position from rtk (its RTK GPS, default) or bsm (what it broadcast)
  --speed   playback speed, 2 = twice as fast

The backend should be in COLLISION_PREDICTION=right_turn or both_turns with COLLISION_SOURCE set
to the same sensor. For the left_turn_N drives (Ouster only), start the backend
with COLLISION_PREDICTION=both_turns to get left-turn warnings. Needs lanelet2 (the conda env in environment.yml) only on
the backend side; this script just sends.
"""
import argparse
import os
import sys
import time

from recorded_data import drive_dir as find_drive, ego_fixes, list_scenarios, read_sdsm_log, sdsm_path

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))  # test_cases/common.py

import common
from core import config


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('drive', nargs='?', help='intersection/condition/scenario, as shown by --list')
    p.add_argument('--list', action='store_true', help='list the recorded drives and exit')
    p.add_argument('--sensor', default=config.COLLISION_SOURCE, choices=['ouster', 'derq', 'msight'])
    p.add_argument('--ego', default='rtk', choices=['rtk', 'bsm'])
    p.add_argument('--speed', type=float, default=1.0)
    args = p.parse_args()

    if args.list or not args.drive:
        drives = list_scenarios()
        print(f'{len(drives)} recorded drives (intersection/condition/scenario):')
        for d in drives:
            sensors = [s for s in ('ouster', 'derq', 'msight') if sdsm_path(find_drive(d), s)]
            print(f'  {d:<55} {", ".join(sensors)}')
        return

    drive_dir = find_drive(args.drive)
    if drive_dir is None:
        sys.exit(f'no recorded drive "{args.drive}" - run with --list to see them')
    log = sdsm_path(drive_dir, args.sensor)
    if log is None:
        sys.exit(f'this drive has no {args.sensor} SDSM - run with --list to see which sensors it has')
    messages, fixes = read_sdsm_log(log), ego_fixes(drive_dir, args.ego)
    if 'left_turn' in os.path.basename(drive_dir) and config.COLLISION_PREDICTION != 'both_turns':
        print(f'Note: deploy.env has COLLISION_PREDICTION={config.COLLISION_PREDICTION}; start the backend with COLLISION_PREDICTION=both_turns '
              'to get left-turn warnings.\n')
    if config.COLLISION_SOURCE != args.sensor:
        print(f'Note: deploy.env has COLLISION_SOURCE={config.COLLISION_SOURCE}; the backend ignores '
              f'{args.sensor} SDSM for collision prediction unless that matches.\n')

    events = sorted([(ts, 'sdsm', hex_str) for ts, hex_str in messages] +
                    [(ts, 'ego', (lat, lon)) for ts, lat, lon in fixes], key=lambda e: e[0])
    first_ts = events[0][0]
    print(f'Replaying {len(messages)} {args.sensor} SDSM + {len(fixes)} {args.ego} GPS fixes '
          f'({(events[-1][0] - first_ts) / args.speed:.0f} s)')

    start = time.time()
    for ts, kind, payload in events:
        time.sleep(max(0.0, start + (ts - first_ts) / args.speed - time.time()))
        if kind == 'ego':
            common.send_ego(*payload)
        else:
            common.send_hex(payload, 'SDSM', common.SDSM_TARGET, quiet=True)
    print('done')


if __name__ == '__main__':
    main()
