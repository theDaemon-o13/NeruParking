"""Зоны платной парковки из GeoJSON и проверка «точка в зоне»."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from .tariff import Spot, distance_m

DEFAULT_PATH = Path(__file__).resolve().parent.parent / "data" / "zones.geojson"
# Улицы на карте — это линии; машина стоит у обочины, плюс погрешность GPS.
LINE_BUFFER_M = 25


@dataclass
class Zone:
    id: str
    name: str
    kind: str  # "polygon" | "line"
    coords: list  # [[lon, lat], ...] (для полигона — внешнее кольцо)


def load_zones(path: Path = DEFAULT_PATH) -> list[Zone]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    zones = []
    for f in data["features"]:
        g, p = f["geometry"], f.get("properties", {})
        zid, name = str(p.get("id", "")), p.get("name", "")
        if g["type"] == "Polygon":
            zones.append(Zone(zid, name, "polygon", g["coordinates"][0]))
        elif g["type"] == "LineString":
            zones.append(Zone(zid, name, "line", g["coordinates"]))
    return zones


def _in_polygon(lon: float, lat: float, ring: list) -> bool:
    inside = False
    j = len(ring) - 1
    for i in range(len(ring)):
        xi, yi = ring[i]
        xj, yj = ring[j]
        if (yi > lat) != (yj > lat) and lon < (xj - xi) * (lat - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


def _dist_to_segment_m(p: Spot, a: Spot, b: Spot) -> float:
    # Локальная плоская проекция — достаточно на масштабе улицы.
    import math

    k = math.cos(math.radians(p.lat))
    ax, ay = a.lon * k, a.lat
    bx, by = b.lon * k, b.lat
    px, py = p.lon * k, p.lat
    dx, dy = bx - ax, by - ay
    t = 0.0 if dx == dy == 0 else max(0, min(1, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)))
    proj = Spot(ay + t * dy, (ax + t * dx) / k)
    return distance_m(p, proj)


def find_zone(spot: Spot, zones: list[Zone], accuracy_m: float = 0) -> Zone | None:
    for z in zones:
        if z.kind == "polygon" and _in_polygon(spot.lon, spot.lat, z.coords):
            return z
        if z.kind == "line":
            limit = LINE_BUFFER_M + min(accuracy_m, 50)
            for (lon1, lat1), (lon2, lat2) in zip(z.coords, z.coords[1:]):
                if _dist_to_segment_m(spot, Spot(lat1, lon1), Spot(lat2, lon2)) <= limit:
                    return z
    return None
