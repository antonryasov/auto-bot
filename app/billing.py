"""Оплата подписки: звёзды Telegram и ручная проверка чека по карте/СБП.

Звёзды приходят сами: Telegram присылает successful_payment, доступ выдаётся мгновенно.
Карта и СБП — по чеку: пользователь присылает скриншот и номер операции, заявка уходит
владельцу, тот одобряет или отклоняет.
"""
from __future__ import annotations

import contextlib
import html
import logging
from typing import Dict, Optional

from aiogram import Bot

from . import access, config, store

log = logging.getLogger(__name__)

METHOD_RU = {'stars': 'звёзды Telegram', 'card': 'карта', 'sbp': 'СБП',
             'manual': 'вручную'}


def esc(value) -> str:
    return html.escape(str(value if value is not None else ''))


def prices_text() -> str:
    return (f'{config.SUB_STARS} ⭐ в месяц — приходит мгновенно, без проверки\n'
            f'{config.SUB_RUB} ₽ в месяц — перевод по карте или СБП, доступ после '
            'проверки чека')


def payment_details() -> str:
    lines = [f'<b>Куда переводить</b>',
             f'Телефон (карта и СБП): <code>{esc(config.PAY_PHONE)}</code>',
             f'Получатель: {esc(config.PAY_NAME)}',
             f'Сумма: <b>{config.SUB_RUB} ₽</b> — ровно, без копеек']
    if config.PAY_BANK:
        lines.append(f'Банк: {esc(config.PAY_BANK)}')
    return '\n'.join(lines)


def order_card(uid: int) -> str:
    """Карточка заявки для владельца."""
    row = store.user(int(uid)) or {}
    orders = store.orders(uid=uid, limit=1)
    last = orders[0] if orders else {}
    sub = access.subscription(uid)
    lines = [f'<b>Пользователь</b> {esc(row.get("first_name") or "—")}',
             f'id: <code>{uid}</code> · @{esc(row.get("username") or "без_юзернейма")}',
             f'Подписка: {esc(sub["title"])}'
             + (f' · до {esc(access.until_text(sub["until"], config.TZ_OFFSET))}'
                if sub.get('until') else ''),
             f'Канал: <code>{esc(store.settings(uid)["channel"] or "не выбран")}</code>',
             f'Публикаций всего: {store.stats(uid)["published_all"]}',
             f'Заявок: {row.get("orders_count") or 0} · оплачено: {row.get("paid_total") or 0} ₽']
    if last:
        lines.append('')
        lines.append(f'<b>Последняя заявка #{last["id"]}</b> · {esc(METHOD_RU.get(last["method"], last["method"]))}'
                     f' · {last["amount"]} {last["currency"]} · {esc(last["status"])}')
        lines.append(f'Создана: {esc(str(last["created"]).replace("T", " ")[:16])}')
        if last.get('operation'):
            lines.append(f'Номер операции: <code>{esc(last["operation"])}</code>')
        if last.get('receipt_text'):
            lines.append(f'Из чека: {esc(last["receipt_text"][:200])}')
    return '\n'.join(lines)


async def stars_invoice(bot: Bot, uid: int) -> None:
    """Счёт на подписку в звёздах: Telegram сам принимает оплату и сообщает нам."""
    from aiogram.types import LabeledPrice
    await bot.send_invoice(
        chat_id=int(uid), title='ШТАБ · Автопостинг — подписка',
        description=f'ИИ ведёт ваш канал {config.SUB_DAYS} дней: посты, опросы, квизы '
                    'по расписанию.',
        payload=f'sub:{config.SUB_DAYS}', provider_token='',
        currency='XTR',
        prices=[LabeledPrice(label='Подписка на месяц', amount=config.SUB_STARS)],
        start_parameter='subscribe')


async def notify_owner(bot: Bot, order_id: int) -> bool:
    """Отправить заявку владельцу: данные, чек и кнопки решения."""
    order = store.order(order_id)
    if not order or not config.ADMIN_CHAT_ID:
        return False
    uid = int(order['uid'])
    row = store.user(uid) or {}
    caption = [
        f'<b>Новая заявка на подписку #{order_id}</b>',
        f'{esc(row.get("first_name") or "—")} · @{esc(row.get("username") or "без_юзернейма")}'
        f' · id <code>{uid}</code>',
        f'Способ: {esc(METHOD_RU.get(order["method"], order["method"]))} · '
        f'сумма: {order["amount"]} {order["currency"]}',
        f'Номер операции: <code>{esc(order["operation"] or "не указан")}</code>',
    ]
    if order.get('receipt_text'):
        caption.append(f'Комментарий: {esc(order["receipt_text"][:300])}')
    text = '\n'.join(caption)
    keyboard = owner_order_keyboard(order_id)

    ok = False
    if order.get('receipt_file'):
        with contextlib.suppress(Exception):
            if order.get('receipt_kind') == 'photo':
                await bot.send_photo(config.ADMIN_CHAT_ID, order['receipt_file'],
                                     caption=text, reply_markup=keyboard)
            else:
                await bot.send_document(config.ADMIN_CHAT_ID, order['receipt_file'],
                                        caption=text, reply_markup=keyboard)
            ok = True
    if not ok:
        with contextlib.suppress(Exception):
            await bot.send_message(config.ADMIN_CHAT_ID, text, reply_markup=keyboard)
            ok = True
    if ok:
        store.log('заявка отправлена владельцу', f'#{order_id}', uid=uid)
    return ok


