"""Панель управления внутри бота: все экраны, кнопки и поля настройки.

Панель — единственное место, где владелец что-то меняет. Команды (/schedule и прочие)
зовут те же функции, поэтому состояние всегда совпадает с тем, что на экране.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import html
import logging
from typing import Dict, Optional, Tuple

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from . import channel as channel_mod
from . import diag
from . import access, config, flow, groq, keyboards as kb, presets, prompts, schedule, store
from . import payflow
from . import texts as T

log = logging.getLogger(__name__)
router = Router()


class Edit(StatesGroup):
    waiting = State()


FIELDS: Dict[str, Dict[str, str]] = {
    'topic': {'label': 'Тематика', 'prompt': 'PROMPT_TOPIC', 'limit': 400},
    'audience': {'label': 'Аудитория', 'prompt': 'PROMPT_AUDIENCE', 'limit': 300},
    'hashtags': {'label': 'Хештеги', 'prompt': 'PROMPT_HASHTAGS', 'limit': 200},
    'cta': {'label': 'CTA', 'prompt': 'PROMPT_CTA', 'limit': 300},
    'stopwords': {'label': 'Стоп-слова', 'prompt': 'PROMPT_STOPWORDS', 'limit': 300},
    'rules': {'label': 'Ограничения', 'prompt': 'PROMPT_RULES', 'limit': 400},
    'language': {'label': 'Язык', 'prompt': 'PROMPT_TOPIC', 'limit': 40},
    'channel': {'label': 'Канал', 'prompt': 'PROMPT_CHANNEL', 'limit': 100},
    'schedule': {'label': 'Ритм', 'prompt': 'PROMPT_SCHEDULE', 'limit': 100},
}

CLEARABLE = {'hashtags', 'cta', 'stopwords', 'rules', 'audience'}


def is_owner(user_id: int) -> bool:
    return config.is_owner(int(user_id))


def esc(value) -> str:
    return html.escape(str(value if value is not None else ''))


# ─── состояние на экране

def rubrics_line(settings: Dict) -> str:
    active = [prompts.RUBRICS[key]['label'] for key in settings.get('rubrics') or []
              if key in prompts.RUBRICS]
    total = len(prompts.RUBRICS)
    if not active:
        return 'все выключены — бот не сможет писать'
    if len(active) == total:
        return f'все {total}'
    return ', '.join(active)


def state_line(settings: Dict) -> str:
    if settings['paused']:
        return T.STATE_PAUSE
    if not settings.get('channel'):
        return T.STATE_NO_CHANNEL
    if not settings.get('topic'):
        return T.STATE_NO_TOPIC
    if not groq.has_key():
        return T.STATE_NO_KEY
    if settings['approve']:
        return T.STATE_MODERATION
    return T.STATE_WORK


def home_screen() -> Tuple[str, object]:
    settings = store.settings()
    stats = store.stats()
    text = T.MAIN.format(
        channel=esc(settings['channel']) or 'не выбран',
        topic=esc((settings['topic'] or 'не задана')[:90]),
        rhythm=schedule.describe(settings),
        rubrics=rubrics_line(settings),
        state=state_line(settings),
        next_at=flow.next_slot_text(settings),
        today=stats['published_today'], week=stats['published_week'],
        total=stats['published_all'], tokens=stats['tokens'])
    sub = access.subscription(store._u())
    if not sub['owner']:
        text += ('\nПодписка: ' + ('активна до '
                 + access.until_text(sub['until'], config.TZ_OFFSET)
                 if sub['active'] else 'не активна — продлите в /sub'))
    markup = kb.main(settings, rubrics_count=len(settings.get('rubrics') or []),
                     paused=settings['paused'], approve=settings['approve'])
    return text, markup


def stats_screen() -> str:
    stats = store.stats()
    return T.STATS.format(today=stats['published_today'], week=stats['published_week'],
                          total=stats['published_all'], polls=stats['polls'],
                          drafts=stats['drafts'], failed=stats['failed'],
                          tokens=stats['tokens'])


def recent_screen() -> Tuple[str, object]:
    posts = store.last_published(5)
    if not posts:
        return T.RECENT_EMPTY, kb.back()
    lines = [T.RECENT_HEAD]
    for index, post in enumerate(posts, start=1):
        when = '—'
        with contextlib.suppress(ValueError):
            when = schedule.human_time(dt.datetime.fromisoformat(post['created']),
                                       config.TZ_OFFSET)
        lines.append(T.RECENT_ITEM.format(num=index, when=when,
                                          kind=flow.KIND_LABEL.get(post['kind'], post['kind']),
                                          rubric=flow.rubric_label(post['rubric']),
                                          preview=flow.plain(post)))
    return '\n'.join(lines), kb.recent(posts)


def ai_screen() -> Tuple[str, object]:
    settings = store.settings()
    text = T.AI_SCREEN.format(model=settings.get('model') or config.GROQ_MODEL,
                              temperature=settings.get('temperature') or 0.9,
                              key=('есть' if groq.has_key() else 'нет — добавьте '
                                   'GROQ_API_KEY в переменные сервера'),
                              last_result=esc(settings.get('last_result') or 'пока ничего'))
    return text, kb.ai(settings)


# ─── служебное

async def _edit(call: CallbackQuery, text: str, markup=None) -> None:
    with contextlib.suppress(Exception):
        if call.message and getattr(call.message, 'text', None) is not None:
            await call.message.edit_text(text, disable_web_page_preview=True,
                                         reply_markup=markup)
            return
    with contextlib.suppress(Exception):
        await call.message.answer(text, disable_web_page_preview=True, reply_markup=markup)


def allowed(user_id: int) -> bool:
    """Панель доступна владельцу и всем, у кого активна подписка."""
    return is_owner(user_id) or access.can_publish(user_id)


async def _deny(target) -> None:
    """Вместо панели показать экран подписки — без ругани и тупиков."""
    if isinstance(target, CallbackQuery):
        await target.answer('Нужна подписка', show_alert=False)
        await payflow.show_subscribe(target, 'Чтобы открыть панель, оформите подписку.')
        return
    await target.answer('Панель открывается после оплаты подписки. Нажмите /sub.')


# ─── главные экраны

@router.callback_query(F.data == 'p:home')
async def cb_home(call: CallbackQuery, state: FSMContext) -> None:
    if not allowed(call.from_user.id):
        await _deny(call)
        return
    await state.clear()
    text, markup = home_screen()
    await _edit(call, text, markup)
    await call.answer()


@router.callback_query(F.data == 'p:what')
async def cb_what(call: CallbackQuery) -> None:
    if not allowed(call.from_user.id):
        await _deny(call)
        return
    settings = store.settings()
    await _edit(call, T.WHAT.format(
        topic=esc(settings['topic']) or 'не задана',
        audience=esc(settings['audience']) or 'не задана',
        rubrics=esc(rubrics_line(settings)),
        stopwords=esc(settings['stopwords']) or 'нет',
        rules=esc(settings['rules']) or 'нет'), kb.what())
    await call.answer()


@router.callback_query(F.data == 'p:how')
async def cb_how(call: CallbackQuery) -> None:
    if not allowed(call.from_user.id):
        await _deny(call)
        return
    settings = store.settings()
    await _edit(call, T.HOW.format(
        tone=esc(settings['tone']) or '—', length=esc(settings['length']) or '—',
        emoji=esc(settings['emoji']) or '—', hashtags=esc(settings['hashtags']) or 'нет',
        cta=esc(settings['cta']) or 'нет', language=esc(settings['language']) or 'русский'),
        kb.how(settings))
    await call.answer()


@router.callback_query(F.data == 'p:when')
async def cb_when(call: CallbackQuery) -> None:
    if not allowed(call.from_user.id):
        await _deny(call)
        return
    settings = store.settings()
    today = (dt.datetime.utcnow() + dt.timedelta(hours=config.TZ_OFFSET)).date()
    slots = schedule.slots_for_day(today, settings, config.TZ_OFFSET)
    slot_text = ', '.join((slot + dt.timedelta(hours=config.TZ_OFFSET)).strftime('%H:%M')
                          for slot in slots[:8]) or 'сегодня слотов нет'
    await _edit(call, T.WHEN.format(rhythm=schedule.describe(settings), slots=slot_text,
                                    next_at=flow.next_slot_text(settings)), kb.when(settings))
    await call.answer()


@router.callback_query(F.data == 'p:rubrics')
async def cb_rubrics(call: CallbackQuery) -> None:
    if not allowed(call.from_user.id):
        await _deny(call)
        return
    settings = store.settings()
    await _edit(call, '<b>Жанры постов</b>\nВключено: ' + rubrics_line(settings)
                + '\n\nБот выбирает жанр случайно из включённых — канал не выглядит '
                  'однообразным.\nОпрос и квиз публикуются как настоящие опросы Telegram.',
                kb.rubrics(settings))
    await call.answer()


@router.callback_query(F.data == 'p:ai')
async def cb_ai(call: CallbackQuery) -> None:
    if not allowed(call.from_user.id):
        await _deny(call)
        return
    text, markup = ai_screen()
    await _edit(call, text, markup)
    await call.answer()


@router.callback_query(F.data == 'p:stats')
async def cb_stats(call: CallbackQuery) -> None:
    if not allowed(call.from_user.id):
        await _deny(call)
        return
    await _edit(call, stats_screen() + '\n\n' + _log_tail_text(), kb.back())
    await call.answer()


def _log_tail_text() -> str:
    rows = [row for row in store.log_tail(40) if row['kind'] in
            ('ошибка ИИ', 'ошибка публикации', 'повтор', 'пропуск')][:3]
    if not rows:
        return 'Ошибок в журнале нет.'
    lines = ['<b>Последние сбои</b>']
    for row in rows:
        lines.append(f'· {row["moment"][5:16].replace("T", " ")} · {esc(row["kind"])}: '
                     f'{esc(row["note"])[:100]}')
    return '\n'.join(lines)


@router.callback_query(F.data == 'p:recent')
async def cb_recent(call: CallbackQuery) -> None:
    if not allowed(call.from_user.id):
        await _deny(call)
        return
    text, markup = recent_screen()
    await _edit(call, text, markup)
    await call.answer()


@router.callback_query(F.data == 'p:diag')
async def cb_diag(call: CallbackQuery, bot: Bot) -> None:
    if not allowed(call.from_user.id):
        await _deny(call)
        return
    await call.answer('Проверяю связь…')
    await _edit(call, await diag.report(bot), kb.back())


@router.callback_query(F.data == 'p:help')
async def cb_help(call: CallbackQuery) -> None:
    if not allowed(call.from_user.id):
        await _deny(call)
        return
    await _edit(call, T.HELP, kb.back())
    await call.answer()


@router.callback_query(F.data == 'p:channel')
async def cb_channel(call: CallbackQuery) -> None:
    if not allowed(call.from_user.id):
        await _deny(call)
        return
    settings = store.settings()
    await _edit(call, '<b>Канал публикации</b>\nСейчас: '
                      f'<code>{esc(settings["channel"]) or "не выбран"}</code>\n\n'
                      + T.PROMPT_CHANNEL, kb.channel())
    await call.answer()


# ─── переключатели

@router.callback_query(F.data.startswith('p:toggle:'))
async def cb_toggle(call: CallbackQuery) -> None:
    if not allowed(call.from_user.id):
        await _deny(call)
        return
    key = call.data.split(':', 2)[2]
    settings = store.settings()
    if key == 'pause':
        store.set_value('paused', '0' if settings['paused'] else '1')
        if not settings['paused']:
            store.log('пауза', 'автопостинг остановлен')
        else:
            store.set_value('next_at', flow.plan_next(store.settings()))
        await call.answer('Остановил' if not settings['paused'] else 'Продолжаю')
    elif key == 'approve':
        store.set_value('approve', '0' if settings['approve'] else '1')
        await call.answer('Черновики включены' if not settings['approve']
                          else 'Черновики выключены')
    else:
        await call.answer()
        return
    text, markup = home_screen()
    await _edit(call, text, markup)


@router.callback_query(F.data.startswith('p:day:'))
async def cb_day(call: CallbackQuery) -> None:
    if not allowed(call.from_user.id):
        await _deny(call)
        return
    day = int(call.data.split(':')[2])
    settings = store.settings()
    active = {int(x) for x in str(settings.get('days') or '').split(',') if x.isdigit()}
    if day in active:
        if len(active) == 1:
            await call.answer('Хотя бы один день нужен', show_alert=True)
            return
        active.discard(day)
    else:
        active.add(day)
    store.set_many({'days': ','.join(str(d) for d in sorted(active))})
    settings = store.settings()
    store.set_value('next_at', flow.plan_next(settings))
    await _edit(call, 'Дни обновлены: <b>' + schedule.describe(settings) + '</b>',
                kb.days(settings))
    await call.answer('Ок')


@router.callback_query(F.data.startswith('p:rub:'))
async def cb_rubric(call: CallbackQuery) -> None:
    if not allowed(call.from_user.id):
        await _deny(call)
        return
    key = call.data.split(':')[2]
    if key not in prompts.RUBRICS:
        await call.answer('Неизвестный жанр', show_alert=True)
        return
    settings = store.settings()
    active = list(settings.get('rubrics') or [])
    if key in active:
        if len(active) == 1:
            await call.answer('Оставьте хотя бы один жанр — иначе писать нечего',
                              show_alert=True)
            return
        active.remove(key)
    else:
        active.append(key)
    store.set_value('rubrics', ','.join(active))
    settings = store.settings()
    await _edit(call, '<b>Жанры постов</b>\nВключено: ' + rubrics_line(settings),
                kb.rubrics(settings))
    await call.answer('Включён' if key in active else 'Выключен')


# ─── пресеты и поля

@router.callback_query(F.data.in_({'p:tone', 'p:length', 'p:emoji', 'p:perday',
                                   'p:window', 'p:interval', 'p:days'}))
async def cb_presets(call: CallbackQuery) -> None:
    if not allowed(call.from_user.id):
        await _deny(call)
        return
    settings = store.settings()
    screens = {
        'p:tone': ('<b>Тон</b>\nСейчас: {}\n\nКаким голосом писать посты?'
                   .format(settings['tone'] or '—'), kb.tone()),
        'p:length': ('<b>Объём</b>\nСейчас: {}\n\nДлина поста в знаках.'
                     .format(settings['length'] or '—'), kb.length()),
        'p:emoji': ('<b>Эмодзи</b>\nСейчас: {}\n\nСколько эмодзи допустимо в тексте.'
                    .format(settings['emoji'] or '—'), kb.emoji()),
        'p:perday': ('<b>Постов в день</b>\nСейчас: {}\n\nСколько постов должен '
                     'выпускать бот в выбранные дни.'
                     .format(settings['per_day']), kb.per_day()),
        'p:window': ('<b>Окно публикаций</b>\nСейчас: {}–{}\n\nВ эти часы бот публикует, '
                     'ночью молчит.'.format(settings['from_time'], settings['to_time']),
                     kb.windows()),
        'p:interval': ('<b>Интервал</b>\nСейчас: {}\n\nРежим «интервал» главнее, чем '
                       '«сколько в день»: бот публикует через равные промежутки.'
                       .format(f'каждые {settings["interval_min"]} мин'
                               if settings['interval_min'] else 'выключен'), kb.intervals()),
        'p:days': ('<b>Дни недели</b>\nСейчас: {}\n\nОтметьте дни, когда публиковать.'
                   .format(schedule.describe(settings)), kb.days(settings)),
    }
    text, markup = screens[call.data]
    await _edit(call, text, markup)
    await call.answer()


@router.callback_query(F.data.startswith('p:tone|') | F.data.startswith('p:length|')
                       | F.data.startswith('p:emoji|'))
async def cb_preset_value(call: CallbackQuery) -> None:
    """Короткий код пресета из кнопки: p:tone|expert → значение и сохранение."""
    if not allowed(call.from_user.id):
        await _deny(call)
        return
    group, _, code = call.data[2:].partition('|')
    chosen = presets.value(group, code)
    if not chosen:
        await call.answer('Не понял вариант', show_alert=True)
        return
    store.set_value(group, chosen)
    settings = store.settings()
    screen = {
        'tone': ('<b>Тон</b>\nСейчас: {}\n\nКаким голосом писать посты?'
                 .format(esc(settings['tone'])), kb.tone()),
        'length': ('<b>Объём</b>\nСейчас: {}\n\nДлина поста в знаках.'
                   .format(esc(settings['length'])), kb.length()),
        'emoji': ('<b>Эмодзи</b>\nСейчас: {}\n\nСколько эмодзи допустимо в тексте.'
                  .format(esc(settings['emoji'])), kb.emoji()),
    }[group]
    await _edit(call, screen[0], screen[1])
    await call.answer('Сохранено')


@router.callback_query(F.data.startswith('p:set:'))
async def cb_set(call: CallbackQuery) -> None:
    if not allowed(call.from_user.id):
        await _deny(call)
        return
    payload = call.data.split(':', 2)[2]
    key, _, value = payload.partition('|')
    ok, message = apply_value(key, value)
    await call.answer(message[:200], show_alert=not ok)
    if not ok:
        return
    settings = store.settings()
    if key in ('per_day', 'interval_min', 'from_time', 'to_time', 'days'):
        store.set_value('next_at', flow.plan_next(settings))
        text, markup = home_screen() if key == 'per_day' else (
            T.WHEN.format(rhythm=schedule.describe(settings), slots='—',
                          next_at=flow.next_slot_text(settings)), kb.when(settings))
        await _edit(call, text, markup)
    elif key == 'model':
        await call.answer(f'Модель: {value}', show_alert=False)
        text, markup = ai_screen()
        await _edit(call, text, markup)
    elif key == 'temperature':
        text, markup = ai_screen()
        await _edit(call, text, markup)
    elif key == 'rubrics':
        settings = store.settings()
        await _edit(call, '<b>Жанры постов</b>\nВключено: ' + rubrics_line(settings),
                    kb.rubrics(settings))
    else:
        await _edit(call, 'Сохранено: <b>{}</b>'.format(esc(value)), kb.back())


def apply_value(key: str, value: str) -> Tuple[bool, str]:
    """Применить настройку из кнопки. Возвращает (ок, что сказать владельцу)."""
    if key == 'window':
        left, _, right = value.partition('|')
        store.set_many({'from_time': left, 'to_time': right})
        return True, f'Окно {left}–{right}'
    if key == 'per_day':
        try:
            number = max(1, min(48, int(value)))
        except ValueError:
            return False, 'Нужно число от 1 до 48'
        store.set_many({'per_day': number, 'interval_min': 0})
        return True, f'{number} постов в день'
    if key == 'interval_min':
        try:
            number = max(0, int(value))
        except ValueError:
            return False, 'Нужно число минут'
        store.set_value('interval_min', number)
        return True, f'каждые {number} мин' if number else 'режим «сколько в день»'
    if key == 'days':
        store.set_value('days', value)
        return True, 'дни обновлены'
    if key == 'rubrics':
        if value == 'all':
            store.set_value('rubrics', ','.join(prompts.RUBRICS))
            return True, 'включены все жанры'
        if value == 'text':
            store.set_value('rubrics', 'useful,story,insight,checklist')
            return True, 'только текстовые жанры'
        store.set_value('rubrics', value)
        return True, 'жанры обновлены'
    if key == 'model':
        store.set_value('model', value)
        return True, f'модель {value}'
    if key == 'temperature':
        store.set_value('temperature', value)
        return True, f'температура {value}'
    if key in ('tone', 'length', 'emoji', 'language', 'hashtags', 'cta', 'stopwords',
               'rules', 'topic', 'audience'):
        store.set_value(key, value)
        return True, 'сохранено'
    return False, 'Такую настройку не знаю'


@router.callback_query(F.data.startswith('p:field:'))
async def cb_field(call: CallbackQuery, state: FSMContext) -> None:
    if not allowed(call.from_user.id):
        await _deny(call)
        return
    key = call.data.split(':')[2]
    spec = FIELDS.get(key)
    if not spec:
        await call.answer('Поле не найдено', show_alert=True)
        return
    await state.set_state(Edit.waiting)
    await state.update_data(field=key)
    prompt = getattr(T, spec['prompt'])
    await _edit(call, prompt, kb.cancel())
    await call.answer()


@router.message(Edit.waiting)
async def field_input(message: Message, state: FSMContext, bot: Bot) -> None:
    if not allowed(message.from_user.id):
        await _deny(message)
        return
    data = await state.get_data()
    key = data.get('field') or ''
    raw = (message.text or '').strip()
    if raw.startswith('/') and raw.lower() not in ('/cancel', '/отмена'):
        await state.clear()
        await message.answer('Ввод отменил — команду пришлите ещё раз.')
        return
    if raw.lower() in ('/cancel', '/отмена', 'отмена'):
        await state.clear()
        text, markup = home_screen()
        await message.answer(T.CANCELLED)
        await message.answer(text, reply_markup=markup)
        return
    spec = FIELDS.get(key) or {}
    if len(raw) > int(spec.get('limit') or 400):
        await message.answer(f'Слишком длинно — до {spec.get("limit")} знаков. '
                             'Сократите и пришлите ещё раз.')
        return
    ok, reply = await apply_input(key, raw, bot)
    if not ok:
        await message.answer(reply)
        return
    await state.clear()
    text, markup = home_screen()
    await message.answer(reply)
    await message.answer(text, reply_markup=markup)


async def apply_input(key: str, raw: str, bot: Bot) -> Tuple[bool, str]:
    """Проверить и сохранить значение, введённое текстом."""
    value = raw.strip()
    if key == 'channel':
        if not value:
            return False, 'Нужно имя канала, например @my_channel'
        name = channel_mod.normalize(value)
        ok, details = await channel_mod.verify(bot, name)
        if not ok:
            return False, T.CHANNEL_ERROR.format(channel=esc(name), reason=esc(details))
        store.set_value('channel', name)
        store.set_value('next_at', flow.plan_next(store.settings()))
        return True, T.CHANNEL_OK.format(channel=esc(name), rights=esc(details))
    if key == 'schedule':
        try:
            changes = schedule.parse(value, store.settings())
        except ValueError as e:
            return False, str(e)
        store.set_many(changes)
        store.set_value('next_at', flow.plan_next(store.settings()))
        return True, 'Готово. Теперь: <b>' + schedule.describe(store.settings()) + '</b>'
    if key in CLEARABLE and value in ('-', '—', 'пусто', 'нет'):
        store.set_value(key, '')
        return True, f'{FIELDS[key]["label"]}: очищено'
    if key == 'topic' and len(value) < 3:
        return False, 'Тематика слишком короткая — опишите хотя бы тремя словами.'
    store.set_value(key, value)
    label = (FIELDS.get(key) or {}).get('label', key)
    if key in ('per_day', 'interval_min', 'from_time', 'to_time', 'days'):
        store.set_value('next_at', flow.plan_next(store.settings()))
    return True, T.SAVED.format(field=label, value=esc(value))


# ─── проверки и генерация

@router.callback_query(F.data == 'p:check_key')
async def cb_check_key(call: CallbackQuery) -> None:
    if not allowed(call.from_user.id):
        await _deny(call)
        return
    await call.answer('Проверяю ключ…')
    result = await groq.check()
    if result['ok']:
        text = T.KEY_OK.format(model=result['model'], tokens=result['tokens'])
        store.set_value('last_result', f'ключ ок · {result["model"]}')
    else:
        text = T.KEY_BAD.format(reason=esc(result['reason']))
        store.set_value('last_result', f'ключ: {result["reason"][:100]}')
    await _edit(call, text, kb.back('p:ai'))


@router.callback_query(F.data == 'p:check_channel')
async def cb_check_channel(call: CallbackQuery, bot: Bot) -> None:
    if not allowed(call.from_user.id):
        await _deny(call)
        return
    settings = store.settings()
    if not settings['channel']:
        await call.answer('Канал ещё не выбран', show_alert=True)
        return
    await call.answer('Проверяю права…')
    ok, details = await channel_mod.verify(bot, settings['channel'])
    text = (T.CHANNEL_OK.format(channel=esc(settings['channel']), rights=esc(details)) if ok
            else T.CHANNEL_ERROR.format(channel=esc(settings['channel']), reason=esc(details)))
    await _edit(call, text, kb.back('p:channel'))


@router.callback_query(F.data == 'p:test')
async def cb_test(call: CallbackQuery, bot: Bot) -> None:
    if not allowed(call.from_user.id):
        await _deny(call)
        return
    await call.answer('ИИ пишет пример…')
    await _edit(call, T.GENERATING, None)
    result = await flow.make_post(status='sample')
    if not result['ok']:
        await _edit(call, T.GEN_FAILED.format(reason=esc(result['error'])), kb.back('p:ai'))
        return
    post = result['post']
    store.set_value('sample_id', str(post['id']))
    await _edit(call, flow.render(post), kb.test_result())


@router.callback_query(F.data == 'p:test:again')
async def cb_test_again(call: CallbackQuery) -> None:
    if not allowed(call.from_user.id):
        await _deny(call)
        return
    await call.answer('Ещё вариант…')
    result = await flow.make_post(status='sample')
    if not result['ok']:
        await _edit(call, T.GEN_FAILED.format(reason=esc(result['error'])), kb.back('p:ai'))
        return
    post = result['post']
    store.set_value('sample_id', str(post['id']))
    await _edit(call, flow.render(post), kb.test_result())


@router.callback_query(F.data == 'p:test:pub')
async def cb_test_publish(call: CallbackQuery, bot: Bot) -> None:
    if not allowed(call.from_user.id):
        await _deny(call)
        return
    post = store.post(int(store.get('sample_id') or 0))
    if not post:
        await call.answer('Пример потерялся — сгенерируйте заново', show_alert=True)
        return
    await call.answer('Публикую…')
    delivered = await flow.deliver(bot, post)
    text = T.PUBLISHED if delivered['ok'] else T.PUBLISH_FAILED.format(
        reason=esc(delivered['reason']))
    home_text, markup = home_screen()
    await _edit(call, text + '\n\n' + home_text, markup)


@router.callback_query(F.data.startswith('p:draft:'))
async def cb_draft(call: CallbackQuery, bot: Bot) -> None:
    if not allowed(call.from_user.id):
        await _deny(call)
        return
    parts = call.data.split(':')
    action, post_id = parts[2], int(parts[3])
    post = store.post(post_id)
    if not post:
        await call.answer('Черновик уже обработан', show_alert=True)
        return
    if action == 'pub':
        delivered = await flow.deliver(bot, post)
        if delivered['ok']:
            await _edit(call, T.DRAFT_PUBLISHED, kb.back())
            await call.answer('Опубликовано')
        else:
            await _edit(call, T.PUBLISH_FAILED.format(reason=delivered['reason']),
                        kb.draft(post_id))
            await call.answer('Не вышло', show_alert=True)
        return
    if action == 'skip':
        store.mark_status(post_id, 'skipped')
        settings = store.settings()
        store.set_value('next_at', flow.plan_next(settings))
        await _edit(call, T.DRAFT_SKIPPED, kb.back())
        await call.answer('Пропустил')
        return
    if action == 'again':
        store.mark_status(post_id, 'skipped', 'заменён другим вариантом')
        await call.answer('Пишу другой…')
        result = await flow.make_post(slot=post.get('slot') or '', status='draft')
        if not result['ok']:
            await _edit(call, T.GEN_FAILED.format(reason=result['error']), kb.back())
            return
        fresh = result['post']
        await _edit(call, T.DRAFT_REGENERATED + '\n\n' + flow.render(fresh),
                    kb.draft(int(fresh['id'])))
        return
    await call.answer()


@router.callback_query(F.data.startswith('p:open:'))
async def cb_open(call: CallbackQuery) -> None:
    if not allowed(call.from_user.id):
        await _deny(call)
        return
    post = store.post(int(call.data.split(':')[2]))
    if not post:
        await call.answer('Пост не найден', show_alert=True)
        return
    when = '—'
    with contextlib.suppress(ValueError):
        when = schedule.human_time(dt.datetime.fromisoformat(post['created']),
                                   config.TZ_OFFSET)
    head = (f'<b>Пост #{post["id"]}</b> · {flow.KIND_LABEL.get(post["kind"], post["kind"])}'
            f' · {flow.rubric_label(post["rubric"])}\n{when} · {post["status"]}'
            f' · {esc(post["model"]) or "—"}\n\n')
    await _edit(call, head + flow.render(post), kb.back('p:recent'))
    await call.answer()


@router.callback_query(F.data == 'p:noop')
async def cb_noop(call: CallbackQuery) -> None:
    await call.answer()
