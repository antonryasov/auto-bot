"""Кабинет владельца бота: заявки, подписчики, выгрузка.

Доступ только для ADMIN_CHAT_ID/ADMIN_IDS — остальным раздел не виден.
Проверка заявок ручная: владелец смотрит чек и сам решает, выдавать ли доступ.
"""
from __future__ import annotations

import contextlib
import html
import json
import logging

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram import BaseMiddleware
from aiogram.types import BufferedInputFile, CallbackQuery, Message

from . import access, billing, config, keyboards as kb, store
from . import texts as T

log = logging.getLogger(__name__)
router = Router()


class Owner(StatesGroup):
    days = State()
    message = State()
    reason = State()
    broadcast = State()


def esc(value) -> str:
    return html.escape(str(value if value is not None else ''))


def name_of(row: dict) -> str:
    return row.get('first_name') or (f'@{row["username"]}' if row.get('username')
                                    else f'id {row["uid"]}')


def owner_stats() -> dict:
    rows = store.users(limit=1000)
    counts = {'active': 0, 'expired': 0, 'blocked': 0, 'guest': 0}
    for row in rows:
        sub = access.subscription(int(row['uid']))
        key = 'blocked' if sub['status'] == access.STATUS_BLOCKED else (
            'active' if sub['active'] else (
                'expired' if sub['raw_status'] == access.STATUS_EXPIRED else 'guest'))
        counts[key] += 1
    orders = store.orders(limit=500)
    approved = sum(1 for o in orders if o['status'] == 'approved')
    rejected = sum(1 for o in orders if o['status'] == 'rejected')
    pending = store.count_orders('pending')
    revenue = sum(int(o['amount'] or 0) for o in orders
                  if o['status'] == 'approved' and o['currency'] == 'RUB')
    return {'rows': rows, 'counts': counts, 'total': len(rows), 'orders': orders,
            'approved': approved, 'rejected': rejected, 'pending': pending,
            'revenue': revenue}


def home_text() -> str:
    stats = owner_stats()
    today = store.stats(config.ADMIN_CHAT_ID) if config.ADMIN_CHAT_ID else {
        'published_today': 0, 'published_all': 0}
    return T.OWNER_HOME.format(total=stats['total'], active=stats['counts']['active'],
                               pending=stats['pending'], today=today['published_today'],
                               total_posts=today['published_all'])


class OwnerOnly(BaseMiddleware):
    """Пускать в кабинет только владельца."""

    async def __call__(self, handler, event, data):
        user = getattr(event, 'from_user', None)
        uid = int(getattr(user, 'id', 0) or 0)
        if not config.is_owner(uid):
            if isinstance(event, CallbackQuery):
                with contextlib.suppress(Exception):
                    await event.answer(T.NOT_OWNER_ADMIN, show_alert=True)
            else:
                with contextlib.suppress(Exception):
                    await event.answer(T.NOT_OWNER_ADMIN)
            return None
        return await handler(event, data)


router.callback_query.middleware(OwnerOnly())
router.message.middleware(OwnerOnly())


# ─── кабинет

@router.callback_query(F.data == 'a:home')
async def cb_home(call: CallbackQuery) -> None:
    stats = owner_stats()
    await call.message.edit_text(home_text(),
                                 reply_markup=kb.owner_main(stats['pending']))
    await call.answer()


@router.callback_query(F.data == 'a:stats')
async def cb_stats(call: CallbackQuery) -> None:
    stats = owner_stats()
    lines = ['<b>Сводка</b>',
             f'Пользователей: {stats["total"]}',
             f'Активных: {stats["counts"]["active"]} · истекли: '
             f'{stats["counts"]["expired"]} · заблокированы: '
             f'{stats["counts"]["blocked"]} · без подписки: {stats["counts"]["guest"]}',
             f'Заявок на проверке: {stats["pending"]}',
             f'Одобрено: {stats["approved"]} · отклонено: {stats["rejected"]}',
             f'Оплачено по чекам: <b>{stats["revenue"]} ₽</b>',
             '',
             f'Цена: {config.SUB_STARS} ⭐ или {config.SUB_RUB} ₽ за {config.SUB_DAYS} дней',
             f'Реквизиты: {esc(config.PAY_PHONE)} · {esc(config.PAY_NAME)}']
    with contextlib.suppress(Exception):
        await call.message.edit_text('\n'.join(lines),
                                     reply_markup=kb.owner_main(stats['pending']))
    await call.answer()


# ─── подписчики

def subs_rows() -> list:
    rows = []
    for row in store.users(limit=1000):
        sub = access.subscription(int(row['uid']))
        rows.append({**row, '_active': bool(sub['active']),
                     '_blocked': sub['status'] == access.STATUS_BLOCKED})
    rows.sort(key=lambda r: (not r['_active'], r.get('first_name') or ''))
    return rows


