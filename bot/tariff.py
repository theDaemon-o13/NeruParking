"""Подсчёт стоимости парковки.

Правила (см. README, раздел «Правила тарифа»):
- платно только в часы работы зоны (по данным neru.tj у всех зон 07:00–22:00),
  ночью бесплатно;
- первые FREE_MINUTES минут платного времени бесплатны, но только на
  «уникальном» месте: если в этот день машина уже стояла в радиусе
  SAME_SPOT_METERS от этой точки, бесплатных минут нет;
- дальше цена зоны (3 сомони) за каждый начатый час;
- кошелька в Неру нет: сумму за день нужно оплатить до PAY_DEADLINE_HOUR (23:00).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, datetime, timedelta

FREE_MINUTES = 10
PRICE_PER_HOUR = 3  # сомони, если у зоны не указано иное
OPENS_MIN = 7 * 60  # 07:00
CLOSES_MIN = 22 * 60  # 22:00
PAY_DEADLINE_HOUR = 23  # до 23:00 нужно оплатить сумму за день
SAME_SPOT_METERS = 50


@dataclass(frozen=True)
class Spot:
    lat: float
    lon: float


@dataclass(frozen=True)
class Rate:
    price_per_hour: int = PRICE_PER_HOUR
    opens_min: int = OPENS_MIN
    closes_min: int = CLOSES_MIN

    def window(self, d: date) -> tuple[datetime, datetime]:
        midnight = datetime(d.year, d.month, d.day)
        return midnight + timedelta(minutes=self.opens_min), midnight + timedelta(minutes=self.closes_min)

    def hours_text(self) -> str:
        f = lambda m: f"{m // 60:02d}:{m % 60:02d}"
        return f"{f(self.opens_min)}–{f(self.closes_min)}"


DEFAULT_RATE = Rate()


def distance_m(a: Spot, b: Spot) -> float:
    """Расстояние по формуле гаверсинусов, в метрах."""
    r = 6_371_000
    p1, p2 = math.radians(a.lat), math.radians(b.lat)
    dp = p2 - p1
    dl = math.radians(b.lon - a.lon)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))


def billing_day(ts: datetime) -> date:
    return ts.date()


def pay_deadline(d: date) -> datetime:
    return datetime(d.year, d.month, d.day, PAY_DEADLINE_HOUR)


def is_unique_spot(spot: Spot, earlier_spots_today: list[Spot]) -> bool:
    return all(distance_m(spot, s) > SAME_SPOT_METERS for s in earlier_spots_today)


def first_paid_moment(start: datetime, rate: Rate = DEFAULT_RATE) -> datetime:
    """Когда для машины, поставленной в start, начнётся платное время."""
    opens, closes = rate.window(start.date())
    if start < opens:
        return opens
    if start >= closes:
        return rate.window(start.date() + timedelta(days=1))[0]
    return start


def free_until(start: datetime, unique: bool, rate: Rate = DEFAULT_RATE) -> datetime | None:
    if not unique:
        return None
    return first_paid_moment(start, rate) + timedelta(minutes=FREE_MINUTES)


@dataclass
class SessionCost:
    total: int
    per_day: dict  # date -> сомони
    paid_minutes: int


def session_cost(start: datetime, end: datetime, unique: bool, rate: Rate = DEFAULT_RATE) -> SessionCost:
    per_day: dict = {}
    paid_total = 0
    free_left = FREE_MINUTES if unique else 0
    d = start.date()
    while d <= end.date():
        opens, closes = rate.window(d)
        a, b = max(start, opens), min(end, closes)
        if b > a:
            minutes = (b - a).total_seconds() / 60
            paid_total += minutes
            used_free = min(free_left, minutes)
            free_left -= used_free
            billable = minutes - used_free
            if billable > 0:
                per_day[d] = math.ceil(billable / 60) * rate.price_per_hour
        d += timedelta(days=1)
    return SessionCost(sum(per_day.values()), per_day, int(paid_total))
