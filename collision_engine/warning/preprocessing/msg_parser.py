"""
Parse SDSM, BSM, and SPaT hex payloads into Frame / RoadUserPoint objects.

Public API
----------
  parse_sdsm_hex(file_ts, hex_data, map_obj, ...)  → (file_ts, sdsm_ts, objects) | None
  parse_bsm_hex(hex_data, map_obj)                 → RoadUserPoint | None
  parse_spat_hex(hex_data, traffic_light_name_to_signalGroup=...)
                                                   → {phase_name: 'r'/'g'/'y'} | None
  build_frame(step, timestamp, objects)             → Frame
  SdsmMerger                                        — stateful same-timestamp merger

  stream_sdsm_file(path, map_obj, ...)              → generator[Frame]  (file/batch)
  parse_sdsm_file(path, map_obj, ...)               → list[Frame]       (file/batch)
"""
import math
import sys
import os
import numpy as np
from datetime import datetime, timezone, timedelta
from typing import Generator, List, Optional, Tuple

from lanelet2.core import GPSPoint
from msight_base.road_user import RoadUserPoint, RoadUserCategory
from msight_base.trajectory import Frame

from warning.utils import rotate_point2_around_point1

# msight_onboard_ui: SDSM is decoded with the UI's own codec (backend/codec),
# which performs the same unit conversions as pyv2xlib's SDSMDecoder for every
# field used here. BSM/SPaT parsing isn't used by the UI and still needs pyv2xlib.
from codec.SDSMDecoder import sdsm_decoder


def bsm_decoder(hex_data):
    from pyv2xlib.BSMDecoder import bsm_decoder as _decode
    return _decode(hex_data)


def spat_decoder(hex_data):
    from pyv2xlib.SPATDecoder import spat_decoder as _decode
    return _decode(hex_data)

_SPEED_UNAVAILABLE_SDSM = 163.82
_SPEED_UNAVAILABLE_BSM  = 50.0   # J2735 BSM speed sentinel (raw value, not m/s)


def _parse_sdsm_timestamp(ts_obj: dict) -> float:
    sec_int = int(ts_obj["second"])
    microsec = int((ts_obj["second"] - sec_int) * 1_000_000)
    dt = datetime(
        year=ts_obj["year"], month=ts_obj["month"], day=ts_obj["day"],
        hour=ts_obj["hour"], minute=ts_obj["minute"],
        second=sec_int, microsecond=microsec,
    )
    return dt.replace(tzinfo=timezone.utc).timestamp()


def _is_speed_unavailable(speed: Optional[float]) -> bool:
    return speed is None or abs(speed - _SPEED_UNAVAILABLE_SDSM) < 0.01


def _heading_deg_to_rad(heading_deg: Optional[float]) -> float:
    return math.radians(float(heading_deg or 0.0))


# --------------------------------------------------------------------------- #
# Frame builder
# --------------------------------------------------------------------------- #

def build_frame(step: int, timestamp: float, objects: List[RoadUserPoint]) -> Frame:
    """Build a Frame, keeping only the first occurrence of each traj_id."""
    frame = Frame(step=step, timestamp=timestamp)
    seen: set = set()
    for obj in objects:
        if obj.traj_id not in seen:
            frame.add_object(obj)
            seen.add(obj.traj_id)
    return frame

_build_frame = build_frame  # backward-compat alias


# --------------------------------------------------------------------------- #
# SDSM hex parser
# --------------------------------------------------------------------------- #

def parse_sdsm_hex(
    file_ts: float,
    hex_data: str,
    map_obj,
    offset: Tuple[float, float] = (0.0, 0.0),
    rotate_angle_rad: float = 0.0,
    source = ""
) -> Optional[Tuple[float, float, List[RoadUserPoint], str]]:
    """
    Parse a single SDSM hex payload.
    Returns (file_ts, sdsm_ts, objects, source_id) or None on decode failure.
    objects is [] when the message sourceID does not match source.
    Object x/y are in map-local coordinates (map centre as origin).
    """
    try:
        msg = sdsm_decoder(hex_data.strip())
    except Exception as e:
        return None

    source_id: str = msg.get('sourceID', '')
    if len(source) > 0 and (not source_id or source_id.lower()[0] != source.lower()[0]):
        return file_ts, 0.0, [], source_id

    ref_lat = msg["refPos"]["lat"]
    ref_lon = msg["refPos"]["long"]
    if ref_lat == 0.0 and ref_lon == 0.0 and map_obj.lat and map_obj.lon:
        # Some sources (e.g. Ouster) don't populate refPos; fall back to the
        # map's own origin, which is what refPos is meant to represent anyway.
        ref_lat, ref_lon = map_obj.lat, map_obj.lon
    p = map_obj.origin_projector.forward(GPSPoint(ref_lat, ref_lon))
    ref_x, ref_y = p.x, p.y

    sdsm_ts = _parse_sdsm_timestamp(msg["sDSMTimeStamp"])

    objects: List[RoadUserPoint] = []
    for obj in msg.get("objects", []):
        common = obj["detObjCommon"]
        lx = common["pos"]["offsetY"] + offset[0]
        ly = common["pos"]["offsetX"] + offset[1]
        if rotate_angle_rad:
            lx, ly = rotate_point2_around_point1([0.0, 0.0], [lx, ly], rotate_angle_rad)

        raw_speed = common.get("speed")
        speed = 0.0 if _is_speed_unavailable(raw_speed) else float(raw_speed)
        heading = np.radians(90 - float(common.get("heading") or 0.0))
        category = (RoadUserCategory.SEDAN
                    if common["objType"] == "vehicle"
                    else RoadUserCategory.PEDESTRIAN)
        obj_ts = sdsm_ts + common["measurementTime"]

        length = width = None
        opt = obj.get("detObjOptData")
        if opt and len(opt) == 2 and opt[0] == "detVeh":
            size = opt[1].get("size") or {}
            if size.get("length") is not None:
                length = float(size["length"])
            if size.get("width") is not None:
                width = float(size["width"])

        objects.append(RoadUserPoint(
            x=ref_x + lx,
            y=ref_y + ly,
            speed=speed,
            heading=heading,
            category=category,
            traj_id=common["objectID"],
            timestamp=obj_ts,
            length=length,
            width=width,
        ))

    return file_ts, sdsm_ts, objects, source_id


