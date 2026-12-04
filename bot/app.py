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
    BotCommand,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    MenuButtonWebApp,
    Message,
    ReplyKeyboardMarkup,
    WebAppInfo,
)
from aiohttp import web

from . import accounting, auth, neru_pay, plates, stations, tariff, vehicle, webapi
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
fuel_stations = stations.load_stations()
dp = Dispatcher()


def now() -> datetime:
    return datetime.now(TZ).replace(tzinfo=None)


def hm(ts: datetime) -> str:
    return ts.strftime("%H:%M")


def map_link(lat: float, lon: float) -> str:
    return f"https://maps.google.com/?q={lat},{lon}"


BTN_PARK, BTN_LEAVE, BTN_CABINET, BTN_FUEL = "Припарковался", "Уехал", "Кабинет", "Заправился"
BTN_CHARGE = "Зарядился"  # та же кнопка у электромобиля


def webapp_url(chat_id: int | None, **params) -> str:
    """Ссылка на мини-приложение. Кнопки клавиатуры не получают initData от Телеграма,
    поэтому в ссылку кладём личный подписанный ключ пользователя (t=...)."""
    if chat_id is not None:
        params["t"] = auth.make_app_token(BOT_TOKEN, chat_id)
    query = "&".join(f"{k}={v}" for k, v in params.items())
    return f"{WEBAPP_URL}?{query}" if query else WEBAPP_URL


def main_keyboard(chat_id: int | None = None) -> ReplyKeyboardMarkup:
    """Постоянная клавиатура: работает на любом телефоне, без автоматизаций."""
    rows = [[KeyboardButton(text=BTN_PARK, request_location=True), KeyboardButton(text=BTN_LEAVE)]]
    if WEBAPP_URL:
        rows.append([
            KeyboardButton(text=BTN_CHARGE if chat_id is not None and is_ev(chat_id) else BTN_FUEL,
                           web_app=WebAppInfo(url=webapp_url(chat_id, screen="fuel"))),
            KeyboardButton(text=BTN_CABINET, web_app=WebAppInfo(url=webapp_url(chat_id))),
        ])
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True, is_persistent=True,
                               input_field_placeholder="Оставили машину? Нажмите «Припарковался»")


# ---------------------------------------------------------------- логика

def zone_rate(s) -> tariff.Rate:
    return accounting.zone_rate(s["zone_id"], zones)


def plate_line(chat_id: int) -> str:
    plate = store.car_settings(chat_id)["plate"]
    if plate:
        return f"Госномер: <code>{plate}</code> — номер и сумма подставятся в оплату сами."
    return "Укажите госномер командой /nomer 0101AA01 — тогда кнопка «Оплатить» сразу откроет оплату с номером и суммой."


def pay_url(chat_id: int, day) -> str:
    """Подписанная ссылка: сервер заполнит форму Неру и откроет оплату DC. Без HTTPS — страница Неру."""
    if PUBLIC_URL.startswith("https://") and store.car_settings(chat_id)["plate"]:
        return f"{PUBLIC_URL}/pay/start/{neru_pay.make_token(BOT_TOKEN, chat_id, day.isoformat())}"
    return accounting.PAY_URL


def pay_markup(chat_id: int, day, due: float) -> InlineKeyboardMarkup | None:
    """Кнопки оплаты: открыть оплату (номер и сумма уже заполнены) + «Я оплатил»."""
    amount = neru_pay.payable_amount(due)
    if not amount:
        return None
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"Оплатить {amount} сомони", url=pay_url(chat_id, day))],
        [InlineKeyboardButton(text=f"Я оплатил {amount} сомони", callback_data=f"paid:{day.isoformat()}")],
    ])


def balance_line(chat_id: int, day, at: datetime) -> str:
    d = accounting.day_summary(store, zones, chat_id, day, at)
    line = f"За {day:%d.%m}: начислено <b>{d['charged']}</b>, оплачено <b>{d['paid']:g}</b>"
    if d["due"]:
        return line + f", осталось оплатить <b>{d['due']:g} сомони</b> до {d['deadline']}"
    return line + " — всё оплачено" if d["charged"] else line


def quiet_free(chat_id: int, auto: bool) -> bool:
    """Молчать о бесплатной парковке: событие пришло от автоматизации, и пользователь выключил такие сообщения."""
    return auto and not store.car_settings(chat_id).get("notify_free", 1)


def is_ev(chat_id: int) -> bool:
    return store.car_settings(chat_id).get("vehicle_type") == "ev"


