"""
ICA test: sends ICA messages (one vehicle's event at the intersection) to the
running backend. Each should appear as a blue vehicle card in the UI and a
red alert pin on the map, then clear itself about 5 s later.

    python test_cases/j2735/test_ica.py                   # every scenario, 4 s apart
    python test_cases/j2735/test_ica.py hard-braking      # just one
    python test_cases/j2735/test_ica.py --list            # show the scenarios
    python test_cases/j2735/test_ica.py --binary          # raw bytes, like a real RSU
"""
import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # test_cases/common.py

import common


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('scenario', nargs='?', default='all', choices=['all', *common.ICA_SCENARIOS])
    p.add_argument('--gap', type=float, default=4.0, help='seconds between messages when sending all')
    p.add_argument('--list', action='store_true', help='list the scenarios and exit')
    common.add_common_args(p)
    args = p.parse_args()

    if args.list:
        for name, s in common.ICA_SCENARIOS.items():
            print(f'  {name:<20} {s["about"]}')
        return
    common.use_binary(args.binary)

    names = list(common.ICA_SCENARIOS) if args.scenario == 'all' else [args.scenario]
    for i, name in enumerate(names):
        if i:
            time.sleep(args.gap)
        common.send_ica(name, msg_cnt=i)
    print('done')


if __name__ == '__main__':
    main()
