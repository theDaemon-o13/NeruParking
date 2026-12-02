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
import time
from datetime import date, timedelta
from urllib.parse import parse_qsl

from aiohttp import web

from . import accounting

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
    if user is None:
        raise web.HTTPUnauthorized(
            text=json.dumps({"ok": False, "error": "open from Telegram"}), content_type="application/json"
        )
    # В личном чате с ботом chat_id совпадает с id пользователя.
    return app["store"], app["zones"], int(user["id"]), app["now"]()


def _report(store, zones, chat_id, at) -> dict:
    today = at.date()
    return {
        "ok": True,
        "now": at.strftime("%H:%M"),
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


def setup(app: web.Application, *, store, zones, bot_token: str, now) -> None:
    app["store"], app["zones"], app["bot_token"], app["now"] = store, zones, bot_token, now
    app.router.add_get("/api/app/report", get_report)
    app.router.add_post("/api/app/payments", add_payment)
    app.router.add_delete("/api/app/payments/{id}", delete_payment)