async def handle_park(bot: Bot, chat_id: int, lat: float, lon: float, accuracy: float, ts: datetime,
                      auto: bool = False):
    if store.open_session(chat_id):
        await handle_leave(bot, chat_id, ts, silent_prefix="Предыдущая стоянка закрыта автоматически.\n", auto=auto)

    spot = tariff.Spot(lat, lon)
    zone = find_zone(spot, zones, accuracy)
    station = None if is_ev(chat_id) else stations.nearest_station(lat, lon, fuel_stations)
    if station and WEBAPP_URL:
        await ask_refuel(bot, chat_id, station)
        if zone is None:
            return  # на АЗС вне платной зоны — достаточно вопроса про заправку
    if zone is None and quiet_free(chat_id, auto):
        return
    if zone is None:
        await bot.send_message(
            chat_id,
            f"Машина оставлена в {hm(ts)} <b>вне платных зон</b> — платить не нужно.\n"
            f"<a href='{map_link(lat, lon)}'>Место на карте</a>",
            reply_markup=main_keyboard(chat_id),
        )
        return

    rate = zone.rate
    day = tariff.billing_day(ts)
    earlier = [tariff.Spot(r["lat"], r["lon"]) for r in store.spots_on_day(chat_id, day)]
    unique = tariff.is_unique_spot(spot, earlier)
    store.start_session(chat_id, ts, lat, lon, zone.id, zone.name, unique, day)

    paid_from = tariff.first_paid_moment(ts, rate)
    lines = [
        f"<b>Стоянка начата</b> в {hm(ts)}",
        f"Зона: {escape(zone.name)}",
        f"Платно {rate.hours_text()}, {rate.price_per_hour} сомони за каждый начатый час.",
    ]
    free_end = tariff.free_until(ts, unique, rate)
    if paid_from > ts:
        lines.append(
            f"Сейчас бесплатно. Оплата начнётся в <b>{hm(paid_from)}</b> — "
            f"без бесплатных минут (они действуют только при въезде в платные часы)."
        )
    elif free_end:
        lines.append(f"Первые {tariff.FREE_MINUTES} минут бесплатно — до <b>{hm(free_end)}</b>.")
    else:
        lines.append("На этом месте вы сегодня уже стояли — бесплатных минут нет.")
    lines.append(f"Сумму за день оплатите в Неру до {tariff.PAY_DEADLINE_HOUR}:00. Когда поедете — нажмите «{BTN_LEAVE}».")
    lines.append(f"<a href='{map_link(lat, lon)}'>Место на карте</a>")
    await bot.send_message(chat_id, "\n".join(lines), reply_markup=main_keyboard(chat_id))


async def ask_refuel(bot: Bot, chat_id: int, station: dict) -> None:
    """Машина остановилась у АЗС — предложить записать заправку с уже выбранной станцией."""
    url = webapp_url(chat_id, screen="fuel", station=station["id"])
    await bot.send_message(
        chat_id,
        f"Вы на АЗС <b>{escape(station['brand'])} · {escape(station['name'])}</b>. Заправляетесь?\n"
        "Запишите литры, цену и пробег — посчитаю расход, а цена появится на карте для всех.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="Записать заправку", web_app=WebAppInfo(url=url))],
        ]),
    )


