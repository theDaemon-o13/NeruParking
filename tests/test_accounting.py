import asyncio
import hashlib
import hmac
import json
import time
from datetime import date, datetime
from urllib.parse import urlencode

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from bot import accounting, tariff, webapi
from bot.storage import Storage
from bot.zones import load_zones

TOKEN = "123:TEST"
ZONES = load_zones()
ZONE = ZONES[0]
NOW = datetime(2026, 12, 2, 15, 0)


def init_data(user_id: int, token: str = TOKEN, auth_date: int | None = None) -> str:
    fields = {"auth_date": str(auth_date or int(time.time())), "user": json.dumps({"id": user_id, "first_name": "T"})}
    check = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    fields["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return urlencode(fields)


def make_store():
    st = Storage(":memory:")
    # закрытая стоянка 10:00–11:20 = 6 сомони (за 02.12)
    sid = st.start_session(1, datetime(2026, 12, 2, 10), 38.56, 68.79, ZONE.id, "Z", True, date(2026, 12, 2))
    c = tariff.session_cost(datetime(2026, 12, 2, 10), datetime(2026, 12, 2, 11, 20), True)
    st.close_session(sid, 1, datetime(2026, 12, 2, 11, 20), c.total, c.per_day)
    # идущая стоянка с 14:00 → к 15:00 = 3 сомони
    st.start_session(1, datetime(2026, 12, 2, 14), 38.56, 68.79, ZONE.id, "Z", True, date(2026, 12, 2))
    return st


def test_init_data_validation():
    assert webapi.validate_init_data(init_data(7), TOKEN)["id"] == 7
    assert webapi.validate_init_data(init_data(7, token="999:OTHER"), TOKEN) is None
    assert webapi.validate_init_data(init_data(7, auth_date=int(time.time()) - 3 * 86400), TOKEN) is None
    assert webapi.validate_init_data("user=%7B%22id%22%3A7%7D&hash=00", TOKEN) is None


def test_day_summary_charged_paid_due():
    st = make_store()
    d = accounting.day_summary(st, ZONES, 1, NOW.date(), NOW)
    assert (d["charged"], d["paid"], d["due"]) == (9, 0, 9)
    st.add_payment(1, NOW.date(), 6, NOW)
    d = accounting.day_summary(st, ZONES, 1, NOW.date(), NOW)
    assert (d["paid"], d["due"], d["overpaid"]) == (6, 3, 0)
    assert [s["running"] for s in d["sessions"]] == [False, True]
    a = accounting.active_session(st, ZONES, 1, NOW)
    assert a["start"] == "14:00" and a["cost"] == 3 and a["minutes"] == 60 and a["free_until"] is None


def test_overpay_does_not_cover_other_days():
    st = make_store()
    st.add_payment(1, date(2026, 12, 1), 20, NOW)  # переплата вчера
    w = accounting.week_report(st, ZONES, 1, NOW.date(), NOW)
    assert w["totals"]["charged"] == 9 and w["totals"]["paid"] == 20
    assert w["totals"]["due"] == 9  # долг за сегодня остаётся
    assert len(w["days"]) == 7 and w["days"][-1]["day"] == "2026-12-02"
    assert w["totals"]["sessions"] == 2


def _client(st):
    app = web.Application()
    webapi.setup(app, store=st, zones=ZONES, bot_token=TOKEN, now=lambda: NOW)
    return TestClient(TestServer(app))


def test_api_flow():
    async def run():
        st = make_store()
        async with _client(st) as c:
            r = await c.get("/api/app/report")
            assert r.status == 401
            h = {"X-Telegram-Init-Data": init_data(1)}
            r = await c.get("/api/app/report", headers=h)
            body = await r.json()
            assert body["today"]["due"] == 9
            r = await c.post("/api/app/payments", json={"amount": "9,00"}, headers=h)
            body = await r.json()
            assert body["today"]["due"] == 0 and body["today"]["paid"] == 9
            pid = body["today"]["payments"][0]["id"]
            # чужой пользователь не может удалить чужую оплату
            r = await c.delete(f"/api/app/payments/{pid}", headers={"X-Telegram-Init-Data": init_data(2)})
            assert r.status == 404
            r = await c.post("/api/app/payments", json={"amount": -5}, headers=h)
            assert r.status == 400
            r = await c.post("/api/app/payments", json={"amount": 3, "day": "2026-11-01"}, headers=h)
            assert r.status == 400
            r = await c.delete(f"/api/app/payments/{pid}", headers=h)
            assert (await r.json())["today"]["due"] == 9

    asyncio.run(run())
