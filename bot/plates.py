"""Госномер машины: нормализация и проверка.

Таджикские номера обычно выглядят как «0101 AA 01» (4 цифры, 2 латинские
буквы, код региона). Люди часто набирают кириллицу вместо латиницы и ставят
пробелы/дефисы по-разному — приводим к одному виду.
"""
from __future__ import annotations

import re

# Кириллические буквы, которые выглядят как латинские на номерах
_LOOKALIKE = str.maketrans("АВЕКМНОРСТХУ", "ABEKMHOPCTXY")
STANDARD = re.compile(r"^(\d{4})([A-Z]{2})(\d{2})$")


def normalize(raw: str) -> str:
    """'0101 аа-01' -> '0101AA01'. Ошибка, если явно не номер."""
    s = (raw or "").upper().translate(_LOOKALIKE)
    s = re.sub(r"[\s\-_.]", "", s)
    if not re.fullmatch(r"[0-9A-Z]{5,10}", s) or not re.search(r"\d", s):
        raise ValueError("Госномер: латинские буквы и цифры, например 0101 AA 01")
    return s


def pretty(plate: str) -> str:
    """'0101AA01' -> '0101 AA 01' для показа; нестандартные — как есть."""
    m = STANDARD.match(plate or "")
    return " ".join(m.groups()) if m else (plate or "")


def is_standard(plate: str) -> bool:
    return bool(STANDARD.match(plate or ""))