# --------------------------------------------------------------------------- #
# BSM hex parser
# --------------------------------------------------------------------------- #

def parse_bsm_hex(hex_data: str, map_obj) -> Optional[RoadUserPoint]:
    """
    Parse a BSM hex payload into a RoadUserPoint for the ego vehicle (traj_id=0).
    Position is in map-local coordinates (map centre as origin).
    Returns None on failure or missing coreData.
    """
    try:
        msg = bsm_decoder(hex_data.strip())
    except Exception:
        return None
    core = msg.get("coreData")
    if not core:
        return None
    p = map_obj.origin_projector.forward(GPSPoint(core["lat"], core["long"]))
    speed = float(core.get("speed", 0.0))
    if speed > _SPEED_UNAVAILABLE_BSM:
        speed = 0.0
    heading = _heading_deg_to_rad(core.get("heading", 0.0))
    return RoadUserPoint(
        traj_id=0,
        x=p.x,
        y=p.y,
        speed=speed,
        heading=heading,
        category=RoadUserCategory.SEDAN,
        length=5.0,
        width=2.0,
    )


# --------------------------------------------------------------------------- #
# SPaT hex parser
# --------------------------------------------------------------------------- #

_last_spat_secs: Optional[float] = None

_EVENT_STATE_MAP = {
    "stop-And-Remain":             'r',
    "stop-Then-Proceed":           'flashing r',
    "permissive-Movement-Allowed": 'g',
    "protected-Movement-Allowed":  'g',
    "pre-Movement":                'y',
    "permissive-clearance":        'y',
    "protected-clearance":         'y',
    "caution-Conflicting-Traffic": 'flashing y',
}


def parse_spat_hex(
    hex_data: str,
    traffic_light_name_to_signalGroup: Optional[dict] = None,
    intersection_name: Optional[str] = None,
) -> Optional[dict]:
    """
    Parse a SPaT hex payload into a phase dict {phase_name: 'r'/'g'/'y'}.

    traffic_light_name_to_signalGroup: {phase_name: signalGroup} from spat.state_name_to_signalGroup.
    intersection_name: short name (e.g. 'HURPKWY-PLY') matched against
        msg['intersections'][idx]['name'] to select the correct intersection.
        Falls back to index 0 if not provided or no match found.

    Returns None on failure or empty result.
    """
    try:
        msg = spat_decoder(hex_data.strip())
        intersections = msg['intersections']
    except Exception:
        return None

    states = None
    spat_ts_unix: Optional[float] = None
    if intersection_name:
        for entry in intersections:
            if entry.get('name') == intersection_name:
                try:
                    states = entry['states']
                    global _last_spat_secs
                    moy = int(entry['moy'])
                    ts_ms = int(entry['timeStamp'])
                    now = datetime.now(timezone.utc)
                    jan_1 = datetime(now.year, 1, 1, tzinfo=timezone.utc)
                    spat_time = jan_1 + timedelta(minutes=moy, milliseconds=ts_ms)
                    if _last_spat_secs is not None and spat_time <= _last_spat_secs:
                        return None
                    _last_spat_secs = spat_time
                    spat_ts_unix = spat_time.timestamp()
                    break
                except Exception as e:
                    pass
                break
    if states is None:
        return None
    # Build signalGroup → state lookup so we match by group number, not list position.
    group_to_state = {s['signalGroup']: s for s in states if 'signalGroup' in s}

    result = {}
    phase_to_group = {
        phase_name: int(signalGroup)
        for phase_name, signalGroup in (traffic_light_name_to_signalGroup or {}).items()
        if phase_name
    }

    for phase_name, group in phase_to_group.items():
        state = group_to_state.get(group)
        if state is None:
            continue
        try:
            event_state = state['state-time-speed'][0]['eventState']
            phase = _EVENT_STATE_MAP.get(event_state)
            if phase:
                result[phase_name] = phase
        except (KeyError, IndexError):
            continue
    if not result:
        return None
    if spat_ts_unix is not None:
        result['_spat_ts'] = spat_ts_unix
    return result


