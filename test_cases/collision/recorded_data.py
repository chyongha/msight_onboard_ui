"""
Helper for replay_intersection.py and check_against_lab.py - not a test itself.

Reads the recorded test drives in test_cases/collision/data/ (copied from
msight_warning_app/data/onboard_offline: just the files these tests use).

  scenarios/<intersection>/<condition>/<scenario>/  raw SDSM logs (sdsm_3434_<sensor>.txt)
      plus the test car's position: rtk_veh.csv (RTK GPS) and bsm.csv (what it broadcast)
  lab_results/<same path>/<sensor>/frames.csv       the lab's own offline warning results
  regenerated_msight/<same path>/                   msight SDSM with pedestrians relabelled 'vru'
"""
import csv
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend'))


DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data')
SCENARIOS_DIR = os.path.join(DATA_DIR, 'scenarios')
RESULTS_DIR = os.path.join(DATA_DIR, 'lab_results')
REGENERATED_DIR = os.path.join(DATA_DIR, 'regenerated_msight')
LEFT_TURN_DIR = os.path.join(DATA_DIR, 'left_turn')  # the lab's staged left-turn drives (Ouster only)

# data folder name -> map_files folder name (same as analysis/06_run_warning.py)
MAP_NAMES = {
    'fuller_huron': 'fuller_huronPkwy',
    'glen_huron': 'glen_huronPkwy',
    'hubbard_huron': 'hubbard_huronPkwy',
    'huron_plymouth': 'huronPkwy_plymouth',
    'maple_mapleVillage': 'maple_maplevillage',
}

_RTK_MIN_STEP_S = 0.05  # RTK is logged at 100 Hz; a GPS feed at 20 Hz is plenty


def list_scenarios() -> list:
    """Every recorded drive, as 'intersection/condition/scenario' names: the pedestrian
    drives (vru_N, data/scenarios) and the left-turn drives (left_turn_N, data/left_turn)."""
    found = []
    for base in (SCENARIOS_DIR, LEFT_TURN_DIR):
        for root, dirs, files in os.walk(base):
            if any(f.startswith('sdsm_3434_') for f in files):
                found.append(os.path.relpath(root, base))
    return sorted(found)


def drive_dir(name: str) -> str | None:
    """Folder of a drive named as list_scenarios() prints it (or a folder path)."""
    for candidate in (name, os.path.join(SCENARIOS_DIR, name), os.path.join(LEFT_TURN_DIR, name)):
        if os.path.isdir(candidate):
            return candidate
    return None


def map_name(intersection: str) -> str:
    return MAP_NAMES.get(intersection, intersection)


def sdsm_path(scenario_dir: str, sensor: str) -> str | None:
    """The SDSM log the lab used for this sensor. msight prefers the regenerated
    copy, where pedestrians are labelled 'vru' instead of msight's 'vehicle'."""
    if sensor == 'msight':
        relative = os.path.relpath(scenario_dir, SCENARIOS_DIR)
        for path in (
            os.path.join(REGENERATED_DIR, relative, 'sdsm_3434_msight.txt'),
            os.path.join(scenario_dir, 'sdsm_3434_msight_new.txt'),
            os.path.join(scenario_dir, 'sdsm_3434_msight.txt'),
        ):
            if os.path.exists(path):
                return path
        return None
    path = os.path.join(scenario_dir, f'sdsm_3434_{sensor}.txt')
    return path if os.path.exists(path) else None


def read_sdsm_log(path: str) -> list:
    """[(received_at, hex), ...] from a `<timestamp>: <hex>` log."""
    messages = []
    with open(path) as f:
        for line in f:
            if ': ' not in line:
                continue
            ts, hex_str = line.strip().split(': ', 1)
            try:
                messages.append((float(ts), hex_str))
            except ValueError:
                continue
    return sorted(messages)


def ego_fixes(scenario_dir: str, kind: str = 'rtk') -> list:
    """[(received_at, lat, lon), ...] for the test car, from RTK GPS or its BSM."""
    path = os.path.join(scenario_dir, 'rtk_veh.csv' if kind == 'rtk' else 'bsm.csv')
    if not os.path.exists(path):
        return []
    fixes = []
    with open(path) as f:
        for row in csv.DictReader(f):
            try:
                fix = (float(row['receiving_timestamp']), float(row['lat']), float(row['lon']))
            except (KeyError, ValueError):
                continue
            if kind == 'rtk' and fixes and fix[0] - fixes[-1][0] < _RTK_MIN_STEP_S:
                continue
            fixes.append(fix)
    return sorted(fixes)


def lab_results() -> list:
    """Every (scenario_dir, intersection, sensor, frames.csv) the lab has results for."""
    found = []
    for root, _, files in os.walk(RESULTS_DIR):
        if 'frames.csv' not in files:
            continue
        relative = os.path.relpath(root, RESULTS_DIR).split(os.sep)
        if len(relative) != 4:
            continue
        intersection, condition, scenario, sensor = relative
        scenario_dir = os.path.join(SCENARIOS_DIR, intersection, condition, scenario)
        if os.path.isdir(scenario_dir):
            found.append((scenario_dir, intersection, sensor, os.path.join(root, 'frames.csv')))
    return sorted(found)


def lab_warning_times(frames_csv: str) -> list:
    """Frame timestamps where the lab's offline run had a warning active."""
    times = []
    with open(frames_csv) as f:
        for row in csv.DictReader(f):
            if row.get('warning_active') in ('1', 'True', 'true'):
                times.append(float(row['timestamp']))
    return times
