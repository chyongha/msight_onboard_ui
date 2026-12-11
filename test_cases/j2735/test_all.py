"""
Combined test: ICA, RSA, SDSM and GPS all at once, the way the car receives
them on the road.

    python test_cases/j2735/test_all.py                  # realistic: SDSM + GPS steady, ICA/RSA at random times, until Ctrl+C
    python test_cases/j2735/test_all.py realistic --seconds 60
    python test_cases/j2735/test_all.py burst            # 6 alerts in 3 s: cards stack, then clear one by one
    python test_cases/j2735/test_all.py stack            # alerts arriving a few seconds apart, overlapping on screen
    python test_cases/j2735/test_all.py quiet            # 15 s of SDSM + GPS only, then one RSA
    python test_cases/j2735/test_all.py --binary         # raw bytes, like a real RSU

SDSM and GPS are sent every 0.5 s in the background during all of them.
"""
import argparse
import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # test_cases/common.py

import common

ALERT_GAP_S = (4.0, 15.0)  # random wait between ICA/RSA in realistic


def random_alert(cnt):
    if random.random() < 0.5:
        common.send_ica(random.choice(list(common.ICA_SCENARIOS)), cnt)
    else:
        common.send_rsa(random.choice(list(common.RSA_SCENARIOS)), cnt)


def realistic(seconds):
    print('realistic: SDSM + GPS every 0.5 s, an ICA or RSA every 4-15 s')
    end = None if seconds is None else time.time() + seconds
    cnt = 0
    while not common.stop.wait(random.uniform(*ALERT_GAP_S)):
        if end is not None and time.time() > end:
            break
        random_alert(cnt)
        cnt += 1


def burst(seconds):
    print('burst: 6 alerts 0.5 s apart')
    time.sleep(2)
    for i in range(6):
        if i % 2 == 0:
            common.send_ica(list(common.ICA_SCENARIOS)[i % len(common.ICA_SCENARIOS)], i)
        else:
            common.send_rsa(list(common.RSA_SCENARIOS)[i % len(common.RSA_SCENARIOS)], i)
        time.sleep(0.5)
    print('watch them clear over the next ~10 s')
    time.sleep(12)


def stack(seconds):
    print('stack: alerts a few seconds apart, so several cards are on screen together')
    time.sleep(2)
    common.send_ica('hazard-stop-braking', 0)
    common.send_rsa('pedestrian-accident', 1)
    time.sleep(3)
    common.send_ica('hazard-lights', 2)
    time.sleep(2)
    common.send_rsa('wet-pavement', 3)
    time.sleep(3)
    common.send_rsa('black-ice', 4)
    common.send_ica('disabled', 5)
    print('watch them clear over the next ~10 s')
    time.sleep(12)


def quiet(seconds):
    print('quiet: only SDSM + GPS for 15 s, then one RSA')
    time.sleep(15)
    common.send_rsa('pedestrian-accident', 0)
    time.sleep(15)


SCENARIOS = {'realistic': realistic, 'burst': burst, 'stack': stack, 'quiet': quiet}


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('scenario', nargs='?', default='realistic', choices=list(SCENARIOS))
    p.add_argument('--seconds', type=float, help='realistic only: stop after this long (default: until Ctrl+C)')
    common.add_common_args(p)
    args = p.parse_args()
    common.use_binary(args.binary)

    common.start_background(common.sdsm_stream, common.ego_stream)
    try:
        SCENARIOS[args.scenario](args.seconds)
    except KeyboardInterrupt:
        pass
    common.stop.set()
    print('done')


if __name__ == '__main__':
    main()
