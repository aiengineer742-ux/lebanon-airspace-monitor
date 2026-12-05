"""Pure geometry helpers. No I/O, no globals mutated, easy to unit-check.

Coordinate convention: WGS84, longitude first (GeoJSON order), degrees.
Distances are metres, computed with a local equirectangular approximation
anchored at the polygon centroid. Over a ~500 km box that is accurate to
well under 1%, which is far below the position noise of ADS-B.
"""
from __future__ import annotations

import math
from typing import Iterable, Sequence

Point = tuple[float, float]  # (lon, lat)

EARTH_R = 6371008.8


def _ring(geometry: dict) -> list[Point]:
    """Return the outer ring of a Polygon/MultiPolygon as a list of (lon, lat)."""
    gtype = geometry.get("type")
    coords = geometry.get("coordinates")
    if gtype == "Polygon":
        return [(float(p[0]), float(p[1])) for p in coords[0]]
    if gtype == "MultiPolygon":
        # Largest ring by vertex count is the mainland; islands are ignored on purpose.
        best = max(coords, key=lambda poly: len(poly[0]))
        return [(float(p[0]), float(p[1])) for p in best[0]]
    raise ValueError(f"unsupported geometry type: {gtype}")


def outer_ring(feature_collection: dict) -> list[Point]:
    return _ring(feature_collection["features"][0]["geometry"])


def centroid(ring: Sequence[Point]) -> Point:
    lon = sum(p[0] for p in ring) / len(ring)
    lat = sum(p[1] for p in ring) / len(ring)
    return (lon, lat)


def point_in_polygon(lon: float, lat: float, ring: Sequence[Point]) -> bool:
    """Ray casting. Boundary points are not guaranteed either way; callers
    treat 'inside' as a soft classification, not a legal determination."""
    inside = False
    n = len(ring)
    j = n - 1
    for i in range(n):
        xi, yi = ring[i]
        xj, yj = ring[j]
        if ((yi > lat) != (yj > lat)) and (
            lon < (xj - xi) * (lat - yi) / (yj - yi) + xi
        ):
            inside = not inside
        j = i
    return inside


def _to_local(lon: float, lat: float, anchor: Point) -> tuple[float, float]:
    """Metres east/north of the anchor."""
    ax, ay = anchor
    x = math.radians(lon - ax) * EARTH_R * math.cos(math.radians(ay))
    y = math.radians(lat - ay) * EARTH_R
    return x, y


def _segment_distance(px: float, py: float, ax: float, ay: float,
                      bx: float, by: float) -> float:
    dx, dy = bx - ax, by - ay
    if dx == 0.0 and dy == 0.0:
        return math.hypot(px - ax, py - ay)
    t = ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)
    t = max(0.0, min(1.0, t))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def distance_to_border_m(lon: float, lat: float, ring: Sequence[Point]) -> float:
    anchor = centroid(ring)
    px, py = _to_local(lon, lat, anchor)
    pts = [_to_local(x, y, anchor) for x, y in ring]
    best = math.inf
    n = len(pts)
    for i in range(n):
        ax, ay = pts[i]
        bx, by = pts[(i + 1) % n]
        d = _segment_distance(px, py, ax, ay, bx, by)
        if d < best:
            best = d
    return best


def bearing_deg(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Initial great-circle bearing from point 1 to point 2, degrees 0..360."""
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.degrees(math.atan2(y, x)) + 360.0) % 360.0


def nearest_border_point(lon: float, lat: float,
                         ring: Sequence[Point]) -> Point:
    anchor = centroid(ring)
    px, py = _to_local(lon, lat, anchor)
    best = math.inf
    best_pt = ring[0]
    for p in ring:
        x, y = _to_local(p[0], p[1], anchor)
        d = math.hypot(px - x, py - y)
        if d < best:
            best = d
            best_pt = p
    return best_pt


def angle_diff(a: float, b: float) -> float:
    """Smallest absolute difference between two bearings, 0..180."""
    d = abs((a - b) % 360.0)
    return min(d, 360.0 - d)


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_R * math.asin(min(1.0, math.sqrt(a)))


def destination(lat: float, lon: float, bearing: float,
                distance_m: float) -> tuple[float, float]:
    """Point reached from (lat, lon) along `bearing` degrees for `distance_m`.
    Returns (lat, lon). Great-circle, so it stays correct over hundreds of km."""
    d = distance_m / EARTH_R
    b = math.radians(bearing)
    p1 = math.radians(lat)
    l1 = math.radians(lon)
    p2 = math.asin(math.sin(p1) * math.cos(d) +
                   math.cos(p1) * math.sin(d) * math.cos(b))
    l2 = l1 + math.atan2(math.sin(b) * math.sin(d) * math.cos(p1),
                         math.cos(d) - math.sin(p1) * math.sin(p2))
    lon_out = (math.degrees(l2) + 540.0) % 360.0 - 180.0
    return (math.degrees(p2), lon_out)
