"""
SDSM test: sends SDSM messages (the objects a roadside sensor sees) to the
running backend. They show up on the map and in the SDSM box, not as cards.

    python test_cases/j2735/test_sdsm.py                 # moving: 2 vehicles + 1 pedestrian driving through, until Ctrl+C
    python test_cases/j2735/test_sdsm.py still           # the same 3 objects standing still
    python test_cases/j2735/test_sdsm.py vehicle         # one vehicle with every optional field (size, lights, class)
    python test_cases/j2735/test_sdsm.py obstacle        # one obstacle (grey marker)
    python test_cases/j2735/test_sdsm.py signal-loss     # 10 s of messages, then silence: markers should clear
    python test_cases/j2735/test_sdsm.py still --seconds 60
    python test_cases/j2735/test_sdsm.py --binary        # raw bytes, like a real RSU

Messages go out once a second (--period to change).
"""
import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # test_cases/common.py

import common

STILL = [
    {'id': 101, 'obj_type': 'vehicle', 'offset_x': 10.0, 'offset_y': 20.0, 'speed': 8.0, 'heading': 270.0,
     'opt_type': 'Veh', 'size_width': 1.8, 'size_length': 4.5},
    {'id': 102, 'obj_type': 'vehicle', 'offset_x': -6.0, 'offset_y': -15.0, 'speed': 6.0, 'heading': 90.0,
     'opt_type': 'Veh', 'size_width': 1.9, 'size_length': 5.0},
    {'id': 103, 'obj_type': 'vru', 'offset_x': 3.0, 'offset_y': -8.0, 'speed': 1.2, 'heading': 200.0,
     'opt_type': 'VRU', 'basic_type': 'aPEDESTRIAN', 'vru_radius_cm': 40},
]
VEHICLE = [
    {'id': 201, 'obj_type': 'vehicle', 'offset_x': -8.0, 'offset_y': 12.0, 'speed': 10.0, 'heading': 45.0,
     'opt_type': 'Veh', 'size_width': 2.0, 'size_length': 5.2,
     'lights': b'2', 'vehicle_class': 10},  # left turn signal on
]
OBSTACLE = [
    {'id': 301, 'obj_type': 'unknown', 'offset_x': 6.0, 'offset_y': 6.0, 'speed': 0.0, 'heading': 0.0,
     'opt_type': 'Obst', 'obst_width': 0.8, 'obst_length': 0.8},
]

# name -> (objects at time t, default seconds to run; None = until Ctrl+C)
SCENARIOS = {
    'moving': (common.moving_sdsm_objects, None),
    'still': (lambda t: STILL, 30),
    'vehicle': (lambda t: VEHICLE, 20),
    'obstacle': (lambda t: OBSTACLE, 20),
    'signal-loss': (lambda t: STILL[:1], 10),
}


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('scenario', nargs='?', default='moving', choices=list(SCENARIOS))
    p.add_argument('--seconds', type=float, help='how long to send (default depends on the scenario)')
    p.add_argument('--period', type=float, default=1.0, help='seconds between messages')
    common.add_common_args(p)
    args = p.parse_args()
    common.use_binary(args.binary)

    objects_at, default_s = SCENARIOS[args.scenario]
    seconds = args.seconds if args.seconds is not None else default_s
    print(f'{args.scenario}: one SDSM every {args.period:g} s, '
          f'{"until Ctrl+C" if seconds is None else f"for {seconds:g} s"}')
    start, cnt = time.time(), 0
    try:
        while seconds is None or time.time() - start < seconds:
            objects = objects_at(time.time() - start)
            common.send_sdsm(cnt, objects, f'{len(objects)} object(s)', quiet=cnt > 0)
            cnt += 1
            time.sleep(args.period)
    except KeyboardInterrupt:
        pass
    print(f'sent {cnt} SDSM')
    if args.scenario == 'signal-loss':
        print('stopped sending - the marker and SDSM box should clear within about 5 s')


if __name__ == '__main__':
    main()
