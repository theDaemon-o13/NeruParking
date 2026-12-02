"""Оплата парковки через форму Неру → платёжная страница DC.

Как это работает на сайте neru.tj/pay:
1. Форма «Номер ТС» + «Сумма» отправляется на neru.tj (с одноразовыми _csrf/random/sign).
2. neru.tj отвечает скрытой формой, которая сама отправляется на
   https://neru-ecom.dc.tj/pay/form.php с подписанным XML-запросом (TKKPG):
   номер, сумма в дирамах, подпись Неру.
3. DC показывает страницу ввода карты.

Бот делает шаг 1 на сервере, а шаг 2 выполняет браузер клиента (наша страница
/pay/start/... сама отправляет полученный запрос в DC). Деньги бот не принимает
и не видит данные карты: оплата идёт напрямую в DC.

Неру принимает только суммы, кратные цене часа (3 сомони).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import html
import math
import re
import time
from dataclasses import dataclass
from urllib.parse import urlparse

import aiohttp

NERU_PAY_URL = "https://neru.tj/pay"
DC_HOST = "neru-ecom.dc.tj"
HOUR_PRICE = 3
LINK_TTL = 3 * 24 * 3600  # ссылка «Оплатить» из сообщения живёт 3 дня


@dataclass
class DcForm:
    action: str   # https://neru-ecom.dc.tj/pay/form.php
    request: str  # подписанный XML


class PayError(Exception):
    pass


def payable_amount(due: float) -> int:
    """Неру принимает суммы, кратные цене часа: округляем долг вверх."""
    return int(math.ceil(due / HOUR_PRICE - 1e-9) * HOUR_PRICE) if due > 0 else 0


def parse_pay_form(page: str) -> dict:
    """Скрытые поля формы оплаты на neru.tj/pay."""
    form = page[page.find('action="/pay"'):]
    fields = {}
    for name in ("_csrf", "action", "random", "sign"):
        m = re.search(r'name="%s" value="([^"]*)"' % re.escape(name), form)
        if not m:
            raise PayError(f"на странице Неру нет поля {name}")
        fields[name] = m.group(1)
    return fields


def parse_redirect_form(page: str) -> DcForm:
    """Ответ Неру: скрытая форма на DC с подписанным запросом."""
    m_action = re.search(r'<form id="redirectForm" action="([^"]+)"', page)
    m_req = re.search(r'<textarea name="Request">(.*?)</textarea>', page, re.S)
    if not (m_action and m_req):
        raise PayError("Неру не вернул форму оплаты — проверьте номер и сумму")
    action = html.unescape(m_action.group(1))
    if urlparse(action).hostname != DC_HOST:
        raise PayError(f"неожиданный адрес оплаты: {action}")
    return DcForm(action, html.unescape(m_req.group(1)).strip())


async def create_dc_form(plate: str, amount: int, timeout: float = 20) -> DcForm:
    if amount <= 0 or amount % HOUR_PRICE:
        raise PayError(f"сумма должна быть кратна {HOUR_PRICE} сомони")
    to = aiohttp.ClientTimeout(total=timeout)
    async with aiohttp.ClientSession(timeout=to, trust_env=True) as s:  # cookie-сессия как у браузера
        async with s.get(NERU_PAY_URL) as r:
            fields = parse_pay_form(await r.text())
        data = aiohttp.FormData()
        for k, v in {**fields, "car_number": plate, "summa": str(amount)}.items():
            data.add_field(k, v)
        async with s.post(NERU_PAY_URL, data=data) as r:
            return parse_redirect_form(await r.text())


# ---------------------------------------------------------------- подписанные ссылки «Оплатить»

def make_token(secret: str, chat_id: int, day: str, now: float | None = None) -> str:
    exp = int((now or time.time()) + LINK_TTL)
    body = f"{chat_id}.{day}.{exp}"
    sig = hmac.new(secret.encode(), body.encode(), hashlib.sha256).hexdigest()[:24]
    return base64.urlsafe_b64encode(f"{body}.{sig}".encode()).decode().rstrip("=")


def read_token(secret: str, token: str, now: float | None = None) -> tuple[int, str] | None:
    try:
        raw = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)).decode()
        chat_id, day, exp, sig = raw.split(".")
    except (ValueError, UnicodeDecodeError):
        return None
    good = hmac.new(secret.encode(), f"{chat_id}.{day}.{exp}".encode(), hashlib.sha256).hexdigest()[:24]
    if not hmac.compare_digest(good, sig) or int(exp) < (now or time.time()):
        return None
    return int(chat_id), day


def redirect_page(form: DcForm, plate: str, amount: int) -> str:
    """Страница, которая сама отправляет подписанный запрос в DC из браузера клиента."""
    return f"""<!doctype html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><meta name="referrer" content="no-referrer">
<title>Оплата парковки</title>
<style>body{{font:16px/1.4 -apple-system,system-ui,sans-serif;margin:0;min-height:100vh;display:grid;place-items:center;
background:#0a1433 url(/webapp/bg.jpg) center bottom/cover;color:#f3f3fb}}
.c{{margin:16px;padding:22px;border-radius:24px;background:rgba(24,20,52,.5);backdrop-filter:blur(24px);
-webkit-backdrop-filter:blur(24px);border:1px solid rgba(255,255,255,.16);max-width:360px;text-align:center}}
button{{margin-top:14px;width:100%;padding:13px;border:0;border-radius:14px;font:inherit;font-weight:600;color:#fff;
background:linear-gradient(#7aa2ff,#2f6df6)}}</style></head><body>
<div class="c"><div>Оплата парковки</div><div style="font-size:30px;font-weight:700;margin:6px 0">{amount} сомони</div>
<div>Госномер <b>{html.escape(plate)}</b></div><div style="opacity:.7;font-size:13px;margin-top:8px">
Открываем платёжную страницу DC…</div>
<form id="f" action="{html.escape(form.action)}" method="POST" enctype="multipart/form-data">
<textarea name="Request" style="display:none">{html.escape(form.request)}</textarea>
<button type="submit">Перейти к оплате</button></form></div>
<script>setTimeout(function(){{document.getElementById('f').submit()}},300)</script></body></html>"""