async def handle_leave(bot: Bot, chat_id: int, ts: datetime, silent_prefix: str = "", auto: bool = False):
    s = store.open_session(chat_id)
    if not s:
        if not silent_prefix and not quiet_free(chat_id, auto):
            d = accounting.day_summary(store, zones, chat_id, tariff.billing_day(ts), ts)
            text = (
                f"Неоплаченных парковок нет."
                if not d["due"]
                # Не пишем «нет неоплаченных», если за сегодня ещё есть долг.
                else f"Сейчас машина не на стоянке. За сегодня осталось оплатить "
                     f"<b>{d['due']:g} сомони</b> до {d['deadline']}."
            )
            await bot.send_message(
                chat_id, f"{text}\nНажмите «{BTN_PARK}», когда оставите машину.",
                reply_markup=main_keyboard(chat_id),
            )
        return
    start = datetime.fromisoformat(s["start_ts"])
    end = max(ts, start)
    cost = tariff.session_cost(start, end, bool(s["is_unique"]), zone_rate(s))
    store.close_session(s["id"], chat_id, end, cost.total, cost.per_day)
    minutes = int((end - start).total_seconds() // 60)
    today = tariff.billing_day(ts)
    if cost.total == 0 and quiet_free(chat_id, auto):
        return  # стоянка оказалась бесплатной (10 минут, ночь) — по настройке не сообщаем
    due = accounting.day_summary(store, zones, chat_id, today, ts)["due"]
    await bot.send_message(
        chat_id,
        f"{silent_prefix}<b>Стоянка завершена</b>: {hm(start)}–{hm(end)} ({minutes} мин, из них платных {cost.paid_minutes})\n"
        f"Зона: {escape(s['zone_name'] or '')}\n"
        f"Стоимость: <b>{cost.total} сомони</b>\n"
        f"{balance_line(chat_id, today, ts)}"
        + (f"\n{plate_line(chat_id)}" if due else ""),
        reply_markup=pay_markup(chat_id, today, due) or main_keyboard(chat_id),
    )


def running(s, at: datetime) -> tariff.SessionCost:
    return accounting.session_cost_at(s, zones, at)


def running_cost(s, at: datetime) -> int:
    return running(s, at).total


async def oil_reminders(bot: Bot, t: datetime) -> None:
    """Один раз на каждую замену: «скоро» (≤500 км или ≤30 дней) и «пора»."""
    for chat_id in store.users():
        if is_ev(chat_id):
            continue  # у электромобиля нет моторного масла
        oil_logs = store.oil_logs(chat_id)
        if not oil_logs:
            continue
        st = vehicle.oil_status(oil_logs, store.fuel_logs(chat_id), store.car_settings(chat_id), t.date())
        if not st["known"] or st["level"] == "ok":
            continue
        if not store.notice_once(chat_id, f"oil:{st['last_id']}:{st['level']}"):
            continue
        left = []
        if st["km_left"] is not None:
            left.append(f"{st['km_left']} км" if st["km_left"] > 0 else f"пробег превышен на {-st['km_left']} км")
        left.append(f"до {st['due_date'][8:10]}.{st['due_date'][5:7]}.{st['due_date'][:4]}")
        head = "Пора менять масло" if st["level"] == "due" else "Скоро замена масла"
        await bot.send_message(
            chat_id,
            f"<b>{head}</b>: {', '.join(left)}.\n"
            f"Последняя замена — {st['last_day'][8:10]}.{st['last_day'][5:7]}"
            + (f" на {st['last_km']} км" if st["last_km"] is not None else "")
            + f". После замены отметьте её в «{BTN_CABINET}» → «Авто».",
            reply_markup=main_keyboard(chat_id),
        )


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
                        f"Бесплатные минуты заканчиваются в {hm(free_end)}. "
                        f"Дальше {rate.price_per_hour} сомони за каждый начатый час.",
                    )
                cost = running_cost(s, t)
                if cost > s["cost_notified"]:
                    store.mark(s["id"], cost_notified=cost)
                    await bot.send_message(
                        s["chat_id"], f"Начался новый платный час. Сейчас: <b>{cost} сомони</b>."
                    )

            if 10 <= t.hour < 20:
                await oil_reminders(bot, t)

            day = tariff.billing_day(t)
            if t >= tariff.pay_deadline(day) - REMIND_BEFORE_DEADLINE:
                for chat_id in store.users():
                    d = accounting.day_summary(store, zones, chat_id, day, t)
                    if d["due"] and not store.daily_notice_sent(chat_id, day):
                        await bot.send_message(
                            chat_id,
                            f"Платное время закончилось. За {day:%d.%m} начислено <b>{d['charged']}</b>, "
                            f"оплачено <b>{d['paid']:g}</b> — осталось оплатить <b>{d['due']:g} сомони</b> "
                            f"до {d['deadline']}.\n{plate_line(chat_id)}",
                            reply_markup=pay_markup(chat_id, day, d["due"]),
                        )
        except Exception:
            log.exception("reminder loop")
        await asyncio.sleep(60)


# ---------------------------------------------------------------- команды

@dp.message(CommandStart())
async def cmd_start(m: Message):
    token = store.token_for(m.chat.id)
    await m.answer(
        "<b>Бортжурнал</b> вашей машины: парковки Душанбе, заправки и масло.\n\n"
        f"<b>{BTN_PARK}</b> — отправит геопозицию: я проверю зону и запущу счётчик.\n"
        f"<b>{BTN_LEAVE}</b> — остановлю счётчик и посчитаю сумму.\n"
        f"<b>{BTN_FUEL}</b> — запишите литры, цену и пробег: посчитаю расход и стоимость километра.\n"
        f"<b>{BTN_CABINET}</b> — оплаты парковок, расходы на машину, масло, карта зон.\n\n"
        "Парковка: платно 07:00–22:00, 3 сомони за каждый начатый час, первые 10 минут бесплатно. "
        "Кошелька в Неру нет — сумму за день оплатите до 23:00.\n\n"
        "На компьютере кнопка геопозиции не работает — отправьте её через скрепку.\n\n"
        "<b>Необязательно: автоматически с iPhone</b>\n"
        f"Токен для «Команд»: <code>{token}</code>\n"
        f"Адрес: <code>{PUBLIC_URL}/api/event</code>",
        reply_markup=main_keyboard(m.chat.id),
    )


