"""Подписка для внешних пользователей: экраны, оплата звёздами и сбор чека.

Звёзды Telegram приходят сами (successful_payment) — доступ выдаётся сразу.
Карта и СБП — по чеку: скриншот + номер операции → заявка владельцу → ручное решение.
"""
from __future__ import annotations

import contextlib
import logging

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message, PreCheckoutQuery

from . import access, billing, config, keyboards as kb, store
from . import texts as T

log = logging.getLogger(__name__)
router = Router()


class Pay(StatesGroup):
    receipt = State()
    operation = State()


def sub_text(uid: int) -> str:
    sub = access.subscription(uid)
    until_line = ''
    if sub.get('until'):
        until_line = T.SUB_UNTIL.format(until=access.until_text(sub['until'], config.TZ_OFFSET),
                                        days=sub['days_left'])
    return T.SUB_SCREEN.format(status=sub['title'], until_line=until_line,
                               plans=billing.prices_text())


def guest_screen() -> tuple:
    return T.GUEST_HELLO.format(stars=config.SUB_STARS, rub=config.SUB_RUB), kb.guest()


async def show_subscribe(target, text: str = '', alert: bool = False) -> None:
    """Показать экран подписки — из команды или из кнопки."""
    uid = target.from_user.id
    body = (text + '\n\n' if text else '') + sub_text(uid)
    markup = kb.sub(access.can_publish(uid))
    if isinstance(target, CallbackQuery):
        with contextlib.suppress(Exception):
            await target.message.edit_text(body, reply_markup=markup)
            return
        with contextlib.suppress(Exception):
            await target.message.answer(body, reply_markup=markup)
        return
    await target.answer(body, reply_markup=markup)


@router.callback_query(F.data == 's:about')
async def cb_about(call: CallbackQuery) -> None:
    text, _ = guest_screen()
    with contextlib.suppress(Exception):
        await call.message.edit_text(text, reply_markup=kb.guest())
    await call.answer()


