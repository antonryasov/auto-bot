"""Расписание публикаций: чистые функции, без базы и без сети.

Время внутри — наивный UTC (как и во всей базе), наружу — часы пользователя:
`TZ_OFFSET` прибавляется только для показа и для расчёта слотов.
"""
from __future__ import annotations

import datetime as dt
import random
from typing import Dict, List, Optional

DAY_NAMES = {1: 'пн', 2: 'вт', 3: 'ср', 4: 'чт', 5: 'пт', 6: 'сб', 7: 'вс'}
DAY_FULL = {1: 'понедельник', 2: 'вторник', 3: 'среда', 4: 'четверг',
            5: 'пятница', 6: 'суббота', 7: 'воскресенье'}


def _hm(text: str) -> Optional[int]:
    """'10:30' → 630 минут."""
    chunk = str(text or '').strip().replace('.', ':')
    if not chunk:
        return None
    if ':' not in chunk:
        if chunk.isdigit() and 0 <= int(chunk) <= 23:
            return int(chunk) * 60
        return None
    hours, _, minutes = chunk.partition(':')
    if not hours.isdigit() or not minutes.isdigit():
        return None
    h, m = int(hours), int(minutes)
    if not (0 <= h <= 23 and 0 <= m <= 59):
        return None
    return h * 60 + m


def window(settings: Dict) -> tuple[int, int]:
    start = _hm(settings.get('from_time')) or 600
    end = _hm(settings.get('to_time')) or 1320
    if end <= start:
        end += 24 * 60          # окно через полночь
    return start, end


def days(settings: Dict) -> List[int]:
    raw = str(settings.get('days') or '1,2,3,4,5,6,7')
    out = []
    for part in raw.replace(' ', '').split(','):
        if part.isdigit() and 1 <= int(part) <= 7 and int(part) not in out:
            out.append(int(part))
    return sorted(out) or [1, 2, 3, 4, 5, 6, 7]


def day_enabled(settings: Dict, day: dt.date, tz_offset: int) -> bool:
    local_day = day + dt.timedelta(hours=0)
    return local_day.isoweekday() in days(settings)


def slots_minutes(settings: Dict) -> List[int]:
    """Слоты внутри суток в минутах от полуночи (по часам пользователя)."""
    start, end = window(settings)
    interval = int(settings.get('interval_min') or 0)
    if interval > 0:
        interval = max(15, interval)
        return list(range(start, end + 1, interval))
    per_day = max(1, min(48, int(settings.get('per_day') or 3)))
    if per_day == 1:
        return [start]
    step = (end - start) / (per_day - 1)
    return [int(round(start + step * i)) for i in range(per_day)]


def slots_for_day(day: dt.date, settings: Dict, tz_offset: int) -> List[dt.datetime]:
    """Слоты конкретного дня как наивный UTC."""
    if not day_enabled(settings, day, tz_offset):
        return []
    out = []
    for minutes in slots_minutes(settings):
        local = dt.datetime.combine(day, dt.time()) + dt.timedelta(minutes=minutes)
        out.append(local - dt.timedelta(hours=tz_offset))
    return out


def next_after(now_utc: dt.datetime, settings: Dict, tz_offset: int,
               jitter_seconds: int = 0) -> Optional[dt.datetime]:
    """Первый слот строго после `now_utc` с учётом дней недели."""
    local_now = now_utc + dt.timedelta(hours=tz_offset)
    for shift in range(0, 15):
        day = local_now.date() + dt.timedelta(days=shift)
        for slot in slots_for_day(day, settings, tz_offset):
            if slot > now_utc:
                if jitter_seconds:
                    slot += dt.timedelta(seconds=random.randint(0, jitter_seconds))
                return slot
    return None


def human_time(moment: Optional[dt.datetime], tz_offset: int) -> str:
    if not moment:
        return '—'
    local = moment + dt.timedelta(hours=tz_offset)
    today = (dt.datetime.utcnow() + dt.timedelta(hours=tz_offset)).date()
    diff = (local.date() - today).days
    clock = local.strftime('%H:%M')
    if diff == 0:
        return f'сегодня в {clock}'
    if diff == 1:
        return f'завтра в {clock}'
    if diff == -1:
        return f'вчера в {clock}'
    return f'{local.strftime("%d.%m")} ({DAY_NAMES.get(local.isoweekday(), "")}) в {clock}'


def describe(settings: Dict) -> str:
    start, end = window(settings)
    fmt = lambda m: f'{(m // 60) % 24:02d}:{m % 60:02d}'  # noqa: E731
    interval = int(settings.get('interval_min') or 0)
    if interval > 0:
        rhythm = f'каждые {interval} мин с {fmt(start)} до {fmt(end % (24 * 60))}'
    else:
        per_day = max(1, int(settings.get('per_day') or 3))
        word = 'пост' if per_day == 1 else 'поста' if per_day < 5 else 'постов'
        rhythm = f'{per_day} {word} в день · {fmt(start)}–{fmt(end % (24 * 60))}'
    weekdays = days(settings)
    if len(weekdays) == 7:
        return rhythm
    if weekdays == [1, 2, 3, 4, 5]:
        return rhythm + ' · будни'
    if weekdays == [6, 7]:
        return rhythm + ' · выходные'
    return rhythm + ' · ' + ', '.join(DAY_NAMES[d] for d in weekdays)


STOP = {'в', 'во', 'на', 'с', 'до', 'по', 'каждый', 'каждые', 'каждую', 'день', 'дня',
        'дней', 'пост', 'поста', 'постов', 'раз', 'мин', 'минут', 'минуты', 'минуту',
        'интервал', 'через', 'и', 'время', 'окно', 'часов', 'час'}


