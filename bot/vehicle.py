"""Машина: расход топлива, стоимость километра, масло.

Расход считается методом «от полного до полного»: литры, залитые после
предыдущего полного бака (включая неполные доливы между ними), делятся на
километры между двумя полными заправками. Без пробега по одометру расход не
посчитать — у бота нет трека поездок, только места стоянок.
"""
from __future__ import annotations

import calendar
from datetime import date, datetime, timedelta

FUEL_TYPES = ["АИ-92", "G-92", "ЭКО-93", "АИ-95", "G-95", "АИ-98", "Z-100", "ДТ", "Пропан", "Метан"]
ELECTRIC = "Электричество"  # у электромобиля «литры» — это кВт·ч, «полный бак» — заряд до 100 %
VEHICLE_TYPES = ("ice", "ev")
OIL_SOON_KM = 500  # предупредить заранее
OIL_SOON_DAYS = 30


def _ts(row) -> datetime:
    return datetime.fromisoformat(row["ts"])


def current_odometer(fuel_logs, oil_logs) -> int | None:
    values = [r["odometer"] for r in list(fuel_logs) + list(oil_logs) if r["odometer"] is not None]
    return max(values) if values else None


def consumption(fuel_logs) -> dict:
    """Отрезки «полный → полный» и средние значения."""
    logs = sorted((r for r in fuel_logs if r["odometer"] is not None), key=lambda r: (r["odometer"], r["ts"]))
    segments, prev_full, liters, money = [], None, 0.0, 0.0
    for r in logs:
        if prev_full is None:
            if r["full"]:
                prev_full = r
            continue
        liters += r["liters"]
        money += r["total"]
        if r["full"]:
            km = r["odometer"] - prev_full["odometer"]
            if km > 0:
                segments.append({
                    "from_km": prev_full["odometer"], "to_km": r["odometer"], "km": km,
                    "liters": round(liters, 2), "money": round(money, 2),
                    "l_per_100": round(liters / km * 100, 1),
                    "day": r["ts"][:10],
                })
            prev_full, liters, money = r, 0.0, 0.0
    total_km = sum(s["km"] for s in segments)
    total_l = sum(s["liters"] for s in segments)
    total_money = sum(s["money"] for s in segments)
    return {
        "segments": segments[-12:],
        "avg_l_per_100": round(total_l / total_km * 100, 1) if total_km else None,
        "cost_per_km": round(total_money / total_km, 2) if total_km else None,
        "km_measured": total_km,
    }


def monthly_km(fuel_logs, oil_logs) -> int | None:
    """Средний пробег за 30 дней по показаниям одометра (нужно ≥ 7 дней наблюдений)."""
    pts = sorted((_ts(r), r["odometer"]) for r in list(fuel_logs) + list(oil_logs) if r["odometer"] is not None)
    if len(pts) < 2:
        return None
    days = (pts[-1][0] - pts[0][0]).total_seconds() / 86400
    km = pts[-1][1] - pts[0][1]
    if days < 7 or km <= 0:
        return None
    return round(km / days * 30)


def last_price(fuel_logs, fuel: str | None = None) -> float | None:
    for r in reversed(list(fuel_logs)):
        if fuel is None or r["fuel"] == fuel:
            return r["price"]
    return None


