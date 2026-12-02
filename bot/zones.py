"""Зоны платной парковки из GeoJSON и проверка «точка в зоне».

data/zones.geojson создаётся скриптом scripts/update_zones.py из данных neru.tj.
У neru.tj каждая зона — отрезок улицы из двух точек (LineString).
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path

from .tariff import DEFAULT_RATE, Rate, Spot, distance_m

DEFAULT_PATH = Path(__file__).resolve().parent.parent / "data" / "zones.geojson"
# Машина стоит у обочины, плюс погрешность GPS.
LINE_BUFFER_M = 25


@dataclass
class Zone:
    id: str
    name: str
    kind: str  # "polygon" | "line"
    coords: list  # [[lon, lat], ...] (для полигона — внешнее кольцо)
    number: str = ""
    district: str = ""
    rate: Rate = field(default_factory=lambda: DEFAULT_RATE)


def load_zones(path: Path = DEFAULT_PATH) -> list[Zone]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    zones = []
    for f in data["features"]:
        g, p = f["geometry"], f.get("properties", {})
        rate = Rate(
            int(p.get("price_per_hour", DEFAULT_RATE.price_per_hour)),
            int(p.get("opens_min", DEFAULT_RATE.opens_min)),
            int(p.get("closes_min", DEFAULT_RATE.closes_min)),
        )
        common = dict(number=str(p.get("number", "")), district=p.get("district", ""), rate=rate)
        zid, name = str(p.get("id", "")), p.get("name", "")
        if g["type"] == "Polygon":
            zones.append(Zone(zid, name, "polygon", g["coordinates"][0], **common))
        elif g["type"] == "LineString":
            zones.append(Zone(zid, name, "line", g["coordinates"], **common))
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
    k = math.cos(math.radians(p.lat))
    ax, ay = a.lon * k, a.lat
    bx, by = b.lon * k, b.lat
    px, py = p.lon * k, p.lat
    dx, dy = bx - ax, by - ay
    t = 0.0 if dx == dy == 0 else max(0, min(1, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)))
    proj = Spot(ay + t * dy, (ax + t * dx) / k)
    return distance_m(p, proj)


def zone_distance_m(spot: Spot, z: Zone) -> float:
    if z.kind == "polygon":
        return 0.0 if _in_polygon(spot.lon, spot.lat, z.coords) else math.inf
    return min(
        _dist_to_segment_m(spot, Spot(lat1, lon1), Spot(lat2, lon2))
        for (lon1, lat1), (lon2, lat2) in zip(z.coords, z.coords[1:])
    )


def find_zone(spot: Spot, zones: list[Zone], accuracy_m: float = 0) -> Zone | None:
    """Ближайшая зона в пределах буфера (зоны на соседних улицах могут пересекаться)."""
    limit = LINE_BUFFER_M + min(accuracy_m, 50)
    best, best_d = None, math.inf
    for z in zones:
        d = zone_distance_m(spot, z)
        if d <= limit and d < best_d:
            best, best_d = z, d
    return best


def find_zone_by_id(zone_id: str, zones: list[Zone]) -> Zone | None:
    return next((z for z in zones if z.id == zone_id), None)
