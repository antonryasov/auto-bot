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

from . import config, diag, flow, groq, panel, schedule, store
from . import texts as T

log = logging.getLogger(__name__)
router = Router()


class RestoreState(StatesGroup):
    """Ждём файл копии после /restore."""
    waiting = State()


def is_owner(user_id: int) -> bool:
    return config.is_owner(int(user_id))


@router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext) -> None:
    await state.clear()
    if not is_owner(message.from_user.id):
        await message.answer(T.NOT_OWNER.format(uid=message.from_user.id))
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
    await message.answer(text, disable_web_page_preview=True, reply_markup=markup)


@router.message(Command('diag'))
async def cmd_diag(message: Message, bot: Bot) -> None:
    """Почему бот молчит: связь, ключ, канал, последние сбои — одной страницей."""
    if not is_owner(message.from_user.id):
        return
    await message.answer(await diag.report(bot))


@router.message(Command('help'))
async def cmd_help(message: Message) -> None:
    if not is_owner(message.from_user.id):
        return
    await message.answer(T.HELP, reply_markup=None)


@router.message(Command('next'))
async def cmd_next(message: Message) -> None:
    if not is_owner(message.from_user.id):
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
    if not is_owner(message.from_user.id):
        return
    store.set_value('paused', '1')
    store.log('пауза', 'командой /pause')
    await message.answer('Пауза. Ничего не публикуется. Продолжить — /resume')


@router.message(Command('resume'))
async def cmd_resume(message: Message) -> None:
    if not is_owner(message.from_user.id):
        return
    store.set_value('paused', '0')
    settings = store.settings()
    store.set_value('next_at', flow.plan_next(settings))
    await message.answer('Продолжаю. Следующий пост: ' + flow.next_slot_text())


@router.message(Command('stats'))
async def cmd_stats(message: Message) -> None:
    if not is_owner(message.from_user.id):
        return
    await message.answer(panel.stats_screen())


@router.message(Command('now'))
async def cmd_now(message: Message, bot: Bot) -> None:
    """Сгенерировать и опубликовать прямо сейчас, не дожидаясь слота."""
    if not is_owner(message.from_user.id):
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
    if not is_owner(message.from_user.id):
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
    if not is_owner(message.from_user.id):
        return
    parts = (message.text or '').split(maxsplit=1)
    if len(parts) < 2:
        await message.answer(T.PROMPT_SCHEDULE)
        return
    _, reply = await panel.apply_input('schedule', parts[1], message.bot)
    await message.answer(reply)


@router.message(Command('channel'))
async def cmd_channel(message: Message, bot: Bot) -> None:
    if not is_owner(message.from_user.id):
        return
    parts = (message.text or '').split(maxsplit=1)
    if len(parts) < 2:
        await message.answer(T.PROMPT_CHANNEL)
        return
    _, reply = await panel.apply_input('channel', parts[1], bot)
    await message.answer(reply)


@router.message(Command('topic'))
async def cmd_topic(message: Message) -> None:
    if not is_owner(message.from_user.id):
        return
    parts = (message.text or '').split(maxsplit=1)
    if len(parts) < 2:
        await message.answer(T.PROMPT_TOPIC)
        return
    _, reply = await panel.apply_input('topic', parts[1], message.bot)
    await message.answer(reply)


@router.message(Command('backup'))
async def cmd_backup(message: Message) -> None:
    if not is_owner(message.from_user.id):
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
    if not is_owner(message.from_user.id):
        return
    await state.set_state(RestoreState.waiting)
    await message.answer(T.RESTORE_PROMPT)


@router.message(RestoreState.waiting, F.document)
async def restore_file(message: Message, state: FSMContext) -> None:
    if not is_owner(message.from_user.id):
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
    if not is_owner(message.from_user.id):
        return
    await message.answer('Чтобы изменить настройку, откройте панель — /start.\n'
                         'Панель: «Что писать», «Как писать», «Ритм», «Жанры», «ИИ».')


@router.message(F.text.startswith('/'))
async def unknown(message: Message) -> None:
    if not is_owner(message.from_user.id):
        return
    await message.answer(T.UNKNOWN)


# ─── тикер

async def tick(bot: Bot) -> dict:
    """Один шаг: старые черновики, затем расписание."""
    try:
        await flow.autopublish_old_drafts(bot)
        result = await flow.run_slot(bot)
        return result
    except Exception as e:  # noqa: BLE001
        log.warning('тикер споткнулся: %s', e)
        store.log('сбой тикера', str(e)[:160])
        return {'done': False, 'why': str(e)[:160]}


def install(dp) -> None:
    dp.include_router(panel.router)
    dp.include_router(router)
