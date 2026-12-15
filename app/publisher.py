"""Публикация в канал: текст, опрос, квиз — и человеческое объяснение ошибок Telegram."""
from __future__ import annotations

import logging
from typing import Dict, Tuple

from aiogram import Bot

from . import store

log = logging.getLogger(__name__)


def explain(error: Exception) -> str:
    text = str(error)
    low = text.lower()
    if 'not enough rights' in low or 'not admin' in low:
        return ('бот не администратор канала или нет права «Публикация сообщений» — '
                'выдайте право в настройках канала')
    if 'chat not found' in low:
        return 'канал не найден: проверьте @имя и что бот добавлен в канал'
    if 'chat_write_forbidden' in low or 'forbidden' in low:
        return 'канал запретил публикацию: включите боту право публиковать'
    if 'too many requests' in low or 'retry after' in low:
        return 'Telegram просит подождать: слишком частые публикации, попробую позже'
    if 'chat_id is empty' in low or 'chat not specified' in low:
        return 'не указан канал — откройте панель и выберите канал'
    if 'message is too long' in low:
        return 'пост длиннее 4096 знаков — сократите объём в настройках ИИ'
    if 'wrong http url' in low or 'unsupported url' in low:
        return 'ссылка в тексте не понравилась Telegram — уберите её из CTA'
    if 'poll' in low and 'option' in low:
        return 'Telegram не принял варианты опроса (длина или число) — перегенерирую'
    return text[:180]


async def publish(bot: Bot, post: Dict) -> Tuple[bool, int, str]:
    """Опубликовать пост. Возвращает (успех, id сообщения, причина отказа)."""
    channel = store.settings(int(post.get('uid') or 0) or None)['channel']
    if not channel:
        return False, 0, 'канал не указан — откройте панель и пришлите @имя канала'
    kind = post.get('kind') or 'text'
    try:
        if kind == 'poll':
            sent = await bot.send_poll(channel, question=post['question'],
                                       options=post['options'], is_anonymous=True,
                                       question_parse_mode=None)
        elif kind == 'quiz':
            sent = await bot.send_poll(
                channel, question=post['question'], options=post['options'],
                type='quiz', correct_option_id=int(post.get('correct_option_id') or 0),
                explanation=(post.get('explanation') or None),
                is_anonymous=True, question_parse_mode=None,
                explanation_parse_mode=None)
        else:
            sent = await bot.send_message(channel, post.get('body') or '…',
                                          parse_mode=None,
                                          disable_web_page_preview=False)
        return True, int(getattr(sent, 'message_id', 0) or 0), ''
    except Exception as e:  # noqa: BLE001
        log.warning('публикация не удалась: %s', e)
        return False, 0, explain(e)
