"""
GPS test: sends this car's position to the running backend, the way
gps_bridge.py does. It shows as the cyan car on the map and in the GPS box.

    python test_cases/gps/test_gps.py                  # moving: drives back and forth near the intersection, until Ctrl+C
    python test_cases/gps/test_gps.py still            # parked in one spot for 15 s
    python test_cases/gps/test_gps.py signal-loss      # 10 s of fixes, then silence: car and GPS box should clear
    python test_cases/gps/test_gps.py moving --seconds 30

Fixes go out every 0.5 s.
"""
import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # test_cases/common.py

import common

PARKED = common.offset_latlon(common.INTERSECTION_LAT, common.INTERSECTION_LON, 5.0, -8.0)

# name -> (position at time t, default seconds; None = until Ctrl+C)
SCENARIOS = {
    'moving': (common.moving_ego_position, None),
    'still': (lambda t: PARKED, 15),
    'signal-loss': (common.moving_ego_position, 10),
}


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('scenario', nargs='?', default='moving', choices=list(SCENARIOS))
    p.add_argument('--seconds', type=float, help='how long to send (default depends on the scenario)')
    args = p.parse_args()

    position_at, default_s = SCENARIOS[args.scenario]
    seconds = args.seconds if args.seconds is not None else default_s
    print(f'{args.scenario}: one GPS fix every 0.5 s, {"until Ctrl+C" if seconds is None else f"for {seconds:g} s"}')
    start, cnt = time.time(), 0
    try:
        while seconds is None or time.time() - start < seconds:
            common.send_ego(*position_at(time.time() - start))
            cnt += 1
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    print(f'sent {cnt} fixes')
    if args.scenario == 'signal-loss':
        print('stopped sending - the car and GPS box should clear within about 5 s')


if __name__ == '__main__':
    main()
