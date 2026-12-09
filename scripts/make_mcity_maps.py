"""
Build lanelet2 maps of the Mcity test facility's intersections for the collision
algorithm, from Mcity's own open-source OpenDRIVE map (MIT licence):
https://github.com/mcity/mcity-digital-twin  (CARLA/.../OpenDrive/McityMap_Main.xodr)

The lab's maps are one intersection each, with the turning lanes tagged
turn_direction=left/right. Mcity's map is the whole facility with no such tags,
so this script:
  1. converts the OpenDRIVE file to one big lanelet2 map (CommonRoad Scenario Designer)
  2. finds the lanes inside each intersection (where lanes split) and groups them
     by OpenDRIVE junction, then cuts out the road around each one
  3. tags the turning lanes there from how much they bend (left / right / straight);
     roundabouts are left out (their entries and exits bend like turns but aren't)
  4. writes collision_engine/map_files/mcity_<E>_<N>/ (lanelet2.osm + configs.json),
     named by metres east / north of Mcity's map origin, plus mcity_overview.png
  5. for Main & State (mcity_052_039, the field-test intersection) also restores
     three lanes the converter broke and matches the lanes on the road there
     (see patch_main_state)

Get the OpenDRIVE file:

    curl -LO https://raw.githubusercontent.com/mcity/mcity-digital-twin/main/CARLA/source_version/McityMap/OpenDrive/McityMap_Main.xodr

Step 1 needs CommonRoad Scenario Designer, which only installs with a workaround
(its compiled extras don't build on recent Python; they are not needed here):

    python3.11 -m venv /tmp/crd && /tmp/crd/bin/pip install --no-deps commonroad-scenario-designer
    /tmp/crd/bin/pip install "commonroad-io==2024.3" "antlr4-python3-runtime==4.9.3" "utm<0.8" "iso3166<3" \\
        lxml pyproj shapely scipy numpy matplotlib omegaconf mgrs pyyaml networkx PyQt6 requests \\
        similaritymeasures ordered-set kdtree pandas
    /tmp/crd/bin/python scripts/make_mcity_maps.py convert McityMap_Main.xodr mcity_full.osm

Steps 2-4 need only the standard library (and matplotlib for the picture):

    python scripts/make_mcity_maps.py build McityMap_Main.xodr mcity_full.osm

Already done once; the result is in collision_engine/map_files/mcity_*/. Run
again only to change the settings below or after Mcity updates its map.
"""
import json
import math
import os
import shutil
import sys
import xml.etree.ElementTree as ET
from collections import defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MAP_DIR = os.path.join(ROOT, 'collision_engine', 'map_files')

TURN_DEG = 45.0             # heading change that makes a lane a turn (less = straight)
MAX_JUNCTION_LANE_M = 60.0  # a lane longer than this is a curving road, not part of an intersection
JUNCTION_REACH_M = 20.0     # a junction lane belongs to the OpenDRIVE junction it passes within this of
MERGE_JUNCTIONS_M = 20.0    # OpenDRIVE junctions closer than this are one intersection
SNAP_GAP_M = 0.7            # lane ends this close to the next lane's start are joined (converter gaps)
ROAD_BEFORE_AFTER_M = 50.0  # how much road before and after the intersection to keep
MIN_ROAD_M = 20.0           # shortest it tries when that much road loops back (small blocks)


# --------------------------------------------------------------------------- #
# 1. OpenDRIVE -> lanelet2 (CommonRoad Scenario Designer)
# --------------------------------------------------------------------------- #

def convert(xodr, out_osm):
    import importlib.abc
    import importlib.machinery
    from unittest import mock

    class _Stub(importlib.abc.MetaPathFinder, importlib.abc.Loader):
        """Stand-ins for compiled packages that only the map repair/export code uses."""
        NAMES = ('commonroad_clcs', 'commonroad_dc', 'pyclothoids', 'commonroad_sumo', 'sumocr')

        def find_spec(self, name, path, target=None):
            if name.split('.')[0] in self.NAMES:
                return importlib.machinery.ModuleSpec(name, self, is_package=True)

        def create_module(self, spec):
            module = mock.MagicMock()
            module.__path__, module.__spec__ = [], spec
            return module

        def exec_module(self, module):
            pass

    sys.meta_path.insert(0, _Stub())
    from crdesigner.map_conversion.map_conversion_interface import opendrive_to_lanelet
    opendrive_to_lanelet(xodr, out_osm)
    print(f'wrote {out_osm}')


