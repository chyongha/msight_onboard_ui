"""
Round-trip test for encode_sdsm.py (the sender script that feeds the RSU).

Encodes every point of encode_sdsm.py's trajectory with its own functions,
decodes the result with this repo's backend decoder, and reports how far
(in meters) each decoded object landed from the true lat/lon it was built from.

encode_sdsm.py imports `pyv2xlib.SDSMEncoder`; that's shimmed here with
backend/codec/SDSMEncoder.py (same sdsm_encoder() signature), so no RSU and
no pyv2xlib install are needed. Requires: pip install geopy numpy

usage:
    python3 test_cases/test_encode_sdsm.py            # offline check, exits 1 on failure
    python3 test_cases/test_encode_sdsm.py --live     # also stream to the local UI (port 3434) to watch on the map
    python3 test_cases/test_encode_sdsm.py --map      # also write sdsm_map.html: sensor, true path, decoded path
"""
import argparse
import contextlib
import io
import json
import os
import socket
import sys
import time
import types
from binascii import unhexlify

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'backend'))
sys.path.insert(0, ROOT)

from codec import SDSMEncoder as _backend_encoder  # noqa: E402

_shim = types.ModuleType('pyv2xlib')
_shim.SDSMEncoder = _backend_encoder
sys.modules['pyv2xlib'] = _shim
sys.modules['pyv2xlib.SDSMEncoder'] = _backend_encoder

import test_cases.encode_sdsm as enc  # noqa: E402
from alert_formatter import format_sdsm  # noqa: E402
from codec.SDSMDecoder import sdsm_decoder  # noqa: E402
from geometry import distance_m  # noqa: E402

# same values as encode_sdsm.py's __main__ block
WAYPOINTS = [
    (42.301272, -83.698665),
    (42.301098, -83.698674),
    (42.300981, -83.698668),
    (42.300922, -83.698639),
    (42.300898, -83.698588),
    (42.300893, -83.698528),
    (42.300894, -83.698243),
]
CENTER = (42.300626, -83.698637)
STEP_M = 10.0 * 0.44704 * 0.1  # 10 mph at 10 Hz
TOLERANCE_M = 0.5  # offsets are sent in 0.1 m units, so anything well above that is a real bug
UI_SDSM_PORT = 3434


def encode_point(lat, lon, hdg, msg_cnt_state):
    vehicle = enc.SDSMRoadUser(traj_id=1, x=lat, y=lon, category=0, confidence=0.93,
                               speed=4.47, heading=hdg, heading_confidence=5.0,
                               conf_int_2sigma=0.8, conf_int_vel_2sigma=0.3)
    data = enc.RoadUserListData(road_user_list=[vehicle], capture_timestamp=time.time())
    with contextlib.redirect_stdout(io.StringIO()):  # the sender prints a banner per message
        encoded = enc.encode_road_user_list_to_sdsm(data, map_center=CENTER, msg_cnt_state=msg_cnt_state)
    return encoded[0][0]  # hex of the first (only) chunk


def run_offline(trajectory, decoded_out=None):
    msg_cnt_state = [0]
    errors = []
    for i, (lat, lon, hdg) in enumerate(trajectory):
        hex_data = encode_point(lat, lon, hdg, msg_cnt_state)
        with contextlib.redirect_stdout(io.StringIO()):  # format_sdsm logs every object
            frame = format_sdsm(sdsm_decoder(hex_data))
        obj = frame['objects'][0]
        err = distance_m(lat, lon, obj['lat'], obj['lon'])
        errors.append(err)
        if decoded_out is not None:
            decoded_out.append((obj['lat'], obj['lon']))
        if i % 20 == 0 or err > TOLERANCE_M:
            print(f'  pt {i:3d}: true ({lat:.7f},{lon:.7f})  decoded ({obj["lat"]:.7f},{obj["lon"]:.7f})  err {err:6.2f} m')

    worst = max(errors)
    print(f'\n{len(errors)} points, mean error {sum(errors) / len(errors):.2f} m, worst {worst:.2f} m')
    if worst > TOLERANCE_M:
        print(f'FAIL: decoded positions are off by more than {TOLERANCE_M} m')
        return False
    print('PASS')
    return True


