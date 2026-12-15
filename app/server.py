"""Веб-сервис: вебхук Telegram + тикер расписания + /health для проверки.

Тикер каждые 30 секунд смотрит, не наступил ли слот: наступил — ИИ пишет пост,
бот публикует. Ничего внешнего для этого не нужно.
"""
from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import html
import json
import logging
import os

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import Update
from aiohttp import web

from . import config, flow, handlers, menu, persist, schedule, store

WEBHOOK_STATE: dict = {'mode': '', 'url': '', 'pending': 0, 'error': ''}

log = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO,
                    format='%(asctime)s %(levelname)s %(name)s: %(message)s')


def mode() -> str:
    """Вебхук — если знаем свой публичный адрес, иначе опрос Telegram (работает везде)."""
    return 'webhook' if config.PUBLIC_URL else 'polling'


def webhook_state() -> dict:
    return dict(WEBHOOK_STATE, mode=mode(), public_url=config.PUBLIC_URL,
                secret=bool(config.WEBHOOK_SECRET))


async def poll_once(bot: Bot, dp: Dispatcher, offset: int = 0) -> int:
    """Один заход в Telegram за обновлениями. Возвращает новый offset."""
    updates = await bot.get_updates(offset=offset or None, timeout=25,
                                    allowed_updates=['message', 'callback_query'])
    for update in updates:
        offset = max(offset, update.update_id + 1)
        with contextlib.suppress(Exception):
            await dp.feed_update(bot, update)
    return offset


async def poller(bot: Bot, dp: Dispatcher, state: dict) -> None:
    offset = 0
    while not state.get('stop'):
        try:
            before = offset
            offset = await poll_once(bot, dp, offset)
            # пауза обязательна: без неё цикл крутится вхолостую и не даёт работать
            # остальным задачам (тикеру, вебхуку), да и Telegram не любит частые запросы
            await asyncio.sleep(0.5 if offset != before else 1.0)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            log.warning('поллинг: %s', e)
            WEBHOOK_STATE['error'] = f'{type(e).__name__}: {str(e)[:120]}'
            await asyncio.sleep(5)


async def refresh_webhook(bot: Bot) -> dict:
    """Спросить у Telegram, как он видит вебхук — это и есть главная диагностика."""
    try:
        info = await bot.get_webhook_info()
        WEBHOOK_STATE.update({'url': getattr(info, 'url', '') or '',
                              'pending': int(getattr(info, 'pending_update_count', 0) or 0),
                              'error': (getattr(info, 'last_error_message', '') or '')[:200]})
    except Exception as e:  # noqa: BLE001
        WEBHOOK_STATE['error'] = f'{type(e).__name__}: {str(e)[:120]}'
    return webhook_state()


def jsonable(value):
    """Привести ответ тикера к JSON-виду: внутри бывают даты и модели aiogram."""
    try:
        return json.loads(json.dumps(value, ensure_ascii=False, default=str))
    except (TypeError, ValueError):
        return {'raw': str(value)[:400]}


async def index(request: web.Request) -> web.Response:
    settings = store.settings()
    stats = store.stats()
    body = ('<h1>ШТАБ · Автопостинг</h1>'
            f'<p>Версия: <code>{html.escape(config.BUILD)}</code></p>'
            f'<p>Канал: <code>{html.escape(settings["channel"] or "не выбран")}</code></p>'
            f'<p>Тема: {html.escape(settings["topic"] or "не задана")}</p>'
            f'<p>Ритм: {html.escape(schedule.describe(settings))}</p>'
            f'<p>Следующий пост: {html.escape(flow.next_slot_text(settings))}</p>'
            f'<p>Опубликовано: сегодня {stats["published_today"]} · '
            f'всего {stats["published_all"]}</p>'
            f'<p>Связь с Telegram: {mode()}'
            + (f' · вебхук {html.escape(WEBHOOK_STATE["url"] or "не установлен")}'
               if mode() == 'webhook' else ' · опрос Telegram (вебхук не нужен)') + '</p>'
            f'<p>Ошибка связи: {html.escape(WEBHOOK_STATE["error"] or "нет")}</p>')
    return web.Response(text=body, content_type='text/html')


async def health(request: web.Request) -> web.Response:
    settings = store.settings()
    return web.json_response({
        'ok': True, 'build': config.BUILD,
        'channel': settings['channel'], 'topic': settings['topic'][:80],
        'paused': settings['paused'], 'approve': settings['approve'],
        'rhythm': schedule.describe(settings),
        'next_at': settings['next_at'],
        'settings': {'per_day': settings['per_day'], 'from_time': settings['from_time'],
                     'to_time': settings['to_time'], 'interval_min': settings['interval_min'],
                     'days': settings['days'], 'model': settings['model'] or config.GROQ_MODEL,
                     'rubrics': settings['rubrics'], 'temperature': settings['temperature']},
        'stats': store.stats(), 'memory': persist.status(),
        'transport': webhook_state(),
        'groq': {'key': bool(config.GROQ_API_KEY),
                 'model': settings['model'] or config.GROQ_MODEL},
    })


