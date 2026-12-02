"""Учёт: сколько начислено, сколько оплачено, сколько осталось оплатить.

Кошелька в Неру нет: каждый день (платно 07:00–22:00) набегает сумма, её нужно
оплатить до 23:00. Оплаты пользователь сам отмечает в мини-приложении.
Переплата за один день на другой не переносится — Неру считает каждый день отдельно.
"""
from __future__ import annotations

from collections import Counter
from datetime import date, datetime, timedelta

from . import tariff
from .zones import find_zone_by_id


def zone_rate(zone_id: str | None, zones) -> tariff.Rate:
    z = find_zone_by_id(zone_id or "", zones)
    return z.rate if z else tariff.DEFAULT_RATE


def session_cost_at(s, zones, at: datetime) -> tariff.SessionCost:
    """Стоимость стоянки: завершённой — по факту, идущей — на момент at."""
    start = datetime.fromisoformat(s["start_ts"])
    end = datetime.fromisoformat(s["end_ts"]) if s["end_ts"] else max(at, start)
    return tariff.session_cost(start, end, bool(s["is_unique"]), zone_rate(s["zone_id"], zones))


def _charged(store, zones, chat_id: int, first: date, last: date, at: datetime) -> dict:
    """Начислено по дням: завершённые стоянки + идущая (на момент at)."""
    charged = dict(store.charged_by_day(chat_id, first, last))
    open_s = store.open_session(chat_id)
    if open_s:
        for d, amount in session_cost_at(open_s, zones, at).per_day.items():
            if first <= d <= last:
                charged[d] = charged.get(d, 0) + amount
    return charged


def _balance(charged: float, paid: float) -> dict:
    return {
        "charged": charged,
        "paid": round(paid, 2),
        "due": round(max(0.0, charged - paid), 2),
        "overpaid": round(max(0.0, paid - charged), 2),
    }


def day_summary(store, zones, chat_id: int, day: date, at: datetime) -> dict:
    charged = _charged(store, zones, chat_id, day, day, at).get(day, 0)
    paid = store.paid_by_day(chat_id, day, day).get(day, 0.0)
    sessions = []
    for s in store.day_sessions(chat_id, day):
        cost = session_cost_at(s, zones, at)
        sessions.append({
            "start": s["start_ts"][11:16],
            "end": s["end_ts"][11:16] if s["end_ts"] else None,
            "zone": s["zone_name"] or "",
            "cost": cost.total,
            "running": s["end_ts"] is None,
        })
    payments = [
        {"id": p["id"], "amount": p["amount"], "time": p["created_ts"][11:16]}
        for p in store.payments_on_day(chat_id, day)
    ]
    return {
        "day": day.isoformat(),
        **_balance(charged, paid),
        "deadline": f"{tariff.PAY_DEADLINE_HOUR}:00",
        "sessions": sessions,
        "payments": payments,
    }


def week_report(store, zones, chat_id: int, today: date, at: datetime, days: int = 7) -> dict:
    first = today - timedelta(days=days - 1)
    charged = _charged(store, zones, chat_id, first, today, at)
    paid = store.paid_by_day(chat_id, first, today)
    rows = []
    for i in range(days):
        d = first + timedelta(days=i)
        rows.append({"day": d.isoformat(), **_balance(charged.get(d, 0), paid.get(d, 0.0))})

    sessions = store.sessions_between(chat_id, first, today)
    parked = paid_minutes = 0
    zone_counts: Counter = Counter()
    for s in sessions:
        start = datetime.fromisoformat(s["start_ts"])
        end = datetime.fromisoformat(s["end_ts"]) if s["end_ts"] else max(at, start)
        parked += int((end - start).total_seconds() // 60)
        paid_minutes += session_cost_at(s, zones, at).paid_minutes
        zone_counts[s["zone_name"] or "—"] += 1

    return {
        "days": rows,
        "totals": {
            "charged": sum(r["charged"] for r in rows),
            "paid": round(sum(r["paid"] for r in rows), 2),
            # долг считаем по дням: переплата одного дня не гасит другой
            "due": round(sum(r["due"] for r in rows), 2),
            "sessions": len(sessions),
            "parked_minutes": parked,
            "paid_minutes": paid_minutes,
        },
        "top_zones": [{"zone": z, "count": c} for z, c in zone_counts.most_common(3)],
    }


def active_session(store, zones, chat_id: int, at: datetime) -> dict | None:
    """Идущая стоянка для карточки «Сейчас» в Кабинете."""
    s = store.open_session(chat_id)
    if not s:
        return None
    start = datetime.fromisoformat(s["start_ts"])
    rate = zone_rate(s["zone_id"], zones)
    free_end = tariff.free_until(start, bool(s["is_unique"]), rate)
    paid_from = tariff.first_paid_moment(start, rate)
    return {
        "start": s["start_ts"][11:16],
        "since_day": s["start_ts"][:10],
        "zone": s["zone_name"] or "",
        "minutes": int((max(at, start) - start).total_seconds() // 60),
        "cost": session_cost_at(s, zones, at).total,
        "free_until": free_end.strftime("%H:%M") if free_end and at < free_end else None,
        "paid_from": paid_from.strftime("%H:%M") if at < paid_from else None,
        "hours": rate.hours_text(),
        "price": rate.price_per_hour,
    }


PAY_URL = "https://neru.tj/pay"  # форма оплаты Неру: госномер + сумма (подставить в ссылке нельзя)


def record_due_payment(store, zones, chat_id: int, day: date, at: datetime) -> float:
    """«Я оплатил»: записывает оплату долга за день (Неру принимает суммы, кратные 3 сомони).
    0 — если платить было нечего."""
    from .neru_pay import payable_amount

    amount = payable_amount(day_summary(store, zones, chat_id, day, at)["due"])
    if amount > 0:
        store.add_payment(chat_id, day, amount, at)
    return amount
