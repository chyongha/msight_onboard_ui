"""
Receive raw bytes, hand them to a decode function, emit the result on a named socket event.

The RSU sends ICA, RSA and SDSM on separate UDP ports, one listener each.
decode_message() peeks the ASN.1 tag, so each listener would decode any of
the three - the port split only matters for where packets arrive. Log lines
are labelled with the type the message really is, and a type arriving on
another type's port is reported once (a sign that UDP_*_PORT in deploy.env
doesn't match the RSU).
"""
import json
import socket
import threading
import time

from core import config
from core.log import log
from v2x import relevance
from v2x.alert_formatter import format_conflict
from collision.conflict import ConflictDetector
from v2x.decoder import decode_message, message_hex



def _create_conflict_detector():
    """A prediction setup problem should disable prediction, not take the whole UI down."""
    if config.COLLISION_PREDICTION == 'off':
        return None
    if config.COLLISION_PREDICTION == 'straight_line':
        return ConflictDetector()
    try:
        from collision.turn_conflict import TurnConflictDetector
        return TurnConflictDetector()
    except Exception as e:
        log(f'[collision] PREDICTION DISABLED: {e!r}')
        if isinstance(e, ImportError) and 'lanelet2' in str(e):
            log(f'[collision] COLLISION_PREDICTION={config.COLLISION_PREDICTION} needs lanelet2: on Linux run ./scripts/setup.sh '
                  '(or pip install -r backend/requirements.txt); on macOS use environment.yml. '
                  'Or set COLLISION_PREDICTION=straight_line.')
        return None


def _map_based():
    return config.COLLISION_PREDICTION in config.MAP_MODES


_conflict_detector = _create_conflict_detector()

_PERIODIC_LOG_EVERY_S = 10  # sdsm/ego arrive continuously (up to several times a second) - log a summary this often instead of every single one


def _now_str() -> str:
    """Local time as HH:MM:SS.mmm - millisecond precision (time.strftime() alone only goes down to whole seconds)."""
    now = time.time()
    millis = int(now % 1 * 1000)
    return time.strftime('%H:%M:%S', time.localtime(now)) + f'.{millis:03d}'


def _log(name: str, text: str):
    """One consistent line shape for every [udp] log line: timestamp first, then a fixed-width name so lines line up in a column, then the message.
    Written in one piece (core.log), so lines from different threads don't get glued together."""
    log(f'[udp {_now_str()}] {name:<7} {text}')


# --- collision log: one line when a warning starts, one when it ends -----------
_WARNING_ENDED_AFTER_S = 1.0   # a warning not repeated for this long has ended (the UI card fades a few s later)
_active_warnings = {}          # card key -> {'started', 'last_seen', 'what', 'min_ttc'}
_warnings_lock = threading.Lock()


def _clock(t: float) -> str:
    return time.strftime('%H:%M:%S', time.localtime(t)) + f'.{int(t % 1 * 10)}'


def _describe_conflict(conflict: dict) -> tuple[str, str]:
    """(what kind of collision, with whom), e.g. ('vehicle merge, your right turn', 'vehicle #303')."""
    turn = conflict.get('turn')
    if conflict.get('kind') == 'vehicle':
        whose = 'your' if conflict['involves_you'] else f'vehicle #{conflict["vehicle"]["id"]}\'s'
        kind = f'vehicle {conflict["conflict"]}, {whose} {turn} turn'
        return kind, f'vehicle #{conflict["other"]["id"]}'
    if not conflict.get('involves_you', True):
        kind = f'pedestrian, vehicle #{(conflict.get("vehicle") or {}).get("id")}\'s {turn or "right"} turn'
    else:
        kind = f'pedestrian, your {turn} turn' if turn else 'pedestrian, straight ahead'
    return kind, f'pedestrian #{conflict["vru"]["id"]}'


