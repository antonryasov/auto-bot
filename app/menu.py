"""Меню команд и описания бота — ставятся при запуске, руками настраивать не нужно.

У обычного пользователя набор короткий: панель, подписка, ритм, канал, тематика.
Владелец видит больше: диагностику, пинг «не спать», копии и кабинет подписчиков.
"""
from __future__ import annotations

import logging

USER_COMMANDS = [
    ('start', 'Панель управления'),
    ('sub', 'Подписка и оплата'),
    ('now', 'Опубликовать прямо сейчас'),
    ('test', 'Пример поста без публикации'),
    ('next', 'Когда следующий пост'),
    ('pause', 'Пауза'),
    ('resume', 'Продолжить'),
    ('stats', 'Итоги'),
    ('schedule', 'Ритм публикаций'),
    ('channel', 'Канал'),
    ('topic', 'Тематика постов'),
    ('me', 'Мой статус и срок'),
    ('help', 'Как это работает'),
]

OWNER_COMMANDS = USER_COMMANDS + [
    ('admin', 'Кабинет: подписчики и заявки'),
    ('diag', 'Диагностика: почему молчит'),
    ('ping', 'Адрес для пинга «не спать»'),
    ('backup', 'Копия настроек'),
    ('restore', 'Восстановить из копии'),
]

COMMANDS = OWNER_COMMANDS          # для совместимости с прежними вызовами


async def install(bot, admin_id: int = 0) -> None:
    from aiogram.types import BotCommand, BotCommandScopeChat, BotCommandScopeDefault
    log = logging.getLogger(__name__)
    common = [BotCommand(command=c, description=d) for c, d in USER_COMMANDS]
    try:
        await bot.set_my_commands(common, scope=BotCommandScopeDefault())
    except Exception as e:  # noqa: BLE001
        log.warning('меню не обновилось: %s', e)
    if admin_id:
        try:
            await bot.set_my_commands(
                [BotCommand(command=c, description=d) for c, d in OWNER_COMMANDS],
                scope=BotCommandScopeChat(chat_id=int(admin_id)))
        except Exception as e:  # noqa: BLE001
            log.warning('меню владельца не обновилось: %s', e)
    from . import texts as T
    try:
        await bot.set_my_description(description=T.DESCRIPTION)
        await bot.set_my_short_description(short_description=T.SHORT)
    except Exception as e:  # noqa: BLE001
        log.warning('описание не обновилось: %s', e)
