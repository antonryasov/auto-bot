"""Команды бота и тикер расписания. Вся логика — в flow.py и panel.py."""
from __future__ import annotations

import contextlib
import datetime as dt
import json
import logging
import os

from aiogram import Bot, F, Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import FSInputFile, Message

from aiogram import BaseMiddleware

from . import access, admin, billing, config, ctx, diag, flow, groq, panel, payflow, schedule, store
from . import texts as T

log = logging.getLogger(__name__)
router = Router()


class RestoreState(StatesGroup):
    """Ждём файл копии после /restore."""
    waiting = State()


def is_owner(user_id: int) -> bool:
    return config.is_owner(int(user_id))


class ContextMiddleware(BaseMiddleware):
    """Запомнить, кто сейчас пишет боту: от этого зависят все настройки."""

    async def __call__(self, handler, event, data):
        user = getattr(event, 'from_user', None)
        uid = int(getattr(user, 'id', 0) or 0)
        token = ctx.current_uid.set(uid)
        try:
            return await handler(event, data)
        finally:
            ctx.current_uid.reset(token)


@router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext) -> None:
    await state.clear()
    uid = int(message.from_user.id)
    store.ensure_user(uid, message.from_user.username or '',
                      message.from_user.first_name or '')
    if not (is_owner(uid) or access.can_publish(uid)):
        text, markup = payflow.guest_screen()
        sub = access.subscription(uid)
        if sub['raw_status'] == access.STATUS_BLOCKED:
            await message.answer(T.ACCESS_BLOCKED.format(contact=billing.esc(config.PAY_PHONE)))
            return
        if sub['until']:
            text += '\n\nПодписка закончилась ' + access.until_text(
                sub['until'], config.TZ_OFFSET) + ' — продлите, чтобы бот снова публиковал.'
        await message.answer(text, disable_web_page_preview=True, reply_markup=markup)
        return
    settings = store.settings()
    if not settings.get('next_at'):
        store.set_value('next_at', flow.plan_next(settings))
    text, markup = panel.home_screen()
    if not settings.get('channel') and not settings.get('topic'):
        text = T.HELLO + '\n\n' + text
    hint = await diag.quick_hint(message.bot)
    if hint:
        text = hint + '\n\n' + text
    if is_owner(uid):
        text += ('\n\n👑 Вы владелец: подписчики и заявки — /admin')
    await message.answer(text, disable_web_page_preview=True, reply_markup=markup)


@router.message(Command('sub', 'subscribe', 'pay', 'подписка'))
async def cmd_sub(message: Message, state: FSMContext) -> None:
    """Подписка: статус, цены, два способа оплаты."""
    await state.clear()
    uid = int(message.from_user.id)
    store.ensure_user(uid, message.from_user.username or '',
                      message.from_user.first_name or '')
    if is_owner(uid):
        await message.answer('У вас доступ владельца — подписка не нужна. '
                             'Подписчики и заявки: /admin')
        return
    text = payflow.sub_text(uid)
    await message.answer(text, disable_web_page_preview=True,
                         reply_markup=kb_sub(access.can_publish(uid)))


def kb_sub(active: bool):
    from . import keyboards as kb
    return kb.sub(active)


@router.message(Command('admin', 'owner', 'админка'))
async def cmd_admin(message: Message) -> None:
    """Кабинет владельца: заявки, подписчики, выгрузка."""
    if not is_owner(message.from_user.id):
        await message.answer(T.NOT_OWNER_ADMIN)
        return
    stats = admin.owner_stats()
    from . import keyboards as kb
    await message.answer(admin.home_text(), disable_web_page_preview=True,
                         reply_markup=kb.owner_main(stats['pending']))


@router.message(Command('me', 'status', 'профиль'))
async def cmd_me(message: Message) -> None:
    """Короткая справка: кто я для бота и до какого числа доступ."""
    uid = int(message.from_user.id)
    sub = access.subscription(uid)
    lines = [f'id: <code>{uid}</code>', f'Статус: {sub["title"]}']
    if sub['until']:
        lines.append('Доступ до: ' + access.until_text(sub['until'], config.TZ_OFFSET)
                     + f' ({sub["days_left"]} дн.)')
    lines.append(f'Оплачено всего: {(store.user(uid) or {}).get("paid_total", 0)} ₽')
    await message.answer('\n'.join(lines))


@router.message(Command('diag'))
async def cmd_diag(message: Message, bot: Bot) -> None:
    """Почему бот молчит: связь, ключ, канал, последние сбои — одной страницей."""
    if not is_owner(message.from_user.id):
        return
    await message.answer(await diag.report(bot))


