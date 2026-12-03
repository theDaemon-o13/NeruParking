"""Карты лояльности: компании, проверка номера и штрих-кода.

На карте обычно два разных числа: номер на лицевой стороне и штрих-код на
обороте (касса сканирует именно штрих-код). Например, у «Мо ҳамсафарем»
номер — 16 цифр, а штрих-код — EAN-13. Храним оба; если штрих-кода нет,
штрих-код рисуется из номера (Code 128).

Логотипы брендов не используем — только название и фирменный цвет.
"""
from __future__ import annotations

import re

# key -> название, программа, цвета карточки (градиент) и текста
COMPANIES = {
    "gazpromneft": {"name": "Газпромнефть", "program": "Мо ҳамсафарем", "colors": ["#0a8ad8", "#0059a8"], "text": "#ffffff"},
    "oriyo": {"name": "Ориё", "program": "Карта лояльности", "colors": ["#f0192b", "#b0000f"], "text": "#ffffff"},
    "other": {"name": "Другая карта", "program": "", "colors": ["#4a4f63", "#22252f"], "text": "#ffffff"},
}
FORMATS = ("EAN13", "EAN8", "UPC", "CODE128", "CODE39", "ITF")
MAX_CARDS = 30


def ean_checksum_ok(code: str) -> bool:
    if not code.isdigit() or len(code) not in (8, 13):
        return False
    digits = [int(c) for c in code]
    body, check = digits[:-1], digits[-1]
    weights = [3, 1] if len(code) == 8 else [1, 3]
    total = sum(d * weights[i % 2] for i, d in enumerate(body))
    return (10 - total % 10) % 10 == check


def detect_format(barcode: str) -> str:
    if ean_checksum_ok(barcode):
        return "EAN13" if len(barcode) == 13 else "EAN8"
    if barcode.isdigit() and len(barcode) == 12:
        return "UPC"
    return "CODE128"


def clean(value: str, limit: int) -> str:
    value = re.sub(r"\s+", "", str(value or "")).upper()
    if len(value) > limit or not re.fullmatch(r"[0-9A-Z\-./+%$]*", value):
        raise ValueError("Номер и штрих-код: только цифры и латинские буквы")
    return value


def validate(data: dict) -> dict:
    company = str(data.get("company") or "")
    if company not in COMPANIES:
        raise ValueError("Выберите компанию")
    title = str(data.get("title") or "").strip()[:40]
    if company == "other" and not title:
        raise ValueError("Укажите название карты")
    number = clean(data.get("number"), 40)
    barcode = clean(data.get("barcode"), 64) or number
    if not barcode:
        raise ValueError("Укажите номер карты или отсканируйте штрих-код")
    fmt = str(data.get("format") or "").upper().replace("-", "").replace("_", "")
    fmt = fmt if fmt in FORMATS else detect_format(barcode)
    if fmt in ("EAN13", "EAN8") and not ean_checksum_ok(barcode):
        fmt = "CODE128"  # неверная контрольная цифра — EAN не нарисовать
    return {"company": company, "title": title, "number": number, "barcode": barcode, "format": fmt}


def card_view(row) -> dict:
    c = COMPANIES.get(row["company"], COMPANIES["other"])
    return {
        "id": row["id"], "company": row["company"],
        "name": row["title"] or c["name"], "program": c["program"] if not row["title"] else "",
        "colors": c["colors"], "text": c["text"],
        "number": row["number"], "barcode": row["barcode"], "format": row["format"],
    }
