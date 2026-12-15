"""Меню команд и описания бота — ставятся при запуске, руками настраивать не нужно."""
from __future__ import annotations

import logging

COMMANDS = [
    ('start', 'Панель управления'),
    ('now', 'Опубликовать прямо сейчас'),
    ('test', 'Пример поста без публикации'),
    ('next', 'Когда следующий пост'),
    ('pause', 'Пауза'),
    ('resume', 'Продолжить'),
    ('stats', 'Итоги'),
    ('schedule', 'Ритм публикаций'),
    ('channel', 'Канал'),
    ('topic', 'Тематика постов'),
    ('diag', 'Диагностика: почему молчит'),
    ('backup', 'Копия настроек'),
    ('restore', 'Восстановить из копии'),
    ('help', 'Как это работает'),
]


async def install(bot, admin_id: int = 0) -> None:
    from aiogram.types import BotCommand, BotCommandScopeChat, BotCommandScopeDefault
    log = logging.getLogger(__name__)
    commands = [BotCommand(command=c, description=d) for c, d in COMMANDS]
    try:
        await bot.set_my_commands(commands, scope=BotCommandScopeDefault())
    except Exception as e:  # noqa: BLE001
        log.warning('меню не обновилось: %s', e)
    if admin_id:
        try:
            await bot.set_my_commands(commands,
                                      scope=BotCommandScopeChat(chat_id=int(admin_id)))
        except Exception as e:  # noqa: BLE001
            log.warning('меню владельца не обновилось: %s', e)
    from . import texts as T
    try:
        await bot.set_my_description(description=T.DESCRIPTION)
        await bot.set_my_short_description(short_description=T.SHORT)
    except Exception as e:  # noqa: BLE001
        log.warning('описание не обновилось: %s', e)
