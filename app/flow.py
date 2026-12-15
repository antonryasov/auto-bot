"""Сердце бота: слот наступил → сгенерировали → опубликовали (или отдали на утверждение).

Здесь же превью, черновики и уведомления владельцу. Всё остальное (панель, команды,
тикер) дёргает эти функции, поэтому поведение одно и то же откуда бы ни пришло.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import html
import logging
from typing import Dict, Optional

from aiogram import Bot

from . import access, ai, config, keyboards as kb, prompts, publisher, schedule, store
from . import texts as T

log = logging.getLogger(__name__)

KIND_LABEL = {'text': 'пост', 'poll': 'опрос', 'quiz': 'квиз'}
RETRY_MINUTES = 7
MAX_RETRIES = 3


def esc(value) -> str:
    """Экранирование для HTML-сообщений бота: пост может содержать «<» и «&»."""
    return html.escape(str(value if value is not None else ''))


def rubric_label(key: str) -> str:
    return (prompts.RUBRICS.get(key) or {}).get('label', key or '—')


def render(post: Dict) -> str:
    """Как пост выглядит — для превью и черновиков."""
    kind = post.get('kind') or 'text'
    if kind == 'poll':
        options = '\n'.join(f'{i}. {opt}' for i, opt in
                            enumerate(post.get('options') or [], start=1))
        return T.PREVIEW_POLL.format(rubric=rubric_label(post.get('rubric', '')),
                                     question=esc(post.get('question') or '—'),
                                     options=esc(options or '—'))
    if kind == 'quiz':
        options = '\n'.join(f'{i}. {opt}' for i, opt in
                            enumerate(post.get('options') or [], start=1))
        correct = int(post.get('correct_option_id') or 0) + 1
        return T.PREVIEW_QUIZ.format(rubric=rubric_label(post.get('rubric', '')),
                                     question=esc(post.get('question') or '—'),
                                     options=esc(options or '—'), correct=correct,
                                     explanation=esc(post.get('explanation') or '—'))
    return T.PREVIEW_HEAD.format(rubric=rubric_label(post.get('rubric', '')),
                                 kind=KIND_LABEL.get(kind, kind),
                                 body=esc(post.get('body')) or T.PREVIEW_EMPTY)


def plain(post: Dict) -> str:
    """Текст поста без разметки — для коротких превью в списках."""
    raw = post.get('question') or post.get('body') or ' '.join(post.get('options') or [])
    return ' '.join(str(raw).split())[:110]


async def make_post(rubric: Optional[str] = None, extra: str = '', slot: str = '',
                    status: str = 'draft', tries: int = 2,
                    uid: Optional[int] = None) -> Dict:
    """Сгенерировать пост и сохранить в базу. Возвращает {ok, post, error, ...}."""
    settings = store.settings(uid)
    if not settings.get('topic'):
        return {'ok': False, 'error': 'не задана тематика — панель → «Что писать» → '
                                      '«Тематика»'}
    avoid = store.recent_texts(10, uid)
    result = await ai.generate(settings, rubric_key=rubric, avoid=avoid, extra=extra,
                              tries=tries)
    if not result['ok']:
        store.log('ошибка ИИ', str(result['error'])[:200], uid=uid)
        return {'ok': False, 'error': str(result['error'])}
    post = result['post']
    post_id = store.create_post(kind=post['kind'], rubric=post['rubric'],
                                body=post['body'], question=post['question'],
                                options=post['options'],
                                correct_option_id=post['correct_option_id'],
                                explanation=post['explanation'], status=status,
                                slot=slot, model=str(result['model']),
                                tokens=int(result['tokens']), uid=uid)
    saved = store.post(post_id) or {}
    return {'ok': True, 'post': saved, 'tokens': int(result['tokens']),
            'model': result['model']}


async def deliver(bot: Bot, post: Dict) -> Dict:
    """Опубликовать пост в канал и записать результат."""
    ok, message_id, reason = await publisher.publish(bot, post)
    owner = int(post.get('uid') or 0) or None
    if ok:
        store.mark_published(int(post['id']), message_id)
        store.set_value('last_result', f'опубликован #{post["id"]} '
                                       f'{dt.datetime.utcnow().isoformat(timespec="minutes")}',
                        uid=owner)
    else:
        owner = int(post.get('uid') or 0) or None
        store.mark_status(int(post['id']), 'failed', reason[:120])
        store.set_value('last_result', f'ошибка #{post["id"]}: {reason[:120]}', uid=owner)
        store.log('ошибка публикации', reason[:200], uid=owner)
        await notify(bot, T.PUBLISH_FAILED.format(reason=esc(reason)), uid=owner)
    return {'ok': ok, 'reason': reason, 'message_id': message_id}


async def notify(bot: Bot, text: str, once_in_minutes: int = 30,
                 uid: Optional[int] = None) -> bool:
    """Написать владельцу канала, но не чаще раза в N минут — иначе бот станет спамом."""
    target = int(uid or config.ADMIN_CHAT_ID or 0)
    if not target:
        return False
    last = store.get('notice_at', '', uid=target)
    if last and once_in_minutes:
        with contextlib.suppress(ValueError):
            if dt.datetime.fromisoformat(last) > dt.datetime.utcnow() - \
                    dt.timedelta(minutes=once_in_minutes):
                return False
    with contextlib.suppress(Exception):
        await bot.send_message(target, text)
        store.set_value('notice_at', dt.datetime.utcnow().isoformat(timespec='seconds'),
                        uid=target)
        return True
    return False


def plan_next(settings: Optional[Dict] = None, after: Optional[dt.datetime] = None,
              jitter: int = 120, uid: Optional[int] = None) -> str:
    settings = settings or store.settings(uid)
    moment = schedule.next_after(after or dt.datetime.utcnow(), settings,
                                 config.TZ_OFFSET, jitter_seconds=jitter)
    return moment.isoformat() if moment else ''


def next_slot_text(settings: Optional[Dict] = None, uid: Optional[int] = None) -> str:
    settings = settings or store.settings(uid)
    raw = str(settings.get('next_at') or '')
    try:
        moment = dt.datetime.fromisoformat(raw)
    except ValueError:
        moment = None
    if not moment:
        moment = schedule.next_after(dt.datetime.utcnow(), settings, config.TZ_OFFSET)
    return schedule.human_time(moment, config.TZ_OFFSET)


def ready(settings: Optional[Dict] = None, uid: Optional[int] = None) -> Dict[str, str]:
    """Готов ли канал работать. Возвращает {ok: '1'|'', why: текст}."""
    settings = settings or store.settings(uid)
    if not settings.get('channel'):
        return {'ok': '', 'why': 'нет канала'}
    if not settings.get('topic'):
        return {'ok': '', 'why': 'нет тематики'}
    if not settings.get('rubrics'):
        return {'ok': '', 'why': 'все жанры выключены'}
    return {'ok': '1', 'why': ''}


async def draft_message(bot: Bot, post: Dict) -> None:
    """Отправить черновик владельцу канала с кнопками решения."""
    target = int(post.get('uid') or config.ADMIN_CHAT_ID or 0)
    if not target:
        return
    slot = post.get('slot') or ''
    when = ''
    if slot:
        with contextlib.suppress(ValueError):
            when = schedule.human_time(dt.datetime.fromisoformat(slot), config.TZ_OFFSET)
    head = T.DRAFT_HEAD.format(rubric=rubric_label(post.get('rubric', '')),
                               slot=f'Слот: {when}' if when else '')
    with contextlib.suppress(Exception):
        await bot.send_message(target, head + render(post),
                               reply_markup=kb.draft(int(post['id'])))


async def run_slot(bot: Bot, uid: Optional[int] = None) -> Dict:
    """Один шаг расписания для одного канала: слот наступил — делаем и публикуем."""
    uid = int(uid or config.ADMIN_CHAT_ID or 0)
    settings = store.settings(uid)
    if not access.can_publish(uid):
        return {'done': False, 'why': 'подписка не активна'}
    if settings['paused']:
        return {'done': False, 'why': 'пауза'}
    gate = ready(settings)
    if not gate['ok']:
        return {'done': False, 'why': gate['why']}
    now = dt.datetime.utcnow()
    raw = str(settings.get('next_at') or '')
    try:
        next_at = dt.datetime.fromisoformat(raw)
    except ValueError:
        next_at = None
    if not next_at:
        store.set_value('next_at', plan_next(settings, now), uid=uid)
        return {'done': False, 'why': 'расписание спланировано'}
    if now < next_at:
        return {'done': False, 'why': 'ещё не время'}

    slot_iso = next_at.isoformat()
    result = await make_post(slot=slot_iso, status='draft' if settings['approve'] else 'sample',
                             uid=uid)
    if not result['ok']:
        retries = int(store.get('retry_count', '', uid) or 0) + 1
        if retries <= MAX_RETRIES:
            store.set_value('retry_count', retries, uid=uid)
            store.set_value('next_at',
                            (now + dt.timedelta(minutes=RETRY_MINUTES)).isoformat(),
                            uid=uid)
            store.log('повтор', f'попытка {retries}: {result["error"][:120]}', uid=uid)
        else:
            store.set_value('retry_count', 0, uid=uid)
            store.set_value('next_at', plan_next(settings, now), uid=uid)
            await notify(bot, T.GEN_FAILED.format(reason=esc(result['error'])),
                         once_in_minutes=0, uid=uid)
        return {'done': False, 'why': result['error']}

    store.set_value('retry_count', 0, uid=uid)
    post = result['post']
    if settings['approve']:
        await draft_message(bot, post)
        store.set_value('next_at', plan_next(settings, now), uid=uid)
        return {'done': True, 'mode': 'черновик', 'post': post}

    delivered = await deliver(bot, post)
    store.set_value('next_at', plan_next(settings, now), uid=uid)
    return {'done': bool(delivered['ok']), 'mode': 'публикация', 'post': post,
            'reason': delivered.get('reason', '')}


async def autopublish_old_drafts(bot: Bot, uid: Optional[int] = None) -> int:
    """Черновик долго висит без ответа — публикуем сами, чтобы канал не встал."""
    settings = store.settings(uid)
    if not settings['approve']:
        return 0
    draft = store.pending_draft(uid)
    if not draft:
        return 0
    try:
        created = dt.datetime.fromisoformat(str(draft.get('created') or ''))
    except ValueError:
        return 0
    if dt.datetime.utcnow() - created < dt.timedelta(minutes=config.DRAFT_WAIT_MIN):
        return 0
    delivered = await deliver(bot, draft)
    if delivered['ok']:
        store.log('черновик опубликован без ответа', f'#{draft["id"]}', uid=uid)
    return 1