@router.callback_query(F.data.startswith('a:subs'))
async def cb_subs(call: CallbackQuery) -> None:
    page = 0
    parts = call.data.split(':')
    if len(parts) > 2 and parts[2].isdigit():
        page = int(parts[2])
    rows = subs_rows()
    stats = owner_stats()
    text = (T.OWNER_SUBS.format(total=stats['total'],
                                active=stats['counts']['active'],
                                expired=stats['counts']['expired'],
                                blocked=stats['counts']['blocked']))
    with contextlib.suppress(Exception):
        await call.message.edit_text(text, reply_markup=kb.owner_subs(rows, page))
    await call.answer()


def user_card(uid: int) -> str:
    row = store.user(uid) or {}
    sub = access.subscription(uid)
    settings = store.settings(uid)
    days = f'{sub["days_left"]} дн.' if sub['days_left'] is not None else 'бессрочно'
    return T.OWNER_USER_CARD.format(
        name=esc(name_of(row)) if row else f'id {uid}',
        username=esc(row.get('username') or 'без_юзернейма'), uid=uid,
        status=esc(sub['title']), until=access.until_text(sub['until'], config.TZ_OFFSET),
        days=days, channel=esc(settings['channel'] or 'не выбран'),
        topic=esc((settings['topic'] or '—')[:80]),
        posts=store.stats(uid)['published_all'], orders=row.get('orders_count') or 0,
        paid=row.get('paid_total') or 0,
        seen=str(row.get('seen') or '—')[:16].replace('T', ' '))


@router.callback_query(F.data.startswith('a:u:'))
async def cb_user(call: CallbackQuery) -> None:
    uid = int(call.data.split(':')[2])
    row = store.user(uid) or {}
    blocked = (row.get('status') == access.STATUS_BLOCKED)
    with contextlib.suppress(Exception):
        await call.message.edit_text(user_card(uid),
                                     reply_markup=kb.owner_user(uid, blocked))
    await call.answer()


@router.callback_query(F.data.startswith('a:give:'))
async def cb_give(call: CallbackQuery, bot: Bot) -> None:
    _, _, uid_raw, days_raw = call.data.split(':')
    uid, days = int(uid_raw), int(days_raw)
    until = access.grant(uid, days=days, plan='month')
    row = store.user(uid) or {}
    with contextlib.suppress(Exception):
        await bot.send_message(uid, T.ACCESS_GRANTED.format(
            until=access.until_text(until, config.TZ_OFFSET)))
    with contextlib.suppress(Exception):
        await call.message.edit_text(user_card(uid), reply_markup=kb.owner_user(uid, False))
    await call.answer(T.OWNER_GRANTED.format(days=days, name=name_of(row),
                                            until=access.until_text(until,
                                                                    config.TZ_OFFSET)),
                      show_alert=True)


@router.callback_query(F.data.startswith('a:days:'))
async def cb_days(call: CallbackQuery, state: FSMContext) -> None:
    uid = int(call.data.split(':')[2])
    row = store.user(uid) or {}
    await state.set_state(Owner.days)
    await state.update_data(target=uid)
    await call.message.answer(T.OWNER_ASK_DAYS.format(name=esc(name_of(row)), uid=uid))
    await call.answer()


@router.message(Owner.days, F.text)
async def step_days(message: Message, state: FSMContext, bot: Bot) -> None:
    uid = int((await state.get_data()).get('target') or 0)
    raw = (message.text or '').strip()
    if raw.lower() in ('/cancel', 'отмена'):
        await state.clear()
        await message.answer('Отменено.')
        return
    if not raw.isdigit() or not 1 <= int(raw) <= 3650:
        await message.answer('Нужно число дней от 1 до 3650. Ещё раз, или /cancel.')
        return
    await state.clear()
    days = int(raw)
    until = access.grant(uid, days=days, plan='month')
    row = store.user(uid) or {}
    with contextlib.suppress(Exception):
        await bot.send_message(uid, T.ACCESS_GRANTED.format(
            until=access.until_text(until, config.TZ_OFFSET)))
    await message.answer(T.OWNER_GRANTED.format(days=days, name=name_of(row),
                                                until=access.until_text(until,
                                                                        config.TZ_OFFSET)),
                         reply_markup=kb.owner_user(uid))


