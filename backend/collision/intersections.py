"""
The mapped intersections, for the UI's "go to intersection" menu.

Reads only each map's configs.json (name + origin), so it works in either
collision mode and without lanelet2.
"""
import json
import os

from core import config


def list_intersections() -> list:
    """[{id, name, lat, lon}, ...] sorted by name, for every map with a lanelet2 map."""
    root = os.path.join(config.COLLISION_ENGINE_DIR, 'map_files')
    found = []
    if not os.path.isdir(root):
        return found
    for folder in os.listdir(root):
        path = os.path.join(root, folder)
        if not os.path.isfile(os.path.join(path, 'lanelet2.osm')):
            continue
        try:
            with open(os.path.join(path, 'configs.json')) as f:
                cfg = json.load(f)
            found.append({
                'id': folder,
                'name': cfg.get('name') or folder,
                'lat': float(cfg['origin']['lat']),
                'lon': float(cfg['origin']['lon']),
            })
        except (OSError, KeyError, ValueError):
            continue
    return sorted(found, key=lambda item: item['name'])
