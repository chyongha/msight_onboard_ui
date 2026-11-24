import math
import sys
import numpy as np
from typing import Union
import logging
import logging.config
import os
from datetime import datetime
from pathlib import Path
import numpy as np
import yaml
import pandas as pd


class DirectionMapper:
    """Bidirectional direction mapping"""
    
    _pairs = [
        ('Northbound', 'Southbound'),
        ('Eastbound', 'Westbound'),
        ('Northeastbound', 'Southwestbound'),
        ('Northwestbound', 'Southeastbound'),
        ('Eastnortheastbound', 'Westsouthwestbound'),
        ('Eastsoutheastbound', 'Westnorthwestbound'),
        ('Westsouthwestbound', 'Eastnortheastbound'),
        ('Westnorthwestbound', 'Eastsoutheastbound')
    ]
    
    def __init__(self):
        self._map = {}
        for a, b in self._pairs:
            self._map[a] = b
            self._map[b] = a
    
    def get_opposite(self, direction):
        return self._map.get(direction)
    
    def are_opposite(self, dir1, dir2):
        return self._map.get(dir1) == dir2




class AllowedLevelsFilter(logging.Filter):
    # Empty list => block everything
    def __init__(self, levels=None, **_):
        super().__init__()
        name_to_level = {k.lower(): v for k, v in logging._nameToLevel.items()}
        self.accepted = {
            name_to_level[s.lower()]
            for s in (levels or [])
            if s.lower() in name_to_level
        }

    def filter(self, record: logging.LogRecord) -> bool:
        return record.levelno in self.accepted  # empty set -> always False

class OnlyMyProjectFilter(logging.Filter):
    def __init__(self, project_root, **_):
        super().__init__()
        self.root = Path(project_root).resolve()

    def filter(self, record: logging.LogRecord) -> bool:
        p = Path(record.pathname).resolve()
        try:
            return p.is_relative_to(self.root)     # 3.9+
        except AttributeError:
            return str(self.root) in str(p)


class Tee:
    """Duplicate output to multiple streams"""
    def __init__(self, *files):
        self.files = files
    
    def write(self, data):
        for f in self.files:
            f.write(data)
            f.flush()
    
    def flush(self):
        for f in self.files:
            f.flush()


def set_logging(settings: dict, location, default_project_root: Path = None, enable_logging=True) -> None:
    log_dir = "logs"
    os.makedirs(log_dir, exist_ok=True)
    log_filename = datetime.now().strftime(f"{location}_%Y-%m-%d_%H:%M:%S.log")
    log_path = os.path.join(log_dir, log_filename)

    custom = settings.get("custom", {})
    levels = custom.get("logging_level", [])
    proj = custom.get("project_root", "<auto>")
    if proj == "<auto>":
        proj = (default_project_root or Path(__file__).resolve().parent.parent)

    settings["filters"] = {
        "allowed_levels": {"()": AllowedLevelsFilter, "levels": levels},
        "only_my_project": {"()": OnlyMyProjectFilter, "project_root": str(proj)},
    }

    if enable_logging:
        # Use the SAME file for both logging and terminal output
        settings['handlers']['file']['filename'] = log_path
        logging.config.dictConfig(settings)

        all_output_file = open(log_path, 'a', buffering=1, encoding='utf-8')
        sys.stdout = Tee(sys.__stdout__, all_output_file)
        sys.stderr = Tee(sys.__stderr__, all_output_file)
    else:
        # If logging is disabled, redirect to a null device
        settings['handlers']['file']['filename'] = os.devnull
        logging.config.dictConfig(settings)

    logging.debug("Show debug")
    logging.info("Show info")
    logging.warning("Show warning")
    logging.error("Show error")
    logging.critical("Show critical")


def is_within_geofence(pt, geofence_coords):

    # Define the geofence as a bounding box (xmin, ymin, xmax, ymax)
    xmin, ymin, xmax, ymax = geofence_coords

    return xmin <= pt[0] <= xmax and ymin <= pt[1] <= ymax


def cal_dis(point1, point2):
    dis = 0
    for x, y in zip(point1, point2):
        dis += (x - y) ** 2
    return dis ** 0.5