# --------------------------------------------------------------------------- #
# Small geometry helpers (local metres around one lat/lon; fine over a few hundred m)
# --------------------------------------------------------------------------- #

def metres_per_degree(lat):
    phi = math.radians(lat)
    return (111132.92 - 559.82 * math.cos(2 * phi) + 1.175 * math.cos(4 * phi),
            111412.84 * math.cos(phi) - 93.5 * math.cos(3 * phi))


class Local:
    def __init__(self, lat0, lon0):
        self.lat0, self.lon0 = lat0, lon0
        self.m_lat, self.m_lon = metres_per_degree(lat0)

    def to_xy(self, lat, lon):
        return (lon - self.lon0) * self.m_lon, (lat - self.lat0) * self.m_lat

    def to_latlon(self, x, y):
        return self.lat0 + y / self.m_lat, self.lon0 + x / self.m_lon


def heading_change_deg(points):
    """Signed change in direction from the start to the end of a polyline (+ = left)."""
    (x0, y0), (x1, y1) = points[0], points[1]
    (x2, y2), (x3, y3) = points[-2], points[-1]
    h0, h1 = math.atan2(y1 - y0, x1 - x0), math.atan2(y3 - y2, x3 - x2)
    return math.degrees(math.atan2(math.sin(h1 - h0), math.cos(h1 - h0)))


def polyline_length(points):
    return sum(math.dist(a, b) for a, b in zip(points, points[1:]))


def mid_line(left, right):
    """Centre line of a lane from its two edges (lists of (x, y), same direction)."""
    k = max(len(left), len(right))
    def at(pts, i):
        f = i * (len(pts) - 1) / (k - 1) if k > 1 else 0
        j = min(int(f), len(pts) - 2)
        t = f - j
        return (pts[j][0] + t * (pts[j + 1][0] - pts[j][0]), pts[j][1] + t * (pts[j + 1][1] - pts[j][1]))
    return [((a[0] + b[0]) / 2, (a[1] + b[1]) / 2) for a, b in ((at(left, i), at(right, i)) for i in range(k))]



# --------------------------------------------------------------------------- #
# 2. Where the OpenDRIVE map is on Earth
# --------------------------------------------------------------------------- #

def read_georeference(xodr):
    """(lat, lon) of the OpenDRIVE file's origin, from its +proj header."""
    geo = ET.parse(xodr).getroot().find('header/geoReference').text
    params = dict(p.split('=', 1) for p in geo.split() if p.startswith('+') and '=' in p)
    return float(params['+lat_0']), float(params['+lon_0'])


def junction_centres(xodr):
    """[(x, y)] centre of each OpenDRIVE junction (mean of its connecting roads'
    geometry points), in metres east/north of the file's origin; junctions closer
    than MERGE_JUNCTIONS_M are one intersection."""
    points = defaultdict(list)
    for road in ET.parse(xodr).getroot().iter('road'):
        if road.get('junction', '-1') != '-1':
            points[road.get('junction')] += [(float(g.get('x')), float(g.get('y'))) for g in road.iter('geometry')]
    centres = []
    for pts in points.values():
        c = (sum(x for x, _ in pts) / len(pts), sum(y for _, y in pts) / len(pts))
        for i, (other, n) in enumerate(centres):
            if math.dist(c, other) < MERGE_JUNCTIONS_M:
                centres[i] = (((other[0] * n + c[0]) / (n + 1), (other[1] * n + c[1]) / (n + 1)), n + 1)
                break
        else:
            centres.append((c, 1))
    return [c for c, _ in centres]