@router.message(Command('ping'))
async def cmd_ping(message: Message) -> None:
    """Готовый адрес для cron-job.org — чтобы не собирать его руками."""
    if not is_owner(message.from_user.id):
        return
    secret = config.cron_secret()
    url = config.ping_url()
    if not secret:
        await message.answer(
            'Ключ пинга не задан. Render → Environment → добавьте переменную '
            '<code>CRON_SECRET</code> с любым словом (например '
            '<code>ryasovcronpostbot</code>) и нажмите Save Changes.')
        return
    if not url:
        await message.answer('Ключ есть, но сервис не знает свой публичный адрес — '
                             'разверните на Render, там он определяется сам.')
        return
    await message.answer(
        '<b>Адрес для пинга</b> (cron-job.org, интервал 10 минут):\n\n'
        f'<code>{url}</code>\n\n'
        'Скопируйте целиком, вместе с <code>/cron?key=</code>. Если сервис ответит '
        '«нет ключа» — значит в переменной CRON_SECRET другое значение, чем здесь.')


@router.message(Command('help'))
async def cmd_help(message: Message) -> None:
    if not (is_owner(message.from_user.id) or access.can_publish(message.from_user.id)):
        await message.answer(T.GUEST_HELLO.format(stars=config.SUB_STARS,
                                                 rub=config.SUB_RUB))
        return
    await message.answer(T.HELP, reply_markup=None)


@router.message(Command('next'))
async def cmd_next(message: Message) -> None:
    if not (is_owner(message.from_user.id) or access.can_publish(message.from_user.id)):
        return
    settings = store.settings()
    rubric = schedule.describe(settings)
    if not settings.get('rubrics'):
        await message.answer(T.NEXT_EMPTY.format(next_at=flow.next_slot_text(settings)))
        return
    await message.answer(T.NEXT_INFO.format(next_at=flow.next_slot_text(settings),
                                            rubric=panel.rubrics_line(settings),
                                            rhythm=rubric))


@router.message(Command('pause'))
async def cmd_pause(message: Message) -> None:
    if not panel.allowed(message.from_user.id):
        return
    store.set_value('paused', '1')
    store.log('пауза', 'командой /pause')
    await message.answer('Пауза. Ничего не публикуется. Продолжить — /resume')


@router.message(Command('resume'))
async def cmd_resume(message: Message) -> None:
    if not panel.allowed(message.from_user.id):
        return
    store.set_value('paused', '0')
    settings = store.settings()
    store.set_value('next_at', flow.plan_next(settings))
    await message.answer('Продолжаю. Следующий пост: ' + flow.next_slot_text())


@router.message(Command('stats'))
async def cmd_stats(message: Message) -> None:
    if not panel.allowed(message.from_user.id):
        return
    await message.answer(panel.stats_screen())


@router.message(Command('now'))
async def cmd_now(message: Message, bot: Bot) -> None:
    """Сгенерировать и опубликовать прямо сейчас, не дожидаясь слота."""
    if not panel.allowed(message.from_user.id):
        return
    await message.answer(T.GENERATING)
    result = await flow.make_post(status='sample')
    if not result['ok']:
        await message.answer(T.GEN_FAILED.format(reason=result['error']))
        return
    post = result['post']
    if store.settings()['approve']:
        await flow.draft_message(bot, post)
        return
    delivered = await flow.deliver(bot, post)
    if delivered['ok']:
        await message.answer(T.PUBLISHED)
    else:
        await message.answer(T.PUBLISH_FAILED.format(reason=delivered['reason']))


@router.message(Command('test'))
async def cmd_test(message: Message) -> None:
    """Показать пример поста, ничего не публикуя."""
    if not panel.allowed(message.from_user.id):
        return
    await message.answer(T.GENERATING)
    result = await flow.make_post(status='sample')
    if not result['ok']:
        await message.answer(T.GEN_FAILED.format(reason=result['error']))
        return
    post = result['post']
    store.set_value('sample_id', str(post['id']))
    from . import keyboards as kb
    await message.answer(flow.render(post), reply_markup=kb.test_result())


@router.message(Command('schedule'))
async def cmd_schedule(message: Message) -> None:
    if not panel.allowed(message.from_user.id):
        return
    parts = (message.text or '').split(maxsplit=1)
    if len(parts) < 2:
        await message.answer(T.PROMPT_SCHEDULE)
        return
    _, reply = await panel.apply_input('schedule', parts[1], message.bot)
    await message.answer(reply)


@router.message(Command('channel'))
async def cmd_channel(message: Message, bot: Bot) -> None:
    if not panel.allowed(message.from_user.id):
        return
    parts = (message.text or '').split(maxsplit=1)
    if len(parts) < 2:
        await message.answer(T.PROMPT_CHANNEL)
        return
    _, reply = await panel.apply_input('channel', parts[1], bot)
    await message.answer(reply)


