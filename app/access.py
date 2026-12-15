"""Подписка: кто имеет право публиковать и до какого числа.

Правило простое: владелец бота — всегда; остальные — пока не истёк срок и нет блокировки.
Срок хранится в UTC, наружу показываем дату по часовому поясу пользователя.
"""
from __future__ import annotations

import datetime as dt
from typing import Dict, Optional

from . import config, store

STATUS_GUEST = 'guest'
STATUS_ACTIVE = 'active'
STATUS_EXPIRED = 'expired'
STATUS_BLOCKED = 'blocked'

STATUS_RU = {STATUS_GUEST: 'без подписки', STATUS_ACTIVE: 'подписка активна',
             STATUS_EXPIRED: 'подписка закончилась', STATUS_BLOCKED: 'заблокирован'}


def _days_left(until: Optional[dt.datetime]) -> int:
    if not until:
        return 0
    delta = until - dt.datetime.utcnow()
    return max(0, int(delta.total_seconds() // 86400) + (1 if delta.total_seconds() > 0 else 0))


def subscription(uid: int) -> Dict[str, object]:
    """Всё про доступ конкретного человека."""
    uid = int(uid)
    owner = config.is_owner(uid)
    row = store.user(uid) or {}
    until = store._parse(row.get('until')) if row.get('until') else None
    status = row.get('status') or STATUS_GUEST
    if owner:
        return {'owner': True, 'status': STATUS_ACTIVE, 'raw_status': STATUS_ACTIVE,
                'until': None, 'days_left': None, 'active': True,
                'plan': 'owner', 'title': 'владелец бота — доступ бессрочный'}
    if status == STATUS_BLOCKED:
        return {'owner': False, 'status': STATUS_BLOCKED, 'raw_status': status,
                'until': until, 'days_left': 0, 'active': False, 'plan': row.get('plan') or '',
                'title': STATUS_RU[STATUS_BLOCKED]}
    active = bool(until and until > dt.datetime.utcnow())
    status = STATUS_ACTIVE if active else (STATUS_EXPIRED if until else STATUS_GUEST)
    return {'owner': False, 'status': status, 'raw_status': row.get('status') or status,
            'until': until, 'days_left': _days_left(until), 'active': active,
            'plan': row.get('plan') or '', 'title': STATUS_RU[status]}


def can_publish(uid: int) -> bool:
    return bool(subscription(uid)['active'])


def until_text(until: Optional[dt.datetime], tz: int = 0) -> str:
    if not until:
        return '—'
    local = until + dt.timedelta(hours=tz)
    return local.strftime('%d.%m.%Y')


def grant(uid: int, days: int = 0, plan: str = 'month', amount: int = 0,
          extend: bool = True) -> dt.datetime:
    """Выдать или продлить доступ. Продление прибавляется к текущему сроку."""
    uid = int(uid)
    days = int(days or config.SUB_DAYS)
    row = store.user(uid) or {}
    current = store._parse(row.get('until')) if row.get('until') else None
    base = current if (extend and current and current > dt.datetime.utcnow()) \
        else dt.datetime.utcnow()
    until = base + dt.timedelta(days=days)
    if row.get('status') == STATUS_BLOCKED:
        pass                              # блокировку не снимаем автоматически
    else:
        store.update_user(uid, status=STATUS_ACTIVE)
    store.update_user(uid, until=until.isoformat(timespec='seconds'), plan=plan,
                      paid_total=int(row.get('paid_total') or 0) + int(amount or 0))
    store.log('подписка', f'выдана до {until.date().isoformat()} (+{days} дн.)', uid=uid)
    return until


def revoke(uid: int) -> None:
    store.update_user(int(uid), status=STATUS_EXPIRED, until='')
    store.log('подписка', 'доступ снят', uid=uid)


def block(uid: int, note: str = '') -> None:
    store.update_user(int(uid), status=STATUS_BLOCKED, note=note)
    store.log('подписка', f'заблокирован {note}'.strip(), uid=uid)


def unblock(uid: int) -> None:
    row = store.user(int(uid)) or {}
    until = store._parse(row.get('until')) if row.get('until') else None
    status = STATUS_ACTIVE if (until and until > dt.datetime.utcnow()) else STATUS_EXPIRED
    store.update_user(int(uid), status=status, note='')
    store.log('подписка', 'разблокирован', uid=uid)


def expiring(days: int = 3) -> list:
    """Кому пора напомнить про продление."""
    out = []
    for row in store.users(status=STATUS_ACTIVE):
        until = store._parse(row.get('until'))
        if not until:
            continue
        left = (until - dt.datetime.utcnow()).total_seconds() / 86400
        if 0 < left <= days:
            out.append({**row, 'days_left': int(left) + 1})
    return out


def sweep_expired() -> int:
    """Пометить истёкшие подписки — чтобы кабинет владельца показывал правду."""
    changed = 0
    now = dt.datetime.utcnow()
    for row in store.users(status=STATUS_ACTIVE):
        until = store._parse(row.get('until'))
        if until and until <= now:
            store.update_user(int(row['uid']), status=STATUS_EXPIRED)
            store.log('подписка', 'срок истёк', uid=int(row['uid']))
            changed += 1
    return changed
