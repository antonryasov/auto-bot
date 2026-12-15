"""База: настройки, черновики, опубликованные посты и журнал.

Соединение берётся на одну операцию и всегда закрывается — иначе вложенные вызовы
(запись в журнал сразу после вставки) роняют базу с «database is locked».
"""
from __future__ import annotations

import contextlib
import datetime as dt
import json
import sqlite3
from typing import Dict, Iterator, List, Optional

DB_PATH = 'autopost.db'

SCHEMA = (
    """CREATE TABLE IF NOT EXISTS settings (
           key TEXT PRIMARY KEY,
           value TEXT NOT NULL DEFAULT ''
       )""",
    """CREATE TABLE IF NOT EXISTS posts (
           id INTEGER PRIMARY KEY AUTOINCREMENT,
           created TEXT NOT NULL DEFAULT '',
           slot TEXT NOT NULL DEFAULT '',
           kind TEXT NOT NULL DEFAULT 'text',
           rubric TEXT NOT NULL DEFAULT '',
           question TEXT NOT NULL DEFAULT '',
           body TEXT NOT NULL DEFAULT '',
           options TEXT NOT NULL DEFAULT '[]',
           correct_option_id INTEGER NOT NULL DEFAULT -1,
           explanation TEXT NOT NULL DEFAULT '',
           status TEXT NOT NULL DEFAULT 'draft',
           message_id INTEGER NOT NULL DEFAULT 0,
           model TEXT NOT NULL DEFAULT '',
           tokens INTEGER NOT NULL DEFAULT 0
       )""",
    """CREATE TABLE IF NOT EXISTS log (
           id INTEGER PRIMARY KEY AUTOINCREMENT,
           moment TEXT NOT NULL DEFAULT '',
           kind TEXT NOT NULL DEFAULT '',
           note TEXT NOT NULL DEFAULT ''
       )""",
)

DEFAULTS: Dict[str, str] = {
    'channel': '',
    'topic': '',
    'audience': '',
    'tone': 'дружелюбно и по делу',
    'length': 'средне: 700–1000 знаков',
    'emoji': 'немного: 2–4 эмодзи',
    'hashtags': '',
    'cta': '',
    'stopwords': '',
    'rules': '',
    'language': 'русский',
    'model': '',
    'rubrics': 'useful,story,insight,checklist,poll,quiz,promo',
    'per_day': '3',
    'from_time': '10:00',
    'to_time': '22:00',
    'interval_min': '0',
    'days': '1,2,3,4,5,6,7',
    'paused': '0',
    'approve': '0',
    'next_at': '',
    'notice_at': '',
    'last_result': '',
    'temperature': '0.9',
}

INT_KEYS = {'per_day', 'interval_min', 'next_at_unused'}
BOOL_KEYS = {'paused', 'approve'}


@contextlib.contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    con = sqlite3.connect(DB_PATH, timeout=20)
    con.row_factory = sqlite3.Row
    try:
        con.execute('PRAGMA busy_timeout=20000')
        yield con
        con.commit()
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()


def init() -> None:
    with connect() as con:
        con.execute('PRAGMA journal_mode=WAL')
        for sql in SCHEMA:
            con.execute(sql)


def _now() -> str:
    return dt.datetime.utcnow().isoformat(timespec='seconds')


# ─── настройки

def get(key: str, fallback: str = '') -> str:
    with connect() as con:
        row = con.execute('SELECT value FROM settings WHERE key=?', (key,)).fetchone()
    if row:
        return row['value']
    return DEFAULTS.get(key, fallback)


def set_value(key: str, value) -> None:
    with connect() as con:
        con.execute('INSERT INTO settings (key, value) VALUES (?,?) '
                    'ON CONFLICT(key) DO UPDATE SET value=excluded.value',
                    (key, str(value)))


def set_many(values: Dict[str, object]) -> None:
    with connect() as con:
        for key, value in values.items():
            con.execute('INSERT INTO settings (key, value) VALUES (?,?) '
                        'ON CONFLICT(key) DO UPDATE SET value=excluded.value',
                        (key, str(value)))


def settings() -> Dict[str, object]:
    with connect() as con:
        rows = {r['key']: r['value'] for r in con.execute('SELECT * FROM settings')}
    merged = {**DEFAULTS, **rows}

    def num(key: str, fallback: int = 0) -> int:
        try:
            return int(str(merged.get(key) or fallback))
        except (TypeError, ValueError):
            return fallback

    rubrics = [part for part in str(merged.get('rubrics') or '').split(',') if part]
    return {
        'channel': str(merged.get('channel') or ''),
        'topic': str(merged.get('topic') or ''),
        'audience': str(merged.get('audience') or ''),
        'tone': str(merged.get('tone') or ''),
        'length': str(merged.get('length') or ''),
        'emoji': str(merged.get('emoji') or ''),
        'hashtags': str(merged.get('hashtags') or ''),
        'cta': str(merged.get('cta') or ''),
        'stopwords': str(merged.get('stopwords') or ''),
        'rules': str(merged.get('rules') or ''),
        'language': str(merged.get('language') or 'русский'),
        'model': str(merged.get('model') or ''),
        'temperature': float(merged.get('temperature') or 0.9),
        'rubrics': rubrics,
        'per_day': max(1, min(48, num('per_day', 3))),
        'from_time': str(merged.get('from_time') or '10:00'),
        'to_time': str(merged.get('to_time') or '22:00'),
        'interval_min': max(0, num('interval_min', 0)),
        'days': str(merged.get('days') or '1,2,3,4,5,6,7'),
        'paused': str(merged.get('paused')) == '1',
        'approve': str(merged.get('approve')) == '1',
        'next_at': str(merged.get('next_at') or ''),
        'notice_at': str(merged.get('notice_at') or ''),
        'last_result': str(merged.get('last_result') or ''),
    }


