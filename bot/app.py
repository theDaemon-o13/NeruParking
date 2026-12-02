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
from pathlib import Path
from zoneinfo import ZoneInfo

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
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

from . import accounting, tariff, webapi
from .storage import Storage
from .zones import find_zone, load_zones

def _load_dotenv() -> None:
    """Читает .env из корня проекта (файл в .gitignore). Переменные окружения важнее."""
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env")
    if not os.path.exists(path):
        return
    for line in open(path, encoding="utf-8"):
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv()

TZ = ZoneInfo("Asia/Dushanbe")
REMIND_BEFORE_DEADLINE = timedelta(hours=1)  # итог за день — в 22:00, когда платное время кончилось

BOT_TOKEN = os.environ.get("BOT_TOKEN", "")
ROOT = Path(__file__).resolve().parent.parent
PUBLIC_URL = os.environ.get("PUBLIC_URL", "http://localhost:8080").rstrip("/")
# Карту (Mini App) бот отдаёт сам: PUBLIC_URL/webapp/. Телеграм открывает её только по HTTPS.
WEBAPP_URL = os.environ.get("WEBAPP_URL") or (f"{PUBLIC_URL}/webapp/" if PUBLIC_URL.startswith("https://") else "")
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

def zone_rate(s) -> tariff.Rate:
    return accounting.zone_rate(s["zone_id"], zones)


def balance_line(chat_id: int, day, at: datetime) -> str:
    d = accounting.day_summary(store, zones, chat_id, day, at)
    line = f"За {day:%d.%m}: начислено <b>{d['charged']}</b>, оплачено <b>{d['paid']:g}</b>"
    if d["due"]:
        return line + f", осталось оплатить <b>{d['due']:g} сомони</b> до {d['deadline']}"
    return line + " — всё оплачено ✅" if d["charged"] else line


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

    rate = zone.rate
    day = tariff.billing_day(ts)
    earlier = [tariff.Spot(r["lat"], r["lon"]) for r in store.spots_on_day(chat_id, day)]
    unique = tariff.is_unique_spot(spot, earlier)
    store.start_session(chat_id, ts, lat, lon, zone.id, zone.name, unique, day)

    paid_from = tariff.first_paid_moment(ts, rate)
    lines = [
        f"🅿️ Платная зона: <b>{escape(zone.name)}</b>",
        f"Начало: {hm(ts)}. Платно {rate.hours_text()}, {rate.price_per_hour} сомони за каждый начатый час.",
    ]
    free_end = tariff.free_until(ts, unique, rate)
    if paid_from > ts:
        lines.append(
            f"🌙 Сейчас бесплатно. Оплата начнётся в <b>{hm(paid_from)}</b> — "
            f"без бесплатных минут (они действуют только при въезде в платные часы)."
        )
    elif free_end:
        lines.append(f"Первые {tariff.FREE_MINUTES} мин бесплатны — до <b>{hm(free_end)}</b>.")
    else:
        lines.append("⚠️ На этом месте вы сегодня уже стояли — бесплатных минут нет.")
    lines.append("Неполный час оплачивается как полный.")
    lines.append(f"Кошелька в Неру нет: сумму за день оплатите до {tariff.PAY_DEADLINE_HOUR}:00 (неоплата или оплата меньшей суммы — штраф).")
    lines.append(f"<a href='{map_link(lat, lon)}'>Место на карте</a>")
    await bot.send_message(chat_id, "\n".join(lines))