MAP_HTML = """<!doctype html>
<html><head><meta charset="utf-8"><title>SDSM round trip</title>
<link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/leaflet.min.css">
<script src="https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/leaflet.min.js"></script>
<style>html,body,#map{height:100%;margin:0}
.legend{background:#fff;padding:8px 10px;font:13px sans-serif;line-height:1.6;border-radius:4px}
.legend i{display:inline-block;width:12px;height:12px;margin-right:6px;vertical-align:-1px}</style>
</head><body><div id="map"></div><script>
const center = __CENTER__, truePath = __TRUE__, decodedPath = __DECODED__;
const map = L.map('map');
L.tileLayer('https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}',
  {maxZoom: 21, maxNativeZoom: 19, attribution: 'Esri'}).addTo(map);
L.polyline(truePath, {color: '#00e676', weight: 4}).bindTooltip('true path (sender waypoints)').addTo(map);
L.polyline(decodedPath, {color: '#ff9f1c', weight: 4, dashArray: '6 6'}).bindTooltip('decoded path (what the UI draws)').addTo(map);
L.circleMarker(truePath[0], {radius: 6, color: '#00e676', fillOpacity: 1}).bindTooltip('true start').addTo(map);
L.circleMarker(decodedPath[0], {radius: 6, color: '#ff9f1c', fillOpacity: 1}).bindTooltip('decoded start').addTo(map);
L.circleMarker(center, {radius: 8, color: '#fff', fillColor: '#e53935', fillOpacity: 1, weight: 2})
  .bindTooltip('sensor / refPos ' + center.join(', '), {permanent: true, direction: 'right'}).addTo(map);
map.fitBounds(L.latLngBounds([center, ...truePath, ...decodedPath]).pad(0.2));
const legend = L.control({position: 'topright'});
legend.onAdd = () => Object.assign(L.DomUtil.create('div', 'legend'), {innerHTML:
  '<i style="background:#e53935"></i>sensor (refPos)<br><i style="background:#00e676"></i>true path<br><i style="background:#ff9f1c"></i>decoded path (UI)'});
legend.addTo(map);
</script></body></html>
"""


def write_map(trajectory, decoded, path):
    html = (MAP_HTML.replace('__CENTER__', json.dumps(list(CENTER)))
            .replace('__TRUE__', json.dumps([[lat, lon] for lat, lon, _ in trajectory]))
            .replace('__DECODED__', json.dumps([list(p) for p in decoded])))
    with open(path, 'w') as f:
        f.write(html)
    print(f'map written to {path}')


def run_live(trajectory):
    msg_cnt_state = [0]
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    print(f'streaming to 127.0.0.1:{UI_SDSM_PORT} at 10 Hz, ctrl+c to stop')
    idx = 0
    while True:
        lat, lon, hdg = trajectory[idx]
        sock.sendto(unhexlify(encode_point(lat, lon, hdg, msg_cnt_state)), ('127.0.0.1', UI_SDSM_PORT))
        idx = (idx + 1) % len(trajectory)
        time.sleep(0.1)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--live', action='store_true', help='stream to the local UI after the offline check')
    parser.add_argument('--map', nargs='?', const=os.path.join(ROOT, 'test_cases', 'sdsm_map.html'),
                        help='write an HTML map of sensor, true path and decoded path (default test_cases/sdsm_map.html)')
    args = parser.parse_args()

    trajectory = enc.build_trajectory(WAYPOINTS, STEP_M)
    decoded = []
    ok = run_offline(trajectory, decoded)
    if args.map:
        write_map(trajectory, decoded, args.map)
    if args.live:
        run_live(trajectory)
    sys.exit(0 if ok else 1)
