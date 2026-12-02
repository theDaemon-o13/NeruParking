from aiohttp.test_utils import TestClient, TestServer

from bot.app import make_web_app


async def _get(path):
    async with TestClient(TestServer(make_web_app(bot=None))) as c:
        r = await c.get(path, allow_redirects=False)
        return r.status, await r.read()


def test_webapp_and_zones_served():
    import asyncio

    status, body = asyncio.run(_get("/webapp/"))
    assert status == 200 and b"Telegram.WebApp" in body
    status, body = asyncio.run(_get("/data/zones.geojson"))
    assert status == 200 and b"FeatureCollection" in body
    status, _ = asyncio.run(_get("/webapp"))
    assert status == 302
    status, _ = asyncio.run(_get("/health"))
    assert status == 200