async def handle_leave(bot: Bot, chat_id: int, ts: datetime, silent_prefix: str = ""):
    s = store.open_session(chat_id)
    if not s:
        if not silent_prefix:
            await bot.send_message(chat_id, "Открытой стоянки нет.")
        return
    start = datetime.fromisoformat(s["start_ts"])
    end = max(ts, start)
    cost = tariff.session_cost(start, end, bool(s["is_unique"]), zone_rate(s))
    store.close_session(s["id"], chat_id, end, cost.total, cost.per_day)
    minutes = int((end - start).total_seconds() // 60)
    today = tariff.billing_day(ts)
    await bot.send_message(
        chat_id,
        f"{silent_prefix}🚗 Стоянка завершена: {hm(start)}–{hm(end)} ({minutes} мин, из них платных {cost.paid_minutes})\n"
        f"Зона: {escape(s['zone_name'] or '')}\n"
        f"Стоимость: <b>{cost.total} сомони</b>\n"
        f"{balance_line(chat_id, today, ts)}\n"
        "Оплатили в Неру — отметьте сумму в мини-приложении (кнопка «Карта» → «Отчёт»).",
    )


def running(s, at: datetime) -> tariff.SessionCost:
    return accounting.session_cost_at(s, zones, at)


def running_cost(s, at: datetime) -> int:
    return running(s, at).total


async def reminder_loop(bot: Bot):
    """Раз в минуту: конец бесплатных минут, каждый новый начатый час, итог дня в 22:00."""
    while True:
        try:
            t = now()
            for s in store.all_open_sessions():
                start = datetime.fromisoformat(s["start_ts"])
                rate = zone_rate(s)
                free_end = tariff.free_until(start, bool(s["is_unique"]), rate)
                if free_end and not s["free_notified"] and t >= free_end - timedelta(minutes=2):
                    store.mark(s["id"], free_notified=1)
                    await bot.send_message(
                        s["chat_id"],
                        f"⏰ Бесплатные минуты заканчиваются в {hm(free_end)}. "
                        f"Дальше {rate.price_per_hour} сомони за каждый начатый час.",
                    )
                cost = running_cost(s, t)
                if cost > s["cost_notified"]:
                    store.mark(s["id"], cost_notified=cost)
                    await bot.send_message(
                        s["chat_id"], f"💸 Начался новый платный час. Сейчас: <b>{cost} сомони</b>."
                    )

            day = tariff.billing_day(t)
            if t >= tariff.pay_deadline(day) - REMIND_BEFORE_DEADLINE:
                for chat_id in store.users():
                    d = accounting.day_summary(store, zones, chat_id, day, t)
                    if d["due"] and not store.daily_notice_sent(chat_id, day):
                        await bot.send_message(
                            chat_id,
                            f"🧾 Платное время закончилось. За {day:%d.%m} начислено <b>{d['charged']}</b>, "
                            f"оплачено <b>{d['paid']:g}</b> — осталось оплатить <b>{d['due']:g} сомони</b> "
                            f"до {d['deadline']}.",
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
        "Команды: /today — итог за день, /stop — завершить стоянку, "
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
    await m.answer(
        f"Стоянки за {day:%d.%m}\n"
        + ("\n".join(lines) or "Стоянок нет")
        + f"\n\n{balance_line(m.chat.id, day, now())}\n"
        "Отчёт за неделю и отметка оплат — в мини-приложении (кнопка «Карта» → «Отчёт»)."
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


def make_session() -> AiohttpSession:
    """Учитывает HTTPS_PROXY и SSL_CERT_FILE, если сервер работает за прокси."""
    import ssl

    session = AiohttpSession(proxy=os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy") or None)
    if os.environ.get("SSL_CERT_FILE"):
        session._connector_init["ssl"] = ssl.create_default_context(cafile=os.environ["SSL_CERT_FILE"])
    return session


def make_web_app(bot: Bot) -> web.Application:
    app = web.Application()
    app["bot"] = bot
    app.router.add_post("/api/event", api_event)
    webapi.setup(app, store=store, zones=zones, bot_token=BOT_TOKEN, now=now)

    async def health(_):
        return web.json_response({"ok": True})

    async def webapp_redirect(_):
        raise web.HTTPFound("/webapp/")

    async def webapp_index(_):
        return web.FileResponse(ROOT / "webapp" / "index.html")

    app.router.add_get("/health", health)
    app.router.add_get("/webapp", webapp_redirect)
    app.router.add_get("/webapp/", webapp_index)
    app.router.add_static("/webapp/", ROOT / "webapp")
    app.router.add_static("/data/", ROOT / "data")
    return app


async def main():
    logging.basicConfig(level=logging.INFO)
    bot = Bot(BOT_TOKEN, session=make_session(), default=DefaultBotProperties(parse_mode="HTML"))
    app = make_web_app(bot)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", PORT).start()
    asyncio.create_task(reminder_loop(bot))
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
