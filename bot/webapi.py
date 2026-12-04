"""API мини-приложения: отчёт и учёт оплат.

Каждый запрос несёт заголовок X-Telegram-Init-Data — строку initData, которую
Телеграм подписывает токеном бота. Проверяем подпись и берём из неё id
пользователя, поэтому каждый видит и меняет только свои данные.
https://core.telegram.org/bots/webapps#validating-data-received-via-the-mini-app
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import time
from datetime import date, timedelta
from urllib.parse import parse_qsl

from aiohttp import web

from . import accounting, auth, cards, neru_pay, plates, stations, vehicle

log = logging.getLogger("webapi")
MAX_INIT_DATA_AGE = 24 * 3600  # initData старше суток не принимаем
MAX_PAYMENT = 10_000  # сомони, защита от опечаток
BACKDATE_DAYS = 6  # оплату можно отметить за сегодня и 6 предыдущих дней


def validate_init_data(init_data: str, bot_token: str, now_ts: float | None = None) -> dict | None:
    """Возвращает пользователя из initData или None, если подпись неверна/устарела."""
    if not init_data or not bot_token:
        return None
    fields = dict(parse_qsl(init_data, keep_blank_values=True))
    received = fields.pop("hash", "")
    check_string = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
    secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    expected = hmac.new(secret, check_string.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, received):
        return None
    try:
        age = (now_ts or time.time()) - int(fields.get("auth_date", "0"))
        user = json.loads(fields.get("user", "{}"))
    except ValueError:
        return None
    if age > MAX_INIT_DATA_AGE or "id" not in user:
        return None
    return user


def _ctx(request: web.Request):
    app = request.app
    user = validate_init_data(request.headers.get("X-Telegram-Init-Data", ""), app["bot_token"])
    if user is not None:
        chat_id = int(user["id"])  # в личном чате с ботом chat_id совпадает с id пользователя
    else:
        # Открыто кнопкой клавиатуры — initData нет, есть личный ключ из ссылки кнопки
        chat_id = auth.read_app_token(app["bot_token"], request.headers.get("X-App-Token", ""))
    if chat_id is None:
        raise web.HTTPUnauthorized(
            text=json.dumps({"ok": False, "error": "open from Telegram"}), content_type="application/json"
        )
    return app["store"], app["zones"], chat_id, app["now"]()


_SECRET = ""  # токен бота: подпись ссылок «Оплатить» (ставится в setup)


def _report(store, zones, chat_id, at) -> dict:
    today = at.date()
    due = accounting.day_summary(store, zones, chat_id, today, at)["due"]
    return {
        "pay_amount": neru_pay.payable_amount(due),
        "pay_path": f"/pay/start/{neru_pay.make_token(_SECRET, chat_id, today.isoformat())}",
        "ok": True,
        "now": at.strftime("%H:%M"),
        "plate": plates.pretty(store.car_settings(chat_id)["plate"]),
        "plate_raw": store.car_settings(chat_id)["plate"],
        "pay_url": accounting.PAY_URL,
        "active": accounting.active_session(store, zones, chat_id, at),
        "today": accounting.day_summary(store, zones, chat_id, today, at),
        "week": accounting.week_report(store, zones, chat_id, today, at),
    }


async def get_report(request: web.Request):
    store, zones, chat_id, at = _ctx(request)
    return web.json_response(_report(store, zones, chat_id, at))


async def add_payment(request: web.Request):
    store, zones, chat_id, at = _ctx(request)
    try:
        data = await request.json()
        amount = float(str(data.get("amount", "")).replace(",", "."))
        day = date.fromisoformat(data["day"]) if data.get("day") else at.date()
    except (ValueError, TypeError, KeyError):
        return web.json_response({"ok": False, "error": "Неверная сумма или дата"}, status=400)
    if not (0 < amount <= MAX_PAYMENT):
        return web.json_response({"ok": False, "error": f"Сумма от 0 до {MAX_PAYMENT}"}, status=400)
    if not (at.date() - timedelta(days=BACKDATE_DAYS) <= day <= at.date()):
        return web.json_response({"ok": False, "error": "Можно отметить оплату только за последние 7 дней"}, status=400)
    store.add_payment(chat_id, day, amount, at)
    return web.json_response(_report(store, zones, chat_id, at))


async def delete_payment(request: web.Request):
    store, zones, chat_id, at = _ctx(request)
    try:
        payment_id = int(request.match_info["id"])
    except ValueError:
        raise web.HTTPNotFound()
    if not store.delete_payment(chat_id, payment_id):
        return web.json_response({"ok": False, "error": "Оплата не найдена"}, status=404)
    return web.json_response(_report(store, zones, chat_id, at))


# ---------------------------------------------------------------- машина

def _num(v, name: str, lo: float, hi: float, required: bool = True):
    if v in (None, ""):
        if required:
            raise ValueError(f"Укажите: {name}")
        return None
    x = float(str(v).replace(",", ".").replace(" ", ""))
    if not (lo <= x <= hi):
        raise ValueError(f"{name}: от {lo:g} до {hi:g}")
    return x


def _car(store, chat_id, at):
    return web.json_response({"ok": True, "car": vehicle.car_report(store, chat_id, at)})


def _bad(e: Exception):
    return web.json_response({"ok": False, "error": str(e)}, status=400)


async def get_car(request: web.Request):
    store, _, chat_id, at = _ctx(request)
    return _car(store, chat_id, at)


async def add_fuel(request: web.Request):
    """Заправка: любые два из трёх (литры, цена за литр, сумма) — третье считаем."""
    store, _, chat_id, at = _ctx(request)
    try:
        d = await request.json()
        liters = _num(d.get("liters"), "литры", 0.1, 300, False)
        price = _num(d.get("price"), "цена за литр", 0.1, 200, False)
        total = _num(d.get("total"), "сумма", 0.1, 20_000, False)
        if liters and price and not total:
            total = liters * price
        elif liters and total and not price:
            price = total / liters
        elif price and total and not liters:
            liters = total / price
        if not (liters and price and total):
            raise ValueError("Укажите два значения из трёх: литры, цена за литр, сумма")
        odometer = _num(d.get("odometer"), "пробег", 0, 3_000_000, False)
        settings = store.car_settings(chat_id)
        is_ev = settings.get("vehicle_type") == "ev"
        fuel = vehicle.ELECTRIC if is_ev else (str(d.get("fuel") or "").strip()[:20] or settings["fuel"])
        station = str(d.get("station") or "").strip()[:80]
        station_id = str(d.get("station_id") or "")
        known = stations.find_station(station_id, request.app["stations"]) if station_id else None
        if station_id and not known:
            raise ValueError("Неизвестная АЗС")
        if known:
            station = f"{known['brand']} · {known['name']}"
    except (ValueError, TypeError) as e:
        return _bad(e)
    store.add_fuel(chat_id, at, liters, price, total, fuel, bool(d.get("full")),
                   int(odometer) if odometer is not None else None, station, station_id)
    if not is_ev:
        store.save_car_settings(chat_id, fuel=fuel)
    return _car(store, chat_id, at)


async def add_oil(request: web.Request):
    store, _, chat_id, at = _ctx(request)
    try:
        d = await request.json()
        kind = d.get("kind")
        if kind not in ("change", "topup"):
            raise ValueError("Тип записи: замена или долив")
        odometer = _num(d.get("odometer"), "пробег", 0, 3_000_000, kind == "change")
        liters = _num(d.get("liters"), "литры масла", 0.05, 20, kind == "topup")
        cost = _num(d.get("cost"), "стоимость", 0, 20_000, False) or 0
        oil = str(d.get("oil") or "").strip()[:60]
    except (ValueError, TypeError) as e:
        return _bad(e)
    store.add_oil(chat_id, at, kind, int(odometer) if odometer is not None else None, liters, oil, cost)
    return _car(store, chat_id, at)


async def delete_car_log(request: web.Request):
    store, _, chat_id, at = _ctx(request)
    table = {"fuel": "fuel_logs", "oil": "oil_logs"}.get(request.match_info["kind"])
    try:
        log_id = int(request.match_info["id"])
    except ValueError:
        raise web.HTTPNotFound()
    if not table or not store.delete_log(table, chat_id, log_id):
        return web.json_response({"ok": False, "error": "Запись не найдена"}, status=404)
    return _car(store, chat_id, at)


async def save_settings(request: web.Request):
    store, _, chat_id, at = _ctx(request)
    try:
        d = await request.json()
        km = _num(d.get("oil_interval_km"), "интервал замены, км", 1000, 30000, False)
        months = _num(d.get("oil_interval_months"), "интервал замены, мес", 1, 36, False)
        plate = plates.normalize(d["plate"]) if d.get("plate") not in (None, "") else None
        vtype = d.get("vehicle_type")
        if vtype is not None and vtype not in vehicle.VEHICLE_TYPES:
            raise ValueError("Тип машины: ice или ev")
        notify_free = None if d.get("notify_free") is None else int(bool(d["notify_free"]))
    except (ValueError, TypeError) as e:
        return _bad(e)
    store.save_car_settings(chat_id, oil_interval_km=int(km) if km else None,
                            oil_interval_months=int(months) if months else None, plate=plate,
                            vehicle_type=vtype, notify_free=notify_free)
    if d.get("report"):  # сохранили номер из Кабинета — вернуть отчёт Кабинета
        return web.json_response(_report(store, request.app["zones"], chat_id, at))
    return _car(store, chat_id, at)


# ---------------------------------------------------------------- оплата: /pay/start/<подписанная ссылка>

def _page(title: str, text: str, status: int = 200) -> web.Response:
    body = f"""<!doctype html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>{title}</title>