def add_months(d: date, months: int) -> date:
    m = d.month - 1 + months
    y, m = d.year + m // 12, m % 12 + 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def oil_status(oil_logs, fuel_logs, settings: dict, today: date) -> dict:
    changes = [r for r in oil_logs if r["kind"] == "change"]
    odo = current_odometer(fuel_logs, oil_logs)
    if not changes:
        return {"known": False, "odometer": odo, "interval_km": settings["oil_interval_km"],
                "interval_months": settings["oil_interval_months"]}
    last = changes[-1]
    due_date = add_months(_ts(last).date(), settings["oil_interval_months"])
    km_left = None
    if last["odometer"] is not None and odo is not None:
        km_left = last["odometer"] + settings["oil_interval_km"] - odo
    days_left = (due_date - today).days
    topups = [r for r in oil_logs if r["kind"] == "topup" and _ts(r) >= _ts(last)]
    topup_l = round(sum(r["liters"] or 0 for r in topups), 2)
    km_since = (odo - last["odometer"]) if (odo is not None and last["odometer"] is not None) else None
    per_1000 = round(topup_l / km_since * 1000, 2) if km_since and km_since >= 500 and topup_l else None
    if (km_left is not None and km_left <= 0) or days_left <= 0:
        level = "due"
    elif (km_left is not None and km_left <= OIL_SOON_KM) or days_left <= OIL_SOON_DAYS:
        level = "soon"
    else:
        level = "ok"
    return {
        "known": True, "level": level, "last_id": last["id"],
        "last_day": last["ts"][:10], "last_km": last["odometer"], "oil": last["oil"],
        "odometer": odo, "km_left": km_left, "due_date": due_date.isoformat(), "days_left": days_left,
        "interval_km": settings["oil_interval_km"], "interval_months": settings["oil_interval_months"],
        "topup_liters": topup_l, "topup_per_1000km": per_1000,
    }


def spend(fuel_logs, oil_logs, first: date, last: date) -> dict:
    inside = lambda r: first <= _ts(r).date() <= last
    return {
        "fuel": round(sum(r["total"] for r in fuel_logs if inside(r)), 2),
        "fuel_liters": round(sum(r["liters"] for r in fuel_logs if inside(r)), 2),
        "oil": round(sum(r["cost"] or 0 for r in oil_logs if inside(r)), 2),
    }


def car_report(store, chat_id: int, at: datetime) -> dict:
    all_fuel, oil_logs = store.fuel_logs(chat_id), store.oil_logs(chat_id)
    settings = store.car_settings(chat_id)
    is_ev = settings.get("vehicle_type") == "ev"
    # Электромобиль считаем по зарядкам, ДВС — по заправкам (если тип машины меняли, записи не смешиваются)
    fuel_logs = [r for r in all_fuel if (r["fuel"] == ELECTRIC) == is_ev]
    today = at.date()
    cons = consumption(fuel_logs)
    mkm = monthly_km(fuel_logs, oil_logs)
    price = (last_price(fuel_logs, ELECTRIC) if is_ev else last_price(fuel_logs, settings["fuel"])) or last_price(fuel_logs)
    forecast = None
    if cons["avg_l_per_100"] and mkm and price:
        liters = cons["avg_l_per_100"] * mkm / 100
        forecast = {"km": mkm, "liters": round(liters), "money": round(liters * price)}

    week_first, month_first = today - timedelta(days=6), today - timedelta(days=29)
    parking = dict(store.charged_by_day(chat_id, month_first, today))
    periods = {}
    for name, first in (("week", week_first), ("month", month_first)):
        s = spend(fuel_logs, oil_logs, first, today)
        s["parking"] = sum(v for d, v in parking.items() if d >= first)
        s["total"] = round(s["fuel"] + s["oil"] + s["parking"], 2)
        periods[name] = s

    from .plates import pretty
    return {
        "settings": {**settings, "notify_free": bool(settings.get("notify_free", 1)),
                     "plate_pretty": pretty(settings.get("plate", ""))},
        "is_ev": is_ev,
        "unit": "кВт·ч" if is_ev else "л",
        "fuel_types": [ELECTRIC] if is_ev else FUEL_TYPES,
        "odometer": current_odometer(fuel_logs, oil_logs),
        "consumption": cons,
        "last_price": price,
        "forecast": forecast,
        "spend": periods,
        "oil": oil_status(oil_logs, fuel_logs, settings, today),
        "fuel_logs": [
            {"id": r["id"], "day": r["ts"][:10], "time": r["ts"][11:16], "odometer": r["odometer"], "liters": r["liters"],
             "price": r["price"], "total": r["total"], "fuel": r["fuel"], "full": bool(r["full"]), "station": r["station"],
             "station_id": r["station_id"]}
            for r in reversed(fuel_logs[-15:])
        ],
        "oil_logs": [
            {"id": r["id"], "day": r["ts"][:10], "kind": r["kind"], "odometer": r["odometer"], "liters": r["liters"],
             "oil": r["oil"], "cost": r["cost"]}
            for r in reversed(oil_logs[-10:])
        ],
    }