DAY_ALIASES = {'пн': 1, 'вт': 2, 'ср': 3, 'чт': 4, 'пт': 5, 'сб': 6, 'вс': 7,
               'пон': 1, 'втор': 2, 'сред': 3, 'четв': 4, 'пятн': 5, 'суб': 6, 'воскр': 7}


def _is_day_token(token: str) -> bool:
    token = token.strip(' ,.;')
    if token in ('каждый', 'день', 'все', 'дни', 'будни', 'будням', 'будних',
                 'выходные', 'выходным', 'по'):
        return True
    if '-' in token:
        left, _, right = token.partition('-')
        return bool((DAY_ALIASES.get(left[:2]) or DAY_ALIASES.get(left[:4]))
                    and (DAY_ALIASES.get(right[:2]) or DAY_ALIASES.get(right[:4])))
    return bool(DAY_ALIASES.get(token[:2]) or DAY_ALIASES.get(token[:4]))


def _parse_days(lowered: str) -> str:
    """«пн-пт», «сб,вс», «вт чт» → '1,2,3,4,5'."""
    picked: set[int] = set()
    for token in lowered.replace(',', ' ').split():
        token = token.strip('.')
        if '-' in token:
            left, _, right = token.partition('-')
            first = DAY_ALIASES.get(left[:4]) or DAY_ALIASES.get(left[:2])
            second = DAY_ALIASES.get(right[:4]) or DAY_ALIASES.get(right[:2])
            if first and second:
                if second >= first:
                    picked.update(range(first, second + 1))
                else:                      # «сб-вс» через конец недели
                    picked.update(range(first, 8))
                    picked.update(range(1, second + 1))
        else:
            number = DAY_ALIASES.get(token[:2]) or DAY_ALIASES.get(token[:4])
            if number:
                picked.add(number)
    return ','.join(str(d) for d in sorted(picked))


def _tidy(word: str) -> str:
    return word.strip(',.;').lower()


def parse(text: str, current: Optional[Dict] = None) -> Dict[str, str]:
    """Разобрать строку настроек: «3 10:00-22:00», «интервал 90 10-22», «пн-пт»."""
    raw = str(text or '').strip()
    if not raw:
        raise ValueError('Пустая строка. Пример: <code>3 10:00-22:00</code>')
    lowered = raw.lower().replace('–', '-').replace('—', '-')
    changes: Dict[str, str] = {}

    if ('каждый день' in lowered or 'все дни' in lowered
            or 'ежедневно' in lowered):
        changes['days'] = '1,2,3,4,5,6,7'
        lowered = ' '.join(w for w in lowered.split() if not _is_day_token(w)
                           and w not in ('ежедневно',))
    if 'пн' in lowered or 'будн' in lowered or 'выходн' in lowered or 'вс' in lowered:
        if 'будн' in lowered:
            changes['days'] = '1,2,3,4,5'
        elif 'выходн' in lowered:
            changes['days'] = '6,7'
        else:
            changes_days = _parse_days(lowered)
            if changes_days:
                changes['days'] = changes_days
        lowered = ' '.join(w for w in lowered.split() if not _is_day_token(w))

    interval = None
    if 'интервал' in lowered:
        rest = lowered.split('интервал', 1)[1].strip()
        number = ''
        for ch in rest:
            if ch.isdigit():
                number += ch
            else:
                break
        if not number:
            raise ValueError('После слова «интервал» нужно число минут. '
                             'Пример: <code>интервал 90 10-22</code>')
        interval = int(number)
        lowered = lowered.replace('интервал', ' ').replace(number, ' ', 1)
        if interval and interval < 15:
            raise ValueError('Интервал меньше 15 минут не ставлю: канал начнёт раздражать, '
                             'а Telegram — ругаться. Пример: <code>интервал 90</code>')

    times = []
    tokens = []
    for token in lowered.replace(',', ' ').split():
        if '-' in token and any(ch.isdigit() for ch in token):
            left, _, right = token.partition('-')
            first, second = _hm(left), _hm(right)
            if first is None or second is None:
                raise ValueError(f'Не понял время «{token}». Пример: <code>10:00-22:00</code>')
            times.append((first, second))
        elif ':' in token:
            value = _hm(token)
            if value is None:
                raise ValueError(f'Не понял время «{token}». Пример: <code>10:00</code>')
            times.append((value, None))
        elif token.isdigit():
            tokens.append(int(token))
        elif _tidy(token) in STOP:
            continue
        else:
            raise ValueError(f'Лишнее в строке: «{token}». '
                             'Пример: <code>3 10:00-22:00</code> или '
                             '<code>интервал 90 10-22</code>')

    if times:
        start = times[0][0]
        end = times[0][1]
        if end is None and len(times) > 1 and times[1][1] is None:
            end = times[1][0]
        # end <= start — это окно через полночь (18:00-01:00), его считаем как есть
        changes['from_time'] = f'{start // 60:02d}:{start % 60:02d}'
        if end is not None:
            changes['to_time'] = f'{end // 60:02d}:{end % 60:02d}'

    if interval is not None:
        changes['interval_min'] = str(interval)
        return changes
    if tokens:
        per_day = tokens[0]
        if not (1 <= per_day <= 48):
            raise ValueError('Постов в день — от 1 до 48.')
        changes['per_day'] = str(per_day)
        changes['interval_min'] = '0'
    if not changes:
        raise ValueError('Ничего не понял. Пример: <code>3 10:00-22:00</code>, '
                         '<code>интервал 90</code>, <code>пн-пт</code>')
    return changes
