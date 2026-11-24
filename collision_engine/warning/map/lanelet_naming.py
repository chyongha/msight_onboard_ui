import numpy as np
from lanelet2 import geometry
from typing import Dict, List, Tuple
from collections import defaultdict
from msight_base.map import LaneShape


def heading_to_direction(heading_rad: float, num_directions: int = 8) -> str:
    """
    Convert heading in radians to cardinal/intercardinal direction.
    
    Args:
        heading_rad: heading in radians (-π to π)
        num_directions: Number of directions to use (4, 8, or 16)
                       4: N, E, S, W
                       8: N, NE, E, SE, S, SW, W, NW
                       16: N, NNE, NE, ENE, E, ESE, SE, SSE, S, SSW, SW, WSW, W, WNW, NW, NNW
        
    Returns:
        Direction string with 'bound' suffix (e.g., 'Northbound', 'Northeastbound')
    """
    # Convert to degrees [0, 360)
    heading_deg = np.degrees(heading_rad) % 360
    
    if num_directions == 4:
        # 4 directions: N, E, S, W (90° each)
        directions = ['Eastbound', 'Northbound', 'Westbound', 'Southbound']
        sector_size = 90.0
        idx = int((heading_deg + sector_size / 2) / sector_size) % 4
        return directions[idx]
    
    elif num_directions == 8:
        # 8 directions: N, NE, E, SE, S, SW, W, NW (45° each)
        directions = [
            'Eastbound',       # 0°
            'Northeastbound',  # 45°
            'Northbound',      # 90°
            'Northwestbound',  # 135°
            'Westbound',       # 180°
            'Southwestbound',  # 225°
            'Southbound',      # 270°
            'Southeastbound',  # 315°
        ]
        sector_size = 45.0
        idx = int((heading_deg + sector_size / 2) / sector_size) % 8
        return directions[idx]
    
    elif num_directions == 16:
        # 16 directions (22.5° each)
        directions = [
            'Eastbound',           # 0°
            'Eastnortheastbound',  # 22.5°
            'Northeastbound',      # 45°
            'Northnortheastbound', # 67.5°
            'Northbound',          # 90°
            'Northnorthwestbound', # 112.5°
            'Northwestbound',      # 135°
            'Westnorthwestbound',  # 157.5°
            'Westbound',           # 180°
            'Westsouthwestbound',  # 202.5°
            'Southwestbound',      # 225°
            'Southsouthwestbound', # 247.5°
            'Southbound',          # 270°
            'Southsoutheastbound', # 292.5°
            'Southeastbound',      # 315°
            'Eastsoutheastbound',  # 337.5°
        ]
        sector_size = 22.5
        idx = int((heading_deg + sector_size / 2) / sector_size) % 16
        return directions[idx]
    
    else:
        raise ValueError(f"num_directions must be 4, 8, or 16, got {num_directions}")


def format_lane_shape(lane_shape: LaneShape) -> str:
    """
    Format LaneShape enum value for use in lanelet names.
    Converts 'left-turn' -> 'Left_Turn', 'straight' -> 'Straight', etc.
    """
    # Get the enum value (e.g., 'left-turn', 'straight')
    value = lane_shape.value
    # Replace hyphens with underscores and title case each word
    return '_'.join(word.capitalize() for word in value.split('-'))