def _log_warning_start(name, conflict, alert, now):
    kind, who = _describe_conflict(conflict)
    ttc = conflict['time_to_conflict']
    if conflict.get('kind') == 'vehicle':
        detail = f'{conflict["gap_s"]:.1f} s apart' if conflict['gap_s'] > 0 else 'there at the same time'
        if conflict.get('side_by_side'):
            detail += ', side by side at the merge'
        elif conflict.get('brake_ms2') is not None:
            detail += f', the one behind must brake {conflict["brake_ms2"]:.1f} m/s2'
    else:
        detail = f'pass within {conflict["min_distance"]:.1f} m'
    _log(name, f'WARNING {alert["type"]} ({kind}) with {who}: collision predicted in {ttc:.1f} s, '
               f'at {_clock(now + ttc)}; {detail}')
    return f'{alert["type"]} ({kind}) with {who}'


def _send_conflicts(socketio, conflicts, frame, name):
    now = time.time()
    with _warnings_lock:
        for conflict in conflicts:
            alert = format_conflict(conflict, frame)
            key = alert['subject']['source_id']
            active = _active_warnings.get(key)
            if active is None:
                what = _log_warning_start(name, conflict, alert, now)
                active = _active_warnings[key] = {'started': now, 'what': what, 'min_ttc': conflict['time_to_conflict']}
            active['last_seen'] = now
            active['min_ttc'] = min(active['min_ttc'], conflict['time_to_conflict'])
            socketio.emit('warning', alert)
        for key, active in list(_active_warnings.items()):
            if now - active['last_seen'] > _WARNING_ENDED_AFTER_S:
                del _active_warnings[key]
                _log(name, f'ended   {active["what"]}: warned for {active["last_seen"] - active["started"]:.1f} s, '
                           f'closest prediction {active["min_ttc"]:.1f} s')


def _run_conflict_prediction(socketio, raw_bytes, frame, name):
    """Prediction failures are logged here so they can never stop the SDSM feed."""
    try:
        if _map_based():
            _conflict_detector.submit(message_hex(raw_bytes), frame)  # handled on its own thread
        else:
            _send_conflicts(socketio, _conflict_detector.process_sdsm(frame), frame, name)
    except Exception as e:
        _log(name, f'collision prediction failed: {e!r}')