@router.callback_query(F.data == 's:sub')
async def cb_sub(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await show_subscribe(call)
    await call.answer()


@router.callback_query(F.data == 's:orders')
async def cb_orders(call: CallbackQuery) -> None:
    text = billing.user_orders_text(call.from_user.id)
    markup = kb.sub(access.can_publish(call.from_user.id))
    with contextlib.suppress(Exception):
        await call.message.edit_text(text, reply_markup=markup)
    await call.answer()


@router.callback_query(F.data == 's:stars')
async def cb_stars(call: CallbackQuery, bot: Bot) -> None:
    await call.answer('Готовлю счёт…')
    try:
        await billing.stars_invoice(bot, call.from_user.id)
    except Exception as e:  # noqa: BLE001
        log.warning('счёт в звёздах не ушёл: %s', e)
        await call.message.answer(
            'Не получилось выставить счёт в звёздах. Оплатите картой или СБП — '
            'кнопка «🏦 Карта или СБП».')
        return
    await call.message.answer(T.PAY_STARS.format(stars=config.SUB_STARS,
                                                 days=config.SUB_DAYS))


@router.callback_query(F.data == 's:rub')
async def cb_rub(call: CallbackQuery) -> None:
    text = T.PAY_CARD.format(details=billing.payment_details())
    with contextlib.suppress(Exception):
        await call.message.edit_text(text, reply_markup=kb.pay_methods())
    await call.answer()


@router.callback_query(F.data == 's:paid')
async def cb_paid(call: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(Pay.receipt)
    await state.update_data(uid=call.from_user.id)
    await call.answer()
    with contextlib.suppress(Exception):
        await call.message.edit_text(T.RECEIPT_PROMPT)
    with contextlib.suppress(Exception):
        await call.message.answer(T.RECEIPT_PROMPT)


@router.message(Pay.receipt)
async def step_receipt(message: Message, state: FSMContext) -> None:
    """Первый шаг: чек. Принимаем фото и файл, текст — как комментарий."""
    text = (message.text or '').strip()
    if text.lower() in ('/cancel', '/отмена', 'отмена'):
        await state.clear()
        await message.answer(T.PAY_CANCELLED, reply_markup=kb.sub(False))
        return
    file_id, kind, note = '', '', ''
    if message.photo:
        file_id, kind = message.photo[-1].file_id, 'photo'
        note = (message.caption or '').strip()
    elif message.document:
        file_id, kind = message.document.file_id, 'document'
        note = (message.caption or '').strip()
    elif text:
        # чек прислали текстом — считаем это описанием, файл попросим ещё раз
        await state.update_data(text_note=text[:300])
        await message.answer('Файл чека не вижу. Пришлите, пожалуйста, скриншот чека '
                             'фотографией или файлом. Если не получается — напишите '
                             'владельцу, разберёмся вручную.')
        return
    else:
        await message.answer(T.RECEIPT_PROMPT)
        return
    await state.update_data(receipt_file=file_id, receipt_kind=kind,
                            receipt_text=(note or '')[:300])
    await state.set_state(Pay.operation)
    await message.answer(T.RECEIPT_GOT)


@router.message(Pay.operation)
async def step_operation(message: Message, state: FSMContext, bot: Bot) -> None:
    """Второй шаг: номер операции → заявка уходит владельцу."""
    raw = (message.text or '').strip()
    if raw.lower() in ('/cancel', '/отмена', 'отмена'):
        await state.clear()
        await message.answer(T.PAY_CANCELLED, reply_markup=kb.sub(False))
        return
    data = await state.get_data()
    uid = int(data.get('uid') or message.from_user.id)
    operation = '' if raw.lower() in ('нет', 'no', '-', 'не знаю') else raw[:120]
    await state.clear()
    order_id = store.create_order(uid, plan='month', method='card', amount=config.SUB_RUB,
                                  currency='RUB', operation=operation,
                                  receipt_kind=data.get('receipt_kind') or '',
                                  receipt_file=data.get('receipt_file') or '',
                                  receipt_text=(data.get('receipt_text') or '')[:300])
    sent = await billing.notify_owner(bot, order_id)
    await message.answer(T.ORDER_SENT.format(order_id=order_id))
    if not sent:
        await message.answer('Владелец получил заявку в личном кабинете — ответ придёт '
                             'сюда.')


@router.callback_query(F.data == 's:nothing')
async def cb_nothing(call: CallbackQuery) -> None:
    await call.answer()


# ─── оплата звёздами: Telegram присылает эти события сам

@router.pre_checkout_query()
async def pre_checkout(query: PreCheckoutQuery) -> None:
    await query.answer(ok=True)


@router.message(F.successful_payment)
async def stars_paid(message: Message, bot: Bot) -> None:
    payment = message.successful_payment
    if not payment:
        return
    uid = int(message.from_user.id)
    days = config.SUB_DAYS
    payload = str(getattr(payment, 'invoice_payload', '') or '')
    if payload.startswith('sub:') and payload[4:].isdigit():
        days = int(payload[4:])
    order_id = store.create_order(uid, plan='month', method='stars',
                                  amount=int(getattr(payment, 'total_amount', 0) or 0),
                                  currency=str(getattr(payment, 'currency', 'XTR') or 'XTR'),
                                  operation=str(getattr(payment, 'telegram_payment_charge_id',
                                                        '') or ''),
                                  status='approved', receipt_text='оплата звёздами')
    until = access.grant(uid, days=days, plan='month',
                         amount=int(getattr(payment, 'total_amount', 0) or 0))
    store.set_order_status(order_id, 'approved', 'оплата звёздами')
    store.log('оплата звёздами', f'{getattr(payment, "total_amount", 0)} XTR, заявка '
                                 f'#{order_id}', uid=uid)
    if config.ADMIN_CHAT_ID:
        with contextlib.suppress(Exception):
            row = store.user(uid) or {}
            await bot.send_message(
                config.ADMIN_CHAT_ID,
                f'⭐ Новая оплата звёздами\n'
                f'{row.get("first_name") or "—"} · @{row.get("username") or "без_юзернейма"}'
                f' · id <code>{uid}</code>\n'
                f'Сумма: {getattr(payment, "total_amount", 0)} XTR · заявка #{order_id}\n'
                f'Доступ до {access.until_text(until, config.TZ_OFFSET)}')
    await message.answer(T.STARS_PAID.format(until=access.until_text(until,
                                                                    config.TZ_OFFSET)))


def install(dp) -> None:
    dp.include_router(router)
