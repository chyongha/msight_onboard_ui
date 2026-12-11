"""
Receive raw bytes, hand them to a decode function, emit the result on a named socket event.

The RSU sends ICA, RSA and SDSM on separate UDP ports, one listener each.
decode_message() peeks the ASN.1 tag, so each listener would decode any of
the three - the port split only matters for where packets arrive.
"""
import json
import socket
import threading
import time

from core import config
from v2x import relevance
from v2x.alert_formatter import format_conflict
from collision.conflict import ConflictDetector
from v2x.decoder import decode_message, message_hex



def _create_conflict_detector():
    """A prediction setup problem should disable prediction, not take the whole UI down."""
    if not config.COLLISION_PREDICTION:
        return None
    if config.COLLISION_MODE == 'simple':
        return ConflictDetector()
    try:
        if config.COLLISION_MODE != 'right_turn':
            raise ValueError(f'unknown COLLISION_MODE {config.COLLISION_MODE!r}')
        from collision.turn_conflict import TurnConflictDetector
        return TurnConflictDetector()
    except Exception as e:
        print(f'[collision] PREDICTION DISABLED: {e!r}')
        if isinstance(e, ImportError) and 'lanelet2' in str(e):
            print('[collision] right_turn mode needs lanelet2: on Linux run ./scripts/setup.sh '
                  '(or pip install -r backend/requirements.txt); on macOS use environment.yml. '
                  'Or set COLLISION_MODE=simple.')
        return None


_conflict_detector = _create_conflict_detector()

_PERIODIC_LOG_EVERY_S = 10  # sdsm/ego arrive continuously (up to several times a second) - log a summary this often instead of every single one


def _now_str() -> str:
    """Local time as HH:MM:SS.mmm - millisecond precision (time.strftime() alone only goes down to whole seconds)."""
    now = time.time()
    millis = int(now % 1 * 1000)
    return time.strftime('%H:%M:%S', time.localtime(now)) + f'.{millis:03d}'


def _log(name: str, text: str):
    """One consistent line shape for every [udp] log line: timestamp first, then a fixed-width name so lines line up in a column, then the message."""
    print(f'[udp {_now_str()}] {name:<7} {text}')


def _send_conflicts(socketio, conflicts, frame, name):
    for conflict in conflicts:
        alert = format_conflict(conflict, frame)
        if conflict['is_new']:
            _log(name, alert['text'])
        socketio.emit('warning', alert)


def _run_conflict_prediction(socketio, raw_bytes, frame, name):
    """Prediction failures are logged here so they can never stop the SDSM feed."""
    try:
        if config.COLLISION_MODE == 'right_turn':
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
    while True:
        raw_bytes, addr = sock.recvfrom(4096)  # raw_bytes - actual bytes that were sent / addr - (sender_ip, sender_port)
        if config.DEBUG_HEX:
            _log(name, f'{len(raw_bytes)} bytes from {addr[0]}: {raw_bytes[:24].hex()}...')
        try:
            event, message = decode_fn(raw_bytes)
        except Exception as e:
            _log(name, f'failed to decode packet from {addr} on port {port}: {e!r}')
            continue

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
                _log(name, f'from {addr[0]}: lat {lat_str}, lon {lon_str} (summarized every {_PERIODIC_LOG_EVERY_S}s)')
        elif event == 'warning':
            show, reason = relevance.is_relevant(message)
            if not show:
                _log(name, f'hidden: {reason}')
                continue
            _log(name, f'from {addr[0]}: {message.get("text")}')  # ICA/RSA are rare - log every one
        elif event == 'sdsm' and time.time() - last_periodic_log > _PERIODIC_LOG_EVERY_S:
            last_periodic_log = time.time()
            _log(name, f'from {addr[0]}: {len(message.get("objects", []))} object(s) (summarized every {_PERIODIC_LOG_EVERY_S}s)')

        if event == 'sdsm' and _conflict_detector is not None and config.COLLISION_MODE == 'right_turn':
            try:
                _conflict_detector.fill_missing_positions(message_hex(raw_bytes), message)
                _conflict_detector.smooth_headings(message)
            except Exception as e:
                _log(name, f'could not place SDSM objects: {e!r}')

        socketio.emit(event, message)

        if event == 'sdsm' and _conflict_detector is not None:
            _run_conflict_prediction(socketio, raw_bytes, message, name)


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
    if _conflict_detector is not None and config.COLLISION_MODE == 'right_turn':
        _conflict_detector.start(lambda conflicts, frame: _send_conflicts(socketio, conflicts, frame, 'SDSM'))
    _start(socketio, host, port, decode_message, 'SDSM')


def start_ego_listener(socketio, host='0.0.0.0', port=4003):
    """Own vehicle position"""
    _start(socketio, host, port, _decode_ego_frame, 'ego GPS')