# --------------------------------------------------------------------------- #
# 3. The converted lanelet2 map
# --------------------------------------------------------------------------- #

class Osm:
    def __init__(self, path, local):
        self.tree = ET.parse(path)
        root = self.tree.getroot()
        self.nodes = {n.get('id'): n for n in root.iter('node')}
        self.ways = {w.get('id'): w for w in root.iter('way')}
        self.lanelets = {}
        for r in root.iter('relation'):
            tags = {t.get('k'): t.get('v') for t in r.iter('tag')}
            if tags.get('type') == 'lanelet':
                self.lanelets[r.get('id')] = r
        self.local = local
        self._read_bounds()
        self.snapped = self._snap_gaps()
        if self.snapped:
            self._read_bounds()
        self._link()

    def _read_bounds(self):
        self.left, self.right, self.centre = {}, {}, {}
        for lid, r in self.lanelets.items():
            members = {m.get('role'): m.get('ref') for m in r.iter('member') if m.get('type') == 'way'}
            self.left[lid] = [nd.get('ref') for nd in self.ways[members['left']].iter('nd')]
            self.right[lid] = [nd.get('ref') for nd in self.ways[members['right']].iter('nd')]
            self.centre[lid] = self._centreline(lid)

    def _snap_gaps(self):
        """Where a lane ends within SNAP_GAP_M of where another starts (both edges)
        but on different points, make them the same points so they connect.
        Returns how many joins were made."""
        ends = {(self.left[l][-1], self.right[l][-1]) for l in self.lanelets}
        starts = {(self.left[l][0], self.right[l][0]) for l in self.lanelets}
        alias = {}
        # sorted so every run makes the same joins
        for el, er in sorted(ends - starts):        # an end nothing starts from
            for sl, sr in sorted(starts - ends):    # a start nothing ends at
                if (sl, sr) in alias or sl in alias or sr in alias:
                    continue
                if math.dist(self.xy(el), self.xy(sl)) <= SNAP_GAP_M and math.dist(self.xy(er), self.xy(sr)) <= SNAP_GAP_M:
                    alias[sl], alias[sr] = el, er
                    break
        if alias:
            for w in self.ways.values():
                for nd in w.iter('nd'):
                    if nd.get('ref') in alias:
                        nd.set('ref', alias[nd.get('ref')])
        return len(alias) // 2

    def _link(self):
        # lanelet2's rule (and the lab's build_relationships): B follows A when
        # A's bounds end on the same two points that B's start on
        starts = defaultdict(list)
        for lid in self.lanelets:
            starts[(self.left[lid][0], self.right[lid][0])].append(lid)
        self.succ = {lid: starts.get((self.left[lid][-1], self.right[lid][-1]), []) for lid in self.lanelets}
        self.pred = defaultdict(list)
        for a, bs in self.succ.items():
            for b in bs:
                self.pred[b].append(a)

    def xy(self, node_id):
        n = self.nodes[node_id]
        return self.local.to_xy(float(n.get('lat')), float(n.get('lon')))

    def _centreline(self, lid):
        return mid_line([self.xy(n) for n in self.left[lid]], [self.xy(n) for n in self.right[lid]])

    def middle(self, lid):
        c = self.centre[lid]
        return c[len(c) // 2]


def has_cycle(lanes, succ):
    state = {}
    def visit(u):
        state[u] = 1
        for v in succ[u]:
            if v in lanes and (state.get(v) == 1 or (v not in state and visit(v))):
                return True
        state[u] = 2
        return False
    return any(visit(u) for u in lanes if u not in state)


def junction_lanes(osm):
    """{lane: 'left' | 'right' | 'straight'} for every lane that is one of several
    ways out of the lane before it (or one of several ways into the lane after
    it), i.e. a lane inside an intersection."""
    result = {}
    for lid, pts in osm.centre.items():
        if not osm.pred[lid] or not osm.succ[lid] or polyline_length(pts) > MAX_JUNCTION_LANE_M:
            continue
        forks = any(len(osm.succ[p]) > 1 for p in osm.pred[lid]) or any(len(osm.pred[s]) > 1 for s in osm.succ[lid])
        if forks:
            change = heading_change_deg(pts)
            result[lid] = 'left' if change > TURN_DEG else 'right' if change < -TURN_DEG else 'straight'
    return result


def roundabout_lanes(osm):
    """Lanes on a roundabout ring: a loop made only of lanes that curve left
    (driving around a city block always needs straight lanes too)."""
    curving = {l for l, pts in osm.centre.items() if heading_change_deg(pts) > 3.0}
    on_ring = set()
    for start in curving:
        stack, seen = [start], set()
        while stack:
            lid = stack.pop()
            for nxt in osm.succ[lid]:
                if nxt == start:
                    on_ring.add(start)
                    stack = []
                    break
                if nxt in curving and nxt not in seen:
                    seen.add(nxt)
                    stack.append(nxt)
    return on_ring


def intersections(osm, kinds, centres):
    """Group junction lanes into intersections: each lane goes to the OpenDRIVE
    junction whose centre it passes closest to (if within JUNCTION_REACH_M)."""
    groups = defaultdict(list)
    for lid in kinds:
        gap, i = min((min(math.dist(p, c) for p in osm.centre[lid]), i) for i, c in enumerate(centres))
        if gap <= JUNCTION_REACH_M:
            groups[i].append(lid)
    return list(groups.values())


def road_around(osm, core, metres):
    """The core lanes plus the lanes leading into them and out of them, up to `metres` each way."""
    keep = set(core)
    for step in (osm.pred, osm.succ):
        frontier = [(l, 0.0) for l in sorted(core, key=int)]
        while frontier:
            lid, done = frontier.pop(0)               # breadth first: shortest distance wins
            for nxt in sorted(step[lid], key=int):
                if nxt in keep:
                    continue
                keep.add(nxt)
                length = polyline_length(osm.centre[nxt])
                if done + length < metres:
                    frontier.append((nxt, done + length))
    return keep


# --------------------------------------------------------------------------- #
# 4. Main & State (mcity_052_039), where the 12/14/2026 field test runs
# --------------------------------------------------------------------------- #

MAIN_STATE = 'mcity_052_039'


class _Editor:
    """Adds and replaces nodes, ways and lanelets on top of a converted map
    without changing it (other intersections' cut-outs share its lanes).
    Has the .nodes / .ways / .lanelets that write_crop reads."""

    def __init__(self, osm):
        self.local = osm.local
        self.nodes, self.ways, self.lanelets = dict(osm.nodes), dict(osm.ways), dict(osm.lanelets)
        self._next = 1 + max(int(e.get('id')) for e in osm.tree.getroot())

    def new_id(self):
        self._next += 1
        return str(self._next - 1)

    def xy(self, node_id):
        n = self.nodes[node_id]
        return self.local.to_xy(float(n.get('lat')), float(n.get('lon')))

    def node(self, x, y):
        lat, lon = self.local.to_latlon(x, y)
        nid = self.new_id()
        self.nodes[nid] = ET.Element('node', {'id': nid, 'lat': repr(lat), 'lon': repr(lon)})
        return nid

    def way_nodes(self, way_id):
        return [nd.get('ref') for nd in self.ways[way_id].iter('nd')]

    def way(self, node_ids, like=None):
        """New way through these nodes, with `like`'s line tags (else an unpainted line)."""
        wid = self.new_id()
        el = ET.Element('way', {'id': wid})
        for n in node_ids:
            ET.SubElement(el, 'nd', {'ref': n})
        tags = [dict(t.attrib) for t in self.ways[like].iter('tag')] if like else [{'k': 'type', 'v': 'virtual'}]
        for t in tags:
            ET.SubElement(el, 'tag', t)
        self.ways[wid] = el
        return wid

    def bounds(self, lid):
        m = {x.get('role'): x.get('ref') for x in self.lanelets[lid].iter('member') if x.get('type') == 'way'}
        return m['left'], m['right']

    def lanelet(self, lid, left, right, like):
        """Lanelet `lid` (new or replaced) with these bounds and `like`'s tags."""
        tags = {t.get('k'): t.get('v') for t in self.lanelets[like].iter('tag')}
        el = ET.Element('relation', {'id': lid})
        ET.SubElement(el, 'member', {'type': 'way', 'ref': left, 'role': 'left'})
        ET.SubElement(el, 'member', {'type': 'way', 'ref': right, 'role': 'right'})
        for k, v in tags.items():
            ET.SubElement(el, 'tag', {'k': k, 'v': v})
        self.lanelets[lid] = el
        return lid

    def centre(self, lid):
        return mid_line(*([self.xy(n) for n in self.way_nodes(w)] for w in self.bounds(lid)))

    def heading(self, lid, at_end):
        """Driving direction (rad) of lanelet `lid` at its end or its start."""
        pts = [[self.xy(n) for n in self.way_nodes(w)] for w in self.bounds(lid)]
        a = [(p[-2] if at_end else p[0]) for p in pts]
        b = [(p[-1] if at_end else p[1]) for p in pts]
        return math.atan2(sum(q[1] - p[1] for p, q in zip(a, b)), sum(q[0] - p[0] for p, q in zip(a, b)))

    def bent(self, way_id, start=None, end=None):
        """Copy of a way, bent smoothly so it starts at node `start` and/or ends at
        node `end` instead; its other end stays put."""
        ids = self.way_nodes(way_id)
        pts = [self.xy(n) for n in ids]
        run = [0.0]
        for p, q in zip(pts, pts[1:]):
            run.append(run[-1] + math.dist(p, q))
        ds = (0.0, 0.0) if start is None else tuple(a - b for a, b in zip(self.xy(start), pts[0]))
        de = (0.0, 0.0) if end is None else tuple(a - b for a, b in zip(self.xy(end), pts[-1]))
        out = []
        for i, ((x, y), s) in enumerate(zip(pts, run)):
            t = s / run[-1]
            w = t * t * (3 - 2 * t)                       # 0 at the start, 1 at the end, smooth
            if i == 0:
                out.append(start or ids[0])
            elif i == len(ids) - 1:
                out.append(end or ids[-1])
            else:
                out.append(self.node(x + (1 - w) * ds[0] + w * de[0], y + (1 - w) * ds[1] + w * de[1]))
        return self.way(out, like=way_id)

    def curve(self, a, b, h_a, h_b, n):
        """New unpainted way from node a to node b leaving a at heading h_a and
        arriving at b at heading h_b (a cubic Hermite curve, n segments)."""
        (x0, y0), (x1, y1) = self.xy(a), self.xy(b)
        k = math.dist((x0, y0), (x1, y1))
        mid = []
        for i in range(1, n):
            t = i / n
            h00, h10, h01, h11 = 2 * t**3 - 3 * t**2 + 1, t**3 - 2 * t**2 + t, -2 * t**3 + 3 * t**2, t**3 - t**2
            mid.append(self.node(h00 * x0 + h10 * k * math.cos(h_a) + h01 * x1 + h11 * k * math.cos(h_b),
                                 h00 * y0 + h10 * k * math.sin(h_a) + h01 * y1 + h11 * k * math.sin(h_b)))
        return self.way([a] + mid + [b])


def patch_main_state(osm, keep, turns):
    """Main & State as it is on the road, checked against Mcity's OpenDRIVE
    file, an aerial photo of the lane paint and the field-test team's drawing
    (12/2026). Returns (map, keep, turns) for write_crop; `osm` is not changed.

    1. Restores three lanes the converter broke: each borrowed the edge of the
       opposite-direction lane beside it without reversing it, so its two edges
       run opposite ways and it came out as a single point. Reversing that edge
       gives the lane exactly as in the OpenDRIVE file:
         4998  northbound left-turn pocket (14 m), left turns 30547 / 30696 into both west lanes
         5177  northbound lane 14-31 m south of the stop line (before it the approach was only 14 m)
         8374  southbound left-turn lane (6 m), left turn 31096 into the east leg
    2. Splits the northbound exit 8359 (one 6.5 m lane in the OpenDRIVE file,
       two lanes on the road) into a west lane (8359, carrying on north via
       26672) and an east lane (bearing north-east via 26278). The northbound
       through (30410), eastbound left (30021) and westbound right (31185) can
       each enter either lane.
    3. Adds a southbound through movement from the inner lane 8374, which the
       OpenDRIVE file has as left-only (no arrows are painted on that approach).
    """
    ed = _Editor(osm)
    keep, turns = set(keep), dict(turns)
    endpoints = set()
    for lid in keep:
        for w in ed.bounds(lid):
            endpoints.update(ed.way_nodes(w)[::len(ed.way_nodes(w)) - 1])

    def snap(node_id):
        """An existing lane-end node at the same spot, so the lanes connect."""
        p = ed.xy(node_id)
        near = [n for n in sorted(endpoints) if n != node_id and math.dist(ed.xy(n), p) < 0.1]
        return near[0] if near else node_id

    # 1. the three broken lanes: their left edge is the borrowed one
    for lid in ('4998', '5177', '8374'):
        left, right = ed.bounds(lid)
        nodes = ed.way_nodes(left)[::-1]
        nodes[0], nodes[-1] = snap(nodes[0]), snap(nodes[-1])
        ed.lanelet(lid, ed.way(nodes, like=left), right, like=lid)
        keep.add(lid)
    for lid in ('30547', '30696', '31096'):
        keep.add(lid)
        turns[lid] = 'left'
    keep.update(('26424', '26564'))      # junction lanes north of here into 8374

    # 2. the northbound exit as two lanes
    left, right = ed.bounds('8359')
    lp, rp = ed.way_nodes(left), ed.way_nodes(right)
    assert len(lp) == len(rp), 'northbound exit edges need matching points to split'
    middle = ed.way([ed.node((ed.xy(a)[0] + ed.xy(b)[0]) / 2, (ed.xy(a)[1] + ed.xy(b)[1]) / 2) for a, b in zip(lp, rp)])
    m_start, m_end = ed.way_nodes(middle)[0], ed.way_nodes(middle)[-1]
    ed.lanelet('8359', left, middle, like='8359')
    east = ed.lanelet(ed.new_id(), middle, right, like='8359')
    keep.add(east)
    for lid, own_lane in (('30021', 'west'), ('30410', 'west'), ('31185', 'east')):
        l, r = ed.bounds(lid)
        other = ed.new_id()
        west_id, east_id = (lid, other) if own_lane == 'west' else (other, lid)
        ed.lanelet(west_id, l, ed.bent(r, end=m_start), like=lid)
        ed.lanelet(east_id, ed.bent(l, end=m_start), r, like=lid)
        keep.add(other)
        turns[other] = turns[lid]
    l, r = ed.bounds('26672')
    ed.lanelet('26672', l, ed.bent(r, start=m_end), like='26672')
    l, r = ed.bounds('26278')
    ed.lanelet('26278', ed.bent(l, start=m_end), r, like='26278')

    # 3. southbound through from the inner lane
    (a_l, a_r), (b_l, b_r) = ([ed.way_nodes(w)[-1] for w in ed.bounds('8374')],
                              [ed.way_nodes(w)[0] for w in ed.bounds('4967')])
    h_in, h_out = ed.heading('8374', at_end=True), ed.heading('4967', at_end=False)
    n = max(2, round(math.dist(ed.xy(a_l), ed.xy(b_l)) / 0.5))
    through = ed.lanelet(ed.new_id(), ed.curve(a_l, b_l, h_in, h_out, n), ed.curve(a_r, b_r, h_in, h_out, n), like='30269')
    keep.add(through)
    turns[through] = 'straight'
    return ed, keep, turns


def write_crop(osm, keep, turns, out_path):
    """lanelet2 .osm with only `keep` (regulatory elements dropped: traffic lights
    and signs aren't used for warnings) and the junction lanes tagged."""
    root = ET.Element('osm', {'version': '0.6', 'generator': 'msight_onboard_ui make_mcity_maps.py'})
    way_ids, node_ids = set(), set()
    for lid in keep:
        for m in osm.lanelets[lid].iter('member'):
            if m.get('type') == 'way':
                way_ids.add(m.get('ref'))
    for wid in way_ids:
        node_ids.update(nd.get('ref') for nd in osm.ways[wid].iter('nd'))
    for nid in sorted(node_ids, key=int):
        n = osm.nodes[nid]
        ET.SubElement(root, 'node', {k: n.get(k) for k in ('id', 'lat', 'lon')} | {'visible': 'true', 'version': '1'})
    for wid in sorted(way_ids, key=int):
        w = osm.ways[wid]
        el = ET.SubElement(root, 'way', {'id': wid, 'visible': 'true', 'version': '1'})
        for child in w:
            el.append(child)
    for lid in sorted(keep, key=int):
        r = osm.lanelets[lid]
        el = ET.SubElement(root, 'relation', {'id': lid, 'visible': 'true', 'version': '1'})
        for m in r.iter('member'):
            if m.get('type') == 'way':
                ET.SubElement(el, 'member', {'type': 'way', 'ref': m.get('ref'), 'role': m.get('role')})
        tags = {t.get('k'): t.get('v') for t in r.iter('tag')}
        if lid in turns:
            tags['subtype'] = 'intersection'
            tags['turn_direction'] = turns[lid]
        for k, v in tags.items():
            ET.SubElement(el, 'tag', {'k': k, 'v': v})
    ET.indent(root)
    ET.ElementTree(root).write(out_path, encoding='UTF-8', xml_declaration=True)


def build(xodr, full_osm, picture=True):
    local = Local(*read_georeference(xodr))
    osm = Osm(full_osm, local)
    turns_all = junction_lanes(osm)
    ring = roundabout_lanes(osm)
    if osm.snapped:
        print(f'joined {osm.snapped} lane ends that missed the next lane by under {SNAP_GAP_M} m')
    made, skipped = [], []
    for old in os.listdir(MAP_DIR):       # start clean: names change if the settings do
        if old.startswith('mcity_') and os.path.isdir(os.path.join(MAP_DIR, old)):
            shutil.rmtree(os.path.join(MAP_DIR, old))
    for core in intersections(osm, turns_all, junction_centres(xodr)):
        # roundabout entries/exits bend like turns but aren't; the lab code
        # handles roundabouts differently, so leave them out
        near_ring = set(core) | {n for l in core for n in osm.pred[l] + osm.succ[l]}
        if near_ring & ring:
            mids = [osm.middle(l) for l in core]
            c = (sum(x for x, _ in mids) / len(mids), sum(y for _, y in mids) / len(mids))
            skipped.append(('mcity_%03d_%03d' % (round(c[0]), round(c[1])), 'part of a roundabout'))
            continue
        turns = {l: turns_all[l] for l in core}
        n_right = sum(v == 'right' for v in turns.values())
        n_left = sum(v == 'left' for v in turns.values())
        mids = [osm.middle(l) for l in core]
        centre = (sum(x for x, _ in mids) / len(mids), sum(y for _, y in mids) / len(mids))
        name = 'mcity_%03d_%03d' % (round(centre[0]), round(centre[1]))   # metres east / north of Mcity's origin
        if not n_left and not n_right:
            skipped.append((name, f'{len(core)} lanes split or merge but none turns'))
            continue
        # the lab's route builder follows lanes back and forward without
        # remembering where it has been, so the cut-out must not loop
        metres = ROAD_BEFORE_AFTER_M
        keep = road_around(osm, core, metres)
        while has_cycle(keep, osm.succ) and metres > MIN_ROAD_M:
            metres -= 10
            keep = road_around(osm, core, metres)
        if has_cycle(keep, osm.succ):
            skipped.append((name, 'its own lanes form a loop (roundabout); not supported by the lab code'))
            continue
        folder = os.path.join(MAP_DIR, name)
        os.makedirs(folder, exist_ok=True)
        source = osm
        if name == MAIN_STATE:
            source, keep, turns = patch_main_state(osm, keep, turns)
        write_crop(source, keep, turns, os.path.join(folder, 'lanelet2.osm'))
        lat, lon = local.to_latlon(*centre)
        with open(os.path.join(folder, 'configs.json'), 'w') as f:
            json.dump({'id': name.upper(), 'name': f'Mcity ({round(centre[0])} m E, {round(centre[1])} m N)',
                       'type': 'intersection',
                       'origin': {'lat': round(lat, 8), 'lon': round(lon, 8), 'rotation': 0, 'x_offset': 0, 'y_offset': 0},
                       'source': 'mcity/mcity-digital-twin McityMap_Main.xodr (MIT), made by scripts/make_mcity_maps.py'},
                      f, indent=4)
        # centre lines of the lanes as written (patched ones included), for the picture
        lines = {lid: source.centre(lid) if source is not osm else osm.centre[lid] for lid in keep}
        made.append((name, centre, core, turns, len(keep), metres, lines))

    print(f'{len(made)} Mcity intersections written to {MAP_DIR}/mcity_*:')
    for name, centre, core, turns, n, metres, _ in made:
        lat, lon = local.to_latlon(*centre)
        counts = {k: sum(v == k for v in turns.values()) for k in ('right', 'left', 'straight')}
        print(f'  {name:<16} {lat:.6f}, {lon:.6f}  {counts["right"]:2d} right, {counts["left"]:2d} left, '
              f'{counts["straight"]:2d} straight  ({n} lanes, {metres:.0f} m of road each side)')
    print(f'{len(skipped)} skipped:')
    for name, why in skipped:
        print(f'  {name:<16} {why}')
    if picture:
        draw(osm, made, os.path.join(MAP_DIR, 'mcity_overview.png'))


def draw(osm, made, out_png):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    colours = {'right': '#cc0000', 'left': '#3388ff', 'straight': '#999999'}
    fig, ax = plt.subplots(figsize=(11, 18))
    # lanes inside a cut-out are drawn as written to its map file (Main & State is
    # patched); the rest of the facility as converted
    in_crops = {lid for *_, lines in made for lid in lines}
    for lid in osm.lanelets:
        if lid not in in_crops:
            xs, ys = zip(*osm.centre[lid])
            ax.plot(xs, ys, color='#dddddd', lw=1, zorder=1)
    for name, centre, core, turns, *_, lines in made:
        for line in lines.values():
            xs, ys = zip(*line)
            ax.plot(xs, ys, color='#dddddd', lw=1, zorder=1)
        for lid, kind in turns.items():
            xs, ys = zip(*lines[lid])
            ax.plot(xs, ys, color=colours[kind], lw=2, zorder=2 + (kind != 'straight'))
            ax.annotate('', xy=lines[lid][-1], xytext=lines[lid][-3],
                        arrowprops={'arrowstyle': '-|>', 'color': colours[kind], 'lw': 1.5}, zorder=4)
        ax.text(centre[0], centre[1], name.replace('mcity_', ''), fontsize=8, ha='center', va='center', zorder=5,
                bbox={'facecolor': 'white', 'alpha': 0.85, 'lw': 0.5, 'edgecolor': '#333'})
    ax.set_aspect('equal')
    ax.set_title('Mcity intersections (label = metres east_north)\nred = right turn, blue = left turn, grey = straight; arrow = driving direction')
    ax.set_xlabel('metres east'), ax.set_ylabel('metres north')
    fig.savefig(out_png, dpi=100, bbox_inches='tight')
    print(f'wrote {out_png}')


if __name__ == '__main__':
    if len(sys.argv) == 4 and sys.argv[1] == 'convert':
        convert(sys.argv[2], sys.argv[3])
    elif len(sys.argv) == 4 and sys.argv[1] == 'build':
        build(sys.argv[2], sys.argv[3])
    else:
        sys.exit(__doc__)
