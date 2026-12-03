"""Скачивает списки АЗС и сохраняет в data/stations.json.

Источники (цен ни у кого нет — цены присылают пользователи бота):
- «Ориё» (oriyo.tj): список станций встроен в страницу.
- «Газпромнефть-Таджикистан» (gpnbonus.tj): публичное API карты АЗС
  /api/public/station/ru и /api/public/district/ru.

Сайт Газпрома не отвечает на запросы из некоторых облаков. Если источник
недоступен, его станции из прежнего stations.json сохраняются. Можно
передать заранее скачанный JSON станций Газпрома в формате бота:

    python scripts/update_stations.py
    python scripts/update_stations.py --gpn-file gpn_stations.json
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.request
from pathlib import Path

URL = "https://oriyo.tj/"
GPN_API = "https://gpnbonus.tj/api/public"
GPN_FUELS = {"АИ92": "АИ-92", "G92": "G-92", "ЭКО-93": "ЭКО-93", "АИ95": "АИ-95", "G95": "G-95", "АИ98": "АИ-98",
             "ДТ": "ДТ", "СУГ": "Пропан"}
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


def _get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; bortjournal-bot/1.0)"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read()


def fetch_oriyo() -> list[dict]:
    return [normalize(s) for s in extract_stations(_get(URL).decode("utf-8")) if s.get("latitude") and s.get("longitude")]


def normalize_gpn(raw: dict, districts: dict) -> dict | None:
    try:
        lat, lon = float(raw["latitude"]), float(raw["longitude"])
    except (KeyError, TypeError, ValueError):
        return None
    oils = sorted(raw.get("oils") or [], key=lambda o: o.get("sort") or 0)
    return {
        "id": f"gpn-{raw['id']}",
        "brand": "Газпромнефть",
        "name": f"АЗС №{raw.get('pnpo') or raw['id']}",
        "address": (raw.get("title") or "").strip(),
        "region": districts.get(raw.get("district"), ""),
        "hours": "",
        "lat": lat, "lon": lon,
        "fuels": [GPN_FUELS.get(o["title"], o["title"]) for o in oils],
        "services": [x["title"] for x in (raw.get("services") or []) if x.get("active")],
    }


def fetch_gpn() -> list[dict]:
    districts = {d["id"]: d.get("title", "") for d in json.loads(_get(f"{GPN_API}/district/ru")).get("content", [])}
    raw = json.loads(_get(f"{GPN_API}/station/ru"))["content"]
    return [s for s in (normalize_gpn(r, districts) for r in raw) if s]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--gpn-file", help="JSON станций Газпрома в формате бота (если сайт недоступен)")
    args = ap.parse_args()
    old = json.loads(OUT.read_text(encoding="utf-8"))["stations"] if OUT.exists() else []
    keep = lambda prefix: [s for s in old if s["id"].startswith(prefix)]

    result = []
    for name, prefix, fetch in (("Ориё", "oriyo-", fetch_oriyo), ("Газпромнефть", "gpn-", fetch_gpn)):
        try:
            if prefix == "gpn-" and args.gpn_file:
                got = json.loads(Path(args.gpn_file).read_text(encoding="utf-8"))
            else:
                got = fetch()
            if not got:
                raise ValueError("пустой список")
            print(f"{name}: {len(got)} АЗС")
        except Exception as e:  # noqa: BLE001
            got = keep(prefix)
            print(f"{name}: источник недоступен ({e}) — оставляю прежние {len(got)} АЗС", file=sys.stderr)
        result += got
    if not result:
        print("Станции не найдены, файл не изменён", file=sys.stderr)
        return 1
    OUT.write_text(json.dumps({"stations": result}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"Сохранено АЗС: {len(result)} -> {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