# --------------------------------------------------------------------------- #
# Stateful same-timestamp merger
# --------------------------------------------------------------------------- #

class SdsmMerger:
    """
    Accumulates parsed SDSM results and emits a merged Frame when the
    SDSM timestamp slot changes.

    Messages whose sdsm_ts differs by less than `slot_tol` seconds from the
    pending slot are considered part of the same frame and merged together.
    The default tolerance (0.05 s) handles sub-sensor timing jitter while
    keeping 100 ms SDSM slots separate.
    """

    def __init__(self, slot_tol: float = 0.05) -> None:
        self._slot_tol         = slot_tol
        self._pending_ts:      Optional[float]     = None
        self._pending_sdsm_ts: Optional[float]     = None
        self._pending_objects: List[RoadUserPoint] = []
        self._step = 0

    def push(
        self,
        file_ts: float,
        sdsm_ts: float,
        objects: List[RoadUserPoint],
    ) -> Optional[Frame]:
        """Feed one parsed result. Returns a Frame when the timestamp slot changes."""
        if self._pending_sdsm_ts is None:
            self._pending_ts      = file_ts
            self._pending_sdsm_ts = sdsm_ts
            self._pending_objects = list(objects)
            return None
        if abs(sdsm_ts - self._pending_sdsm_ts) <= self._slot_tol:
            existing = {o.traj_id for o in self._pending_objects}
            self._pending_objects += [o for o in objects if o.traj_id not in existing]
            return None
        frame = build_frame(self._step, self._pending_ts, self._pending_objects)
        setattr(frame, "sdsm_timestamp", self._pending_sdsm_ts)
        self._step           += 1
        self._pending_ts      = file_ts
        self._pending_sdsm_ts = sdsm_ts
        self._pending_objects = list(objects)
        return frame

    def flush(self) -> Optional[Frame]:
        """Return any pending frame (call at end of a stream or session)."""
        if self._pending_sdsm_ts is None:
            return None
        frame = build_frame(self._step, self._pending_ts, self._pending_objects)
        setattr(frame, "sdsm_timestamp", self._pending_sdsm_ts)
        self._step += 1
        self._pending_sdsm_ts = None
        self._pending_objects = []
        return frame


# --------------------------------------------------------------------------- #
# File-based helpers (batch / offline mode)
# --------------------------------------------------------------------------- #

def _parse_line(
    line: str,
    map_obj,
    offset: Tuple[float, float] = (0.0, 0.0),
    rotate_angle_rad: float = 0.0,
) -> Optional[Tuple[float, float, List[RoadUserPoint]]]:
    line = line.strip()
    if not line:
        return None
    try:
        ts_str, hex_data = line.split(": ", 1)
        file_ts = float(ts_str)
    except Exception:
        return None
    result = parse_sdsm_hex(file_ts, hex_data, map_obj, offset, rotate_angle_rad)
    if result is None:
        return None
    ft, st, objects, _ = result
    if not objects:
        return None
    return ft, st, objects


def stream_sdsm_lines(
    lines,
    map_obj,
    offset: Tuple[float, float] = (0.0, 0.0),
    rotate_angle_deg: float = 0.0,
) -> Generator[Frame, None, None]:
    """Yield one Frame at a time from an iterable of raw SDSM log line strings."""
    rotate_angle_rad = math.radians(rotate_angle_deg)
    merger = SdsmMerger()
    for line in lines:
        result = _parse_line(line, map_obj, offset, rotate_angle_rad)
        if result is None:
            continue
        frame = merger.push(*result)
        if frame is not None:
            yield frame
    final = merger.flush()
    if final is not None:
        yield final


def stream_sdsm_file(
    filepath: str,
    map_obj,
    offset: Tuple[float, float] = (0.0, 0.0),
    rotate_angle_deg: float = 0.0,
) -> Generator[Frame, None, None]:
    """Yield one Frame at a time from an SDSM log file."""
    with open(filepath) as f:
        yield from stream_sdsm_lines(f, map_obj, offset, rotate_angle_deg)


def parse_sdsm_file(
    filepath: str,
    map_obj,
    offset: Tuple[float, float] = (0.0, 0.0),
    rotate_angle_deg: float = 0.0,
) -> List[Frame]:
    """Load all (merged) frames from an SDSM log file into a list."""
    return list(stream_sdsm_file(filepath, map_obj, offset, rotate_angle_deg))
