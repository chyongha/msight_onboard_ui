"""
lat/lon <-> local meters

Local east/north math on the WGS84 ellipsoid: degrees are converted with the
ellipsoid's radii of curvature at that latitude, which stays within
millimeters of a true geodesic over the few hundred meters an RSU covers.

Deliberately not UTM easting/northing: UTM grid north is rotated from true
north by the meridian convergence (~1.8 deg here, zone 17T), so adding
true-north SDSM offsets to UTM coords rotates every object around refPos
(~3 cm per meter of range).
"""
import math

# WGS84 semi-major axis and first eccentricity squared
_WGS84_A = 6378137.0
_WGS84_E2 = 6.69437999014e-3


def meters_per_deg_lat(lat_deg: float) -> float:
    s = math.sin(math.radians(lat_deg))
    meridian_radius = _WGS84_A * (1 - _WGS84_E2) / (1 - _WGS84_E2 * s * s) ** 1.5
    return meridian_radius * math.pi / 180


def meters_per_deg_lon(lat_deg: float) -> float:
    phi = math.radians(lat_deg)
    prime_vertical_radius = _WGS84_A / math.sqrt(1 - _WGS84_E2 * math.sin(phi) ** 2)
    return prime_vertical_radius * math.cos(phi) * math.pi / 180


def distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Straight-line meters between two lat/lon points (same local approximation as above)."""
    mid_lat = (lat1 + lat2) / 2
    north = (lat2 - lat1) * meters_per_deg_lat(mid_lat)
    east = (lon2 - lon1) * meters_per_deg_lon(mid_lat)
    return math.hypot(east, north)


def offset_latlon(lat: float, lon: float, east_m: float, north_m: float):
    """(lat, lon) shifted by (east_m, north_m) meters."""
    dlat = north_m / meters_per_deg_lat(lat)
    dlon = east_m / meters_per_deg_lon(lat)
    return lat + dlat, lon + dlon


def rectangle_corners_latlon(lat: float, lon: float, heading_deg: float,
                              length_m: float, width_m: float):
    """4 corners of a vehicle-footprint rectangle centered at (lat, lon),
    as [lat, lon] pairs, front-right/front-left/rear-left/rear-right order.

    heading_deg: compass heading, clockwise from north (0=N, 90=E) -- same
    convention as ICA/RSA's heading fields elsewhere in this repo, chosen
    deliberately so there's one heading convention across the whole app.
    """
    heading_rad = math.radians(heading_deg)
    hl = max(length_m, 0.1) / 2.0
    hw = max(width_m, 0.1) / 2.0
    sin_h = math.sin(heading_rad)
    cos_h = math.cos(heading_rad)

    corners = []
    for forward, left in ((hl, -hw), (hl, hw), (-hl, hw), (-hl, -hw)):
        east = forward * sin_h - left * cos_h
        north = forward * cos_h + left * sin_h
        c_lat, c_lon = offset_latlon(lat, lon, east, north)
        corners.append([round(c_lat, 7), round(c_lon, 7)])
    return corners
