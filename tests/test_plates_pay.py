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
    assert "<code>0101AA01</code>" in text
    buttons = [b for row in markup.inline_keyboard for b in row]
    assert buttons[0].url == accounting.PAY_URL and buttons[1].callback_data == "paid:2026-12-02"