<style>body{{font:16px/1.45 -apple-system,system-ui,sans-serif;margin:0;min-height:100vh;display:grid;place-items:center;
background:#0a1433 url(/webapp/bg.jpg) center bottom/cover;color:#f3f3fb}}.c{{margin:16px;padding:22px;border-radius:24px;
background:rgba(24,20,52,.5);backdrop-filter:blur(24px);-webkit-backdrop-filter:blur(24px);border:1px solid rgba(255,255,255,.16);
max-width:360px}}a{{color:#9db8ff}}</style></head><body><div class="c"><b>{title}</b><p>{text}</p></div></body></html>"""
    return web.Response(text=body, content_type="text/html", status=status)


async def pay_start(request: web.Request):
    app = request.app
    parsed = neru_pay.read_token(app["bot_token"], request.match_info["token"])
    if not parsed:
        return _page("Ссылка устарела", "Откройте оплату заново из бота «Бортжурнал».", 404)
    chat_id, day_iso = parsed
    at, store, zones = app["now"](), app["store"], app["zones"]
    day = date.fromisoformat(day_iso)
    plate = store.car_settings(chat_id)["plate"]
    if not plate:
        return _page("Нужен госномер", "Отправьте боту команду <b>/nomer 0101AA01</b> со своим номером и откройте оплату снова.")
    amount = neru_pay.payable_amount(accounting.day_summary(store, zones, chat_id, day, at)["due"])
    if not amount:
        return _page("Платить нечего", f"За {day:%d.%m} всё уже отмечено как оплаченное.")
    try:
        form = await app["create_dc_form"](plate, amount)
    except Exception:
        log.exception("neru pay")
        return _page("Не удалось открыть оплату",
                     f"Оплатите на <a href='{accounting.PAY_URL}'>neru.tj/pay</a>: номер <b>{plates.pretty(plate)}</b>, "
                     f"сумма <b>{amount}</b> сомони. Потом нажмите в боте «Я оплатил».", 502)
    return web.Response(text=neru_pay.redirect_page(form, plates.pretty(plate), amount), content_type="text/html",
                        headers={"Cache-Control": "no-store"})


# ---------------------------------------------------------------- карты лояльности

def _cards(store, chat_id):
    return web.json_response({
        "ok": True,
        "cards": [cards.card_view(r) for r in store.cards(chat_id)],
        "companies": [{"key": k, **v} for k, v in cards.COMPANIES.items()],
    })


async def get_cards(request: web.Request):
    store, _, chat_id, _ = _ctx(request)
    return _cards(store, chat_id)


async def add_card(request: web.Request):
    store, _, chat_id, at = _ctx(request)
    try:
        card = cards.validate(await request.json())
        if len(store.cards(chat_id)) >= cards.MAX_CARDS:
            raise ValueError(f"Не больше {cards.MAX_CARDS} карт")
    except (ValueError, TypeError) as e:
        return _bad(e)
    store.add_card(chat_id, at, **card)
    return _cards(store, chat_id)


async def delete_card(request: web.Request):
    store, _, chat_id, _ = _ctx(request)
    try:
        card_id = int(request.match_info["id"])
    except ValueError:
        raise web.HTTPNotFound()
    if not store.delete_card(chat_id, card_id):
        return web.json_response({"ok": False, "error": "Карта не найдена"}, status=404)
    return _cards(store, chat_id)


# ---------------------------------------------------------------- карта: АЗС с ценами и зарядки (публично)

async def map_stations(request: web.Request):
    app = request.app
    return web.json_response({"ok": True, **stations.map_stations(app["store"], app["stations"], app["now"]())},
                             headers={"Cache-Control": "max-age=60"})


async def map_chargers(request: web.Request):
    try:
        data = await request.app["chargers"].get()
    except Exception:
        log.exception("chargers")
        return web.json_response({"ok": False, "error": "Данные о зарядках сейчас недоступны"}, status=502)
    return web.json_response({"ok": True, **data}, headers={"Cache-Control": "max-age=30"})


def setup(app: web.Application, *, store, zones, bot_token: str, now, create_dc_form=None,
          station_list=None, chargers=None) -> None:
    global _SECRET
    _SECRET = bot_token
    app["store"], app["zones"], app["bot_token"], app["now"] = store, zones, bot_token, now
    app["create_dc_form"] = create_dc_form or neru_pay.create_dc_form
    app["stations"] = station_list if station_list is not None else stations.load_stations()
    app["chargers"] = chargers or stations.ChargerCache()
    app.router.add_get("/api/map/stations", map_stations)
    app.router.add_get("/api/map/chargers", map_chargers)
    app.router.add_get("/pay/start/{token}", pay_start)
    app.router.add_get("/api/app/report", get_report)
    app.router.add_post("/api/app/payments", add_payment)
    app.router.add_delete("/api/app/payments/{id}", delete_payment)
    app.router.add_get("/api/app/car", get_car)
    app.router.add_post("/api/app/fuel", add_fuel)
    app.router.add_post("/api/app/oil", add_oil)
    app.router.add_post("/api/app/car/settings", save_settings)
    app.router.add_get("/api/app/cards", get_cards)
    app.router.add_post("/api/app/cards", add_card)
    app.router.add_delete("/api/app/cards/{id}", delete_card)
    app.router.add_delete("/api/app/{kind}/{id}", delete_car_log)
