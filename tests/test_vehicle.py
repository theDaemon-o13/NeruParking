import asyncio
from datetime import date, datetime

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from bot import vehicle, webapi
from bot.storage import Storage
from tests.test_accounting import TOKEN, ZONES, init_data

NOW = datetime(2026, 12, 20, 12, 0)


def fill(st, day, odo, liters, price, full=True, fuel="АИ-92"):
    st.add_fuel(1, datetime(2026, 12, day, 9), liters, price, liters * price, fuel, full, odo)


def test_full_to_full_consumption():
    st = Storage(":memory:")
    fill(st, 1, 6000, 40, 14.5)           # первый полный бак — точка отсчёта
    fill(st, 5, 6200, 15, 14.5, full=False)  # долив
    fill(st, 9, 6480, 23, 14.67)          # полный: 15 + 23 = 38 л на 480 км
    c = vehicle.consumption(st.fuel_logs(1))
    assert c["segments"][0]["l_per_100"] == 7.9
    assert c["avg_l_per_100"] == 7.9 and c["km_measured"] == 480
    assert c["cost_per_km"] == round((15 * 14.5 + 23 * 14.67) / 480, 2)


def test_no_full_pair_no_consumption():
    st = Storage(":memory:")
    fill(st, 1, 6000, 40, 14.5, full=False)
    fill(st, 9, 6480, 23, 14.67, full=False)
    assert vehicle.consumption(st.fuel_logs(1))["avg_l_per_100"] is None


def test_oil_status_levels():
    st = Storage(":memory:")
    st.add_oil(1, datetime(2026, 6, 1), "change", 10_000, oil="5W-40")
    fill(st, 1, 17_600, 40, 14.5)
    s = vehicle.oil_status(st.oil_logs(1), st.fuel_logs(1), st.car_settings(1), date(2026, 12, 2))
    assert s["km_left"] == 400 and s["level"] == "soon"
    fill(st, 9, 18_100, 40, 14.5)
    s = vehicle.oil_status(st.oil_logs(1), st.fuel_logs(1), st.car_settings(1), date(2026, 12, 9))
    assert s["level"] == "due"
    # по времени: 12 месяцев прошло, даже если пробег маленький
    st2 = Storage(":memory:")
    st2.add_oil(1, datetime(2025, 12, 1), "change", 10_000)
    s = vehicle.oil_status(st2.oil_logs(1), [], st2.car_settings(1), date(2026, 12, 2))
    assert s["level"] == "due"


def test_oil_topup_per_1000():
    st = Storage(":memory:")
    st.add_oil(1, datetime(2026, 11, 1), "change", 10_000)
    st.add_oil(1, datetime(2026, 11, 20), "topup", 11_000, liters=0.5)
    s = vehicle.oil_status(st.oil_logs(1), [], st.car_settings(1), date(2026, 12, 1))
    assert s["topup_per_1000km"] == 0.5


def test_car_api():
    async def run():
        st = Storage(":memory:")
        app = web.Application()
        webapi.setup(app, store=st, zones=ZONES, bot_token=TOKEN, now=lambda: NOW)
        async with TestClient(TestServer(app)) as c:
            h = {"X-Telegram-Init-Data": init_data(1)}
            assert (await c.get("/api/app/car")).status == 401
            r = await c.post("/api/app/fuel", json={"liters": "40", "total": "586,8", "odometer": 6000, "full": True}, headers=h)
            car = (await r.json())["car"]
            assert car["fuel_logs"][0]["price"] == 14.67 and car["odometer"] == 6000
            r = await c.post("/api/app/fuel", json={"liters": 40}, headers=h)
            assert r.status == 400
            r = await c.post("/api/app/oil", json={"kind": "change", "odometer": 6000, "oil": "5W-40"}, headers=h)
            car = (await r.json())["car"]
            assert car["oil"]["known"] and car["oil"]["km_left"] == 8000
            fid = car["fuel_logs"][0]["id"]
            r = await c.delete(f"/api/app/fuel/{fid}", headers={"X-Telegram-Init-Data": init_data(2)})
            assert r.status == 404
            r = await c.delete(f"/api/app/fuel/{fid}", headers=h)
            assert (await r.json())["car"]["fuel_logs"] == []
            r = await c.post("/api/app/car/settings", json={"oil_interval_km": 7000}, headers=h)
            assert (await r.json())["car"]["oil"]["km_left"] == 7000

    asyncio.run(run())
