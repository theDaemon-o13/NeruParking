import asyncio
from datetime import datetime

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

import bot.app as A
from bot import vehicle, webapi
from bot.storage import Storage
from tests.test_accounting import TOKEN, ZONES, init_data
from tests.test_bot_messages import FakeBot
from tests.test_stations import ST

NOW = datetime(2026, 12, 4, 12)
FAR = (38.70, 68.60)  # вне платных зон


def _setup(monkeypatch, **settings):
    st = Storage(":memory:")
    st.save_car_settings(5, **settings)
    monkeypatch.setattr(A, "store", st)
    monkeypatch.setattr(A, "fuel_stations", ST)
    monkeypatch.setattr(A, "WEBAPP_URL", "https://x.example/webapp/")
    return st, FakeBot()


def test_free_parking_quiet_only_for_automation(monkeypatch):
    st, b = _setup(monkeypatch, notify_free=0)
    asyncio.run(A.handle_park(b, 5, *FAR, 10, NOW, auto=True))
    asyncio.run(A.handle_leave(b, 5, NOW, auto=True))
    assert b.sent == []                                   # автоматизация — тихо
    asyncio.run(A.handle_park(b, 5, *FAR, 10, NOW))       # нажали кнопку сами — ответ есть
    assert "вне платных зон" in b.sent[-1]
    st.save_car_settings(5, notify_free=1)
    asyncio.run(A.handle_leave(b, 5, NOW, auto=True))
    assert b.sent[-1].startswith("Неоплаченных парковок нет")


def test_zero_cost_session_quiet(monkeypatch):
    st, b = _setup(monkeypatch, notify_free=0)
    z = A.zones[0]
    st.start_session(5, datetime(2026, 12, 4, 11, 55), 38.5, 68.7, z.id, z.name, True, NOW.date())
    asyncio.run(A.handle_leave(b, 5, NOW, auto=True))     # 5 минут — бесплатно
    assert b.sent == [] and st.open_session(5) is None   # стоянка всё равно закрыта


def test_ev_no_refuel_question_and_no_oil(monkeypatch):
    st, b = _setup(monkeypatch, vehicle_type="ev")
    asyncio.run(A.handle_park(b, 5, 38.5502, 68.7302, 10, NOW))   # рядом с АЗС
    assert not any("Заправляетесь" in t for t in b.sent)
    st.token_for(5)
    st.add_oil(5, datetime(2025, 1, 1), "change", 1000)
    n = len(b.sent)
    asyncio.run(A.oil_reminders(b, NOW))
    assert len(b.sent) == n
    labels = [btn.text for row in A.main_keyboard(5).keyboard for btn in row]
    assert "Зарядился" in labels and "Заправился" not in labels


def test_car_report_ev_units_and_separate_logs():
    st = Storage(":memory:")
    st.add_fuel(1, datetime(2026, 12, 1, 9), 40, 14.5, 580, "АИ-92", True, 1000)
    st.add_fuel(1, datetime(2026, 12, 2, 9), 30, 1.56, 46.8, vehicle.ELECTRIC, True, 2000)
    st.add_fuel(1, datetime(2026, 12, 3, 9), 15, 1.56, 23.4, vehicle.ELECTRIC, True, 2100)
    st.save_car_settings(1, vehicle_type="ev")
    r = vehicle.car_report(st, 1, NOW)
    assert r["is_ev"] and r["unit"] == "кВт·ч" and r["fuel_types"] == [vehicle.ELECTRIC]
    assert r["consumption"]["avg_l_per_100"] == 15.0 and r["last_price"] == 1.56
    assert all(f["fuel"] == vehicle.ELECTRIC for f in r["fuel_logs"])
    st.save_car_settings(1, vehicle_type="ice")
    assert all(f["fuel"] != vehicle.ELECTRIC for f in vehicle.car_report(st, 1, NOW)["fuel_logs"])


def test_settings_api():
    async def run():
        st = Storage(":memory:")
        app = web.Application()
        webapi.setup(app, store=st, zones=ZONES, bot_token=TOKEN, now=lambda: NOW, station_list=[])
        async with TestClient(TestServer(app)) as c:
            h = {"X-Telegram-Init-Data": init_data(1)}
            r = await c.post("/api/app/car/settings", json={"vehicle_type": "ev", "notify_free": False}, headers=h)
            car = (await r.json())["car"]
            assert car["is_ev"] and car["settings"]["notify_free"] is False
            assert (await c.post("/api/app/car/settings", json={"vehicle_type": "truck"}, headers=h)).status == 400
            r = await c.post("/api/app/fuel", json={"liters": 30, "price": 1.56, "fuel": "АИ-92"}, headers=h)
            assert (await r.json())["car"]["fuel_logs"][0]["fuel"] == vehicle.ELECTRIC   # у EV всегда электричество

    asyncio.run(run())
