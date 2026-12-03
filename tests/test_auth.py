import asyncio
from datetime import datetime
from urllib.parse import parse_qs, urlparse

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

import bot.app as A
from bot import auth, webapi
from bot.storage import Storage
from tests.test_accounting import TOKEN, ZONES


def test_app_token_roundtrip_and_expiry():
    t = auth.make_app_token(TOKEN, 42, now=1000)
    assert auth.read_app_token(TOKEN, t, now=2000) == 42
    assert auth.read_app_token("999:OTHER", t, now=2000) is None          # чужая подпись
    assert auth.read_app_token(TOKEN, t, now=1000 + auth.APP_TOKEN_TTL + 1) is None  # истёк
    assert auth.read_app_token(TOKEN, "garbage") is None and auth.read_app_token(TOKEN, "") is None


def test_api_accepts_app_token_from_keyboard_link():
    async def run():
        app = web.Application()
        webapi.setup(app, store=Storage(":memory:"), zones=ZONES, bot_token=TOKEN, now=lambda: datetime(2026, 12, 3, 12),
                     station_list=[])
        async with TestClient(TestServer(app)) as c:
            assert (await c.get("/api/app/report")).status == 401
            r = await c.get("/api/app/report", headers={"X-App-Token": auth.make_app_token(TOKEN, 7)})
            assert r.status == 200 and (await r.json())["ok"]
            r = await c.get("/api/app/report", headers={"X-App-Token": auth.make_app_token("1:FAKE", 7)})
            assert r.status == 401

    asyncio.run(run())


def test_keyboard_web_app_buttons_carry_token(monkeypatch):
    monkeypatch.setattr(A, "WEBAPP_URL", "https://x.example/webapp/")
    monkeypatch.setattr(A, "BOT_TOKEN", TOKEN)
    kb = A.main_keyboard(42)
    urls = [b.web_app.url for row in kb.keyboard for b in row if b.web_app]
    assert len(urls) == 2
    for u in urls:
        assert auth.read_app_token(TOKEN, parse_qs(urlparse(u).query)["t"][0]) == 42
    assert "screen=fuel" in urls[0]
