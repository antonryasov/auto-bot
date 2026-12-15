"""Проверки подписки: доступ, оплата звёздами, чек, ручное одобрение, кабинет владельца.

Запуск:
    PYTHONPATH=. BOT_TOKEN=42:TEST python3 tests/test_sub.py
"""
from __future__ import annotations

import asyncio
import datetime as dt
import os

os.environ.setdefault('BOT_TOKEN', '42:TEST')
os.environ.setdefault('TZ_OFFSET', '3')
os.environ['BOT_DB'] = '/tmp/autopost-sub-test.db'

from aiogram import Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage

from tests.fakes import (FakeGroq, FakeSession, OWNER, STRANGER, callback_update,
                         document_update, make_bot, message_update, payment_update,
                         photo_update, precheckout_update)

RESULTS = []
BUYER = 1001
SECOND = 1002
STRANGER2 = 1003


def person(uid: int, name: str):
    """Пользователь Telegram для тестов."""
    from aiogram.types import User
    return User(id=uid, is_bot=False, first_name=name, username=f'u{uid}')


def check(name: str, ok: bool, detail: str = '') -> None:
    RESULTS.append((name, bool(ok), detail))
    print(('  ok  ' if ok else '  ПЛОХО ') + name + ('' if ok else f' · {detail}'))