def cal_heading(point1, point2):
    # calculate the heading from point1 to point2
    # right 0, up pi / 2
    heading = math.atan2(point2[1] - point1[1], point2[0] - point1[0])
    return heading


def check_heading_difference(heading1, heading2, target_diff, order=False, tolerance=1e-6):
    """
    Checks if the angular difference between two headings equals the target difference.
    
    Parameters:
        heading1 (float): First heading in radians.
        heading2 (float): Second heading in radians.
        target_diff (float): Target angular difference in radians.
        tolerance (float): Acceptable tolerance for floating-point comparison.
        
    Returns:
        bool: True if the angular difference equals the target difference within the specified tolerance.
    """
    diff = angular_difference(heading1, heading2, order)
    return abs(diff - target_diff) <= tolerance


def angular_difference(heading1, heading2, order=False):
    """
    Computes the minimal angular difference between two headings.
    
    Parameters:
        heading1 (float): First heading in radians.
        heading2 (float): Second heading in radians.
        
    Returns:
        float: Minimal angular difference in radians, within [0, π].
    """
    diff = (heading2 - heading1) % (2 * math.pi)
    if not order:
        diff = min(diff, 2 * math.pi - diff)
    return diff


def proj_rect_to_vector(rect, projection_vector):
    width, height, theta, center_x, center_y = rect
    # Given values
    # width = 4    # Width of the rectangle
    # height = 2   # Height of the rectangle
    # theta = np.radians(30)  # Rotation angle in degrees converted to radians
    # center_x, center_y = 2, 3  # Center of the rectangle
    # projection_vector = np.array([1, 1])  # Direction of projection

    # Normalize projection vector
    projection_vector = projection_vector / np.linalg.norm(projection_vector)

    # Define rectangle corners relative to its center
    half_w, half_h = width / 2, height / 2
    corners = np.array([
        [-half_w, -half_h],
        [half_w, -half_h],
        [half_w, half_h],
        [-half_w, half_h]
    ])

    # Rotation matrix
    rotation_matrix = np.array([
        [np.cos(theta), -np.sin(theta)],
        [np.sin(theta), np.cos(theta)]
    ])

    # Rotate corners
    rotated_corners = corners @ rotation_matrix.T

    # Translate rotated corners to the center position
    translated_corners = rotated_corners + np.array([center_x, center_y])

    # Project translated corners onto the vector
    translated_projections = translated_corners @ projection_vector

    # Find the min and max projected values
    min_proj_translated = np.min(translated_projections)
    max_proj_translated = np.max(translated_projections)

    # Get the shadow endpoints
    shadow_end_1_translated = min_proj_translated * projection_vector
    shadow_end_2_translated = max_proj_translated * projection_vector

    # Return shadow endpoints
    return shadow_end_1_translated, shadow_end_2_translated


def rotate_point2_around_point1(point1, point2, angle):
    # rotate point2 around point1 clockwise
    x1, y1 = point1[:2]
    x2, y2 = point2[:2]

    x = x1 + math.cos(angle) * (x2 - x1) + math.sin(angle) * (y2 - y1)
    y = y1 - math.sin(angle) * (x2 - x1) + math.cos(angle) * (y2 - y1)
    return [x, y]


def merge_ranges(ranges):
    # Sort ranges by start
    ranges = sorted(ranges, key=lambda x: x[0])
    merged = []

    for start, end in ranges:
        if not merged or merged[-1][1] < start:  
            # No overlap
            merged.append([start, end])
        else:
            # Overlap -> extend the last interval
            merged[-1][1] = max(merged[-1][1], end)

    return merged


class TypeHandler:
    """Clean handler for mixed types (int, numpy.int64, str)."""
    
    @staticmethod
    def get_type_info(value) -> str:
        """Get type identifier string."""
        if isinstance(value, np.int64):
            return "numpy.int64"
        elif isinstance(value, np.integer):  # Other numpy ints
            return f"numpy.{value.dtype.name}"
        elif isinstance(value, int):
            return "int"
        elif isinstance(value, str):
            return "str"
        else:
            return "unknown"
    
    @staticmethod
    def to_serializable(value) -> Union[int, str]:
        """Convert to JSON-serializable format."""
        if isinstance(value, np.integer):
            return int(value)
        return value  # int and str are already serializable
    
    @staticmethod
    def from_serializable(value: Union[int, str], type_info: str):
        """Restore original type."""
        if type_info == "numpy.int64":
            return np.int64(value)
        elif type_info.startswith("numpy.int"):
            dtype = type_info.replace("numpy.", "")
            return getattr(np, dtype)(value)
        elif type_info == "int":
            return int(value)
        elif type_info == "str":
            return str(value)
        else:
            return value  # Fallback