@dp.message(Command("today"))
async def cmd_today(m: Message):
    day = tariff.billing_day(now())
    lines = []
    for s in store.day_sessions(m.chat.id, day):
        st = datetime.fromisoformat(s["start_ts"])
        en = datetime.fromisoformat(s["end_ts"]) if s["end_ts"] else None
        cost = s["cost"] if en else f"~{running_cost(s, now())} (идёт)"
        lines.append(f"{hm(st)}–{hm(en) if en else '…'} {escape(s['zone_name'] or '')}: {cost}")
    due = accounting.day_summary(store, zones, m.chat.id, day, now())["due"]
    await m.answer(
        f"Стоянки за {day:%d.%m}\n"
        + ("\n".join(lines) or "Стоянок нет")
        + f"\n\n{balance_line(m.chat.id, day, now())}"
        + (f"\n{plate_line(m.chat.id)}" if due else f"\nОтчёт за неделю — в «{BTN_CABINET}»."),
        reply_markup=pay_markup(m.chat.id, day, due) or main_keyboard(m.chat.id),
    )


@dp.message(Command("stop"))
async def cmd_stop(m: Message, bot: Bot):
    await handle_leave(bot, m.chat.id, now())


@dp.callback_query(F.data.startswith("paid:"))
async def on_paid(cq: CallbackQuery):
    try:
        day = datetime.fromisoformat(cq.data.split(":", 1)[1]).date()
    except ValueError:
        await cq.answer()
        return
    chat_id = cq.message.chat.id if cq.message else cq.from_user.id
    amount = accounting.record_due_payment(store, zones, chat_id, day, now())
    if not amount:
        await cq.answer(f"За {day:%d.%m} платить нечего — всё уже отмечено.", show_alert=True)
        return
    await cq.answer("Оплата записана")
    if cq.message:
        await cq.message.edit_reply_markup(reply_markup=None)
        await cq.message.answer(
            f"Записал оплату <b>{amount:g} сомони</b> за {day:%d.%m}.\n{balance_line(chat_id, day, now())}",
            reply_markup=main_keyboard(chat_id),
        )


@dp.message(Command("nomer"))
async def cmd_nomer(m: Message):
    arg = (m.text or "").split(maxsplit=1)
    if len(arg) < 2:
        cur = store.car_settings(m.chat.id)["plate"]
        await m.answer(
            (f"Сейчас: <code>{cur}</code>\n" if cur else "")
            + "Чтобы указать госномер, отправьте: /nomer 0101AA01", reply_markup=main_keyboard(m.chat.id))
        return
    try:
        plate = plates.normalize(arg[1])
    except ValueError as e:
        await m.answer(str(e), reply_markup=main_keyboard(m.chat.id))
        return
    store.save_car_settings(m.chat.id, plate=plate)
    warn = "" if plates.is_standard(plate) else "\nФормат необычный — проверьте, что номер введён верно."
    await m.answer(f"Госномер сохранён: <code>{plate}</code>{warn}", reply_markup=main_keyboard(m.chat.id))


@dp.message(F.text == BTN_LEAVE)
async def on_leave_button(m: Message, bot: Bot):
    await handle_leave(bot, m.chat.id, now())


@dp.message(F.text == BTN_PARK)
async def on_park_text(m: Message):
    # Бывает в Telegram Desktop: кнопка геопозиции там не работает и приходит просто текст.
    await m.answer("Не вижу геопозицию. На компьютере отправьте её через скрепку → «Геопозиция», "
                   "на телефоне — кнопкой «Припарковался».", reply_markup=main_keyboard(m.chat.id))


@dp.message(F.location)
async def on_location(m: Message, bot: Bot):
    loc = m.location
    await handle_park(bot, m.chat.id, loc.latitude, loc.longitude, loc.horizontal_accuracy or 0, now())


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
        await handle_park(bot, chat_id, lat, lon, _num(data.get("accuracy", 0) or 0), ts, auto=True)
    elif event == "leave":
        await handle_leave(bot, chat_id, ts, auto=True)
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


async def setup_bot_ui(bot: Bot) -> None:
    """Кнопка меню «Кабинет» и список команд — бот ставит их сам, без BotFather."""
    try:
        await bot.set_my_commands([
            BotCommand(command="start", description="Кнопки и как пользоваться"),
            BotCommand(command="today", description="Итог за день"),
            BotCommand(command="stop", description="Завершить стоянку"),
            BotCommand(command="nomer", description="Госномер машины для оплаты"),
        ])
        if WEBAPP_URL:
            await bot.set_chat_menu_button(
                menu_button=MenuButtonWebApp(text=BTN_CABINET, web_app=WebAppInfo(url=WEBAPP_URL))
            )
    except Exception:
        log.exception("не удалось обновить меню бота")


async def main():
    logging.basicConfig(level=logging.INFO)
    bot = Bot(BOT_TOKEN, session=make_session(), default=DefaultBotProperties(parse_mode="HTML"))
    app = make_web_app(bot)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", PORT).start()
    await setup_bot_ui(bot)
    asyncio.create_task(reminder_loop(bot))
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
