"""Geodesic distance, bounding-box, WKT, and polygon ring geometry helpers."""

from __future__ import annotations

import math
import re
from collections.abc import Sequence

from shapely.geometry import MultiPolygon, Point, Polygon
from shapely.ops import nearest_points

EARTH_RADIUS_M = 6371008.8
METERS_PER_DEG_LAT = 111320.0


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Compute exact spherical Haversine distance in meters between two WGS84 points."""
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp * 0.5) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl * 0.5) ** 2
    return 2.0 * EARTH_RADIUS_M * math.asin(min(1.0, math.sqrt(a)))


def bbox_around(lat: float, lon: float, radius_m: float) -> tuple[float, float, float, float]:
    """Return `(south, west, north, east)` bounding box in degrees for `radius_m` around `(lat, lon)`."""
    if radius_m < 0:
        raise ValueError(f"radius_m must be non-negative, got {radius_m}")
    dlat = radius_m / METERS_PER_DEG_LAT
    cos_lat = max(1e-6, abs(math.cos(math.radians(lat))))
    dlon = radius_m / (METERS_PER_DEG_LAT * cos_lat)
    return (lat - dlat, lon - dlon, lat + dlat, lon + dlon)


def _point_on_segment(
    lat: float,
    lon: float,
    lat1: float,
    lon1: float,
    lat2: float,
    lon2: float,
    eps: float = 1e-11,
) -> bool:
    """Return True if `(lat, lon)` lies directly on segment `(lat1, lon1) -> (lat2, lon2)`."""
    if (
        lat < min(lat1, lat2) - eps
        or lat > max(lat1, lat2) + eps
        or lon < min(lon1, lon2) - eps
        or lon > max(lon1, lon2) + eps
    ):
        return False
    cross = (lon - lon1) * (lat2 - lat1) - (lat - lat1) * (lon2 - lon1)
    return abs(cross) <= eps


def point_in_ring(lat: float, lon: float, ring: Sequence[Sequence[float]]) -> bool:
    """
    Ray-casting point-in-polygon check for a ring of `[lat, lon]` coordinates.
    Points lying directly on a ring vertex or edge are treated as inside (`True`).
    """
    n = len(ring)
    if n < 3:
        return False

    inside = False
    j = n - 1
    for i in range(n):
        yi, xi = float(ring[i][0]), float(ring[i][1])
        yj, xj = float(ring[j][0]), float(ring[j][1])
        if _point_on_segment(lat, lon, yi, xi, yj, xj):
            return True
        if (yi > lat) != (yj > lat):
            denom = yj - yi
            x_intersect = (xj - xi) * (lat - yi) / (denom if abs(denom) > 1e-15 else 1e-15) + xi
            if lon < x_intersect:
                inside = not inside
        j = i
    return inside


def dist_to_rings_m(lat: float, lon: float, rings: Sequence[Sequence[Sequence[float]]]) -> float:
    """
    Minimum geodesic distance in meters from `(lat, lon)` to a multi-ring polygon
    represented as `[[[lat, lon], ...], ...]`. Returns `0.0` if inside or on boundary.
    """
    if not rings:
        return float("inf")

    for r in rings:
        if len(r) >= 3 and point_in_ring(lat, lon, r):
            return 0.0

    cos_lat = math.cos(math.radians(lat))
    best = float("inf")
    for r in rings:
        m = len(r)
        if m == 0:
            continue
        if m == 1:
            d = haversine_m(lat, lon, float(r[0][0]), float(r[0][1]))
            if d < best:
                best = d
            continue

        # Iterate all segments; include closing edge if ring is not explicitly closed
        is_closed = float(r[0][0]) == float(r[-1][0]) and float(r[0][1]) == float(r[-1][1])
        seg_count = (m - 1) if is_closed else m
        for i in range(seg_count):
            nxt = (i + 1) % m
            lat1, lon1 = float(r[i][0]), float(r[i][1])
            lat2, lon2 = float(r[nxt][0]), float(r[nxt][1])
            dx = (lon2 - lon1) * cos_lat
            dy = lat2 - lat1
            l2 = dx * dx + dy * dy
            if l2 <= 1e-18:
                t = 0.0
            else:
                t = max(0.0, min(1.0, (((lon - lon1) * cos_lat) * dx + (lat - lat1) * dy) / l2))
            d = haversine_m(lat, lon, lat1 + t * dy, lon1 + t * (lon2 - lon1))
            if d < best:
                best = d
    return best


def parse_linestring_coords(wkt_str: str) -> list[tuple[float, float]]:
    """Parse WKT `LINESTRING(lon lat, ...)` into `[(lat, lon), ...]`."""
    m = re.match(r"^LINESTRING\s*\((.+)\)$", (wkt_str or "").strip(), flags=re.I)
    if not m:
        return []
    pts: list[tuple[float, float]] = []
    for pair in m.group(1).split(","):
        parts = pair.strip().split()
        if len(parts) >= 2:
            pts.append((round(float(parts[1]), 7), round(float(parts[0]), 7)))
    return pts


def polygon_to_rings(geom: Polygon | MultiPolygon, decimals: int = 5) -> list[list[list[float]]]:
    """Convert Shapely `Polygon` or `MultiPolygon` exterior rings to `[[[lat, lon], ...], ...]`."""
    polys = [geom] if isinstance(geom, Polygon) else list(geom.geoms)
    rings: list[list[list[float]]] = []
    for poly in polys:
        if poly.is_empty:
            continue
        ring: list[list[float]] = []
        for lon, lat in poly.exterior.coords:
            pt = [round(float(lat), decimals), round(float(lon), decimals)]
            if not ring or ring[-1] != pt:
                ring.append(pt)
        if len(ring) >= 3 and ring[0] != ring[-1]:
            ring.append(ring[0])
        if len(ring) >= 4:
            rings.append(ring)
    return rings


def polygon_edge_distance_m(
    poly: Polygon | MultiPolygon,
    lat: float,
    lon: float,
) -> tuple[float, float, float]:
    """
    Return `(dist_m, nearest_lat, nearest_lon)` from `(lat, lon)` to Shapely polygon `poly`.
    `dist_m` is `0.0` if `(lat, lon)` is inside or on the boundary of `poly`.
    """
    pt = Point(lon, lat)
    if poly.contains(pt) or poly.touches(pt):
        return 0.0, lat, lon
    nearest_on_poly, _ = nearest_points(poly, pt)
    d = haversine_m(lat, lon, nearest_on_poly.y, nearest_on_poly.x)
    return d, nearest_on_poly.y, nearest_on_poly.x
