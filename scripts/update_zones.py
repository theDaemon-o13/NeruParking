"""Скачивает парковочные зоны neru.tj и сохраняет их в data/zones.geojson.

Источник — тот же API, из которого карта https://neru.tj/zones-parking
берёт зоны. Это внутренний API сайта: формат могут поменять без
предупреждения, поэтому бот работает с локальной копией, а этот скрипт
запускается вручную или по расписанию (например, раз в неделю).

    python scripts/update_zones.py
"""
from __future__ import annotations

import json
import re
import sys
import urllib.request
from pathlib import Path

API_URL = "https://api.parking.dc.tj/api/v1/getMarkerParking"
OUT = Path(__file__).resolve().parent.parent / "data" / "zones.geojson"


def parse_schedule(text: str) -> tuple[int, int]:
    """'07:00 - 22:00', '07.00 до 22.00', '7:00 то 22:00' -> (420, 1320) минут от полуночи."""
    times = re.findall(r"(\d{1,2})[:.](\d{2})", text or "")
    if len(times) != 2:
        return 7 * 60, 22 * 60  # значение, общее для всех зон на момент написания
    (h1, m1), (h2, m2) = times
    return int(h1) * 60 + int(m1), int(h2) * 60 + int(m2)


def to_feature(p: dict) -> dict | None:
    try:
        a = [float(p["polygon2"]), float(p["polygon1"])]  # [lon, lat]
        b = [float(p["polygon4"]), float(p["polygon3"])]
    except (KeyError, TypeError, ValueError):
        return None
    opens, closes = parse_schedule(p.get("work_schedule", ""))
    return {
        "type": "Feature",
        "properties": {
            "id": str(p["id"]),
            "number": p.get("name", ""),
            "name": f"№{p.get('name', '')} — {p.get('address', '')}".strip(),
            "address": p.get("address", ""),
            "district": p.get("zone_name", ""),
            "city": p.get("city", ""),
            "price_per_hour": int(float(p.get("tarif") or 3)),
            "opens_min": opens,
            "closes_min": closes,
            "places": int(p.get("all_place") or 0),
            "places_disabled": int(p.get("invalid") or 0),
        },
        "geometry": {"type": "LineString", "coordinates": [a, b]},
    }


def main() -> int:
    req = urllib.request.Request(API_URL, headers={"User-Agent": "parking-bot/1.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        data = json.load(r)
    parks = data.get("parks")
    if not isinstance(parks, list) or not parks:
        print("Неожиданный ответ API, файл не изменён", file=sys.stderr)
        return 1
    features = [f for f in map(to_feature, parks) if f]
    OUT.write_text(
        json.dumps({"type": "FeatureCollection", "features": features}, ensure_ascii=False, indent=1),
        encoding="utf-8",
    )
    print(f"Сохранено зон: {len(features)} из {len(parks)} -> {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