def propagate_turn_types(map_obj) -> Dict[int, LaneShape]:
    """
    Propagate turn types from successors to predecessors using existing relationships.
    
    Rules:
    - If a STRAIGHT lanelet's successors only contain LEFT_TURN, mark it as LEFT_TURN
    - If a STRAIGHT lanelet's successors only contain RIGHT_TURN, mark it as RIGHT_TURN
    - If a STRAIGHT lanelet has both STRAIGHT and turn successors, keep it STRAIGHT
    
    Args:
        map_obj: Map object with lanelet_shapes and relationships already built
        
    Returns:
        Updated dictionary of lanelet_id -> LaneShape
    """
    # Start with existing shapes from the map
    lane_shapes = dict(map_obj.lanelet_shapes)
    
    # Add STRAIGHT as default for lanelets without explicit shape
    for lanelet in map_obj.laneletLayer:
        if lanelet.id not in lane_shapes:
            lane_shapes[lanelet.id] = LaneShape.STRAIGHT
    
    # Iteratively propagate turn types backwards
    changed = True
    max_iterations = 10  # Prevent infinite loops
    iteration = 0
    
    while changed and iteration < max_iterations:
        changed = False
        iteration += 1
        
        for lanelet_id, shape in list(lane_shapes.items()):
            # Only propagate for currently STRAIGHT lanelets
            if shape != LaneShape.STRAIGHT:
                continue
            
            # Get successors using existing relationships
            successor_ids = map_obj.get_successors(lanelet_id)
            if not successor_ids:
                continue
            
            # Get shapes of successors
            successor_shapes = [lane_shapes.get(sid, LaneShape.STRAIGHT) 
                              for sid in successor_ids]
            
            # Check if all successors are the same turn type
            unique_shapes = set(successor_shapes)
            
            # If all successors are LEFT_TURN (and no STRAIGHT)
            if unique_shapes == {LaneShape.LEFT_TURN}:
                lane_shapes[lanelet_id] = LaneShape.LEFT_TURN
                changed = True
            
            # If all successors are RIGHT_TURN (and no STRAIGHT)
            elif unique_shapes == {LaneShape.RIGHT_TURN}:
                lane_shapes[lanelet_id] = LaneShape.RIGHT_TURN
                changed = True
            
            # If all successors are U_TURN (and no STRAIGHT)
            elif unique_shapes == {LaneShape.U_TURN}:
                lane_shapes[lanelet_id] = LaneShape.U_TURN
                changed = True
    
    return lane_shapes


def get_rightmost_point(lanelet) -> float:
    """
    Get a metric for the rightmost position of a lanelet.
    This uses the right bound's average position.
    
    Args:
        lanelet: Lanelet object
        
    Returns:
        A position metric (for sorting)
    """
    # Get the midpoint of the right bound
    if len(lanelet.rightBound) == 0:
        return 0.0
    
    mid_idx = len(lanelet.rightBound) // 2
    mid_point = lanelet.rightBound[mid_idx]
    
    # Return x, y as tuple for potential 2D sorting
    return (mid_point.x, mid_point.y)


def sort_lanes_right_to_left(lanelet_ids: List[int], map_obj, direction: str) -> List[int]:
    """
    Sort lanelets from right to left based on their direction of travel.
    
    Args:
        lanelet_ids: List of lanelet IDs to sort
        map_obj: Map object
        direction: Direction string (e.g., 'Northbound', 'Northeastbound', 'Northnortheastbound')
        
    Returns:
        Sorted list of lanelet IDs (rightmost first)
    """
    # Get lanelets
    lanelets = []
    for ll_id in lanelet_ids:
        for ll in map_obj.laneletLayer:
            if ll.id == ll_id:
                lanelets.append(ll)
                break
    
    if not lanelets:
        return lanelet_ids
    
    # Extract primary and secondary directions from the direction string
    # Examples: 'Northbound' -> primary='North', secondary=None
    #           'Northeastbound' -> primary='North', secondary='East'
    #           'Northnortheastbound' -> primary='North', secondary='East' (more north than east)
    direction_lower = direction.lower().replace('bound', '')
    
    # Determine the dominant direction(s)
    has_north = 'north' in direction_lower
    has_south = 'south' in direction_lower
    has_east = 'east' in direction_lower
    has_west = 'west' in direction_lower
    
    def get_sort_key(lanelet):
        # Use the midpoint of the lanelet's right bound
        if len(lanelet.rightBound) > 0:
            mid_idx = len(lanelet.rightBound) // 2
            point = lanelet.rightBound[mid_idx]
        else:
            # Fallback to centerline
            mid_idx = len(lanelet.centerline) // 2
            point = lanelet.centerline[mid_idx]
        
        # Determine sort order based on primary direction
        # Pure cardinal directions
        if has_north and not has_south and not has_east and not has_west:
            # Pure Northbound: right = smaller x
            return point.x
        elif has_south and not has_north and not has_east and not has_west:
            # Pure Southbound: right = larger x
            return -point.x
        elif has_east and not has_north and not has_south and not has_west:
            # Pure Eastbound: right = smaller y
            return point.y
        elif has_west and not has_north and not has_south and not has_east:
            # Pure Westbound: right = larger y
            return -point.y
        
        # Diagonal directions (intercardinal and secondary intercardinal)
        elif has_north and has_east:
            # Northeast quadrant: right = smaller (x - y)
            # More north -> more weight on x, more east -> more weight on -y
            return point.x - point.y
        elif has_north and has_west:
            # Northwest quadrant: right = smaller (x + y)
            return point.x + point.y
        elif has_south and has_east:
            # Southeast quadrant: right = larger (x + y)
            return -(point.x + point.y)
        elif has_south and has_west:
            # Southwest quadrant: right = larger (x - y)
            return -(point.x - point.y)
        else:
            # Fallback
            return point.x
    
    # Sort lanelets
    sorted_lanelets = sorted(lanelets, key=get_sort_key)
    
    # Return sorted IDs
    return [ll.id for ll in sorted_lanelets]