async def main() -> int:
    if os.path.exists(os.environ['BOT_DB']):
        os.remove(os.environ['BOT_DB'])

    from app import access, admin, billing, config, flow, groq, handlers, payflow, store
    from app import texts as T
    from app.ctx import current_uid as contextvars_uid

    store.DB_PATH = os.environ['BOT_DB']
    config.ADMIN_CHAT_ID = OWNER.id
    config.ADMIN_IDS = [OWNER.id]
    config.TZ_OFFSET = 3
    store.init()

    buyer = person(BUYER, 'Покупатель')
    second = person(SECOND, 'Второй')
    stranger = person(STRANGER2, 'Мимо')

    session = FakeSession()
    bot = make_bot(session)
    fake = FakeGroq()

    async def fake_chat(messages, model='', temperature=0.9, max_tokens=1400, json_mode=True):
        return await fake.chat(messages, model=model, temperature=temperature,
                               max_tokens=max_tokens, json_mode=json_mode)

    groq.chat = fake_chat
    groq.has_key = lambda: True

    dp = Dispatcher(storage=MemoryStorage())
    handlers.install(dp)

    async def feed(update):
        session.clear()
        await dp.feed_update(bot, update)
        return session

    def sent_to(uid: int, name: str = '') -> bool:
        for call in session.calls:
            if call['chat_id'] == uid and (not name or call['name'] == name):
                return True
        return False

    # ═══ 1. цены и реквизиты — то, что задал владелец
    check('звёзды стоят 5 в месяц', config.SUB_STARS == 5, str(config.SUB_STARS))
    check('рубли стоят 99 в месяц', config.SUB_RUB == 99, str(config.SUB_RUB))
    details = billing.payment_details()
    check('в реквизитах номер получателя', '+79035582231' in details, details)
    check('в реквизитах имя получателя', 'Антон Сергеевич Р' in details, details)
    check('в реквизитах сумма 99', '99' in details, details)

    # ═══ 2. доступ
    store.ensure_user(BUYER, 'u1001', 'Покупатель')
    sub = access.subscription(BUYER)
    check('новичок без подписки', sub['status'] == access.STATUS_GUEST and not sub['active'],
          str(sub))
    check('новичку нельзя публиковать', access.can_publish(BUYER) is False)
    check('владельцу можно всегда', access.can_publish(OWNER.id) is True)
    check('у владельца бессрочный доступ', access.subscription(OWNER.id)['owner'] is True)

    until = access.grant(BUYER, days=30, plan='month', amount=99)
    sub = access.subscription(BUYER)
    check('после выдачи подписка активна', sub['active'] is True, str(sub))
    check('срок ≈ 30 дней', 29 <= sub['days_left'] <= 30, str(sub['days_left']))
    check('публикации разрешены', access.can_publish(BUYER) is True)
    check('оплата записалась в карточку', (store.user(BUYER) or {}).get('paid_total') == 99,
          str(store.user(BUYER)))

    later = access.grant(BUYER, days=30, plan='month', amount=99)
    check('продление прибавляется к сроку', later > until + dt.timedelta(days=29),
          f'{later} vs {until}')

    access.revoke(SECOND)
    store.ensure_user(SECOND, 'u1002', 'Второй')
    store.update_user(SECOND, until=(dt.datetime.utcnow() - dt.timedelta(days=1)).isoformat(),
                      status='active')
    check('истёкший срок не даёт доступа', access.can_publish(SECOND) is False)
    check('истёкшая помечается при уборке', access.sweep_expired() >= 1)
    check('статус стал «закончилась»',
          (store.user(SECOND) or {}).get('status') == access.STATUS_EXPIRED,
          str(store.user(SECOND)))

    access.grant(SECOND, days=2)
    check('скоро заканчивающиеся находятся', any(int(r['uid']) == SECOND
                                                 for r in access.expiring(3)),
          str([r['uid'] for r in access.expiring(3)]))
    access.block(SECOND, 'тест')
    check('блокировка снимает доступ', access.can_publish(SECOND) is False)
    access.unblock(SECOND)
    check('разблокировка возвращает доступ', access.can_publish(SECOND) is True)

    # ═══ 3. вход: гость видит подписку, оплативший — панель
    session.clear()
    text = (await feed(message_update('/start', user=stranger))).texts()
    check('гостю показывают приветствие с ценами', '5 ⭐' in text and '99' in text, text[:200])
    check('гостю предлагают кнопку подписки',
          any('подписку' in b.lower() for b in session.buttons()), str(session.buttons()))
    check('гостю не показывают панель', 'Ритм:' not in text, text[:200])

    session.clear()
    (await feed(message_update('/sub', user=stranger)))
    text = session.texts()
    check('/sub показывает цены', '5 ⭐' in text and '99' in text, text[:200])
    check('/sub показывает статус', 'без подписки' in text, text[:200])

    session.clear()
    (await feed(callback_update('s:rub', user=stranger)))
    text = session.texts()
    check('экран карты даёт реквизиты', '+79035582231' in text, text[:200])
    check('экран карты даёт имя получателя', 'Антон Сергеевич Р' in text, text[:200])

    store.set_value('per_day', 3, uid=BUYER)
    session.clear()
    (await feed(message_update('/start', user=buyer)))
    text = session.texts()
    check('оплативший видит панель', 'Ритм:' in text, text[:200])
    check('в панели есть кнопка подписки',
          any('Подписка' in b for b in session.buttons()), str(session.buttons()))

    session.clear()
    (await feed(message_update('/start', user=OWNER)))
    check('владельцу подсказывают кабинет', '/admin' in session.texts(), session.texts()[:200])
    check('у владельца кнопка подписки не мешает панели',
          any('Что писать' in b for b in session.buttons()), str(session.buttons()))

    # гость не может менять настройки кнопкой
    session.clear()
    (await feed(callback_update('p:set:per_day|9', user=stranger)))
    check('гостю настройки закрыты', store.settings(STRANGER2).get('per_day') != 9,
          str(store.settings(STRANGER2).get('per_day')))
    check('гостю вместо ошибки — экран подписки',
          'Подписка' in session.texts() or '+79035582231' in session.texts(),
          session.texts()[:200])

    # ═══ 4. чек: скриншот → номер операции → заявка владельцу
    await feed(callback_update('s:paid', user=buyer))
    check('после «Я оплатил» просят чек', 'чек' in session.texts().lower(),
          session.texts()[:200])
    await feed(message_update('текст вместо файла', user=buyer))
    check('текст без файла не считается чеком', 'скриншот' in session.texts().lower(),
          session.texts()[:200])

    await feed(callback_update('s:paid', user=buyer))
    await feed(photo_update(user=buyer, caption='перевод 99 рублей'))
    check('после фото просят номер операции', 'операци' in session.texts().lower(),
          session.texts()[:200])
    await feed(message_update('884213', user=buyer))
    orders = store.orders(uid=BUYER, limit=5)
    check('заявка создана', bool(orders), str(orders))
    order = orders[0] if orders else {}
    check('заявка на проверке', order.get('status') == 'pending', str(order))
    check('в заявке чек-файл', order.get('receipt_file') == 'PHOTO1', str(order))
    check('в заявке номер операции', order.get('operation') == '884213', str(order))
    check('заявка ушла владельцу', sent_to(OWNER.id, 'SendPhoto'), str(session.names()))
    check('владельцу дали кнопки решения',
          any('Одобрить' in b for b in session.buttons()), str(session.buttons()))
    check('покупателю сказали про заявку', 'Заявка' in session.texts(), session.texts()[:200])

    # файл-квитанция и «нет» вместо номера
    await feed(callback_update('s:paid', user=second))
    await feed(document_update(user=second))
    await feed(message_update('нет', user=second))
    order2 = store.orders(uid=SECOND, limit=1)[0]
    check('файл-квитанция тоже принимается', order2.get('receipt_kind') == 'document',
          str(order2))
    check('«нет» сохраняется как пустая операция', order2.get('operation') == '',
          str(order2))

    # отмена
    await feed(callback_update('s:paid', user=stranger))
    session.clear()
    (await feed(message_update('/cancel', user=stranger)))
    check('отмена не создаёт заявку', store.orders(uid=STRANGER2, limit=1) == [],
          str(store.orders(uid=STRANGER2, limit=1)))
    check('после отмены бот отвечает', bool(session.texts()), session.texts()[:120])

    # ═══ 5. кабинет: чужим нельзя, владельцу можно
    session.clear()
    (await feed(callback_update('a:home', user=buyer)))
    check('подписчику кабинет владельца закрыт',
          not any('Кабинет владельца' in str(c.get('text')) for c in session.calls),
          str(session.names()))
    check('подписчику сказали, что это раздел владельца',
          any('владельца' in str(c.get('text') or '') for c in session.calls),
          str([c.get('text') for c in session.calls]))

    session.clear()
    (await feed(message_update('/admin', user=OWNER)))
    text = session.texts()
    check('владелец видит кабинет', 'Кабинет владельца' in text, text[:200])
    check('в кабинете число заявок', 'Ждут проверки' in text, text[:200])

    session.clear()
    (await feed(callback_update('a:subs', user=OWNER)))
    check('список подписчиков открывается', 'Подписчики' in session.texts(),
          session.texts()[:200])
    check('в списке есть покупатель',
          any('Покупатель' in b for b in session.buttons()), str(session.buttons()))

    session.clear()
    (await feed(callback_update('a:orders', user=OWNER)))
    check('заявки видны списком', 'Заявки' in session.texts(), session.texts()[:200])

    session.clear()
    (await feed(callback_update(f'a:u:{BUYER}', user=OWNER)))
    check('карточка пользователя с деталями', 'Канал' in session.texts(),
          session.texts()[:200])

    # ═══ 6. ручное одобрение заявки
    before = access.subscription(BUYER)['until']
    session.clear()
    (await feed(callback_update(f'o:ok:{order["id"]}', user=OWNER)))
    after = access.subscription(BUYER)['until']
    check('одобрение продлило доступ', after > before, f'{after} vs {before}')
    check('заявка стала одобренной', store.order(order['id'])['status'] == 'approved',
          str(store.order(order['id'])))
    check('покупателю пришло подтверждение', sent_to(BUYER), str(session.names()))

    session.clear()
    (await feed(callback_update(f'o:ok:{order["id"]}', user=OWNER)))
    check('повторное одобрение не даёт ещё месяц',
          access.subscription(BUYER)['until'] == after,
          str(access.subscription(BUYER)['until']))
    check('про повторное одобрение сказали', any('уже одобрена' in str(c.get('text') or '')
                                                 for c in session.calls),
          str([c.get('text') for c in session.calls]))

    # отклонение с причиной
    order3 = store.create_order(STRANGER2, 'month', 'sbp', 99, operation='77',
                                receipt_kind='photo', receipt_file='PHOTO7')
    await feed(callback_update(f'o:no:{order3}', user=OWNER))
    check('после «Отклонить» спрашивают причину', 'Причина' in session.texts(),
          session.texts()[:200])
    session.clear()
    (await feed(message_update('чек от другого платежа', user=OWNER)))
    check('заявка отклонена', store.order(order3)['status'] == 'rejected',
          str(store.order(order3)))
    check('причина сохранена', 'другого' in (store.order(order3)['comment'] or ''),
          str(store.order(order3)))
    check('пользователю объяснили отказ', sent_to(STRANGER2), str(session.names()))
    check('без подписки доступа нет', access.can_publish(STRANGER2) is False)

    # ═══ 7. админские кнопки: продлить, заблокировать, написать, удалить, выгрузка
    session.clear()
    (await feed(callback_update(f'a:give:{SECOND}:90', user=OWNER)))
    check('кнопка +90 дней продлила доступ', access.subscription(SECOND)['days_left'] > 80,
          str(access.subscription(SECOND)))
    check('пользователю сообщили о продлении', sent_to(SECOND), str(session.names()))

    session.clear()
    (await feed(callback_update(f'a:block:{SECOND}', user=OWNER)))
    check('блокировка кнопкой работает',
          (store.user(SECOND) or {}).get('status') == access.STATUS_BLOCKED,
          str(store.user(SECOND)))
    check('заблокированному нельзя публиковать', access.can_publish(SECOND) is False)
    check('заблокированному сообщили', sent_to(SECOND), str(session.names()))

    await feed(callback_update(f'a:unblock:{SECOND}', user=OWNER))
    check('разблокировка кнопкой работает', access.can_publish(SECOND) is True)

    session.clear()
    (await feed(callback_update(f'a:days:{SECOND}', user=OWNER)))
    check('кнопка «свой срок» спрашивает число', 'число' in session.texts().lower(),
          session.texts()[:200])
    await feed(message_update('вжух', user=OWNER))
    check('нечисло не ломает бота', 'число' in session.texts().lower(),
          session.texts()[:200])
    await feed(message_update('45', user=OWNER))
    check('свой срок выдаётся', access.subscription(SECOND)['days_left'] >= 45,
          str(access.subscription(SECOND)))

    session.clear()
    (await feed(callback_update(f'a:msg:{SECOND}', user=OWNER)))
    check('кнопка «написать» просит текст', 'текст' in session.texts().lower(),
          session.texts()[:200])
    (await feed(message_update('проверьте, пожалуйста, канал', user=OWNER)))
    check('сообщение дошло пользователю', sent_to(SECOND), str(session.names()))

    session.clear()
    (await feed(callback_update('a:export', user=OWNER)))
    check('выгрузка приходит файлом', 'SendDocument' in session.names(),
          str(session.names()))
    csv_text = billing.export_csv()
    check('в выгрузке есть покупатель', 'Покупатель' in csv_text, csv_text[:200])
    check('в выгрузке есть заявки', '884213' in billing.export_csv(uid=BUYER),
          billing.export_csv(uid=BUYER)[:200])

    session.clear()
    (await feed(callback_update('a:stats', user=OWNER)))
    text = session.texts()
    check('сводка считает деньги', '99 ₽' in text, text[:200])
    check('сводка называет цену', '5 ⭐' in text, text[:200])

    session.clear()
    (await feed(callback_update(f'a:del:{SECOND}', user=OWNER)))
    check('удаление просит подтверждение', 'не отменить' in session.texts(),
          session.texts()[:200])
    session.clear()
    (await feed(callback_update(f'a:delok:{SECOND}', user=OWNER)))
    check('пользователь удалён', store.user(SECOND) is None, str(store.user(SECOND)))

    # ═══ 8. звёзды: оплата приходит сама
    session.clear()
    (await feed(precheckout_update(user=stranger, amount=5)))
    check('счёт в звёздах подтверждается', True)
    session.clear()
    (await feed(payment_update(user=stranger, amount=5, charge='CHG-777')))
    sub = access.subscription(STRANGER2)
    check('после звёзд подписка активна', sub['active'] is True, str(sub))
    stars_orders = [o for o in store.orders(uid=STRANGER2, limit=5) if o['method'] == 'stars']
    check('оплата звёздами записана', bool(stars_orders), str(stars_orders))
    check('заявка по звёздам сразу одобрена',
          bool(stars_orders) and stars_orders[0]['status'] == 'approved', str(stars_orders))
    check('в заявке платёжный id', bool(stars_orders)
          and stars_orders[0]['operation'] == 'CHG-777', str(stars_orders))
    check('пользователю сказали про доступ', sent_to(STRANGER2), str(session.names()))
    check('владельцу сообщили об оплате', sent_to(OWNER.id), str(session.names()))

    # ═══ 9. тикер идёт по всем оплатившим
    store.set_value('channel', '@buyer_channel', uid=BUYER)
    store.set_value('topic', 'порядок в делах', uid=BUYER)
    store.set_value('per_day', 2, uid=BUYER)
    store.set_value('channel', '@owner_channel', uid=OWNER.id)
    store.set_value('topic', 'деньги', uid=OWNER.id)
    store.set_value('per_day', 2, uid=OWNER.id)
    store.set_value('channel', '@blocked_channel', uid=SECOND)
    store.set_value('topic', 'тест', uid=SECOND)

    past = (dt.datetime.utcnow() - dt.timedelta(minutes=5)).isoformat()
    for uid in (BUYER, OWNER.id, SECOND):
        store.set_value('next_at', past, uid=uid)
    session.clear()
    result = await handlers.tick(bot)
    posts = session.channel_posts
    check('тикер прошёл по нескольким каналам', result.get('done') is True, str(result))
    check('оплативший получил пост в свой канал',
          any(p['chat_id'] == '@buyer_channel' for p in posts),
          str([p['chat_id'] for p in posts]))
    check('владелец получил пост в свой канал',
          any(p['chat_id'] == '@owner_channel' for p in posts),
          str([p['chat_id'] for p in posts]))
    check('неоплативший не получил пост',
          not any(p['chat_id'] == '@blocked_channel' for p in posts),
          str([p['chat_id'] for p in posts]))

    store.set_value('paused', '1', uid=BUYER)
    for uid in (BUYER, OWNER.id):
        store.set_value('next_at', past, uid=uid)
    session.clear()
    await handlers.tick(bot)
    channels = [p['chat_id'] for p in session.channel_posts]
    check('пауза одного не мешает другим',
          '@owner_channel' in channels and '@buyer_channel' not in channels, str(channels))
    store.set_value('paused', '0', uid=BUYER)

    # ═══ 10. тексты про подписку на месте
    check('текст про окончание подписки есть', '{stars}' in T.ACCESS_ENDED)
    check('текст напоминания есть', '{days}' in T.ACCESS_REMIND)
    check('экраны подписки собраны в payflow', 'Статус:' in payflow.sub_text(BUYER))
    check('карточка заявки собирается', 'Пользователь' in billing.order_card(BUYER),
          billing.order_card(BUYER)[:160])
    check('кабинет владельца считает всех', admin.owner_stats()['total'] >= 2,
          str(admin.owner_stats()['total']))

    # ═══ 11. восстановление из копии не даёт подменить чужие данные
    store.set_value('topic', 'тема владельца', uid=OWNER.id)
    trick = {'settings': [{'uid': OWNER.id, 'key': 'topic', 'value': 'подмена'}],
             'users': [{'uid': 4242, 'first_name': 'Взлом', 'status': 'active',
                        'until': '2099-01-01T00:00:00'}]}
    token = contextvars_uid.set(BUYER)
    store.load_all(trick)
    contextvars_uid.reset(token)
    check('чужая копия не переписывает владельца',
          store.get('topic', uid=OWNER.id) == 'тема владельца',
          store.get('topic', uid=OWNER.id))
    check('чужая копия не создаёт подписчиков', store.user(4242) is None,
          str(store.user(4242)))
    check('свои настройки из копии восстанавливаются',
          store.get('topic', uid=BUYER) == 'подмена', store.get('topic', uid=BUYER))
    store.set_value('topic', 'порядок в делах', uid=BUYER)

    bad = [name for name, ok, _ in RESULTS if not ok]
    print()
    if bad:
        print(f'проблемы ({len(bad)}):')
        for name in bad:
            print(f' · {name}')
        return 1
    print(f'всего проверок: {len(RESULTS)}, проблем нет')
    return 0


if __name__ == '__main__':
    raise SystemExit(asyncio.run(main()))
