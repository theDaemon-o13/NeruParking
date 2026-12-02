from datetime import datetime

from bot import tariff
from bot.tariff import Spot
from bot.zones import find_zone, load_zones


def t(h, m=0, d=1):
    return datetime(2026, 12, d, h, m)


def cost(a, b, unique=True):
    return tariff.session_cost(a, b, unique).total


def test_free_10_minutes():
    assert cost(t(10), t(10, 10)) == 0


def test_eleventh_minute_starts_paid_hour():
    assert cost(t(10), t(10, 11)) == 3


def test_started_hours_rounded_up():
    # 10:00–11:20: 80 мин − 10 бесплатных = 70 → 2 начатых часа
    assert cost(t(10), t(11, 20)) == 6


def test_not_unique_spot_no_free_minutes():
    assert cost(t(10), t(10, 5), unique=False) == 3


def test_night_is_free():
    assert cost(t(22), t(23, 59)) == 0
    assert cost(t(23), t(6, 59, d=2), unique=False) == 0


def test_only_paid_hours_count():
    # 06:00–07:30: платных 30 мин − 10 бесплатных → 1 час
    assert cost(t(6), t(7, 30)) == 3
    # 21:30–23:00: платных 30 мин
    assert cost(t(21, 30), t(23), unique=False) == 3


def test_overnight_split_by_days():
    c = tariff.session_cost(t(21), t(8, d=2), unique=True)
    # день 1: 21:00–22:00 = 60 − 10 = 50 мин → 3; день 2: 07:00–08:00 → 3
    assert c.per_day == {t(0).date(): 3, t(0, d=2).date(): 3}


def test_30_minutes_is_full_hour():
    # из ответа neru.tj: менее 60 минут — как полный час
    assert cost(t(10), t(10, 40)) == 3


def test_no_free_minutes_when_parked_at_night():
    assert tariff.free_until(t(23), True) is None
    assert tariff.free_until(t(5), True) is None
    # поставил в 06:55, уехал в 07:05: 5 платных минут без бесплатных → 3
    assert cost(t(6, 55), t(7, 5)) == 3


def test_free_minutes_do_not_carry_to_morning():
    # 21:55 → 5 бесплатных минут до 22:00, утром 07:00–07:05 уже платно
    assert cost(t(21, 55), t(7, 5, d=2)) == 3


def test_repeat_parking_gets_free_minutes_by_default():
    a = Spot(38.58, 68.78)
    assert tariff.is_unique_spot(a, [a])  # REQUIRE_UNIQUE_SPOT = False


def test_unique_spot_radius(monkeypatch):
    monkeypatch.setattr(tariff, "REQUIRE_UNIQUE_SPOT", True)
    a = Spot(38.5800, 68.7800)
    near = Spot(38.5802, 68.7801)  # ~25 м
    far = Spot(38.5850, 68.7800)  # ~550 м
    assert not tariff.is_unique_spot(near, [a])
    assert tariff.is_unique_spot(far, [a])


def test_real_zones_loaded():
    zones = load_zones()
    assert len(zones) > 100
    assert all(z.rate.price_per_hour == 3 for z in zones)


def test_find_real_zone():
    zones = load_zones()
    # середина зоны №3001 (ул. Валаматзода), см. data/zones.geojson
    z = find_zone(Spot(38.5618, 68.79453), zones)
    assert z is not None and z.number == "3001"
    assert find_zone(Spot(38.70, 68.60), zones) is None  # за городом