@router.message(Command('topic'))
async def cmd_topic(message: Message) -> None:
    if not panel.allowed(message.from_user.id):
        return
    parts = (message.text or '').split(maxsplit=1)
    if len(parts) < 2:
        await message.answer(T.PROMPT_TOPIC)
        return
    _, reply = await panel.apply_input('topic', parts[1], message.bot)
    await message.answer(reply)


@router.message(Command('backup'))
async def cmd_backup(message: Message) -> None:
    if not panel.allowed(message.from_user.id):
        return
    snapshot = store.dump_all()
    payload = {'app': 'shtab-autopost', 'version': 1,
               'exported': dt.datetime.now().isoformat(timespec='seconds'),
               'settings': snapshot.get('settings', []),
               'posts': snapshot.get('posts', [])[-300:]}
    path = '/tmp/autopost-backup.json'
    with open(path, 'w', encoding='utf-8') as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=1)
    await message.answer_document(FSInputFile(path, filename='autopost-backup.json'),
                                  caption=T.BACKUP_SENT)
    with contextlib.suppress(OSError):
        os.remove(path)


@router.message(Command('restore'))
async def cmd_restore(message: Message, state: FSMContext) -> None:
    if not panel.allowed(message.from_user.id):
        return
    await state.set_state(RestoreState.waiting)
    await message.answer(T.RESTORE_PROMPT)


@router.message(RestoreState.waiting, F.document)
async def restore_file(message: Message, state: FSMContext) -> None:
    if not panel.allowed(message.from_user.id):
        return
    try:
        file = await message.bot.get_file(message.document.file_id)
        raw = await message.bot.download_file(file.file_path)
        payload = json.loads(raw.read().decode('utf-8'))
        rows = store.load_all({'settings': payload.get('settings') or [],
                               'posts': payload.get('posts') or []})
    except Exception as e:  # noqa: BLE001
        await message.answer(T.RESTORE_FAIL)
        log.warning('восстановление не удалось: %s', e)
        return
    await state.clear()
    store.set_value('next_at', flow.plan_next(store.settings()))
    await message.answer(T.RESTORE_DONE.format(rows=rows, posts=len(store.dump_all()['posts'])))


@router.message(RestoreState.waiting)
async def restore_wait(message: Message) -> None:
    await message.answer(T.RESTORE_PROMPT)


@router.message(F.text & ~F.text.startswith('/'))
async def plain_text(message: Message) -> None:
    """Текст вне панели — не молчим, а показываем, что делать."""
    if not panel.allowed(message.from_user.id):
        return
    await message.answer('Чтобы изменить настройку, откройте панель — /start.\n'
                         'Панель: «Что писать», «Как писать», «Ритм», «Жанры», «ИИ».')


@router.message(F.text.startswith('/'))
async def unknown(message: Message) -> None:
    if not panel.allowed(message.from_user.id):
        return
    await message.answer(T.UNKNOWN)


# ─── тикер

async def tick(bot: Bot) -> dict:
    """Один шаг: черновики и расписание — для каждого канала с активной подпиской."""
    done, results = [], []
    try:
        access.sweep_expired()
        await remind_expiring(bot)
        for uid in store.active_uids():
            if not access.can_publish(uid):
                continue
            try:
                await flow.autopublish_old_drafts(bot, uid)
                result = await flow.run_slot(bot, uid)
            except Exception as e:  # noqa: BLE001
                log.warning('тикер споткнулся у %s: %s', uid, e)
                store.log('сбой тикера', str(e)[:160], uid=uid)
                continue
            results.append({'uid': uid, **result})
            if result.get('done'):
                done.append(uid)
        return {'done': bool(done), 'uids': done, 'results': results,
                'why': '' if done else 'слотов не было'}
    except Exception as e:  # noqa: BLE001
        log.warning('тикер споткнулся: %s', e)
        store.log('сбой тикера', str(e)[:160])
        return {'done': False, 'why': str(e)[:160]}


async def remind_expiring(bot: Bot, days: int = 3) -> int:
    """Раз в сутки — предупредить тех, у кого подписка на исходе."""
    today = dt.datetime.utcnow().date().isoformat()
    if store.get('remind_date', '', uid=config.ADMIN_CHAT_ID or 0) == today:
        return 0
    store.set_value('remind_date', today, uid=config.ADMIN_CHAT_ID or 0)
    sent = 0
    for row in access.expiring(days):
        uid = int(row['uid'])
        sub = access.subscription(uid)
        with contextlib.suppress(Exception):
            await bot.send_message(uid, T.ACCESS_REMIND.format(
                days=row['days_left'], until=access.until_text(sub['until'],
                                                               config.TZ_OFFSET)))
            sent += 1
    return sent


def install(dp) -> None:
    dp.message.middleware(ContextMiddleware())
    dp.callback_query.middleware(ContextMiddleware())
    dp.include_router(panel.router)
    dp.include_router(payflow.router)
    dp.include_router(admin.router)
    dp.include_router(router)
