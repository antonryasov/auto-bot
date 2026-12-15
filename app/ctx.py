"""Текущий пользователь на время обработки обновления.

Многопользовательский режим без переписывания всего кода: middleware кладёт Telegram id
в ContextVar, а `store` и остальные модули читают его как значение по умолчанию.
ContextVar безопасен в асинхронном коде: у каждой задачи своё значение.
"""
from __future__ import annotations

from contextvars import ContextVar

current_uid: ContextVar[int] = ContextVar('current_uid', default=0)


def uid() -> int:
    return int(current_uid.get() or 0)
