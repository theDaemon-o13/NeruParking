"""Скачивает список АЗС и сохраняет в data/stations.json.

Источник — сайт сети «Ориё» (oriyo.tj): список станций встроен в страницу
(название, адрес, часы, координаты, виды топлива, услуги). Цен там нет —
цены в боте присылают сами пользователи при записи заправки.

«Газпром нефть Таджикистан» открытого списка с координатами не даёт
(сайт gpnbonus.ru недоступен из облака) — добавим, когда будет источник.

    python scripts/update_stations.py
"""
from __future__ import annotations

import json
import sys
import urllib.request
from pathlib import Path

URL = "https://oriyo.tj/"
OUT = Path(__file__).resolve().parent.parent / "data" / "stations.json"
FUELS = {"ai92": "АИ-92", "ai95": "АИ-95", "z100": "Z-100", "dt": "ДТ", "propan": "Пропан"}
SERVICES = {"carWash": "мойка", "miniMarket": "магазин", "toilet": "туалет", "electricCharge": "электрозарядка"}


def extract_stations(page: str) -> list[dict]:
    """Next.js кладёт данные в self.__next_f.push(...) с экранированными кавычками."""
    text = page.replace('\\"', '"')
    start = text.find('"stations":[')
    if start < 0:
        raise ValueError("на странице не найден список станций")
    arr, depth = text[start + len('"stations":'):], 0
    for i, ch in enumerate(arr):
        depth += ch == "["
        depth -= ch == "]"
        if depth == 0:
            return json.loads(arr[: i + 1].replace('\\\\"', '\\"'))
    raise ValueError("список станций обрезан")


def normalize(raw: dict) -> dict:
    return {
        "id": f"oriyo-{raw['id']}",
        "brand": "Ориё",
        "name": raw["name"].strip(),
        "address": (raw.get("address") or "").strip(),
        "region": raw.get("region") or "",
        "hours": raw.get("workingHours") or "",
        "lat": float(raw["latitude"]),
        "lon": float(raw["longitude"]),
        "fuels": [name for key, name in FUELS.items() if raw.get(key)],
        "services": [name for key, name in SERVICES.items() if raw.get(key)],
    }


def main() -> int:
    req = urllib.request.Request(URL, headers={"User-Agent": "Mozilla/5.0 (compatible; bortjournal-bot/1.0)"})
    with urllib.request.urlopen(req, timeout=30) as r:
        stations = [normalize(s) for s in extract_stations(r.read().decode("utf-8"))
                    if s.get("latitude") and s.get("longitude")]
    if not stations:
        print("Станции не найдены, файл не изменён", file=sys.stderr)
        return 1
    OUT.write_text(json.dumps({"stations": stations}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"Сохранено АЗС: {len(stations)} -> {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
