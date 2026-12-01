"""Телеграм-бот + HTTP API для iPhone Shortcuts.

Запуск:  python -m bot.app
Переменные окружения: BOT_TOKEN, WEBAPP_URL, PUBLIC_URL, PORT, DB_PATH.
"""
from __future__ import annotations

import asyncio
import logging
import os
from datetime import datetime, timedelta
from html import escape
from zoneinfo import ZoneInfo

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.filters import Command, CommandStart
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
    WebAppInfo,
)
from aiohttp import web

from . import tariff
from .storage import Storage
from .zones import find_zone, load_zones

TZ = ZoneInfo("Asia/Dushanbe")
REMIND_BEFORE_CLOSE = timedelta(hours=1)  # итог за сутки — в 22:00

BOT_TOKEN = os.environ.get("BOT_TOKEN", "")
WEBAPP_URL = os.environ.get("WEBAPP_URL", "")  # https://<user>.github.io/<repo>/webapp/
PUBLIC_URL = os.environ.get("PUBLIC_URL", "http://localhost:8080")
PORT = int(os.environ.get("PORT", "8080"))

log = logging.getLogger("parking")
store = Storage(os.environ.get("DB_PATH", "parking.db"))
zones = load_zones()
dp = Dispatcher()


def now() -> datetime:
    return datetime.now(TZ).replace(tzinfo=None)


def hm(ts: datetime) -> str:
    return ts.strftime("%H:%M")


def map_link(lat: float, lon: float) -> str:
    return f"https://maps.google.com/?q={lat},{lon}"


def webapp_keyboard() -> ReplyKeyboardMarkup | None:
    if not WEBAPP_URL:
        return None
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text="🗺 Карта зон", web_app=WebAppInfo(url=WEBAPP_URL))]],
        resize_keyboard=True,
    )


# ---------------------------------------------------------------- логика

async def handle_park(bot: Bot, chat_id: int, lat: float, lon: float, accuracy: float, ts: datetime):
    if store.open_session(chat_id):
        await handle_leave(bot, chat_id, ts, silent_prefix="Предыдущая стоянка закрыта автоматически.\n")

    spot = tariff.Spot(lat, lon)
    zone = find_zone(spot, zones, accuracy)
    if zone is None:
        await bot.send_message(
            chat_id,
            f"🅿️ Машина оставлена в {hm(ts)} — <b>вне платных зон</b>.\n"
            f"<a href='{map_link(lat, lon)}'>Место на карте</a>",
        )
        return

    day = tariff.billing_day(ts)
    earlier = [tariff.Spot(r["lat"], r["lon"]) for r in store.spots_on_day(chat_id, day)]
    unique = tariff.is_unique_spot(spot, earlier)
    store.start_session(chat_id, ts, lat, lon, zone.id, zone.name, unique, day)

    free = tariff.free_until(ts, unique)
    free_line = (
        f"Бесплатно до <b>{hm(free)}</b> ({tariff.FREE_MINUTES} мин).\n"
        if free
        else "⚠️ На этом месте вы уже стояли сегодня — бесплатных минут нет.\n"
    )
    await bot.send_message(
        chat_id,
        f"🅿️ Платная зона: <b>{escape(zone.name)}</b>\n"
        f"Начало: {hm(ts)}\n{free_line}"
        f"Дальше {tariff.PRICE_PER_HOUR} сомони за каждый начатый час.\n"
        f"Сутки закрываются в {tariff.DAY_CLOSE_HOUR}:00 — до этого времени нужно оплатить.\n"
        f"<a href='{map_link(lat, lon)}'>Место на карте</a>",
    )


