import asyncio
from datetime import date, datetime

import pytest

import bot.app as A
from bot import accounting, plates, tariff
from bot.storage import Storage
from tests.test_bot_messages import FakeBot


def test_normalize_plates():
    assert plates.normalize("0101 аа-01") == "0101AA01"  # кириллица → латиница
    assert plates.normalize(" 1234 tj 05 ") == "1234TJ05"
    assert plates.pretty("0101AA01") == "0101 AA 01"
    assert plates.is_standard("0101AA01") and not plates.is_standard("AB123")
    for bad in ["", "абв", "12", "!!!!!!"]:
        with pytest.raises(ValueError):
            plates.normalize(bad)


def _session(st, chat_id=5):
    z = A.zones[0]
    sid = st.start_session(chat_id, datetime(2026, 12, 2, 10), 38.5, 68.7, z.id, z.name, True, date(2026, 12, 2))
    c = tariff.session_cost(datetime(2026, 12, 2, 10), datetime(2026, 12, 2, 11, 20), True)
    st.close_session(sid, chat_id, datetime(2026, 12, 2, 11, 20), c.total, c.per_day)


def test_record_due_payment_once():
    st = Storage(":memory:")
    _session(st)
    now = datetime(2026, 12, 2, 15)
    assert accounting.record_due_payment(st, A.zones, 5, date(2026, 12, 2), now) == 6
    assert accounting.record_due_payment(st, A.zones, 5, date(2026, 12, 2), now) == 0  # повторно не записывает


def test_leave_message_has_pay_buttons(monkeypatch):
    st = Storage(":memory:")
    monkeypatch.setattr(A, "store", st)
    st.save_car_settings(5, plate="0101AA01")
    z = A.zones[0]
    st.start_session(5, datetime(2026, 12, 2, 10), 38.5, 68.7, z.id, z.name, True, date(2026, 12, 2))
    sent = []

    class Bot(FakeBot):
        async def send_message(self, chat_id, text, **kw):
            sent.append((text, kw.get("reply_markup")))

    asyncio.run(A.handle_leave(Bot(), 5, datetime(2026, 12, 2, 11, 20)))
    text, markup = sent[-1]
    assert "<code>0101AA01</code>" in text and "Оплатить 6 сомони" == markup.inline_keyboard[0][0].text
    buttons = [b for row in markup.inline_keyboard for b in row]
    assert buttons[0].url == accounting.PAY_URL and buttons[1].callback_data == "paid:2026-12-02"


# ---------------------------------------------------------------- оплата через Неру → DC
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from bot import neru_pay, webapi
from tests.test_accounting import TOKEN

NERU_REPLY = """<html><body>
<form id="redirectForm" action="https://neru-ecom.dc.tj/pay/form.php" enctype="multipart/form-data" method="POST" style="display: none;">
    <textarea name="Request">        <TKKPG><Request><Operation>Payment</Operation><Order><Merchant>1</Merchant>
    <Account>0101AA01</Account><Amount>600</Amount><AddParams><Sign>abc</Sign></AddParams></Order></Request></TKKPG>
    </textarea></form><script>document.getElementById("redirectForm").submit();</script></body></html>"""


def test_payable_amount_multiple_of_3():
    assert [neru_pay.payable_amount(x) for x in (0, 1, 3, 4.5, 6)] == [0, 3, 3, 6, 6]


def test_parse_neru_pages():
    page = '<form method="post" action="/pay"><input type="hidden" name="_csrf" value="c"><input type="hidden" name="action" value="0">' \
           '<input type="hidden" name="random" value="1"><input type="hidden" name="sign" value="s">'
    assert neru_pay.parse_pay_form(page) == {"_csrf": "c", "action": "0", "random": "1", "sign": "s"}
    f = neru_pay.parse_redirect_form(NERU_REPLY)
    assert f.action == "https://neru-ecom.dc.tj/pay/form.php" and "<Amount>600</Amount>" in f.request
    with pytest.raises(neru_pay.PayError):
        neru_pay.parse_redirect_form(NERU_REPLY.replace("neru-ecom.dc.tj", "evil.example"))


def test_token_roundtrip():
    t = neru_pay.make_token(TOKEN, 5, "2026-12-02", now=1000)
    assert neru_pay.read_token(TOKEN, t, now=2000) == (5, "2026-12-02")
    assert neru_pay.read_token("other", t, now=2000) is None
    assert neru_pay.read_token(TOKEN, t, now=1000 + neru_pay.LINK_TTL + 1) is None


def test_pay_start_page():
    async def run():
        st = Storage(":memory:")
        _session(st)
        calls = []

        async def fake_create(plate, amount):
            calls.append((plate, amount))
            return neru_pay.parse_redirect_form(NERU_REPLY)

        app = web.Application()
        webapi.setup(app, store=st, zones=A.zones, bot_token=TOKEN, now=lambda: datetime(2026, 12, 2, 15),
                     create_dc_form=fake_create)
        tok = neru_pay.make_token(TOKEN, 5, "2026-12-02")
        async with TestClient(TestServer(app)) as c:
            r = await c.get(f"/pay/start/{tok}")
            assert "Нужен госномер" in await r.text()
            st.save_car_settings(5, plate="0101AA01")
            r = await c.get(f"/pay/start/{tok}")
            body = await r.text()
            assert r.status == 200 and 'action="https://neru-ecom.dc.tj/pay/form.php"' in body
            assert calls == [("0101AA01", 6)]
            st.add_payment(5, date(2026, 12, 2), 6, datetime(2026, 12, 2, 15))
            assert "Платить нечего" in await (await c.get(f"/pay/start/{tok}")).text()
            assert (await c.get("/pay/start/garbage")).status == 404

    asyncio.run(run())
