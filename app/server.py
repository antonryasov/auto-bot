"""Веб-сервис: вебхук Telegram + тикер расписания + /health для проверки.

Тикер каждые 30 секунд смотрит, не наступил ли слот: наступил — ИИ пишет пост,
бот публикует. Ничего внешнего для этого не нужно.
"""
from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import hashlib
import hmac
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
from urllib.parse import unquote

from . import config, flow, handlers, menu, persist, schedule, store

# реальное состояние связи, а не предположения по переменным окружения
WEBHOOK_STATE: dict = {'mode': '', 'url': '', 'pending': 0,
                       'set_error': '', 'tg_error': '', 'secret': ''}

log = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO,
                    format='%(asctime)s %(levelname)s %(name)s: %(message)s')


def mode() -> str:
    """Вебхук — если знаем свой публичный адрес, иначе опрос Telegram (работает везде)."""
    return 'webhook' if config.PUBLIC_URL else 'polling'


def webhook_state() -> dict:
    state = dict(WEBHOOK_STATE)
    state['mode'] = WEBHOOK_STATE.get('mode') or mode()
    state['public_url'] = config.PUBLIC_URL
    return state


async def set_transport(bot: Bot, app: web.Application) -> str:
    """Настроить связь с Telegram: вебхук, при неудаче — опрос. Возвращает режим."""
    if mode() == 'polling':
        log.info('публичный адрес не задан — работаю опросом Telegram (вебхук не нужен)')
        with contextlib.suppress(Exception):
            await bot.delete_webhook(drop_pending_updates=False)
        WEBHOOK_STATE['mode'] = 'polling'
        return 'polling'

    url = config.PUBLIC_URL + '/webhook'
    secret = config.webhook_secret()
    if config.secret_was_cleaned():
        log.warning('WEBHOOK_SECRET содержал символы, которые Telegram не принимает — '
                    'использую очищенное значение')
    attempts = []
    if secret:
        attempts.append(('с секретом', {'secret_token': secret}))
    attempts.append(('без секрета', {}))

    for label, extra in attempts:
        kwargs = {'drop_pending_updates': True,
                  'allowed_updates': ['message', 'callback_query'], **extra}
        try:
            await bot.set_webhook(url, **kwargs)
            WEBHOOK_STATE.update({'mode': 'webhook', 'url': url, 'set_error': '',
                                  'secret': 'да' if secret else 'нет'})
            log.info('вебхук установлен (%s): %s', label, url)
            return 'webhook'
        except Exception as e:  # noqa: BLE001
            reason = str(e)[:200]
            WEBHOOK_STATE['set_error'] = f'{label}: {reason}'
            log.error('вебхук НЕ установлен (%s, %s): %s', label, url, reason)

    log.warning('перехожу на опрос Telegram — сообщения будут доходить и так')
    with contextlib.suppress(Exception):
        await bot.delete_webhook(drop_pending_updates=False)
    WEBHOOK_STATE['mode'] = 'polling'
    WEBHOOK_STATE.setdefault('secret', 'нет')
    app['poller'] = asyncio.create_task(poller(bot, app['dp'], app['poll_state']))
    return 'polling'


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
            WEBHOOK_STATE['tg_error'] = f'опрос: {type(e).__name__}: {str(e)[:120]}'
            await asyncio.sleep(5)


async def refresh_webhook(bot: Bot) -> dict:
    """Спросить у Telegram, как он видит вебхук. Ошибку установки не затираем."""
    try:
        info = await bot.get_webhook_info()
        WEBHOOK_STATE.update({'url': getattr(info, 'url', '') or '',
                              'pending': int(getattr(info, 'pending_update_count', 0) or 0),
                              'tg_error': (getattr(info, 'last_error_message', '') or '')[:200]})
    except Exception as e:  # noqa: BLE001
        WEBHOOK_STATE['tg_error'] = f'{type(e).__name__}: {str(e)[:120]}'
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
            + f' · {html.escape(webhook_state()["mode"])}'
            + (f' · вебхук {html.escape(WEBHOOK_STATE["url"])}'
               if WEBHOOK_STATE['url'] else '') + '</p>'
            f'<p>Ошибка установки: {html.escape(WEBHOOK_STATE["set_error"] or "нет")}</p>'
            f'<p>Ошибка Telegram: {html.escape(WEBHOOK_STATE["tg_error"] or "нет")}</p>'
            '<hr><p><b>Адреса сервиса</b><br>'
            '<code>/health</code> — техническое состояние<br>'
            '<code>/cron?key=КЛЮЧ</code> — пинг «не спать» (ключ — это CRON_SECRET)<br>'
            '<code>/webhook</code> — приём обновлений Telegram</p>'
            + ('<p>Пинг для cron-job.org:<br>'
               f'<code>{html.escape(config.PUBLIC_URL)}/cron?key=ВСТАВЬТЕ_CRON_SECRET</code></p>'
               if config.PUBLIC_URL else ''))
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
        'cron': {'set': bool(config.cron_secret()),
                 'length': len(config.cron_secret()),
                 'url_ready': bool(config.ping_url())},
        'subscription': subscription_state(),
    })