def setup_configs(config_path, location, source, enable_upload_list=False):
    with open(f'{config_path}/general_configs.yaml') as file:
        general_configs = yaml.safe_load(file)
    if os.path.exists(f'{config_path}/{source}_configs/{location}.yaml'):
        with open(f'{config_path}/{source}_configs/{location}.yaml') as file:
            source_configs = yaml.safe_load(file)
    else:
        source_configs = {}
    intersection_config_path = f'{config_path}/intersection_configs/{location}.yaml'
    if os.path.exists(intersection_config_path):
        with open(intersection_config_path) as file:
            intersection_configs = yaml.safe_load(file)
    else:
        intersection_configs = {}
    configs = merge_configs([general_configs, intersection_configs, source_configs])

    intersection_list_path = f'{config_path}/intersection_list.csv'
    if os.path.exists(intersection_list_path):
        intersection_list = pd.read_csv(intersection_list_path)
        intersection_name_idx = intersection_list.keys().tolist().index('Abbreviation')
        intersection_name_list = intersection_list.iloc[:, intersection_name_idx].tolist()
        if location in intersection_name_list:
            collection_idx = intersection_list.keys().tolist().index('Deployment for data collection')
            sensor_1_idx = intersection_list.keys().tolist().index("URL's (Sensor 1)")
            sensor_2_idx = intersection_list.keys().tolist().index("URL's (Sensor 2)")
            location_idx = intersection_name_list.index(location)
            collection = intersection_list.iloc[location_idx, collection_idx]
            for key, value in configs.get('s3', {}).items():
                if isinstance(value, dict):
                    for sub_key, sub_value in value.items():
                        if isinstance(sub_value, str):
                            configs['s3'][key][sub_key] = sub_value.replace('{collection}', collection).replace('{name}', location).replace('{source}', source)

            sensor_num = 0
            if isinstance(intersection_list.iloc[location_idx, sensor_1_idx], str) and intersection_list.iloc[location_idx, sensor_1_idx].startswith('rtsp'):
                sensor_num += 1
            if isinstance(intersection_list.iloc[location_idx, sensor_2_idx], str) and intersection_list.iloc[location_idx, sensor_2_idx].startswith('rtsp'):
                sensor_num += 1
            if sensor_num:
                configs.setdefault('intersection', {})['sensor_name'] = [f'gs_{location}{i+1}' for i in range(sensor_num)]

    if location in configs.get('notification_list', []):
        configs.setdefault('output', {})['send_notification_flag'] = True

    if enable_upload_list and location in configs.get('upload_list', {}):
        configs.setdefault('output', {})['push_to_db'] = True
        delete_detectors = [
            d for d in configs.get('conflict_detection', {})
            if d not in configs['upload_list'][location]
        ]
        for d in delete_detectors:
            del configs['conflict_detection'][d]

    return configs


def setup_data_path(configs, local_data_root, output_root, local_date, local_hour):
    local_data_path_root_list = [
        f"{local_data_root}/{local_data_type}" \
        for local_data_type in configs['local_data']['local_data_list']
    ]
    local_data_path = {
        local_data_type: f"{local_data_path_root}/{local_date}/{local_hour}" \
        for local_data_type, local_data_path_root in zip(configs['local_data']['local_data_list'], local_data_path_root_list)
    }
    output_path = f"{output_root}/{local_date}/{local_hour}"
    return local_data_path, local_data_path_root_list, output_path


def merge_configs(config_list):
    merged_config = {}
    for config in config_list:
        if not config:
            continue
        for key, value in config.items():
            if key not in merged_config:
                merged_config[key] = value
            else:
                if isinstance(value, dict) and isinstance(merged_config[key], dict):
                    merged_config[key] = merge_configs([merged_config[key], value])
                elif value is not None:
                    merged_config[key] = value
    return merged_config


