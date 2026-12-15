"""Проверка веб-сервиса: страницы, /health, вебхук, защита секретами, тикер.

Запуск: PYTHONPATH=. BOT_TOKEN=42:TEST python3 tests/test_server.py
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import os

os.environ.setdefault('BOT_TOKEN', '42:TEST')
os.environ['WEBHOOK_SECRET'] = 'secret-123'
os.environ['CRON_SECRET'] = 'cron-123'
os.environ['PUBLIC_URL'] = ''
os.environ['BOT_DB'] = '/tmp/autopost-server.db'

from aiohttp.test_utils import TestClient, TestServer
from aiogram.types import Chat, Message, Update

from tests.fakes import FakeGroq, FakeSession, OWNER
from tests.test_core import RESULTS, check

OWNER_ID = OWNER.id


async def main() -> int:
    from app import config, groq, handlers, server, store

    store.DB_PATH = os.environ['BOT_DB']
    if os.path.exists(store.DB_PATH):
        os.remove(store.DB_PATH)

    fake = FakeGroq()

    async def fake_chat(messages, model='', temperature=0.9, max_tokens=1400, json_mode=True):
        return await fake.chat(messages, model=model, temperature=temperature,
                               max_tokens=max_tokens, json_mode=json_mode)

    groq.chat = fake_chat
    groq.has_key = lambda: True
    config.GROQ_API_KEY = 'gsk_test_key_only_for_tests'

    app = server.build_app()
    config.ADMIN_CHAT_ID = OWNER_ID
    config.ADMIN_IDS = [OWNER_ID]
    config.WEBHOOK_SECRET = 'secret-123'
    config.CRON_SECRET = 'cron-123'
    session = FakeSession()
    app['bot'].session = session
    store.set_many({'channel': '@nu_takoe_ot_antona',
                    'topic': 'малый бизнес: деньги и порядок',
                    'rubrics': 'useful,poll,quiz', 'approve': '0', 'paused': '0',
                    'per_day': '3', 'from_time': '10:00', 'to_time': '22:00'})

    async with TestClient(TestServer(app)) as client:
        resp = await client.get('/')
        body = await resp.text()
        check('страница открывается', resp.status == 200, str(resp.status))
        check('на странице имя бота', 'Автопостинг' in body, body[:120])
        check('на странице тема канала', 'малый бизнес' in body, body[:200])
        check('на странице ритм', 'в день' in body or 'мин' in body, body[:200])

        data = await (await client.get('/health')).json()
        check('/health отвечает ok', data.get('ok') is True)
        check('/health показывает модель ИИ', 'model' in data['settings'], str(data)[:200])
        check('/health показывает статистику', 'published_all' in data['stats'])
        check('/health знает про режим черновиков', data.get('approve') is False)

        check('без публичного адреса сервис работает опросом, а не вебхуком',
              data['transport']['mode'] == 'polling', str(data['transport'])[:160])
        check('в режиме опроса старый вебхук снят',
              'DeleteWebhook' in session.names(), str(session.names())[:200])
        check('/health показывает ключ Groq', data['groq']['key'] is True, str(data['groq']))
        check('/health различает ошибку установки и ошибку Telegram',
              'set_error' in data['transport'] and 'tg_error' in data['transport'],
              str(data['transport']))
        check('/health называет версию сборки с номером', data['build'].startswith('v'),
              data['build'])

        resp = await client.get('/cron', params={'key': 'не тот'})
        check('/cron без ключа отклонён', resp.status == 403, str(resp.status))
        resp = await client.get('/cron', params={'key': 'чужой'})
        payload = await resp.json()
        check('неверный ключ даёт 403 с подсказкой',
              resp.status == 403 and 'CRON_SECRET' in payload.get('hint', ''),
              str(payload)[:200])
        check('подсказка называет длину ожидаемого ключа',
              payload.get('key_expected_length') == len('cron-123'), str(payload)[:200])

        resp = await client.get('/cron', params={'key': ' "cron-123" '})
        check('лишние кавычки и пробелы в ключе прощаются', resp.status == 200,
              str(resp.status))

        resp = await client.get('/cron', params={'secret': 'cron-123'})
        check('ключ можно прислать параметром secret', resp.status == 200, str(resp.status))

        resp = await client.get('/cron')
        payload = await resp.json()
        check('без ключа в адресе подсказка про ?key=', '?key=' in payload.get('hint', ''),
              str(payload)[:200])

        check('/health рассказывает про ключ пинга',
              data['cron']['set'] is True and data['cron']['length'] == len('cron-123'),
              str(data['cron']))

        sub = data['subscription']
        check('/health показывает цены подписки',
              sub['price_stars'] == 5 and sub['price_rub'] == 99, str(sub))
        check('/health считает подписчиков и заявки',
              'users' in sub and 'active' in sub and 'pending_orders' in sub, str(sub))

        resp = await client.get('/cron', params={'key': 'cron-123'})
        payload = await resp.json()
        check('/cron с ключом работает', resp.status == 200, str(resp)[:160])
        check('/cron возвращает результат шага', 'tick' in payload, str(payload)[:200])
        check('/cron проходит по всем каналам', 'uids' in payload['tick'],
              str(payload['tick'])[:200])

        resp = await client.get('/key=secret-123', allow_redirects=False)
        check('опечатка /key=... переадресуется на /cron?key=...',
              resp.status in (301, 302, 307, 308) and 'cron?key=secret-123' in
              resp.headers.get('Location', ''), f"{resp.status} {resp.headers.get('Location')}")

        body = await (await client.get('/')).text()
        check('на главной написано, как собрать адрес пинга', '/cron?key=' in body,
              body[-260:])

        resp = await client.get('/чепуха')
        check('неизвестный адрес всё-таки 404', resp.status == 404, str(resp.status))

        resp = await client.post('/webhook', json={'update_id': 1})
        check('вебхук без секрета отклонён', resp.status == 403, str(resp.status))
        resp = await client.post('/webhook', json={'update_id': 1, 'мусор': True},
                                 headers={'X-Telegram-Bot-Api-Secret-Token': 'secret-123'})
        check('мусор в вебхуке не роняет сервис', resp.status == 200, str(resp.status))

        upd = Update(update_id=7, message=Message(
            message_id=1, date=dt.datetime.now(), chat=Chat(id=OWNER_ID, type='private'),
            from_user=OWNER, text='/start'))
        resp = await client.post('/webhook', json=json.loads(upd.model_dump_json()),
                                 headers={'X-Telegram-Bot-Api-Secret-Token': 'secret-123'})
        check('вебхук с секретом принят', resp.status == 200, str(resp.status))
        check('команда дошла до бота: панель отправлена',
              any('Автопостинг' in str(m.get('text')) for m in session.owner_messages),
              str(session.owner_messages)[:160])

        # слот наступил — тикер через /cron публикует пост
        session.clear()
        store.set_value('next_at', (dt.datetime.utcnow() - dt.timedelta(minutes=1)).isoformat())
        resp = await client.get('/cron', params={'key': 'чужой'})
        payload = await resp.json()
        check('неверный ключ даёт 403 с подсказкой',
              resp.status == 403 and 'CRON_SECRET' in payload.get('hint', ''),
              str(payload)[:200])
        check('подсказка называет длину ожидаемого ключа',
              payload.get('key_expected_length') == len('cron-123'), str(payload)[:200])

        resp = await client.get('/cron', params={'key': ' "cron-123" '})
        check('лишние кавычки и пробелы в ключе прощаются', resp.status == 200,
              str(resp.status))

        resp = await client.get('/cron', params={'secret': 'cron-123'})
        check('ключ можно прислать параметром secret', resp.status == 200, str(resp.status))

        resp = await client.get('/cron')
        payload = await resp.json()
        check('без ключа в адресе подсказка про ?key=', '?key=' in payload.get('hint', ''),
              str(payload)[:200])

        check('/health рассказывает про ключ пинга',
              data['cron']['set'] is True and data['cron']['length'] == len('cron-123'),
              str(data['cron']))

        resp = await client.get('/cron', params={'key': 'cron-123'})
        payload = await resp.json()
        check('наступивший слот публикует пост в канал', len(session.channel_posts) == 1,
              str(payload)[:200])
        check('счётчик публикаций вырос', store.stats()['published_all'] >= 1,
              str(store.stats()))

        # пауза: тикер ничего не публикует
        store.set_value('paused', '1')
        store.set_value('next_at', (dt.datetime.utcnow() - dt.timedelta(minutes=1)).isoformat())
        session.clear()
        await client.get('/cron', params={'key': 'cron-123'})
        check('на паузе тикер не публикует', not session.channel_posts)

    bad = [name for name, ok, _ in RESULTS if not ok]
    print()
    if bad:
        print(f'проблемы ({len(bad)}):')
        for name in bad:
            print(' ·', name)
        return 1
    print(f'всего проверок: {len(RESULTS)}, проблем нет')
    return 0


if __name__ == '__main__':
    raise SystemExit(asyncio.run(main()))
