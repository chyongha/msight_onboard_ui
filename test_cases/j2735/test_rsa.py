"""
RSA test: sends RSA messages (road hazards at the intersection) to the running
backend. Each should appear as a card in the UI and a red alert pin on the map,
then clear itself about 5 s later.

    python test_cases/j2735/test_rsa.py                     # every scenario, 4 s apart
    python test_cases/j2735/test_rsa.py black-ice           # just one
    python test_cases/j2735/test_rsa.py out-of-range        # the distance filter, see below
    python test_cases/j2735/test_rsa.py --list
    python test_cases/j2735/test_rsa.py --binary            # raw bytes, like a real RSU

out-of-range checks that an RSA is hidden when this car is farther from the
hazard than the RSA's extent: the same 100 m pedestrian-accident RSA is sent
with the car 400 m away (backend prints "hidden", no card) and then 20 m away
(card shown).
"""
import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # test_cases/common.py

import common


def hold_ego_east_of_hazard(east_m: float, seconds: float):
    lat, lon = common.offset_latlon(common.INTERSECTION_LAT, common.INTERSECTION_LON, east_m, 0.0)
    end = time.time() + seconds
    while time.time() < end:
        common.send_ego(lat, lon)
        time.sleep(0.5)


def out_of_range():
    print('car 400 m from the hazard, sending a 100 m RSA -> expect it hidden')
    hold_ego_east_of_hazard(400.0, 2)
    common.send_rsa('pedestrian-accident', 0)
    hold_ego_east_of_hazard(400.0, 4)
    print('car 20 m from the hazard, sending the same RSA -> expect it shown')
    hold_ego_east_of_hazard(20.0, 2)
    common.send_rsa('pedestrian-accident', 1)
    hold_ego_east_of_hazard(20.0, 8)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('scenario', nargs='?', default='all', choices=['all', 'out-of-range', *common.RSA_SCENARIOS])
    p.add_argument('--gap', type=float, default=4.0, help='seconds between messages when sending all')
    p.add_argument('--list', action='store_true', help='list the scenarios and exit')
    common.add_common_args(p)
    args = p.parse_args()

    if args.list:
        for name, s in common.RSA_SCENARIOS.items():
            print(f'  {name:<20} {s["about"]}, applies for {s.get("extent", "no extent given")}')
        print(f'  {"out-of-range":<20} the same RSA hidden when the car is too far, shown when close')
        return
    common.use_binary(args.binary)

    if args.scenario == 'out-of-range':
        out_of_range()
    else:
        names = list(common.RSA_SCENARIOS) if args.scenario == 'all' else [args.scenario]
        for i, name in enumerate(names):
            if i:
                time.sleep(args.gap)
            common.send_rsa(name, msg_cnt=i)
    print('done')


if __name__ == '__main__':
    main()
