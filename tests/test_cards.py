import asyncio
from datetime import datetime

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from bot import cards, webapi
from bot.storage import Storage
from tests.test_accounting import TOKEN, ZONES, init_data


def test_ean_and_format_detection():
    assert cards.ean_checksum_ok("4006381333931") and not cards.ean_checksum_ok("4006381333932")
    assert cards.ean_checksum_ok("96385074")
    assert cards.detect_format("4006381333931") == "EAN13"
    assert cards.detect_format("1234567812345678") == "CODE128"  # 16 цифр — номер карты, не EAN


def test_validate():
    c = cards.validate({"company": "gazpromneft", "number": "1234 5678 1234 5678", "barcode": "4006381333931"})
    assert c == {"company": "gazpromneft", "title": "", "number": "1234567812345678", "barcode": "4006381333931", "format": "EAN13"}
    # без штрих-кода — рисуем номер
    c = cards.validate({"company": "oriyo", "number": "ab-123"})
    assert c["barcode"] == "AB-123" and c["format"] == "CODE128"
    # EAN с неверной контрольной цифрой рисуем как Code 128
    assert cards.validate({"company": "oriyo", "barcode": "4006381333932", "format": "EAN13"})["format"] == "CODE128"
    for bad in [{"company": "nope", "number": "1"}, {"company": "oriyo"}, {"company": "other", "number": "1"},
                {"company": "oriyo", "number": "абв"}]:
        with pytest.raises(ValueError):
            cards.validate(bad)


def test_cards_api():
    async def run():
        st = Storage(":memory:")
        app = web.Application()
        webapi.setup(app, store=st, zones=ZONES, bot_token=TOKEN, now=lambda: datetime(2026, 12, 3, 12), station_list=[])
        async with TestClient(TestServer(app)) as c:
            h = {"X-Telegram-Init-Data": init_data(1)}
            assert (await c.get("/api/app/cards")).status == 401
            r = await c.post("/api/app/cards", json={"company": "gazpromneft", "number": "1234567812345678",
                                                    "barcode": "4006381333931"}, headers=h)
            body = await r.json()
            card = body["cards"][0]
            assert card["name"] == "Газпромнефть" and card["program"] == "Мо ҳамсафарем" and card["format"] == "EAN13"
            assert {x["key"] for x in body["companies"]} == {"gazpromneft", "oriyo", "other"}
            r = await c.post("/api/app/cards", json={"company": "other", "title": "Магазин", "number": "777"}, headers=h)
            assert [x["name"] for x in (await r.json())["cards"]] == ["Газпромнефть", "Магазин"]
            # чужой пользователь не видит и не удаляет
            h2 = {"X-Telegram-Init-Data": init_data(2)}
            assert (await (await c.get("/api/app/cards", headers=h2)).json())["cards"] == []
            assert (await c.delete(f"/api/app/cards/{card['id']}", headers=h2)).status == 404
            r = await c.delete(f"/api/app/cards/{card['id']}", headers=h)
            assert [x["name"] for x in (await r.json())["cards"]] == ["Магазин"]
            assert (await c.post("/api/app/cards", json={"company": "oriyo"}, headers=h)).status == 400

    asyncio.run(run())
