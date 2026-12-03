"""Подписанные ключи доступа к мини-приложению.

Телеграм не передаёт initData мини-приложению, открытому кнопкой обычной
клавиатуры (KeyboardButton) — так открываются «Кабинет» и «Заправился».
Поэтому бот кладёт в ссылку таких кнопок личный ключ: chat_id + срок + HMAC
токеном бота. Клавиатура отправляется в личный чат, ключ виден только владельцу
и обновляется при каждом сообщении бота с клавиатурой.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import time

APP_TOKEN_TTL = 30 * 24 * 3600


def _sign(secret: str, body: str) -> str:
    return hmac.new(secret.encode(), f"app.{body}".encode(), hashlib.sha256).hexdigest()[:32]


def make_app_token(secret: str, chat_id: int, now: float | None = None) -> str:
    body = f"{chat_id}.{int((now or time.time()) + APP_TOKEN_TTL)}"
    return base64.urlsafe_b64encode(f"{body}.{_sign(secret, body)}".encode()).decode().rstrip("=")


def read_app_token(secret: str, token: str, now: float | None = None) -> int | None:
    if not token or not secret:
        return None
    try:
        chat_id, exp, sig = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)).decode().split(".")
        if not hmac.compare_digest(_sign(secret, f"{chat_id}.{exp}"), sig) or int(exp) < (now or time.time()):
            return None
        return int(chat_id)
    except (ValueError, UnicodeDecodeError):
        return None
