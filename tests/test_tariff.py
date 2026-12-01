from datetime import datetime

from bot import tariff
from bot.tariff import Spot
from bot.zones import find_zone, load_zones


def t(h, m=0, d=1):
    return datetime(2026, 12, d, h, m)


def test_free_10_minutes():
    assert tariff.session_cost(t(10), t(10, 10), unique=True).total == 0


def test_eleventh_minute_starts_paid_hour():
    assert tariff.session_cost(t(10), t(10, 11), unique=True).total == 3


def test_started_hours_rounded_up():
    # 10:00–11:20: 80 мин − 10 бесплатных = 70 → 2 начатых часа
    assert tariff.session_cost(t(10), t(11, 20), unique=True).total == 6


def test_not_unique_spot_no_free_minutes():
    assert tariff.session_cost(t(10), t(10, 5), unique=False).total == 3


def test_split_at_23():
    c = tariff.session_cost(t(22, 30), t(23, 45), unique=False)
    assert c.per_day == {t(0).date(): 3, t(0, d=2).date(): 3}


def test_billing_day_after_23_is_next_day():
    assert tariff.billing_day(t(23, 1)) == t(0, d=2).date()
    assert tariff.billing_day(t(22, 59)) == t(0).date()


def test_unique_spot_radius():
    a = Spot(38.5800, 68.7800)
    near = Spot(38.5802, 68.7801)  # ~25 м
    far = Spot(38.5850, 68.7800)  # ~550 м
    assert not tariff.is_unique_spot(near, [a])
    assert tariff.is_unique_spot(far, [a])


def test_demo_zones():
    zones = load_zones()
    assert find_zone(Spot(38.5800, 68.7801), zones).id == "demo-1"  # у линии
    assert find_zone(Spot(38.5785, 68.7740), zones).id == "demo-2"  # в полигоне
    assert find_zone(Spot(38.60, 68.70), zones) is None