@router.callback_query(F.data.startswith('a:block:'))
async def cb_block(call: CallbackQuery, bot: Bot) -> None:
    uid = int(call.data.split(':')[2])
    access.block(uid, 'заблокирован владельцем')
    row = store.user(uid) or {}
    with contextlib.suppress(Exception):
        await bot.send_message(uid, 'Доступ к боту закрыт владельцем. Если это ошибка — '
                                    f'напишите: {esc(config.PAY_PHONE)}')
    with contextlib.suppress(Exception):
        await call.message.edit_text(user_card(uid), reply_markup=kb.owner_user(uid, True))
    await call.answer(T.OWNER_BLOCKED.format(name=name_of(row)), show_alert=True)


@router.callback_query(F.data.startswith('a:unblock:'))
async def cb_unblock(call: CallbackQuery) -> None:
    uid = int(call.data.split(':')[2])
    access.unblock(uid)
    row = store.user(uid) or {}
    with contextlib.suppress(Exception):
        await call.message.edit_text(user_card(uid), reply_markup=kb.owner_user(uid, False))
    await call.answer(T.OWNER_UNBLOCKED.format(name=name_of(row)))


@router.callback_query(F.data.startswith('a:msg:'))
async def cb_msg(call: CallbackQuery, state: FSMContext) -> None:
    uid = int(call.data.split(':')[2])
    row = store.user(uid) or {}
    await state.set_state(Owner.message)
    await state.update_data(target=uid)
    await call.message.answer(T.OWNER_ASK_MESSAGE.format(name=esc(name_of(row)), uid=uid))
    await call.answer()


@router.message(Owner.message, F.text)
async def step_message(message: Message, state: FSMContext, bot: Bot) -> None:
    uid = int((await state.get_data()).get('target') or 0)
    text = (message.text or '').strip()
    if text.lower() in ('/cancel', 'отмена'):
        await state.clear()
        await message.answer('Отменено.')
        return
    await state.clear()
    row = store.user(uid) or {}
    with contextlib.suppress(Exception):
        await bot.send_message(uid, f'<b>Сообщение от владельца бота</b>\n{esc(text)}')
    store.log('сообщение владельца', text[:120], uid=uid)
    await message.answer(T.OWNER_SENT.format(name=name_of(row)),
                         reply_markup=kb.owner_user(uid))


@router.callback_query(F.data.startswith('a:del:'))
async def cb_del(call: CallbackQuery) -> None:
    uid = int(call.data.split(':')[2])
    row = store.user(uid) or {}
    with contextlib.suppress(Exception):
        await call.message.edit_text(
            f'Удалить пользователя {esc(name_of(row))} (id <code>{uid}</code>)?\n'
            'Пропадут настройки, история постов, заявки и подписка. '
            'Это действие не отменить.', reply_markup=kb.owner_confirm_delete(uid))
    await call.answer()


@router.callback_query(F.data.startswith('a:delok:'))
async def cb_delok(call: CallbackQuery) -> None:
    uid = int(call.data.split(':')[2])
    row = store.user(uid) or {}
    store.delete_user(uid)
    with contextlib.suppress(Exception):
        await call.message.edit_text(f'Пользователь {esc(name_of(row))} удалён.',
                                     reply_markup=kb.owner_subs(subs_rows()))
    await call.answer(T.OWNER_DELETED.format(name=name_of(row)))


# ─── заявки

@router.callback_query(F.data == 'a:orders')
async def cb_orders(call: CallbackQuery) -> None:
    stats = owner_stats()
    pending = [o for o in stats['orders'] if o['status'] == 'pending']
    text = T.OWNER_ORDERS.format(pending=len(pending), approved=stats['approved'],
                                 rejected=stats['rejected'])
    if pending:
        text += '\n\n' + '\n'.join(
            T.OWNER_ORDER_ROW.format(id=o['id'],
                                     name=esc(name_of(store.user(int(o['uid'])) or {})),
                                     amount=o['amount'], currency=o['currency'],
                                     method=billing.METHOD_RU.get(o['method'], o['method']),
                                     status='на проверке') for o in pending)
    with contextlib.suppress(Exception):
        await call.message.edit_text(text, reply_markup=kb.owner_orders(pending or stats['orders'][:8]))
    await call.answer()


