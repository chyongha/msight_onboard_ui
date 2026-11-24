from enum import Enum
from typing import List, Dict


class ManeuverType(Enum):
    LEFT_TURN = 1
    RIGHT_TURN = 2
    THROUGH = 3
    U_TURN = 4


class Maneuver:
    def __init__(self,
                 source_id: int,  # Lanelet ID of the starting maneuver node
                 dst_id: int,  # Lanelet ID of the ending maneuver node
                 type: ManeuverType,  # Type of maneuver
                 path: list,  # List of lanelets comprising the maneuver
                 source_direction=None,
                 dst_direction=None
                 ):
        self.source_id = source_id
        self.dst_id = dst_id
        self.type = type
        self.path = path
        self.source_direction = source_direction
        self.dst_direction = dst_direction
    
    def __repr__(self):
        if self.source_direction is None or self.dst_direction is None:
            return f"Maneuver (source_id={self.source_id}, dst_id={self.dst_id}, type={self.type}, path={self.path})"   
        return f"Maneuver {self.source_direction}-->{self.dst_direction} (source_id={self.source_id}, dst_id={self.dst_id}, type={self.type}, path={self.path})"


##### build maneuver graph from lanelet map and map configs
from lanelet2.traffic_rules import create, Locations, Participants

# For cars in Germany:
traffic_rules = create(Locations.Germany, Participants.Vehicle)
from lanelet2 import routing


DIRECTIONS = ["north", "east", "south", "west"]
def build_maneuvers_graph_for_four_lane_intersection(ll_map, routing_graph=None):
    if routing_graph is None:
        routing_graph = routing.RoutingGraph(ll_map.base_map(), traffic_rules)
    maneuvers = []
    for source in DIRECTIONS:
        for dst in DIRECTIONS:
            if source == dst:
                continue
            source_ids = ll_map.approaches[source + "_in"]["lanelets"]
            dst_ids = ll_map.approaches[dst + "_out"]["lanelets"]
            turn_type = classify_turn(source, dst)
            maneuvers.extend(_build_lanelet_path(source_ids, dst_ids, routing_graph, turn_type, source, dst, ll_map))
    lanelet_to_maneuvers = _build_lanelet_to_maneuvers(maneuvers)
    
    return maneuvers, lanelet_to_maneuvers

def classify_turn(src_dir, dst_dir):
    si = DIRECTIONS.index(src_dir)
    di = DIRECTIONS.index(dst_dir)

    if di == (si + 2) % 4:
        return ManeuverType.THROUGH
    elif di == (si + 1) % 4:
        return ManeuverType.LEFT_TURN
    elif di == (si - 1) % 4:
        return ManeuverType.RIGHT_TURN
    else:
        # anything else is probably a U-turn or weird diagonal; skip if you want
        return None
def _build_lanelet_path(source_ids, dst_ids, routing_graph, turn_type, source_direction, dst_direction, ll_map) -> List[Maneuver]:
    maneuvers = []
    for source_id in source_ids:
        for dst_id in dst_ids:
            source_ll = ll_map.laneletLayer.get(source_id)
            dst_ll = ll_map.laneletLayer.get(dst_id)
            if source_ll is None or dst_ll is None:
                continue
            route = routing_graph.getRoute(source_ll, dst_ll)
            if route is not None:
                shortest_path = route.shortestPath()
                maneuvers.append(Maneuver(source_id, dst_id, turn_type, shortest_path, source_direction=source_direction, dst_direction=dst_direction))
    return maneuvers
    
def _build_lanelet_to_maneuvers(maneuvers: List[Maneuver]) -> Dict[int, List[Maneuver]]:
    """
    Build a reverse index: lanelet_id -> list of Maneuver objects that use this lanelet.
    Works whether Maneuver.route is a list of lanelet IDs or a list of lanelet2 lanelet objects.
    """
    idx = dict()

    for m in maneuvers:
        if m.path is None:
            continue

        for ll in m.path:
            # path might be a LaneletSequence (objects) or already ints
            lanelet_id = ll if isinstance(ll, int) else ll.id
            if lanelet_id not in idx:
                idx[lanelet_id] = []
            idx[lanelet_id].append(m)

    return idx
            