def subscription_state() -> dict:
    """Сколько людей пользуются ботом и сколько заявок ждут проверки."""
    from . import access
    try:
        rows = store.users(limit=1000)
        active = sum(1 for row in rows if access.subscription(int(row['uid']))['active'])
        return {'users': len(rows), 'active': active,
                'pending_orders': store.count_orders('pending'),
                'price_stars': config.SUB_STARS, 'price_rub': config.SUB_RUB,
                'days': config.SUB_DAYS}
    except Exception as e:  # noqa: BLE001
        return {'error': str(e)[:120]}


def _clean_key(value: str) -> str:
    """Привести ключ из адреса к сравнимому виду: %-кодировка, пробелы, кавычки."""
    return unquote(str(value or '')).strip().strip('"').strip("'").strip()


async def cron(request: web.Request) -> web.Response:
    """Пинг «не спать» + шанс догнать пропущенный слот."""
    expected = config.cron_secret()
    given = ''
    for name in ('key', 'secret', 'token'):
        if name in request.query:
            given = _clean_key(request.query.get(name, ''))
            break
    if expected and not hmac.compare_digest(given.encode(), expected.encode()):
        hint = ('ключ из адреса не совпал с переменной CRON_SECRET. Откройте Render → '
                'Environment → CRON_SECRET и скопируйте значение целиком. Готовый адрес '
                'присылает бот по команде /ping')
        if not given:
            hint = ('в адресе нет ключа. Нужен вид /cron?key=ВАШ_CRON_SECRET — '
                    'готовый адрес присылает бот по команде /ping')
        return web.json_response({'ok': False, 'error': 'нет ключа', 'hint': hint,
                                  'key_expected_length': len(expected),
                                  'key_given_length': len(given)}, status=403)
    bot: Bot = request.app['bot']
    result = await handlers.tick(bot)
    return web.json_response({'ok': True, 'tick': jsonable(result),
                              'stats': store.stats()})


async def forgot_cron(request: web.Request) -> web.Response:
    """Типичная опечатка в адресе пинга: /key=... вместо /cron?key=...

    Не отдаём 404, а переводим на правильный адрес — иначе человек правит URL наугад.
    """
    tail = request.match_info.get('tail', '')
    raise web.HTTPMovedPermanently(location=f'/cron?key={tail}')


async def webhook(request: web.Request) -> web.Response:
    secret = config.webhook_secret()
    if secret and request.headers.get('X-Telegram-Bot-Api-Secret-Token') != secret:
        return web.json_response({'ok': False}, status=403)
    bot: Bot = request.app['bot']
    dp: Dispatcher = request.app['dp']
    data = await request.json()
    with contextlib.suppress(Exception):
        await dp.feed_update(bot, Update.model_validate(data, context={'bot': bot}))
    return web.json_response({'ok': True})


async def heal_once(bot: Bot, app: web.Application) -> bool:
    """Повторная попытка поставить вебхук, если работает опрос.

    Нужна, когда причина сбоя была временной: неверный секрет, перезапуск Render,
    моргнувшая сеть. Раз в 10 минут пробуем снова — и возвращаемся на вебхук.
    """
    if WEBHOOK_STATE.get('mode') != 'polling' or not config.PUBLIC_URL:
        return False
    url = config.PUBLIC_URL + '/webhook'
    secret = config.webhook_secret()
    kwargs = {'drop_pending_updates': False,
              'allowed_updates': ['message', 'callback_query']}
    if secret:
        kwargs['secret_token'] = secret
    try:
        await bot.set_webhook(url, **kwargs)
    except Exception as e:  # noqa: BLE001
        WEBHOOK_STATE['set_error'] = f'повторная попытка: {str(e)[:160]}'
        return False
    app['poll_state']['stop'] = True
    if app.get('poller'):
        with contextlib.suppress(Exception):
            app['poller'].cancel()
    if app.get('healer'):
        with contextlib.suppress(Exception):
            app['healer'].cancel()
        app['poller'] = None
    WEBHOOK_STATE.update({'mode': 'webhook', 'url': url, 'set_error': ''})
    log.info('вебхук установлен повторной попыткой — опрос остановлен')
    return True


async def healer(bot: Bot, app: web.Application) -> None:
    while True:
        await asyncio.sleep(600)
        try:
            await heal_once(bot, app)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            log.warning('повторная установка вебхука: %s', e)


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
    app['healer'] = asyncio.create_task(healer(bot, app))
    if not config.cron_secret():
        log.warning('CRON_SECRET не задан — адрес /cron открыт для всех. Для пинга '
                    'из cron-job.org добавьте переменную CRON_SECRET в Render')
    await set_transport(bot, app)
    await refresh_webhook(bot)


async def on_cleanup(app: web.Application) -> None:
    app['poll_state']['stop'] = True
    with contextlib.suppress(Exception):
        app['ticker'].cancel()
    if app.get('poller'):
        with contextlib.suppress(Exception):
            app['poller'].cancel()
    if app.get('healer'):
        with contextlib.suppress(Exception):
            app['healer'].cancel()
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
    app.router.add_get('/key={tail}', forgot_cron)
    app.router.add_post('/webhook', webhook)
    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)
    return app


def main() -> None:
    web.run_app(build_app(), host='0.0.0.0', port=int(os.environ.get('PORT', '8080')))


if __name__ == '__main__':
    main()
