"""АЗС, цены на топливо от пользователей и электрозарядки для карты.

- АЗС: data/stations.json (scripts/update_stations.py, сеть «Ориё»).
- Цены: из заправок пользователей, привязанных к АЗС. Для каждой АЗС и вида
  топлива — последняя цена за 30 дней и когда её прислали. Наружу уходят
  только цены, без пользователей.
- Зарядки: живой API карты neru.tj (api.parking.dc.tj/getMarkerPower), кеш 60 с.
"""
from __future__ import annotations

import json
import statistics
import time
from datetime import datetime, timedelta
from pathlib import Path

import aiohttp

STATIONS_PATH = Path(__file__).resolve().parent.parent / "data" / "stations.json"
CHARGERS_URL = "https://api.parking.dc.tj/api/v1/getMarkerPower"
PRICE_DAYS = 30
CHARGERS_TTL = 60


def load_stations(path: Path = STATIONS_PATH) -> list[dict]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))["stations"]
    except FileNotFoundError:
        return []


NEAR_STATION_M = 80  # «вы на АЗС», если ближе (погрешность GPS + размер площадки)


def nearest_station(lat: float, lon: float, stations: list[dict], limit_m: float = NEAR_STATION_M) -> dict | None:
    from .tariff import Spot, distance_m

    best = min(stations, key=lambda s: distance_m(Spot(lat, lon), Spot(s["lat"], s["lon"])), default=None)
    if best and distance_m(Spot(lat, lon), Spot(best["lat"], best["lon"])) <= limit_m:
        return best
    return None


def find_station(station_id: str, stations: list[dict]) -> dict | None:
    return next((s for s in stations if s["id"] == station_id), None)


def prices_by_station(rows, at: datetime) -> dict:
    """{station_id: {fuel: {"price": x, "day": "YYYY-MM-DD", "reports": n}}} — последняя цена."""
    out: dict = {}
    for r in rows:  # отсортированы по времени: последняя перезапишет
        cur = out.setdefault(r["station_id"], {}).get(r["fuel"])
        out[r["station_id"]][r["fuel"]] = {
            "price": r["price"], "day": r["ts"][:10], "reports": (cur["reports"] if cur else 0) + 1,
        }
    return out


def city_prices(rows) -> dict:
    """Медиана последних цен по видам топлива — ориентир по городу."""
    by_fuel: dict = {}
    for r in rows:
        by_fuel.setdefault(r["fuel"], []).append(r["price"])
    return {f: round(statistics.median(v[-20:]), 2) for f, v in by_fuel.items()}


def map_stations(store, stations: list[dict], at: datetime) -> dict:
    rows = store.station_prices(at - timedelta(days=PRICE_DAYS))
    prices = prices_by_station(rows, at)
    return {
        "stations": [{**s, "prices": prices.get(s["id"], {})} for s in stations],
        "city_prices": city_prices(rows),
        "price_days": PRICE_DAYS,
    }


# ---------------------------------------------------------------- зарядки

STATUS = {"Available": "free", "Charging": "busy", "Start charging": "busy", "Preparing": "busy",
          "Finishing": "busy", "Reserved": "busy"}


def normalize_charger(raw: dict) -> dict | None:
    try:
        lat, lon = float(raw["marker1"]), float(raw["marker2"])
    except (KeyError, TypeError, ValueError):
        return None
    connectors = [STATUS.get(c.get("status"), "off") for c in (raw.get("connectors_info") or [])]
    power = str(raw.get("connector_capacity") or "").upper().replace("W", "").strip()
    return {
        "id": str(raw.get("id")),
        "address": (raw.get("address") or raw.get("name") or "").strip(),
        "lat": lat, "lon": lon,
        "hours": raw.get("work_schedule") or "",
        # В данных neru мощность записана как «120W»; по смыслу это кВт для быстрой зарядки.
        "power_kw": int(power) if power.isdigit() else None,
        "tariff": raw.get("TariffValue"),
        "connectors": connectors,
        "free": connectors.count("free"),
    }


class ChargerCache:
    def __init__(self, fetch=None):
        self._fetch = fetch or self._download
        self._data: list[dict] = []
        self._at = 0.0

    @staticmethod
    async def _download() -> list[dict]:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15), trust_env=True) as s:
            async with s.get(CHARGERS_URL) as r:
                return (await r.json(content_type=None)).get("powers", [])

    async def get(self) -> dict:
        if time.time() - self._at > CHARGERS_TTL:
            try:
                self._data = [c for c in map(normalize_charger, await self._fetch()) if c]
                self._at = time.time()
            except Exception:  # neru недоступен — отдаём последнее, что было
                if not self._data:
                    raise
        return {"chargers": self._data, "updated": int(self._at)}