@router.callback_query(F.data.startswith('o:open:'))
async def cb_open_order(call: CallbackQuery) -> None:
    order_id = int(call.data.split(':')[2])
    order = store.order(order_id)
    if not order:
        await call.answer('Заявка не найдена', show_alert=True)
        return
    uid = int(order['uid'])
    row = store.user(uid) or {}
    lines = [f'<b>Заявка #{order_id}</b>',
             f'{esc(name_of(row))} · @{esc(row.get("username") or "без_юзернейма")}'
             f' · id <code>{uid}</code>',
             f'Способ: {esc(billing.METHOD_RU.get(order["method"], order["method"]))}'
             f' · {order["amount"]} {order["currency"]}',
             f'Создана: {esc(str(order["created"]).replace("T", " ")[:16])}',
             f'Статус: {esc(order["status"])}',
             f'Операция: <code>{esc(order["operation"] or "не указана")}</code>']
    if order.get('receipt_text'):
        lines.append(f'Комментарий: {esc(order["receipt_text"][:300])}')
    if order.get('comment'):
        lines.append(f'Решение: {esc(order["comment"][:200])}')
    with contextlib.suppress(Exception):
        if order.get('receipt_file') and order.get('receipt_kind') == 'photo':
            await call.message.answer_photo(order['receipt_file'],
                                            caption='\n'.join(lines),
                                            reply_markup=kb.owner_order(order_id))
        elif order.get('receipt_file'):
            await call.message.answer_document(order['receipt_file'],
                                               caption='\n'.join(lines),
                                               reply_markup=kb.owner_order(order_id))
        else:
            await call.message.answer('\n'.join(lines),
                                      reply_markup=kb.owner_order(order_id))
    await call.answer()


@router.callback_query(F.data.startswith('o:user:'))
async def cb_order_user(call: CallbackQuery) -> None:
    order = store.order(int(call.data.split(':')[2]))
    if not order:
        await call.answer('Заявка не найдена', show_alert=True)
        return
    uid = int(order['uid'])
    row = store.user(uid) or {}
    blocked = row.get('status') == access.STATUS_BLOCKED
    with contextlib.suppress(Exception):
        await call.message.answer(user_card(uid), reply_markup=kb.owner_user(uid, blocked))
    await call.answer()


async def _decide(call: CallbackQuery, bot: Bot, days: int) -> None:
    order_id = int(call.data.split(':')[2])
    result = await billing.approve(bot, order_id, days=days or config.SUB_DAYS)
    if not result.get('ok'):
        await call.answer(result.get('error') or 'не получилось', show_alert=True)
        return
    mark = '✅ Одобрено'
    with contextlib.suppress(Exception):
        await call.message.edit_caption(caption='Заявка одобрена · доступ выдан')
    with contextlib.suppress(Exception):
        await call.message.edit_text(f'{mark}. Доступ до '
                                     f'{access.until_text(result["until"], config.TZ_OFFSET)}')
    await call.answer(f'{mark}: +{days or config.SUB_DAYS} дней')


@router.callback_query(F.data.startswith('o:ok365:'))
async def cb_ok365(call: CallbackQuery, bot: Bot) -> None:
    await _decide(call, bot, 365)


@router.callback_query(F.data.startswith('o:ok:'))
async def cb_ok(call: CallbackQuery, bot: Bot) -> None:
    await _decide(call, bot, config.SUB_DAYS)


@router.callback_query(F.data.startswith('o:no:'))
async def cb_no(call: CallbackQuery, state: FSMContext) -> None:
    order_id = int(call.data.split(':')[2])
    await state.set_state(Owner.reason)
    await state.update_data(order_id=order_id)
    await call.message.answer(T.OWNER_ASK_REASON.format(order_id=order_id))
    await call.answer()


@router.message(Owner.reason, F.text)
async def step_reason(message: Message, state: FSMContext, bot: Bot) -> None:
    order_id = int((await state.get_data()).get('order_id') or 0)
    raw = (message.text or '').strip()
    await state.clear()
    if not order_id:
        await message.answer('Заявка потерялась — откройте «Заявки» заново.')
        return
    reason = '' if raw in ('-', '—', 'нет') else raw[:200]
    result = await billing.reject(bot, order_id, reason)
    await message.answer('Заявка отклонена, пользователю ушло объяснение.'
                         if result.get('ok') else 'Заявка не найдена.')


# ─── выгрузка

@router.callback_query(F.data == 'a:export')
async def cb_export(call: CallbackQuery) -> None:
    csv_text = billing.export_csv()
    stats = owner_stats()
    data = BufferedInputFile(csv_text.encode('utf-8-sig'), filename='подписчики.csv')
    with contextlib.suppress(Exception):
        await call.message.answer_document(
            data, caption=T.OWNER_EXPORT.format(rows=stats['total'],
                                                orders=len(stats['orders'])))
    await call.answer()


@router.callback_query(F.data == 'a:dump')
async def cb_dump(call: CallbackQuery) -> None:
    payload = {'users': store.users(limit=1000), 'orders': store.orders(limit=1000)}
    data = BufferedInputFile(json.dumps(payload, ensure_ascii=False, indent=2,
                                        default=str).encode('utf-8'),
                             filename='бэкап-подписчики.json')
    with contextlib.suppress(Exception):
        await call.message.answer_document(data, caption='Резервная копия данных.')
    await call.answer()


def install(dp) -> None:
    dp.include_router(router)