def _listen_loop(socketio, host, port, decode_fn, name):
    # creates a udp socket
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)  # SOCK_DGRAM = UDP
    sock.bind((host, port))
    _log(name, f'listening on {host}:{port}')

    last_periodic_log = 0.0  # shared throttle for whichever of SDSM/ego this listener is (each listener only ever handles one or the other)
    wrong_port_warned = set()      # message types already reported as arriving on this (another type's) port
    failures = {'count': 0, 'last_log': 0.0}  # undecodable packets since the last report on this port
    while True:
        raw_bytes, addr = sock.recvfrom(4096)  # raw_bytes - actual bytes that were sent / addr - (sender_ip, sender_port)
        try:
            event, message = decode_fn(raw_bytes)
        except Exception as e:
            # e.g. a message type this UI doesn't use (an RSU may also send SPaT/MAP):
            # the first one in full, then a count every _PERIODIC_LOG_EVERY_S instead of every packet
            failures['count'] += 1
            if failures['last_log'] == 0.0 or time.time() - failures['last_log'] > _PERIODIC_LOG_EVERY_S:
                first = failures['last_log'] == 0.0
                _log(name, (f'failed to decode packet ({len(raw_bytes)} bytes, starts {raw_bytes[:12].hex()}) '
                            f'from {addr} on port {port}: {e!r}' if first else
                            f'{failures["count"]} packet(s) on port {port} could not be decoded in the last '
                            f'{_PERIODIC_LOG_EVERY_S}s (latest: {e!r})'))
                failures['count'], failures['last_log'] = 0, time.time()
            continue

        # label log lines with what the message really is: the decoder reads the
        # type from the message itself, whichever port it came in on
        kind = name if event == 'ego' else message.get('type', name)
        if kind != name and kind not in wrong_port_warned:
            wrong_port_warned.add(kind)
            _log(kind, f'arriving on port {port}, which deploy.env assigns to {name}. It is still handled '
                       f'as {kind} (the type is read from the message). To match the sender, set '
                       f'UDP_{kind}_PORT={port} in deploy.env and UDP_{name}_PORT to the port it really sends {name} on')
        if config.DEBUG_HEX and event != 'ego':
            shown = raw_bytes.hex() if config.DEBUG_HEX >= 2 else raw_bytes[:24].hex() + '...'
            _log(kind, f'{len(raw_bytes)} bytes from {addr[0]} on port {port}: {shown}')

        if event == 'ego':
            relevance.update_ego(message)
            if _conflict_detector is not None:
                _conflict_detector.update_ego(message)
            if time.time() - last_periodic_log > _PERIODIC_LOG_EVERY_S:
                last_periodic_log = time.time()
                lat, lon = message.get('lat'), message.get('lon')
                # 6 decimal places ~= 11cm of precision - plenty for a log line, and far more readable than Python's raw float repr (e.g. 42.2974101688825)
                lat_str = f'{lat:.6f}' if isinstance(lat, (int, float)) else lat
                lon_str = f'{lon:.6f}' if isinstance(lon, (int, float)) else lon
                _log(kind, f'from {addr[0]}: lat {lat_str}, lon {lon_str} (summarized every {_PERIODIC_LOG_EVERY_S}s)')
        elif event == 'warning':
            show, reason = relevance.is_relevant(message)
            if not show:
                _log(kind, f'hidden: {reason}')
                continue
            _log(kind, f'from {addr[0]}: {message.get("text")}')  # ICA/RSA are rare - log every one
        elif event == 'sdsm' and time.time() - last_periodic_log > _PERIODIC_LOG_EVERY_S:
            last_periodic_log = time.time()
            _log(kind, f'from {addr[0]}: {len(message.get("objects", []))} object(s) (summarized every {_PERIODIC_LOG_EVERY_S}s)')

        if event == 'sdsm' and _conflict_detector is not None and _map_based():
            try:
                _conflict_detector.fill_missing_positions(message_hex(raw_bytes), message)
                _conflict_detector.smooth_headings(message)
            except Exception as e:
                _log(kind, f'could not place SDSM objects: {e!r}')

        socketio.emit(event, message)

        if event == 'sdsm' and _conflict_detector is not None:
            _run_conflict_prediction(socketio, raw_bytes, message, kind)


def _start(socketio, host, port, decode_fn, name):
    threading.Thread(
        target=_listen_loop, args=(socketio, host, port, decode_fn, name),
        daemon=True,
    ).start()

def _decode_ego_frame(raw_bytes: bytes) -> tuple[str, dict]:
    # Already flat lat, long, timestamp JSON format from gps_bridge.py
    return 'ego', json.loads(raw_bytes.decode('utf-8'))

def start_ica_listener(socketio, host='0.0.0.0', port=4000):
    """background thread listening to ICA messages"""
    _start(socketio, host, port, decode_message, 'ICA')


def start_rsa_listener(socketio, host='0.0.0.0', port=4001):
    """background thread listening to RSA messages"""
    _start(socketio, host, port, decode_message, 'RSA')


def start_sdsm_listener(socketio, host='0.0.0.0', port=4002):
    """background thread listening to SDSM messages"""
    if _conflict_detector is not None and _map_based():
        _conflict_detector.start(lambda conflicts, frame: _send_conflicts(socketio, conflicts, frame, 'SDSM'))
    _start(socketio, host, port, decode_message, 'SDSM')


def start_ego_listener(socketio, host='0.0.0.0', port=4003):
    """Own vehicle position"""
    _start(socketio, host, port, _decode_ego_frame, 'ego GPS')