def name_all_lanelets_of_intersection(map_obj, num_directions: int = 8) -> Dict[int, str]:
    """
    Generate names for all lanelets in the format: Direction-TurnType-Number
    Example: 'Northbound-Left_Turn-1', 'Southbound-Straight-2'

    Args:
        map_obj: Map object with lanelet_shapes and relationships already built
        num_directions: Number of directions to use (4, 8, or 16)
                       4: N, E, S, W
                       8: N, NE, E, SE, S, SW, W, NW (default)
                       16: N, NNE, NE, ENE, E, ESE, SE, SSE, S, SSW, SW, WSW, W, WNW, NW, NNW

    Returns:
        Dictionary mapping lanelet_id -> name string
    """
    # Step 1: Propagate turn types based on successors
    lane_shapes = propagate_turn_types(map_obj)

    # Step 2: Calculate heading for each lanelet using the first segment heading.
    # The first segment is closest to the intersection for approach lanelets,
    # giving the most relevant direction for the opposing-lane check.
    lanelet_headings = {}
    for lanelet in map_obj.laneletLayer:
        lanelet_headings[lanelet.id] = float(lanelet.attributes['heading'].split(',')[0])

    # Step 3: Assign directions by propagating outward from intersection lanelets.
    #
    # Intersection lanelets: direction from own heading (unchanged).
    # Approach lanelets (predecessors of intersection): SAME direction as the
    #   intersection lanelet they feed into.
    # Departure lanelets (successors of intersection): OPPOSITE direction of the
    #   approach lanelets on the same branch.
    # Any lanelet not reached by propagation falls back to its own heading.

    _INT_SUBTYPES = {'intersection', 'enter', 'exit'}

    # Direction lists in CCW order for each resolution, used to compute opposites.
    _DIR_LISTS = {
        4:  ['Eastbound', 'Northbound', 'Westbound', 'Southbound'],
        8:  ['Eastbound', 'Northeastbound', 'Northbound', 'Northwestbound',
             'Westbound', 'Southwestbound', 'Southbound', 'Southeastbound'],
        16: ['Eastbound', 'Eastnortheastbound', 'Northeastbound', 'Northnortheastbound',
             'Northbound', 'Northnorthwestbound', 'Northwestbound', 'Westnorthwestbound',
             'Westbound', 'Westsouthwestbound', 'Southwestbound', 'Southsouthwestbound',
             'Southbound', 'Southsoutheastbound', 'Southeastbound', 'Eastsoutheastbound'],
    }

    def _opposite(direction):
        dirs = _DIR_LISTS[num_directions]
        idx = dirs.index(direction)
        return dirs[(idx + len(dirs) // 2) % len(dirs)]

    # First pass: intersection lanelet directions from own headings.
    int_dirs = {}  # int lanelet_id -> direction
    for lanelet in map_obj.laneletLayer:
        if lanelet.attributes['subtype'] in _INT_SUBTYPES:
            int_dirs[lanelet.id] = heading_to_direction(
                lanelet_headings[lanelet.id], num_directions)

    # Second pass: propagate approach directions backward through predecessors.
    approach_dirs = {}  # non-int lanelet_id -> direction

    def _propagate_approach(lanelet_id, direction, visited):
        for pred_id in map_obj.get_predecessors(lanelet_id):
            if pred_id in visited:
                continue
            visited.add(pred_id)
            pred = map_obj.laneletLayer.get(pred_id)
            if pred is None or pred.attributes['subtype'] in _INT_SUBTYPES:
                continue
            if pred_id not in approach_dirs:
                approach_dirs[pred_id] = direction
            _propagate_approach(pred_id, direction, visited)

    visited_approach = set(int_dirs)
    for int_id, direction in int_dirs.items():
        _propagate_approach(int_id, direction, visited_approach)

    # Third pass: assign departure directions via the opposing lane.
    #
    # For each non-intersection successor of an intersection lanelet, walk LEFT
    # neighbors until one with an approximately opposite heading is found.  That
    # lanelet is the opposing-traffic lane on the same road (an approach lane
    # already labeled by the second pass).  The departure direction is the
    # OPPOSITE of that reference lanelet's direction label.
    #
    # Fallback: if no left neighbor with opposite heading exists, use the
    # geometrically nearest lanelet with an opposite heading as the reference.
    departure_dirs = {}  # non-int lanelet_id -> direction

    def _heading_opposite(h1, h2):
        """True if h1 and h2 are within 22.5° of being 180° apart."""
        diff = abs(h1 - h2) % (2 * np.pi)
        if diff > np.pi:
            diff = 2 * np.pi - diff
        return abs(diff - np.pi) < np.pi / 8

    def _find_left_opposite(lanelet_id, own_heading, visited=None):
        """Walk left neighbors; return first whose heading is ~opposite."""
        if visited is None:
            visited = set()
        visited.add(lanelet_id)
        for left_id in map_obj.get_left_neighbors(lanelet_id):
            if left_id in visited:
                continue
            lh = lanelet_headings.get(left_id)
            if lh is not None and _heading_opposite(own_heading, lh):
                return left_id
            result = _find_left_opposite(left_id, own_heading, visited)
            if result is not None:
                return result
        return None

    def _find_closest_approach_opposite(lanelet_id, own_heading):
        """
        Among all approach lanelets with an approximately opposite heading,
        return the closest one by centroid distance.  Restricting to approach
        lanelets prevents picking up lanelets from the far side of the
        intersection while still handling roads where the two directions do not
        share a common boundary (so _find_left_opposite returns None).
        Returns None if no such approach lanelet exists (one-way road).
        """
        ll = map_obj.laneletLayer.get(lanelet_id)
        if ll is None:
            return None
        pts = list(ll.centerline)
        if not pts:
            return None
        cx = np.mean([p.x for p in pts])
        cy = np.mean([p.y for p in pts])
        best_id, best_dist = None, float('inf')
        for ref_id in approach_dirs:
            oh = lanelet_headings.get(ref_id)
            if oh is None or not _heading_opposite(own_heading, oh):
                continue
            ref_ll = map_obj.laneletLayer.get(ref_id)
            if ref_ll is None:
                continue
            opts = list(ref_ll.centerline)
            if not opts:
                continue
            ocx = np.mean([p.x for p in opts])
            ocy = np.mean([p.y for p in opts])
            d = (cx - ocx) ** 2 + (cy - ocy) ** 2
            if d < best_dist:
                best_dist = d
                best_id = ref_id
        return best_id

    def _assign_departure_dirs(lanelet_id, visited):
        for succ_id in map_obj.get_successors(lanelet_id):
            if succ_id in visited:
                continue
            visited.add(succ_id)
            succ = map_obj.laneletLayer.get(succ_id)
            if succ is None or succ.attributes['subtype'] in _INT_SUBTYPES:
                continue
            if succ_id not in departure_dirs:
                own_heading = lanelet_headings[succ_id]
                ref_id = _find_left_opposite(succ_id, own_heading)
                if ref_id is None:
                    ref_id = _find_closest_approach_opposite(succ_id, own_heading)
                if ref_id is not None:
                    # Two-way road: use the opposite of the opposing approach lane's direction.
                    ref_dir = (approach_dirs.get(ref_id) or
                               heading_to_direction(lanelet_headings[ref_id], num_directions))
                    departure_dirs[succ_id] = _opposite(ref_dir)
                else:
                    # One-way road: no opposing approach lane — use own heading.
                    departure_dirs[succ_id] = heading_to_direction(own_heading, num_directions)
            _assign_departure_dirs(succ_id, visited)

    visited_departure = set(int_dirs)
    for int_id in int_dirs:
        _assign_departure_dirs(int_id, visited_departure)

    # Expose flat sets so behavior recognition can detect opposing-lane matches.
    map_obj.approach_lanelet_ids = set(approach_dirs.keys())
    map_obj.departure_lanelet_ids = set(departure_dirs.keys())

    # Combine into lanelet_info with direction and turn_type.
    lanelet_info = {}  # lanelet_id -> (direction, turn_type)

    for lanelet in map_obj.laneletLayer:
        ll_id = lanelet.id
        subtype = lanelet.attributes['subtype']

        if subtype in _INT_SUBTYPES:
            direction = int_dirs.get(ll_id,
                                     heading_to_direction(lanelet_headings[ll_id], num_directions))
        elif ll_id in approach_dirs:
            direction = approach_dirs[ll_id]
        elif ll_id in departure_dirs:
            direction = departure_dirs[ll_id]
        else:
            direction = heading_to_direction(lanelet_headings[ll_id], num_directions)

        if subtype == 'intersection':
            turn_type = lane_shapes.get(ll_id, LaneShape.STRAIGHT)
        else:
            successors = map_obj.get_successors(ll_id)
            successors_shapes = set([lane_shapes.get(sid, LaneShape.STRAIGHT) for sid in successors])
            if LaneShape.STRAIGHT in successors_shapes:
                turn_type = LaneShape.STRAIGHT
            elif len(successors_shapes) > 1:
                turn_type = LaneShape.STRAIGHT
            elif len(successors_shapes) == 0:
                turn_type = lane_shapes.get(ll_id, LaneShape.STRAIGHT)
            else:
                turn_type = list(successors_shapes)[0]

        lanelet_info[ll_id] = (direction, format_lane_shape(turn_type))

    # Step 4: For each group, sort from right to left and assign numbers
    lanelet_names = {}
    approach_groups = defaultdict(set)  # direction -> set of lanelet_ids leading to intersections
    departure_groups = defaultdict(set)  # direction -> set of lanelet_ids leading away from intersections

    def _get_successive_lanelets(lanelet_id):
        successors = map_obj.get_successors(lanelet_id)
        all_successors = set(successors)
        for succ_id in successors:
            all_successors.update(_get_successive_lanelets(succ_id))
        return all_successors

    for ll_id, (direction, turn_type) in lanelet_info.items():
        # Count how many right neighbors have the same direction and movement
        # Number = count of right neighbors + 1 (this lanelet itself)
        count = 0
        current_id = ll_id

        # Keep checking right neighbors
        while True:
            right_neighbors = map_obj.get_right_neighbors(current_id)

            # Find right neighbor with same direction and movement
            found_right = False
            for right_id in right_neighbors:
                if right_id in lanelet_info:
                    right_dir, right_turn = lanelet_info[right_id]
                    if right_dir == direction and right_turn == turn_type:
                        count += 1
                        current_id = right_id
                        found_right = True
                        break

            if not found_right:
                break

        # Number is: count of right neighbors + 1
        number = count + 1
        name = f"{direction}-{turn_type}-{number}"
        lanelet_names[ll_id] = name

        if map_obj.laneletLayer.get(ll_id).attributes['subtype'] != 'intersection':
            # Get successive lanelets list recursively
            approach = False
            for succ_id in _get_successive_lanelets(ll_id):
                if map_obj.laneletLayer.get(succ_id).attributes['subtype'] != 'intersection':
                    approach = True
            if approach:
                approach_groups[direction].add(ll_id)
            else:
                departure_groups[direction].add(ll_id)
    map_obj.lanelet_names = lanelet_names
    map_obj.approach_groups = approach_groups
    map_obj.departure_groups = departure_groups

    return map_obj


def name_all_lanelets_of_roundabout(map_obj, num_directions: int = 8) -> Dict[int, str]:
    """
    Generate names for all lanelets in a roundabout in the format: Direction-TurnType-Number
    Example: 'Northbound-Left_Turn-1', 'Southbound-Straight-2'

    Args:
        map_obj: Map object with lanelet_shapes and relationships already built
        num_directions: Number of directions to use (4, 8, or 16)
                       4: N, E, S, W
                       8: N, NE, E, SE, S, SW, W, NW (default)
                       16: N, NNE, NE, ENE, E, ESE, SE, SSE, S, SSW, SW, WSW, W, WNW, NW, NNW
    Returns:
        Dictionary mapping lanelet_id -> name string
    """
    lanelet_headings = {}
    for lanelet in map_obj.laneletLayer:
        heading = float(lanelet.attributes['heading'].split(',')[0])
        lanelet_headings[lanelet.id] = heading

    def _check_approach_departure(lanelet_id, approach_flag, departure_flag):
        if approach_flag or departure_flag:
            return approach_flag, departure_flag
        successors = map_obj.get_successors(lanelet_id)
        if not successors and not approach_flag and not departure_flag:
            departure_flag = True
            return approach_flag, departure_flag
        else:
            for succ_id in successors:
                lanelet = map_obj.laneletLayer.get(succ_id)
                if lanelet.attributes['subtype'] == 'roundabout':
                    approach_flag = True
                    return approach_flag, departure_flag
                else:
                    approach_flag, departure_flag = _check_approach_departure(succ_id, approach_flag, departure_flag)
                    if approach_flag or departure_flag:
                        return approach_flag, departure_flag
        return approach_flag, departure_flag

    lanelet_names = {}
    for lanelet in map_obj.laneletLayer:
        ll_id = lanelet.id
        heading = lanelet_headings[ll_id]
        direction = heading_to_direction(heading, num_directions)

        if lanelet.attributes['subtype'] == 'roundabout':
            lane_type = 'roundabout'
            number = 1
            if 'position' in lanelet.attributes and lanelet.attributes['position'] == 'inner':
                number = 2
        elif lanelet.attributes['subtype'] == 'crosswalk':
            lane_type = 'crosswalk'
            number = 1
        else:
            approach_flag, departure_flag = _check_approach_departure(ll_id, False, False)
            if approach_flag and not departure_flag:
                lane_type = 'approach'
            elif departure_flag and not approach_flag:
                lane_type = 'departure'
            elif not approach_flag and departure_flag:
                lane_type = 'approach'
            else:
                lane_type = 'unknown'

            count = 0
            current_id = ll_id
            right_neighbors = map_obj.get_right_neighbors(current_id)
            # Keep checking right neighbors
            while right_neighbors:
                count += 1
                if len(right_neighbors) > 1:
                    # If multiple right neighbors, we cannot determine the relationship, break the loop
                    break
                current_id = right_neighbors[0]
                right_neighbors = map_obj.get_right_neighbors(current_id)

            # Number is: count of right neighbors + 1
            number = count + 1

        lanelet_names[ll_id] = f"{direction}-{lane_type}-{number}"
    
    map_obj.lanelet_names = lanelet_names
    return map_obj
