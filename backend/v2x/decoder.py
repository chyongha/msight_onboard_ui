"""
Turns raw bytes into dictionary {type, warning, text, lat, lon}  that gets socketio.emit() to the frontend
RSU sends out hex strings
"""
import threading
from binascii import unhexlify  # turns hex string into bytes

from codec.utils import load_v2xlib
from codec.ICADecoder import ica_decoder
from codec.RSADecoder import rsa_decoder
from codec.SDSMDecoder import sdsm_decoder
from v2x.alert_formatter import format_ica, format_rsa, format_sdsm

v2xlib = load_v2xlib()  # the pycrate-generated ASN.1 codec

# The codec's decoder objects are shared and not thread-safe: two threads in one
# at once get errors like "'NoneType' object has no attribute '_typeref'" (or a
# wrong result). The UDP listeners and the collision worker (turn_conflict.py)
# decode on different threads, so every decode holds this.
CODEC_LOCK = threading.Lock()

# J2735 standards 
_MSG_ID_ICA = 23  # 0x17
_MSG_ID_RSA = 27  # 0x1b
_MSG_ID_SDSM = 41  # 0x29

# msg_id -> (which decoder to run, which formatter to use to convert it into a dict, which Socket.IO event name to emit it under)
_DISPATCH = {
    _MSG_ID_ICA: (ica_decoder, format_ica, 'warning'),
    _MSG_ID_RSA: (rsa_decoder, format_rsa, 'warning'),
    _MSG_ID_SDSM: (sdsm_decoder, format_sdsm, 'sdsm'),
}


# used only in _peek_message_id() - maps the human-readable message name pycrate gives back to the same numeric IDs above
_NAME_TO_ID = {
    'IntersectionCollision': _MSG_ID_ICA,
    'RoadSideAlert': _MSG_ID_RSA,
    'SensorDataSharingMessage': _MSG_ID_SDSM,
}


_WRAPPER_SCAN_BYTES = 32  # covers a 1609.2 security envelope in front of the MessageFrame


def _find_message_frame(hex_str: str) -> tuple[int, int] | None:
    """
    Some senders wrap the MessageFrame in a security envelope (eg an IEEE 1609.2
    signed SPDU) before the actual UPER-encoded MessageFrame. Scan forward for the
    byte offset where a known DSRCmsgID shows up and treat that as the real start.
    Returns (offset, msg_id) or None.
    """
    raw = unhexlify(hex_str)  # hex text -> actual bytes 
    limit = min(_WRAPPER_SCAN_BYTES, len(raw) - 1)  # don't scan past the end of the packet, and need 2 bytes left to read at each offset
    for offset in range(1, limit):  # offset 0 already tried by the fast path in _peek_message_id()
        # same 2-bytes-as-16-bit-int-then-mask trick as the fast path, just
        # done by hand here (we're reading from the middle of `raw`, not a
        # hex string, so int(hex_str[:4], 16) isn't available) -
        # raw[offset] is the high byte, raw[offset + 1] the low byte
        candidate = ((raw[offset] << 8) | raw[offset + 1]) & 0x7FFF
        if candidate in _DISPATCH:  # found a recognizable ID sitting at this offset  
            return offset, candidate
    return None  # if nothing recognizable shows up, give up 


def _peek_message_id(hex_str: str) -> tuple[int, str]:
    """
    3 different ways to check the message id (ICA, RSA, or SDSM)
    1. J2735 encoded message starts with 1 extension bit + the 15-bit DSRCmsgID, so the ID is the first 2 bytes masked to 15 bits
    2. pycrate parse the whole MessageFrame
    3. the message may be wrapped in a security envelope - scan ahead for a byte offset where a known DSRCmsgID appears and trim to it
    Returns (msg_id, hex_str) - hex_str is trimmed to where the MessageFrame actually starts.
    """
    # trial 1 
    fast_id = int(hex_str[:4], 16) & 0x7FFF  # first 4 hex chars = first 2 bytes = 16 bits; mask drops the leading extension bit
    if fast_id in _DISPATCH:  # it's one of ICA, RSA, SDSM - done
        return fast_id, hex_str

    # trial 2 
    try:
        frame = v2xlib.MessageFrame.MessageFrame  # ASN messageframe definition 
        frame.from_uper_ws(unhexlify(hex_str))  # decode the UPER-encoded bytes into that structure 
        name = frame()['value'][0]  # MessageFrame is a CHOICE - this reads which alternative (message type name) it actually picked
        if name in _NAME_TO_ID:  # it parsed fine and it's a type we handle
            return _NAME_TO_ID[name], hex_str
    except Exception:  # not a valid message frame 
        pass

    # trial 3 
    found = _find_message_frame(hex_str)
    if found is not None:
        offset, msg_id = found
        return msg_id, hex_str[offset * 2:]  # trim the hex string to start at that offset (x2 because each byte is 2 hex chars) - everything before it (the wrapper) is discarded
    return fast_id, hex_str  # nothing worked 


def _to_hex_str(raw_bytes: bytes) -> str:
    """
    if the payload is entirely hex characters treat it as the mock's text form, otherwise hex-encode it
    """
    try:
        text = raw_bytes.decode('ascii').strip()  # try reading the hex characters as a plain text first 
        int(text, 16)  # confirm it's actually valid hex digits 
        return text  
    except (UnicodeDecodeError, ValueError):
        # UnicodeDecodeError: a real RSU's raw binary has bytes >= 128, which aren't valid ASCII at all
        # ValueError: the bytes happened to decode as ASCII text but weren't valid hex digits (int(text, 16) throws) 
        return raw_bytes.hex()  # either way, this is real binary - hex-encode it ourselves instead


def message_hex(raw_bytes: bytes) -> str:
    """The packet as a hex string, trimmed to where its MessageFrame starts."""
    return _peek_message_id(_to_hex_str(raw_bytes))[1]


def decode_message(raw_bytes: bytes) -> tuple[str, dict]:
    """
    returns event name, socket dictionary
    """
    hex_str = _to_hex_str(raw_bytes)  # normalize to a hex string

    # check message type - hex_str may come back trimmed if a security wrapper was stripped
    msg_id, hex_str = _peek_message_id(hex_str)
    if msg_id not in _DISPATCH:  # all three trials failed 
        raise ValueError(f'Unrecognized message id: {msg_id} (0x{msg_id:04x}), starts with hex {hex_str[:24]}')  # caught by udp_listener.py, which logs it and moves on rather than crashing the listener thread

    decode_fn, format_fn, event = _DISPATCH[msg_id] 
    with CODEC_LOCK:
        decoded = decode_fn(hex_str)
    return event, format_fn(decoded)  # format_fn flattens that nested structure into the simple {type, lat, lon, ...} shape the frontend expects
