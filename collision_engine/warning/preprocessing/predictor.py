"""
Constant-velocity future trajectory prediction.

Heading follows the J2735 convention: degrees clockwise from North.
  vx (easting)  = speed * sin(heading_rad)
  vy (northing) = speed * cos(heading_rad)
"""
import math
from typing import List, Tuple
from msight_base.road_user import RoadUserPoint


def predict_trajectory(
    obj: RoadUserPoint,
    horizon: float = 5.0,
    dt: float = 0.5,
) -> List[Tuple[float, float, float]]:
    """
    Predict future positions using constant velocity.

    Returns a list of (t, x, y) tuples where t is seconds from now,
    x is UTM easting, y is UTM northing.
    """
    heading_rad = math.radians(obj.heading)
    vx = obj.speed * math.sin(heading_rad)
    vy = obj.speed * math.cos(heading_rad)

    n_steps = round(horizon / dt) + 1
    return [
        (i * dt, obj.x + vx * i * dt, obj.y + vy * i * dt)
        for i in range(n_steps)
    ]