async def cron(request: web.Request) -> web.Response:
    """Пинг «не спать» + шанс догнать пропущенный слот."""
    key = request.query.get('key', '')
    if config.CRON_SECRET and key != config.CRON_SECRET:
        return web.json_response({'ok': False, 'error': 'нет ключа'}, status=403)
    bot: Bot = request.app['bot']
    result = await handlers.tick(bot)
    return web.json_response({'ok': True, 'tick': jsonable(result),
                              'stats': store.stats()})


async def webhook(request: web.Request) -> web.Response:
    chat_id = request.match_info.get('chat_id') if 'chat_id' in request.match_info else None
    secret = config.WEBHOOK_SECRET
    if secret and request.headers.get('X-Telegram-Bot-Api-Secret-Token') != secret:
        return web.json_response({'ok': False}, status=403)
    bot: Bot = request.app['bot']
    dp: Dispatcher = request.app['dp']
    data = await request.json()
    with contextlib.suppress(Exception):
        await dp.feed_update(bot, Update.model_validate(data, context={'bot': bot}))
    return web.json_response({'ok': True})


async def ticker(bot: Bot) -> None:
    step = 0
    while True:
        try:
            await handlers.tick(bot)
        except Exception as e:  # noqa: BLE001
            log.warning('тикер: %s', e)
        step += 1
        if step % 4 == 0:
            with contextlib.suppress(Exception):
                await persist.push('по расписанию')
        await asyncio.sleep(config.TICK_SECONDS)


async def on_startup(app: web.Application) -> None:
    store.init()
    restored = await persist.restore_if_empty()
    log.info('память: %s', restored)
    bot: Bot = app['bot']
    settings = store.settings()
    if not settings.get('next_at'):
        store.set_value('next_at', flow.plan_next(settings))
    with contextlib.suppress(Exception):
        me = await bot.get_me()
        log.info('запущен @%s', me.username)
    with contextlib.suppress(Exception):
        await menu.install(bot, config.ADMIN_CHAT_ID)
    app['ticker'] = asyncio.create_task(ticker(bot))
    app['poller'] = None
    app['poll_state'] = {'stop': False}
    if mode() == 'webhook':
        url = config.PUBLIC_URL + '/webhook'
        try:
            kwargs = {'drop_pending_updates': True,
                      'allowed_updates': ['message', 'callback_query']}
            if config.WEBHOOK_SECRET:
                kwargs['secret_token'] = config.WEBHOOK_SECRET
            await bot.set_webhook(url, **kwargs)
            log.info('вебхук установлен: %s', url)
        except Exception as e:  # noqa: BLE001
            log.error('вебхук НЕ установлен (%s): %s — перехожу на опрос Telegram', url, e)
            WEBHOOK_STATE['error'] = f'вебхук не установлен: {str(e)[:150]}'
            app['poller'] = asyncio.create_task(poller(bot, app['dp'], app['poll_state']))
    else:
        log.info('публичный адрес не задан — работаю опросом Telegram (вебхук не нужен)')
        with contextlib.suppress(Exception):
            await bot.delete_webhook(drop_pending_updates=False)
        app['poller'] = asyncio.create_task(poller(bot, app['dp'], app['poll_state']))
    await refresh_webhook(bot)


async def on_cleanup(app: web.Application) -> None:
    app['poll_state']['stop'] = True
    with contextlib.suppress(Exception):
        app['ticker'].cancel()
    if app.get('poller'):
        with contextlib.suppress(Exception):
            app['poller'].cancel()
    with contextlib.suppress(Exception):
        await persist.push('остановка', force=True)
    with contextlib.suppress(Exception):
        await app['bot'].session.close()


def build_app() -> web.Application:
    if not config.BOT_TOKEN:
        raise SystemExit('не задан BOT_TOKEN')
    store.DB_PATH = config.DB_PATH
    store.init()
    defaults = {'per_day': config.DEFAULT_PER_DAY, 'from_time': config.DEFAULT_FROM,
                'to_time': config.DEFAULT_TO}
    for key, value in defaults.items():
        if not store.get(key, ''):
            store.set_value(key, value)
    if not store.get('model'):
        store.set_value('model', config.GROQ_MODEL)
    bot = Bot(config.BOT_TOKEN, session=AiohttpSession(),
              default=DefaultBotProperties(parse_mode='HTML'))
    dp = Dispatcher(storage=MemoryStorage())
    handlers.install(dp)
    app = web.Application()
    app['bot'] = bot
    app['dp'] = dp
    app.router.add_get('/', index)
    app.router.add_get('/health', health)
    app.router.add_get('/cron', cron)
    app.router.add_post('/webhook', webhook)
    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)
    return app


def main() -> None:
    web.run_app(build_app(), host='0.0.0.0', port=int(os.environ.get('PORT', '8080')))


if __name__ == '__main__':
    main()
