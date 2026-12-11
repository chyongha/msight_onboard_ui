# collision_engine

The lab's right-turn collision-warning algorithm, copied from
`msight_warning_app` so this UI runs on its own. `backend/collision/turn_conflict.py`
is the only thing that uses it.

| Folder | What it is | Copied from |
|---|---|---|
| `warning/` | Tracking, lane matching, path prediction, conflict detection (only the 18 files the UI loads) | `msight_warning_app/warning/` |
| `msight_base/` | Road-user and trajectory classes the algorithm is built on (BSD-3, see its LICENSE) | `MSight_base/msight_base/` |
| `map_files/` | Lane maps for the 15 intersections that have a `lanelet2.osm` | `msight_warning_app/map_files/` |
| `configs/` | Warning thresholds and per-sensor position corrections | `msight_warning_app/configs/` |

## Changes from the originals

- `warning/preprocessing/msg_parser.py` decodes SDSM with the UI's own
  `backend/codec`, which does the same unit conversions as pyv2xlib for
  every field the algorithm reads, so pyv2xlib isn't needed.
- `msight_base/map.py` imports commonroad only inside `MapObject`, which
  the UI doesn't use, so commonroad and matplotlib aren't needed.

Nothing else in the algorithm was changed. To pick up fixes from the lab,
copy the updated files over and rerun
`python test_cases/collision/check_against_lab.py`.

## Known issue in the original algorithm

The lab's own scripts remove "the car's own detection" by deleting the
object nearest the car's GPS, whatever its type, so a pedestrian within
5 m can be deleted at the most dangerous moment. The UI does this step
itself (`_substitute_ego` in `backend/collision/turn_conflict.py`) and only
removes vehicles.