def owner_order_keyboard(order_id: int):
    from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text='✅ Одобрить · 30 дней',
                              callback_data=f'o:ok:{order_id}')],
        [InlineKeyboardButton(text='✅ Одобрить · 365 дней',
                              callback_data=f'o:ok365:{order_id}')],
        [InlineKeyboardButton(text='❌ Отклонить', callback_data=f'o:no:{order_id}')],
        [InlineKeyboardButton(text='👤 Карточка пользователя',
                              callback_data=f'u:card:{order_id}')],
    ])


async def approve(bot: Bot, order_id: int, days: int = 0, note: str = '') -> Dict:
    """Одобрить заявку: выдать доступ и обрадовать человека."""
    order = store.order(order_id)
    if not order:
        return {'ok': False, 'error': 'заявка не найдена'}
    if order['status'] == 'approved':
        return {'ok': False, 'error': 'заявка уже одобрена'}
    uid = int(order['uid'])
    until = access.grant(uid, days=days or config.SUB_DAYS, plan=order['plan'],
                         amount=int(order['amount'] or 0))
    store.set_order_status(order_id, 'approved', note)
    store.log('заявка одобрена', f'#{order_id} до {until.date().isoformat()}', uid=uid)
    text = (f'Оплата подтверждена ✅\n\n'
            f'Подписка активна до <b>{access.until_text(until, config.TZ_OFFSET)}</b>.\n'
            f'Открывайте панель — /start — и настройте канал, тему и ритм.')
    with contextlib.suppress(Exception):
        await bot.send_message(uid, text)
    return {'ok': True, 'until': until}


async def reject(bot: Bot, order_id: int, reason: str = '') -> Dict:
    order = store.order(order_id)
    if not order:
        return {'ok': False, 'error': 'заявка не найдена'}
    uid = int(order['uid'])
    store.set_order_status(order_id, 'rejected', reason)
    store.log('заявка отклонена', f'#{order_id} {reason}'.strip(), uid=uid)
    text = ('Оплату не удалось подтвердить.\n'
            + (f'Причина: {esc(reason)}\n\n' if reason else '\n')
            + 'Проверьте, что перевели ровно '
              f'{config.SUB_RUB} ₽ на {esc(config.PAY_PHONE)}, и пришлите чек ещё раз '
              'командой /pay. Если уверены, что всё верно — напишите владельцу.')
    with contextlib.suppress(Exception):
        await bot.send_message(uid, text)
    return {'ok': True}


def user_orders_text(uid: int) -> str:
    rows = store.orders(uid=int(uid), limit=5)
    if not rows:
        return 'Заявок пока нет.'
    lines = ['<b>Ваши платежи</b>']
    for row in rows:
        when = str(row['created']).replace('T', ' ')[:16]
        state = {'pending': 'на проверке', 'approved': 'подтверждён',
                 'rejected': 'отклонён'}.get(row['status'], row['status'])
        lines.append(f'· {when} · {row["amount"]} {row["currency"]} · '
                     f'{esc(METHOD_RU.get(row["method"], row["method"]))} · {state}')
    return '\n'.join(lines)


def export_csv(uid: Optional[int] = None) -> str:
    """Выгрузка пользователей и заявок в CSV — открывается в Excel и Google Таблицах."""
    import csv
    import io
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=';', lineterminator='\n')
    if uid:
        writer.writerow(['дата', 'сумма', 'валюта', 'способ', 'статус', 'операция',
                         'комментарий'])
        for row in store.orders(uid=uid, limit=500):
            writer.writerow([row['created'], row['amount'], row['currency'],
                             METHOD_RU.get(row['method'], row['method']), row['status'],
                             row['operation'], row['receipt_text']])
    else:
        writer.writerow(['id', 'имя', 'юзернейм', 'статус', 'до', 'дней осталось', 'канал',
                         'тема', 'публикаций', 'заявок', 'оплачено ₽', 'создан', 'был'])
        for row in store.users(limit=1000):
            sub = access.subscription(int(row['uid']))
            settings = store.settings(int(row['uid']))
            writer.writerow([
                row['uid'], row['first_name'], '@' + (row['username'] or ''),
                access.STATUS_RU.get(sub['status'], sub['status']),
                access.until_text(sub['until'], config.TZ_OFFSET),
                sub['days_left'] if sub['days_left'] is not None else '',
                settings['channel'], settings['topic'][:80],
                store.stats(int(row['uid']))['published_all'],
                row['orders_count'], row['paid_total'],
                str(row['created'])[:10], str(row['seen'])[:16].replace('T', ' ')])
    return buffer.getvalue()
