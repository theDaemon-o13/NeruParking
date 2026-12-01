"""Подсчёт стоимости парковки.

Правила (см. README, раздел «Правила тарифа»):
- первые FREE_MINUTES минут бесплатны, но только на «уникальном» месте:
  если за текущие расчётные сутки машина уже стояла в радиусе
  SAME_SPOT_METERS от этой точки, бесплатных минут нет;
- дальше PRICE_PER_HOUR сомони за каждый начатый час;
- расчётные сутки закрываются в DAY_CLOSE_HOUR (23:00): всё, что набежало
  за сутки, нужно оплатить до этого времени. Стоянка, которая переходит
  через 23:00, делится на две части, и каждая считается в свои сутки.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta

FREE_MINUTES = 10
PRICE_PER_HOUR = 3  # сомони
DAY_CLOSE_HOUR = 23  # 23:00 — граница расчётных суток
SAME_SPOT_METERS = 50


@dataclass(frozen=True)
class Spot:
    lat: float
    lon: float


def distance_m(a: Spot, b: Spot) -> float:
    """Расстояние по формуле гаверсинусов, в метрах."""
    r = 6_371_000
    p1, p2 = math.radians(a.lat), math.radians(b.lat)
    dp = p2 - p1
    dl = math.radians(b.lon - a.lon)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))


def billing_day(ts: datetime) -> datetime.date:
    """Расчётные сутки: [23:00 вчера, 23:00 сегодня) относятся к «сегодня»."""
    if ts.hour >= DAY_CLOSE_HOUR:
        return (ts + timedelta(days=1)).date()
    return ts.date()


def day_deadline(day) -> datetime:
    """Момент закрытия расчётных суток (до него нужно оплатить)."""
    return datetime(day.year, day.month, day.day, DAY_CLOSE_HOUR)


def is_unique_spot(spot: Spot, earlier_spots_today: list[Spot]) -> bool:
    return all(distance_m(spot, s) > SAME_SPOT_METERS for s in earlier_spots_today)


def cost_for_minutes(minutes: float, free: bool) -> int:
    """Стоимость одного отрезка стоянки внутри одних суток."""
    billable = minutes - (FREE_MINUTES if free else 0)
    if billable <= 0:
        return 0
    return math.ceil(billable / 60) * PRICE_PER_HOUR


def split_by_days(start: datetime, end: datetime) -> list[tuple[datetime, datetime]]:
    """Режет интервал по границам 23:00."""
    parts = []
    cur = start
    while cur < end:
        boundary = day_deadline(billing_day(cur))
        nxt = min(end, boundary)
        parts.append((cur, nxt))
        cur = nxt
    return parts


@dataclass
class SessionCost:
    total: int
    per_day: dict  # date -> сомони
    free_applied: bool


def session_cost(start: datetime, end: datetime, unique: bool) -> SessionCost:
    """Стоимость одной стоянки. Бесплатные минуты — только в первом отрезке."""
    per_day: dict = {}
    for i, (a, b) in enumerate(split_by_days(start, end)):
        minutes = (b - a).total_seconds() / 60
        c = cost_for_minutes(minutes, free=unique and i == 0)
        day = billing_day(a)
        per_day[day] = per_day.get(day, 0) + c
    return SessionCost(sum(per_day.values()), per_day, unique)


def free_until(start: datetime, unique: bool) -> datetime | None:
    return start + timedelta(minutes=FREE_MINUTES) if unique else None