async def handle_leave(bot: Bot, chat_id: int, ts: datetime, silent_prefix: str = ""):
    s = store.open_session(chat_id)
    if not s:
        if not silent_prefix:
            await bot.send_message(chat_id, "Открытой стоянки нет.")
        return
    start = datetime.fromisoformat(s["start_ts"])
    end = max(ts, start)
    cost = tariff.session_cost(start, end, bool(s["is_unique"]))
    store.close_session(s["id"], chat_id, end, cost.total, cost.per_day)
    minutes = int((end - start).total_seconds() // 60)
    today = tariff.billing_day(ts)
    await bot.send_message(
        chat_id,
        f"{silent_prefix}🚗 Стоянка завершена: {hm(start)}–{hm(end)} ({minutes} мин)\n"
        f"Зона: {escape(s['zone_name'] or '')}\n"
        f"Стоимость: <b>{cost.total} сомони</b>\n"
        f"Итого за сутки: <b>{store.day_total(chat_id, today)} сомони</b> "
        f"(оплатить до {tariff.DAY_CLOSE_HOUR}:00)",
    )


def running_cost(s, at: datetime) -> int:
    start = datetime.fromisoformat(s["start_ts"])
    return tariff.session_cost(start, at, bool(s["is_unique"])).total


async def reminder_loop(bot: Bot):
    """Раз в минуту: конец бесплатных минут, начало каждого нового часа, итог дня в 22:00."""
    while True:
        try:
            t = now()
            for s in store.all_open_sessions():
                start = datetime.fromisoformat(s["start_ts"])
                free_min = tariff.FREE_MINUTES if s["is_unique"] else 0
                paid_from = start + timedelta(minutes=free_min)
                if s["is_unique"] and not s["free_notified"] and t >= paid_from - timedelta(minutes=2):
                    store.mark(s["id"], free_notified=1)
                    await bot.send_message(
                        s["chat_id"],
                        f"⏰ Бесплатные минуты заканчиваются в {hm(paid_from)}. "
                        f"Дальше {tariff.PRICE_PER_HOUR} сомони/час.",
                    )
                if t >= paid_from:
                    hours = int((t - paid_from).total_seconds() // 3600) + 1
                    if hours > s["hours_notified"]:
                        store.mark(s["id"], hours_notified=hours)
                        await bot.send_message(
                            s["chat_id"],
                            f"💸 Идёт {hours}-й платный час. Сейчас: <b>{running_cost(s, t)} сомони</b>.",
                        )

            day = tariff.billing_day(t)
            if t >= tariff.day_deadline(day) - REMIND_BEFORE_CLOSE:
                for chat_id in store.users():
                    total = store.day_total(chat_id, day)
                    open_s = store.open_session(chat_id)
                    if open_s:
                        total += running_cost(open_s, t)
                    if total and not store.daily_notice_sent(chat_id, day):
                        await bot.send_message(
                            chat_id,
                            f"🧾 За сутки набежало <b>{total} сомони</b>. "
                            f"Оплатите до {tariff.DAY_CLOSE_HOUR}:00.",
                        )
        except Exception:
            log.exception("reminder loop")
        await asyncio.sleep(60)


# ---------------------------------------------------------------- команды

@dp.message(CommandStart())
async def cmd_start(m: Message):
    token = store.token_for(m.chat.id)
    await m.answer(
        "Привет! Я считаю платные парковки Душанбе.\n\n"
        "<b>Ваш персональный токен для Shortcut:</b>\n"
        f"<code>{token}</code>\n\n"
        f"Адрес API: <code>{PUBLIC_URL}/api/event</code>\n"
        "Инструкция по настройке — в репозитории, файл shortcut/SETUP.md.\n\n"
        "Команды: /today — итог за сутки, /stop — завершить стоянку, "
        "/test — проверка HTML-форматирования. Можно просто отправить геопозицию — "
        "это начнёт стоянку вручную.",
        reply_markup=webapp_keyboard(),
    )


@dp.message(Command("today"))
async def cmd_today(m: Message):
    day = tariff.billing_day(now())
    lines = []
    for s in store.day_sessions(m.chat.id, day):
        st = datetime.fromisoformat(s["start_ts"])
        en = datetime.fromisoformat(s["end_ts"]) if s["end_ts"] else None
        cost = s["cost"] if en else f"~{running_cost(s, now())} (идёт)"
        lines.append(f"• {hm(st)}–{hm(en) if en else '…'} {escape(s['zone_name'] or '')}: {cost}")
    total = store.day_total(m.chat.id, day)
    await m.answer(
        f"Сутки до {tariff.DAY_CLOSE_HOUR}:00 {day:%d.%m}\n"
        + ("\n".join(lines) or "Стоянок нет")
        + f"\n\nЗавершённые: <b>{total} сомони</b>"
    )


@dp.message(Command("stop"))
async def cmd_stop(m: Message, bot: Bot):
    await handle_leave(bot, m.chat.id, now())


@dp.message(Command("test"))
async def cmd_test(m: Message):
    """Этап 1: что умеет Телеграм в сообщениях и через Mini App."""
    kb = None
    if WEBAPP_URL:
        kb = InlineKeyboardMarkup(
            inline_keyboard=[[InlineKeyboardButton(text="Открыть HTML Mini App", web_app=WebAppInfo(url=WEBAPP_URL))]]
        )
    await m.answer(
        "<b>жирный</b> <i>курсив</i> <u>подчёркнутый</u> <s>зачёркнутый</s> "
        "<tg-spoiler>спойлер</tg-spoiler> <code>код</code>\n"
        "<blockquote>цитата</blockquote>"
        "<pre><code class='language-python'>print('pre')</code></pre>\n"
        "<a href='https://neru.tj'>ссылка</a>\n\n"
        "Это всё HTML, который Телеграм поддерживает в сообщениях. "
        "Таблиц, картинок, CSS и JS в сообщениях нет — для этого Mini App (кнопка ниже).",
        reply_markup=kb,
    )


@dp.message(F.location)
async def on_location(m: Message, bot: Bot):
    loc = m.location
    await handle_park(bot, m.chat.id, loc.latitude, loc.longitude, loc.horizontal_accuracy or 0, now())


@dp.message(F.web_app_data)
async def on_webapp_data(m: Message):
    await m.answer(f"Mini App прислал данные: <code>{escape(m.web_app_data.data)}</code>")


# ---------------------------------------------------------------- HTTP API для Shortcut

def _num(v) -> float:
    # Shortcuts на русской локали может прислать «38,57».
    return float(str(v).replace(",", ".").strip())


async def api_event(request: web.Request):
    bot: Bot = request.app["bot"]
    try:
        data = await request.json()
    except Exception:
        data = dict(await request.post())
    chat_id = store.chat_by_token(str(data.get("token", "")))
    if chat_id is None:
        return web.json_response({"ok": False, "error": "bad token"}, status=403)
    event = data.get("event")
    ts = now()
    if event == "park":
        try:
            lat, lon = _num(data["lat"]), _num(data["lon"])
        except (KeyError, ValueError):
            return web.json_response({"ok": False, "error": "lat/lon required"}, status=400)
        await handle_park(bot, chat_id, lat, lon, _num(data.get("accuracy", 0) or 0), ts)
    elif event == "leave":
        await handle_leave(bot, chat_id, ts)
    else:
        return web.json_response({"ok": False, "error": "event must be park|leave"}, status=400)
    return web.json_response({"ok": True})


async def main():
    logging.basicConfig(level=logging.INFO)
    bot = Bot(BOT_TOKEN, default=DefaultBotProperties(parse_mode="HTML"))
    app = web.Application()
    app["bot"] = bot
    app.router.add_post("/api/event", api_event)
    app.router.add_get("/health", lambda r: web.json_response({"ok": True}))
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", PORT).start()
    asyncio.create_task(reminder_loop(bot))
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
