import asyncio
from datetime import date, datetime

import bot.app as A
from bot import tariff
from bot.storage import Storage


class FakeBot:
    def __init__(self):
        self.sent = []

    async def send_message(self, chat_id, text, **kw):
        self.sent.append(text)


def test_leave_without_parking_messages(monkeypatch):
    st = Storage(":memory:")
    monkeypatch.setattr(A, "store", st)
    now = datetime(2026, 12, 2, 15, 0)
    b = FakeBot()
    asyncio.run(A.handle_leave(b, 5, now))
    assert b.sent[-1].startswith("Неоплаченных парковок нет.")

    # есть неоплаченный долг за сегодня — не пишем «нет неоплаченных»
    z = A.zones[0]
    sid = st.start_session(5, datetime(2026, 12, 2, 10), 38.5, 68.7, z.id, z.name, True, date(2026, 12, 2))
    c = tariff.session_cost(datetime(2026, 12, 2, 10), datetime(2026, 12, 2, 11, 20), True)
    st.close_session(sid, 5, datetime(2026, 12, 2, 11, 20), c.total, c.per_day)
    asyncio.run(A.handle_leave(b, 5, now))
    assert "осталось оплатить <b>6 сомони</b>" in b.sent[-1]
    st.add_payment(5, date(2026, 12, 2), 6, now)
    asyncio.run(A.handle_leave(b, 5, now))
    assert b.sent[-1].startswith("Неоплаченных парковок нет.")