# ─── посты

def create_post(kind: str, rubric: str, body: str = '', question: str = '',
                options: Optional[List[str]] = None, correct_option_id: int = -1,
                explanation: str = '', status: str = 'draft', slot: str = '',
                model: str = '', tokens: int = 0) -> int:
    with connect() as con:
        cur = con.execute(
            'INSERT INTO posts (created, slot, kind, rubric, question, body, options, '
            'correct_option_id, explanation, status, model, tokens) '
            'VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
            (_now(), slot, kind, rubric, question, body,
             json.dumps(options or [], ensure_ascii=False), int(correct_option_id),
             explanation, status, model, int(tokens)))
        post_id = int(cur.lastrowid)
    log('создан', f'#{post_id} {kind}/{rubric}')
    return post_id


def post(post_id: int) -> Optional[Dict]:
    with connect() as con:
        row = con.execute('SELECT * FROM posts WHERE id=?', (int(post_id),)).fetchone()
    return _as_post(row) if row else None


def _as_post(row) -> Dict:
    data = dict(row)
    try:
        data['options'] = json.loads(data.get('options') or '[]')
    except ValueError:
        data['options'] = []
    return data


def update_post(post_id: int, **fields) -> None:
    if not fields:
        return
    if 'options' in fields:
        fields['options'] = json.dumps(fields['options'], ensure_ascii=False)
    columns = ', '.join(f'{key}=?' for key in fields)
    with connect() as con:
        con.execute(f'UPDATE posts SET {columns} WHERE id=?',
                    [*fields.values(), int(post_id)])


def mark_published(post_id: int, message_id: int) -> None:
    update_post(post_id, status='published', message_id=int(message_id))
    log('опубликован', f'#{post_id}')


def mark_status(post_id: int, status: str, note: str = '') -> None:
    update_post(post_id, status=status)
    log(status, f'#{post_id} {note}'.strip())


def last_published(limit: int = 10) -> List[Dict]:
    with connect() as con:
        rows = con.execute("SELECT * FROM posts WHERE status='published' "
                           'ORDER BY id DESC LIMIT ?', (limit,)).fetchall()
    return [_as_post(r) for r in rows]


def pending_draft() -> Optional[Dict]:
    with connect() as con:
        row = con.execute("SELECT * FROM posts WHERE status='draft' "
                          'ORDER BY id DESC LIMIT 1').fetchone()
    return _as_post(row) if row else None


def recent_texts(limit: int = 12) -> List[str]:
    """Что уже выходило — чтобы ИИ не повторялся."""
    with connect() as con:
        rows = con.execute("SELECT kind, question, body FROM posts WHERE status='published' "
                           'ORDER BY id DESC LIMIT ?', (limit,)).fetchall()
    out = []
    for row in rows:
        text = ' '.join(str(row['question'] or row['body'] or '').split())
        if text:
            out.append(text[:160])
    return out


def log(kind: str, note: str = '') -> None:
    with connect() as con:
        con.execute('INSERT INTO log (moment, kind, note) VALUES (?,?,?)',
                    (_now(), kind, note))


def log_tail(limit: int = 30) -> List[Dict]:
    with connect() as con:
        rows = con.execute('SELECT * FROM log ORDER BY id DESC LIMIT ?', (limit,)).fetchall()
    return [dict(r) for r in rows]


def stats() -> Dict[str, int]:
    today = dt.date.today().isoformat()
    week = (dt.date.today() - dt.timedelta(days=6)).isoformat()
    with connect() as con:
        def one(sql: str, args: tuple = ()) -> int:
            return int(con.execute(sql, args).fetchone()['c'])
        return {
            'published_today': one("SELECT COUNT(*) c FROM posts WHERE status='published' "
                                   'AND created >= ?', (today + 'T00:00:00',)),
            'published_week': one("SELECT COUNT(*) c FROM posts WHERE status='published' "
                                  'AND created >= ?', (week + 'T00:00:00',)),
            'published_all': one("SELECT COUNT(*) c FROM posts WHERE status='published'"),
            'drafts': one("SELECT COUNT(*) c FROM posts WHERE status='draft'"),
            'failed': one("SELECT COUNT(*) c FROM posts WHERE status='failed'"),
            'tokens': one('SELECT COALESCE(SUM(tokens),0) c FROM posts'),
            'polls': one("SELECT COUNT(*) c FROM posts WHERE status='published' "
                         "AND kind IN ('poll','quiz')"),
        }


def by_kind() -> Dict[str, int]:
    with connect() as con:
        rows = con.execute("SELECT kind, COUNT(*) c FROM posts WHERE status='published' "
                           'GROUP BY kind').fetchall()
    return {r['kind']: int(r['c']) for r in rows}


def dump_all() -> Dict[str, list]:
    out: Dict[str, list] = {}
    with connect() as con:
        for table in ('settings', 'posts', 'log'):
            out[table] = [dict(r) for r in con.execute(f'SELECT * FROM {table}')]
    return out


def load_all(snapshot: Dict) -> int:
    total = 0
    with connect() as con:
        for table in ('settings', 'posts', 'log'):
            rows = snapshot.get(table) or []
            if not rows:
                continue
            con.execute(f'DELETE FROM {table}')
            columns = [r[1] for r in con.execute(f'PRAGMA table_info({table})').fetchall()]
            for row in rows:
                keys = [k for k in row if k in columns]
                if not keys:
                    continue
                marks = ','.join('?' * len(keys))
                con.execute(f'INSERT OR REPLACE INTO {table} '
                            f'({",".join(keys)}) VALUES ({marks})', [row[k] for k in keys])
                total += 1
    return total
