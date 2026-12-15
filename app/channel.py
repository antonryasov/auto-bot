"""Проверка канала и прав бота — одна на все экраны."""
from __future__ import annotations

from typing import Tuple

from aiogram import Bot

from . import publisher


def normalize(raw: str) -> str:
    """'@имя', 'имя', 'https://t.me/имя', '-1001234567890' → '@имя' или id."""
    text = str(raw or '').strip()
    for prefix in ('https://t.me/', 'http://t.me/', 't.me/'):
        if text.startswith(prefix):
            text = text[len(prefix):]
    text = text.split('?')[0].strip('/')
    if text.lstrip('-').isdigit():
        return text
    return '@' + text.lstrip('@')


async def verify(bot: Bot, channel: str) -> Tuple[bool, str]:
    """Проверить, что канал существует и бот может в нём публиковать."""
    try:
        chat = await bot.get_chat(channel)
    except Exception as e:  # noqa: BLE001
        return False, publisher.explain(e)
    me = await bot.get_me()
    try:
        member = await bot.get_chat_member(chat.id, me.id)
    except Exception as e:  # noqa: BLE001
        return False, publisher.explain(e)
    status = getattr(member, 'status', '')
    if status not in ('administrator', 'creator'):
        return False, ('бот не администратор канала — добавьте его в администраторы '
                       'с правом «Публикация сообщений»')
    if getattr(member, 'can_post_messages', True) is False:
        return False, 'у бота нет права «Публикация сообщений» — включите его в правах'
    title = getattr(chat, 'title', '') or ''
    return True, f'администратор, публикация разрешена{f" · {title}" if title else ""}'
