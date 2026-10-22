"""
Runs the real test_cases/encode_sdsm.py (its own __main__: waypoints, EAST_M, CENTER, 10 Hz loop)
but sends to the local UI instead of the RSU, so edits to encode_sdsm.py show up on the map as-is.

How: socket.socket is swapped for a fake RSU socket before the script runs. Whatever the
script would send to the RSU (sdsm_header.txt text + SDSM hex) is stripped down to the
SDSM hex and forwarded over UDP to the UI's SDSM port - the same text-hex form the
backend already accepts from the mock senders.

pyv2xlib is shimmed with backend/codec/SDSMEncoder.py (same as test_encode_sdsm.py).
Requires: pip install geopy numpy -r backend/requirements.txt

usage (start the UI first with ./run_all.sh):
    python3 test_cases/run_encode_sdsm_to_ui.py
    python3 test_cases/run_encode_sdsm_to_ui.py --port 3434 --script path/to/other_sender.py

Compare the sender's "[sdsm] point i/N: (lat, lon)" lines (truth) with the
"[ui] decoded object" lines printed here (what the UI draws).
"""
import argparse
import contextlib
import io
import os
import re
import runpy
import socket
import sys
import tempfile
import types
from binascii import unhexlify

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'backend'))

import config  # noqa: E402  (loads deploy.env)
from codec import SDSMEncoder as _backend_encoder  # noqa: E402
from alert_formatter import format_sdsm  # noqa: E402
from codec.SDSMDecoder import sdsm_decoder  # noqa: E402

_shim = types.ModuleType('pyv2xlib')
_shim.SDSMEncoder = _backend_encoder
sys.modules['pyv2xlib'] = _shim
sys.modules['pyv2xlib.SDSMEncoder'] = _backend_encoder

_TRAILING_HEX = re.compile(r'([0-9a-fA-F]+)\s*$')
_RealSocket = socket.socket


def make_fake_rsu_socket(ui_addr):
    ui_sock = _RealSocket(socket.AF_INET, socket.SOCK_DGRAM)

    class FakeRSUSocket:
        """Stands in for the script's connected UDP socket to the RSU."""

        def __init__(self, *args, **kwargs):
            self.rsu_addr = None

        def connect(self, addr):
            self.rsu_addr = addr
            print(f'[ui] intercepted RSU {addr[0]}:{addr[1]} -> forwarding to UI {ui_addr[0]}:{ui_addr[1]}')

        def send(self, payload):
            match = _TRAILING_HEX.search(payload.decode('ascii', errors='replace'))
            if not match:
                print('[ui] no SDSM hex found in payload, skipped')
                return len(payload)
            hex_data = match.group(1)
            ui_sock.sendto(hex_data.encode('ascii'), ui_addr)

            with contextlib.redirect_stdout(io.StringIO()):  # format_sdsm logs every object
                frame = format_sdsm(sdsm_decoder(hex_data))
            for obj in frame['objects']:
                print(f'[ui] decoded object {obj["id"]}: ({obj["lat"]:.6f}, {obj["lon"]:.6f})')
            return len(payload)

        def close(self):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.close()

    return FakeRSUSocket


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Run encode_sdsm.py against the local UI instead of the RSU.')
    parser.add_argument('--script', default=os.path.join(ROOT, 'test_cases', 'encode_sdsm.py'), help='sender script to run')
    parser.add_argument('--host', default='127.0.0.1', help='UI backend host')
    parser.add_argument('--port', type=int, default=config.UDP_SDSM_PORT,
                        help='UI SDSM UDP port (default: UDP_SDSM_PORT from deploy.env)')
    args, script_args = parser.parse_known_args()  # anything else (e.g. --rsu ipv6) goes to the script

    script = os.path.abspath(args.script)
    socket.socket = make_fake_rsu_socket((args.host, args.port))

    # the script reads sdsm_header.txt from the cwd - use the real one if it's there, else an empty one
    if not os.path.exists('sdsm_header.txt'):
        os.chdir(tempfile.mkdtemp())
        open('sdsm_header.txt', 'w').close()

    sys.argv = [script] + script_args
    try:
        runpy.run_path(script, run_name='__main__')
    except KeyboardInterrupt:
        print('\n[ui] stopped')
