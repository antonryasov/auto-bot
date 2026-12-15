"""Диагностика «почему бот молчит» — одной страницей, прямо в чате.

Собирает всё, что нужно для ответа: как бот связан с Telegram, жив ли ключ ИИ,
есть ли права в канале, что последнее сломалось.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import html

from aiogram import Bot

from . import channel as channel_mod
from . import config, flow, groq, schedule, store


def server_state() -> dict:
    """Реальное состояние связи из сервиса (без обращения к сети)."""
    try:
        from .server import webhook_state
        return webhook_state()
    except Exception:  # noqa: BLE001
        return {}


def esc(value) -> str:
    return html.escape(str(value if value is not None else ''))


async def transport(bot: Bot) -> dict:
    """Что Telegram думает про наш вебхук."""
    try:
        info = await bot.get_webhook_info()
        return {'ok': True, 'url': getattr(info, 'url', '') or '',
                'pending': int(getattr(info, 'pending_update_count', 0) or 0),
                'error': (getattr(info, 'last_error_message', '') or '')[:200],
                'mode': 'webhook' if config.PUBLIC_URL else 'polling',
                'public_url': config.PUBLIC_URL}
    except Exception as e:  # noqa: BLE001
        return {'ok': False, 'url': '', 'pending': 0,
                'error': f'{type(e).__name__}: {str(e)[:120]}',
                'mode': 'webhook' if config.PUBLIC_URL else 'polling',
                'public_url': config.PUBLIC_URL}


async def report(bot: Bot) -> str:
    settings = store.settings()
    stats = store.stats()
    lines = ['<b>Диагностика</b>']

    link = await transport(bot)
    runtime = server_state()
    if runtime.get('mode'):
        link['mode'] = runtime['mode']
    if link['mode'] == 'webhook':
        if link['url']:
            lines.append(f'Связь с Telegram: вебхук <code>{esc(link["url"])}</code>')
        else:
            lines.append('Связь с Telegram: <b>вебхук не установлен</b> — сообщения до '
                         'бота не доходят')
    else:
        lines.append('Связь с Telegram: опрос (вебхук не нужен) — этот режим работает '
                     'на любом сервере')
    if not link['ok']:
        lines.append(f'Проверка связи: <b>ошибка</b> {esc(link["error"])}')
    if runtime.get('set_error'):
        lines.append(f'Вебхук не установился: {esc(runtime["set_error"])}')
    if runtime.get('tg_error'):
        lines.append(f'Ошибка от Telegram: {esc(runtime["tg_error"])}')
    if runtime.get('mode') == 'polling' and runtime.get('set_error'):
        lines.append('Работаю опросом Telegram — сообщения доходят, это нормальный '
                     'запасной режим.')
    if link['pending']:
        lines.append(f'Ждут обработки: <b>{link["pending"]}</b> сообщений — значит Telegram '
                     'пишет, а сервис не отвечает (спит или падает)')

    lines.append('Ключ Groq: ' + ('есть' if groq.has_key() else '<b>нет</b> — добавьте '
                                  'GROQ_API_KEY в переменные сервера'))
    lines.append(f'Модель ИИ: <code>{esc(settings.get("model") or config.GROQ_MODEL)}</code>')

    if settings['channel']:
        ok, details = await channel_mod.verify(bot, settings['channel'])
        mark = 'ок' if ok else '<b>проблема</b>'
        lines.append(f'Канал <code>{esc(settings["channel"])}</code>: {mark} — '
                     f'{esc(details)}')
    else:
        lines.append('Канал: <b>не выбран</b> — панель → «📣 Канал»')

    lines.append('Тематика: ' + (esc(settings['topic'][:120]) if settings['topic']
                                 else '<b>не задана</b> — панель → «🧠 Что писать»'))
    lines.append('Жанры: ' + (', '.join(settings['rubrics']) or '<b>все выключены</b>'))
    lines.append(f'Ритм: {esc(schedule.describe(settings))}')
    lines.append('Состояние: ' + ('пауза' if settings['paused'] else 'работает')
                 + (' · черновики' if settings['approve'] else ''))
    lines.append(f'Следующий пост: {esc(flow.next_slot_text(settings))}')
    lines.append(f'Опубликовано: сегодня {stats["published_today"]} · всего '
                 f'{stats["published_all"]} · сбоев {stats["failed"]}')

    rows = [row for row in store.log_tail(30)
            if row['kind'] in ('ошибка ИИ', 'ошибка публикации', 'сбой тикера', 'повтор')][:3]
    if rows:
        lines.append('')
        lines.append('<b>Последние сбои</b>')
        for row in rows:
            moment = str(row['moment']).replace('T', ' ')[5:16]
            lines.append(f'· {moment} · {esc(row["kind"])}: {esc(row["note"])[:120]}')
    else:
        lines.append('Сбоев в журнале нет.')

    if config.ADMIN_CHAT_ID:
        lines.append('')
        lines.append(f'Ваш id в Telegram: <code>{config.ADMIN_CHAT_ID}</code>')
    return '\n'.join(lines)


async def quick_hint(bot: Bot) -> str:
    """Короткий ответ на «бот молчит» для /start, когда ничего не настроено."""
    link = await transport(bot)
    if link['mode'] == 'webhook' and not link['url']:
        return ('Сообщения до бота не доходят: вебхук не установлен. Откройте на сервере '
                '<code>/health</code> — в блоке transport будет причина. Чаще всего это '
                'неверный BOT_TOKEN или сервис не запустился.')
    return ''
