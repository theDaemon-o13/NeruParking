import asyncio
import os
import sqlite3
from datetime import datetime

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from bot import stations, webapi
from bot.storage import Storage
from tests.test_accounting import TOKEN, ZONES, init_data

NOW = datetime(2026, 12, 3, 12)
ST = [{"id": "oriyo-1", "brand": "Ориё", "name": "НФС №02", "address": "ул. 1", "region": "Душанбе", "hours": "Круглосуточно",
       "lat": 38.55, "lon": 68.73, "fuels": ["АИ-92", "АИ-95"], "services": ["мойка"]}]
RAW_CHARGER = {"id": "10006", "TariffValue": 1.56, "connector_capacity": "120W", "address": "ул. Гиссарская 75",
               "marker1": "38.59", "marker2": "68.73", "work_schedule": "от 08:00 до 22:00",
               "connectors_info": [{"status": "Available"}, {"status": "Charging"}]}


def test_extract_oriyo_page():
    import importlib.util, pathlib
    spec = importlib.util.spec_from_file_location("us", pathlib.Path("scripts/update_stations.py"))
    us = importlib.util.module_from_spec(spec); spec.loader.exec_module(us)
    page = 'x self.__next_f.push([1,"3:{\\"stations\\":[{\\"id\\":1,\\"name\\":\\"НФС\\",\\"latitude\\":38.5,\\"longitude\\":68.7,' \
           '\\"ai92\\":true,\\"dt\\":true,\\"z100\\":false,\\"toilet\\":true}]}"])'
    s = us.normalize(us.extract_stations(page)[0])
    assert s["id"] == "oriyo-1" and s["fuels"] == ["АИ-92", "ДТ"] and s["services"] == ["туалет"]


def test_charger_normalize():
    c = stations.normalize_charger(RAW_CHARGER)
    assert c["power_kw"] == 120 and c["free"] == 1 and c["connectors"] == ["free", "busy"]
    assert stations.normalize_charger({"marker1": None}) is None


def test_prices_latest_per_station():
    st = Storage(":memory:")
    st.add_fuel(1, datetime(2026, 12, 1, 9), 30, 14.5, 435, "АИ-92", True, 1000, "x", "oriyo-1")
    st.add_fuel(2, datetime(2026, 12, 2, 9), 20, 14.67, 293.4, "АИ-92", True, 2000, "x", "oriyo-1")
    st.add_fuel(2, datetime(2026, 10, 1, 9), 20, 12.0, 240, "АИ-95", True, 1500, "x", "oriyo-1")  # старше 30 дней
    m = stations.map_stations(st, ST, NOW)
    p = m["stations"][0]["prices"]
    assert p == {"АИ-92": {"price": 14.67, "day": "2026-12-02", "reports": 2}}
    assert m["city_prices"] == {"АИ-92": 14.59}


def test_fuel_log_migration(tmp_path):
    db = tmp_path / "old.db"
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE fuel_logs (id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER NOT NULL, ts TEXT NOT NULL,"
              " odometer INTEGER, liters REAL NOT NULL, price REAL NOT NULL, total REAL NOT NULL, fuel TEXT NOT NULL,"
              " full INTEGER NOT NULL, station TEXT NOT NULL DEFAULT '')")
    c.execute("INSERT INTO fuel_logs (chat_id, ts, liters, price, total, fuel, full) VALUES (1,'2026-12-01T09:00:00',30,14.5,435,'АИ-92',1)")
    c.commit(); c.close()
    st = Storage(str(db))
    assert st.fuel_logs(1)[0]["station_id"] == ""


def test_map_api_and_station_fuel():
    async def run():
        st = Storage(":memory:")
        calls = []

        async def fake_fetch():
            calls.append(1)
            return [RAW_CHARGER]

        app = web.Application()
        webapi.setup(app, store=st, zones=ZONES, bot_token=TOKEN, now=lambda: NOW, station_list=ST,
                     chargers=stations.ChargerCache(fake_fetch))
        async with TestClient(TestServer(app)) as c:
            h = {"X-Telegram-Init-Data": init_data(1)}
            r = await c.post("/api/app/fuel", json={"liters": 30, "price": 14.6, "station_id": "oriyo-1", "fuel": "АИ-92"}, headers=h)
            assert (await r.json())["car"]["fuel_logs"][0]["station"] == "Ориё · НФС №02"
            r = await c.post("/api/app/fuel", json={"liters": 30, "price": 14.6, "station_id": "nope"}, headers=h)
            assert r.status == 400
            body = await (await c.get("/api/map/stations")).json()
            assert body["stations"][0]["prices"]["АИ-92"]["price"] == 14.6
            body = await (await c.get("/api/map/chargers")).json()
            await c.get("/api/map/chargers")
            assert body["chargers"][0]["free"] == 1 and calls == [1]  # второй запрос — из кеша

    asyncio.run(run())


def test_nearest_station():
    assert stations.nearest_station(38.5502, 68.7302, ST)["id"] == "oriyo-1"  # ~30 м
    assert stations.nearest_station(38.56, 68.73, ST) is None                  # ~1 км


def test_park_near_station_asks_refuel(monkeypatch):
    import bot.app as A
    from tests.test_bot_messages import FakeBot
    monkeypatch.setattr(A, "store", Storage(":memory:"))
    monkeypatch.setattr(A, "fuel_stations", ST)
    monkeypatch.setattr(A, "WEBAPP_URL", "https://x.example/webapp/")
    sent = []

    class Bot(FakeBot):
        async def send_message(self, chat_id, text, **kw):
            sent.append((text, kw.get("reply_markup")))

    asyncio.run(A.handle_park(Bot(), 9, 38.5502, 68.7302, 10, NOW))
    assert len(sent) == 1 and "Заправляетесь?" in sent[0][0]  # вне платной зоны — только вопрос
    url = sent[0][1].inline_keyboard[0][0].web_app.url
    assert "screen=fuel" in url and "station=oriyo-1" in url and "t=" in url


def test_gazprom_normalize():
    import importlib.util, pathlib
    spec = importlib.util.spec_from_file_location("us2", pathlib.Path("scripts/update_stations.py"))
    us = importlib.util.module_from_spec(spec); spec.loader.exec_module(us)
    raw = {"id": 1, "title": "Саидали Вализода 1,1", "pnpo": "1", "latitude": "38.55119", "longitude": "68.87453", "district": 1,
           "oils": [{"title": "СУГ", "sort": 2}, {"title": "G92", "sort": 1}, {"title": "АИ95", "sort": 6}],
           "services": [{"title": "WI-FI", "active": False}, {"title": "Наличие заправщиков", "active": True}]}
    s = us.normalize_gpn(raw, {1: "Душанбе"})
    assert s["id"] == "gpn-1" and s["fuels"] == ["G-92", "Пропан", "АИ-95"] and s["services"] == ["Наличие заправщиков"]
    assert s["region"] == "Душанбе" and us.normalize_gpn({"id": 2, "latitude": "x"}, {}) is None


def test_station_file_has_both_chains():
    all_st = stations.load_stations()
    brands = {s["brand"] for s in all_st}
    assert {"Ориё", "Газпромнефть"} <= brands and len({s["id"] for s in all_st}) == len(all_st)
