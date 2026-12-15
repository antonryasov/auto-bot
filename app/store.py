"""База: пользователи, подписки, заявки на оплату, настройки и посты каждого канала.

Все данные привязаны к `uid` — Telegram id владельца канала. Владелец бота
(ADMIN_CHAT_ID) — такой же пользователь, только с бессрочным доступом.

Соединение берётся на одну операцию и всегда закрывается: иначе вложенные вызовы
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
           uid INTEGER NOT NULL DEFAULT 0,
           key TEXT NOT NULL,
           value TEXT NOT NULL DEFAULT '',
           PRIMARY KEY (uid, key)
       )""",
    """CREATE TABLE IF NOT EXISTS posts (
           id INTEGER PRIMARY KEY AUTOINCREMENT,
           uid INTEGER NOT NULL DEFAULT 0,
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
           uid INTEGER NOT NULL DEFAULT 0,
           moment TEXT NOT NULL DEFAULT '',
           kind TEXT NOT NULL DEFAULT '',
           note TEXT NOT NULL DEFAULT ''
       )""",
    """CREATE TABLE IF NOT EXISTS users (
           uid INTEGER PRIMARY KEY,
           username TEXT NOT NULL DEFAULT '',
           first_name TEXT NOT NULL DEFAULT '',
           created TEXT NOT NULL DEFAULT '',
           seen TEXT NOT NULL DEFAULT '',
           status TEXT NOT NULL DEFAULT 'guest',
           until TEXT NOT NULL DEFAULT '',
           plan TEXT NOT NULL DEFAULT '',
           note TEXT NOT NULL DEFAULT '',
           paid_total INTEGER NOT NULL DEFAULT 0,
           orders_count INTEGER NOT NULL DEFAULT 0
       )""",
    """CREATE TABLE IF NOT EXISTS orders (
           id INTEGER PRIMARY KEY AUTOINCREMENT,
           uid INTEGER NOT NULL DEFAULT 0,
           created TEXT NOT NULL DEFAULT '',
           plan TEXT NOT NULL DEFAULT 'month',
           method TEXT NOT NULL DEFAULT 'card',
           amount INTEGER NOT NULL DEFAULT 0,
           currency TEXT NOT NULL DEFAULT 'RUB',
           status TEXT NOT NULL DEFAULT 'pending',
           operation TEXT NOT NULL DEFAULT '',
           receipt_kind TEXT NOT NULL DEFAULT '',
           receipt_file TEXT NOT NULL DEFAULT '',
           receipt_text TEXT NOT NULL DEFAULT '',
           reviewed TEXT NOT NULL DEFAULT '',
           comment TEXT NOT NULL DEFAULT ''
       )""",
    """CREATE INDEX IF NOT EXISTS idx_posts_uid ON posts(uid, status)""",
    """CREATE INDEX IF NOT EXISTS idx_orders_uid ON orders(uid, status)""",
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
    'sample_id': '0',
    'retry_count': '0',
}


def _owner_uid() -> int:
    from . import config
    return int(config.ADMIN_CHAT_ID or 0)


def _u(uid: Optional[int] = None) -> int:
    """Чей это запрос: явно указанный uid → текущий пользователь → владелец бота."""
    if uid:
        return int(uid)
    try:
        from .ctx import uid as ctx_uid
        current = ctx_uid()
        if current:
            return current
    except Exception:  # noqa: BLE001
        pass
    return _owner_uid()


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


def _migrate(con: sqlite3.Connection) -> None:
    """Старая база (одна на владельца) → база с uid. Данные не теряются."""
    columns = [row[1] for row in con.execute('PRAGMA table_info(settings)').fetchall()]
    if columns and 'uid' not in columns:
        con.execute('ALTER TABLE settings RENAME TO settings_old')
        con.execute(SCHEMA[0])
        for row in con.execute('SELECT * FROM settings_old').fetchall():
            con.execute('INSERT OR REPLACE INTO settings (uid, key, value) VALUES (?,?,?)',
                        (_owner_uid(), row['key'], row['value']))
        con.execute('DROP TABLE settings_old')
    columns = [row[1] for row in con.execute('PRAGMA table_info(posts)').fetchall()]
    if columns and 'uid' not in columns:
        con.execute('ALTER TABLE posts ADD COLUMN uid INTEGER NOT NULL DEFAULT 0')
        con.execute('UPDATE posts SET uid=?', (_owner_uid(),))


def init() -> None:
    with connect() as con:
        con.execute('PRAGMA journal_mode=WAL')
        for sql in SCHEMA:
            con.execute(sql)
        _migrate(con)


def _now() -> str:
    return dt.datetime.utcnow().isoformat(timespec='seconds')


def today() -> str:
    return dt.date.today().isoformat()


# ─── настройки канала (на каждого пользователя свои)

def get(key: str, fallback: str = '', uid: Optional[int] = None) -> str:
    with connect() as con:
        row = con.execute('SELECT value FROM settings WHERE uid=? AND key=?',
                          (_u(uid), key)).fetchone()
    if row:
        return row['value']
    return DEFAULTS.get(key, fallback)


def set_value(key: str, value, uid: Optional[int] = None) -> None:
    with connect() as con:
        con.execute('INSERT INTO settings (uid, key, value) VALUES (?,?,?) '
                    'ON CONFLICT(uid, key) DO UPDATE SET value=excluded.value',
                    (_u(uid), key, str(value)))


def set_many(values: Dict[str, object], uid: Optional[int] = None) -> None:
    with connect() as con:
        for key, value in values.items():
            con.execute('INSERT INTO settings (uid, key, value) VALUES (?,?,?) '
                        'ON CONFLICT(uid, key) DO UPDATE SET value=excluded.value',
                        (_u(uid), key, str(value)))


def settings(uid: Optional[int] = None) -> Dict[str, object]:
    with connect() as con:
        rows = {r['key']: r['value'] for r in
                con.execute('SELECT key, value FROM settings WHERE uid=?', (_u(uid),))}
    merged = {**DEFAULTS, **rows}

    def num(key: str, fallback: int = 0) -> int:
        try:
            return int(str(merged.get(key) or fallback))
        except (TypeError, ValueError):
            return fallback

    rubrics = [part for part in str(merged.get('rubrics') or '').split(',') if part]
    return {
        'uid': _u(uid),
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
                model: str = '', tokens: int = 0, uid: Optional[int] = None) -> int:
    with connect() as con:
        cur = con.execute(
            'INSERT INTO posts (uid, created, slot, kind, rubric, question, body, options, '
            'correct_option_id, explanation, status, model, tokens) '
            'VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)',
            (_u(uid), _now(), slot, kind, rubric, question, body,
             json.dumps(options or [], ensure_ascii=False), int(correct_option_id),
             explanation, status, model, int(tokens)))
        post_id = int(cur.lastrowid)
    log('создан', f'#{post_id} {kind}/{rubric}', uid=uid)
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
    data['uid'] = int(data.get('uid') or 0)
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
    post_data = post(post_id) or {}
    update_post(post_id, status='published', message_id=int(message_id))
    log('опубликован', f'#{post_id}', uid=post_data.get('uid') or None)


def mark_status(post_id: int, status: str, note: str = '') -> None:
    post_data = post(post_id) or {}
    update_post(post_id, status=status)
    log(status, f'#{post_id} {note}'.strip(), uid=post_data.get('uid') or None)


def last_published(limit: int = 10, uid: Optional[int] = None) -> List[Dict]:
    with connect() as con:
        rows = con.execute("SELECT * FROM posts WHERE uid=? AND status='published' "
                           'ORDER BY id DESC LIMIT ?', (_u(uid), limit)).fetchall()
    return [_as_post(r) for r in rows]


def pending_draft(uid: Optional[int] = None) -> Optional[Dict]:
    with connect() as con:
        row = con.execute("SELECT * FROM posts WHERE uid=? AND status='draft' "
                          'ORDER BY id DESC LIMIT 1', (_u(uid),)).fetchone()
    return _as_post(row) if row else None


def recent_texts(limit: int = 12, uid: Optional[int] = None) -> List[str]:
    """Что уже выходило у этого канала — чтобы ИИ не повторялся."""
    with connect() as con:
        rows = con.execute("SELECT kind, question, body FROM posts WHERE uid=? "
                           "AND status='published' ORDER BY id DESC LIMIT ?",
                           (_u(uid), limit)).fetchall()
    out = []
    for row in rows:
        text = ' '.join(str(row['question'] or row['body'] or '').split())
        if text:
            out.append(text[:160])
    return out


def log(kind: str, note: str = '', uid: Optional[int] = None) -> None:
    with connect() as con:
        con.execute('INSERT INTO log (uid, moment, kind, note) VALUES (?,?,?,?)',
                    (_u(uid), _now(), kind, note))


def log_tail(limit: int = 30, uid: Optional[int] = None) -> List[Dict]:
    with connect() as con:
        if uid:
            rows = con.execute('SELECT * FROM log WHERE uid=? ORDER BY id DESC LIMIT ?',
                               (int(uid), limit)).fetchall()
        else:
            rows = con.execute('SELECT * FROM log ORDER BY id DESC LIMIT ?',
                               (limit,)).fetchall()
    return [dict(r) for r in rows]


def stats(uid: Optional[int] = None) -> Dict[str, int]:
    day = today()
    week = (dt.date.today() - dt.timedelta(days=6)).isoformat()
    with connect() as con:
        def one(sql: str, args: tuple = ()) -> int:
            return int(con.execute(sql, args).fetchone()['c'])
        who = _u(uid)
        return {
            'published_today': one("SELECT COUNT(*) c FROM posts WHERE uid=? AND "
                                   "status='published' AND created >= ?",
                                   (who, day + 'T00:00:00')),
            'published_week': one("SELECT COUNT(*) c FROM posts WHERE uid=? AND "
                                  "status='published' AND created >= ?",
                                  (who, week + 'T00:00:00')),
            'published_all': one("SELECT COUNT(*) c FROM posts WHERE uid=? AND "
                                 "status='published'", (who,)),
            'drafts': one("SELECT COUNT(*) c FROM posts WHERE uid=? AND status='draft'",
                          (who,)),
            'failed': one("SELECT COUNT(*) c FROM posts WHERE uid=? AND status='failed'",
                          (who,)),
            'tokens': one('SELECT COALESCE(SUM(tokens),0) c FROM posts WHERE uid=?',
                          (who,)),
            'polls': one("SELECT COUNT(*) c FROM posts WHERE uid=? AND status='published' "
                         "AND kind IN ('poll','quiz')", (who,)),
        }


def by_kind(uid: Optional[int] = None) -> Dict[str, int]:
    with connect() as con:
        rows = con.execute("SELECT kind, COUNT(*) c FROM posts WHERE uid=? AND "
                           "status='published' GROUP BY kind", (_u(uid),)).fetchall()
    return {r['kind']: int(r['c']) for r in rows}


# ─── пользователи и подписки

def ensure_user(uid: int, username: str = '', first_name: str = '') -> Dict:
    """Завести пользователя при первом обращении и обновить имя/юзернейм."""
    uid = int(uid)
    now = _now()
    with connect() as con:
        row = con.execute('SELECT * FROM users WHERE uid=?', (uid,)).fetchone()
        if row is None:
            con.execute('INSERT INTO users (uid, username, first_name, created, seen, status) '
                        "VALUES (?,?,?,?,?,'guest')",
                        (uid, username or '', first_name or '', now, now))
        else:
            con.execute('UPDATE users SET seen=?, username=?, first_name=? WHERE uid=?',
                        (now, username or row['username'], first_name or row['first_name'],
                         uid))
    return user(uid) or {}


def user(uid: int) -> Optional[Dict]:
    with connect() as con:
        row = con.execute('SELECT * FROM users WHERE uid=?', (int(uid),)).fetchone()
    return dict(row) if row else None


def users(limit: int = 200, status: Optional[str] = None) -> List[Dict]:
    with connect() as con:
        if status:
            rows = con.execute('SELECT * FROM users WHERE status=? '
                               'ORDER BY seen DESC LIMIT ?', (status, limit)).fetchall()
        else:
            rows = con.execute('SELECT * FROM users ORDER BY seen DESC LIMIT ?',
                               (limit,)).fetchall()
    return [dict(r) for r in rows]


def update_user(uid: int, **fields) -> None:
    if not fields:
        return
    columns = ', '.join(f'{key}=?' for key in fields)
    with connect() as con:
        con.execute(f'UPDATE users SET {columns} WHERE uid=?',
                    [*fields.values(), int(uid)])


def delete_user(uid: int) -> None:
    """Полное удаление пользователя: данные канала, заявки, сам пользователь."""
    with connect() as con:
        for table in ('settings', 'posts', 'orders'):
            con.execute(f'DELETE FROM {table} WHERE uid=?', (int(uid),))
        con.execute('DELETE FROM users WHERE uid=?', (int(uid),))


def count_users(status: Optional[str] = None) -> int:
    with connect() as con:
        if status:
            row = con.execute('SELECT COUNT(*) c FROM users WHERE status=?',
                              (status,)).fetchone()
        else:
            row = con.execute('SELECT COUNT(*) c FROM users').fetchone()
    return int(row['c'])


def active_uids() -> List[int]:
    """Кому сейчас можно публиковать: владелец бота + оплатившие с непрошедшим сроком."""
    owner = _owner_uid()
    out = [owner] if owner else []
    with connect() as con:
        rows = con.execute("SELECT uid, until FROM users WHERE status='active'").fetchall()
    now = dt.datetime.utcnow()
    for row in rows:
        if int(row['uid']) == owner:
            continue
        until = _parse(row['until'])
        if until and until > now and int(row['uid']) not in out:
            out.append(int(row['uid']))
    return out


def all_uids_with_setup() -> List[int]:
    """Все, у кого что-то настроено — чтобы планировать расписание даже без оплаты."""
    with connect() as con:
        rows = con.execute("SELECT DISTINCT uid FROM settings WHERE key='channel' "
                           "AND value<>''").fetchall()
    return [int(r['uid']) for r in rows]


def _parse(value) -> Optional[dt.datetime]:
    try:
        return dt.datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None


# ─── заявки на оплату

def create_order(uid: int, plan: str = 'month', method: str = 'card', amount: int = 99,
                 currency: str = 'RUB', operation: str = '', receipt_kind: str = '',
                 receipt_file: str = '', receipt_text: str = '',
                 status: str = 'pending') -> int:
    with connect() as con:
        cur = con.execute(
            'INSERT INTO orders (uid, created, plan, method, amount, currency, status, '
            'operation, receipt_kind, receipt_file, receipt_text) '
            'VALUES (?,?,?,?,?,?,?,?,?,?,?)',
            (int(uid), _now(), plan, method, int(amount), currency, status,
             operation, receipt_kind, receipt_file, receipt_text))
        order_id = int(cur.lastrowid)
        con.execute('UPDATE users SET orders_count=orders_count+1 WHERE uid=?', (int(uid),))
    log('заявка', f'#{order_id} {method} {amount} {currency}', uid=uid)
    return order_id


def order(order_id: int) -> Optional[Dict]:
    with connect() as con:
        row = con.execute('SELECT * FROM orders WHERE id=?', (int(order_id),)).fetchone()
    return dict(row) if row else None


def orders(status: Optional[str] = None, uid: Optional[int] = None, limit: int = 50) -> List[Dict]:
    query = 'SELECT * FROM orders'
    args: List = []
    where = []
    if status:
        where.append('status=?')
        args.append(status)
    if uid:
        where.append('uid=?')
        args.append(int(uid))
    if where:
        query += ' WHERE ' + ' AND '.join(where)
    query += ' ORDER BY id DESC LIMIT ?'
    args.append(limit)
    with connect() as con:
        rows = con.execute(query, args).fetchall()
    return [dict(r) for r in rows]


def set_order_status(order_id: int, status: str, comment: str = '') -> None:
    with connect() as con:
        con.execute('UPDATE orders SET status=?, comment=?, reviewed=? WHERE id=?',
                    (status, comment, _now(), int(order_id)))


def count_orders(status: str = 'pending') -> int:
    with connect() as con:
        row = con.execute('SELECT COUNT(*) c FROM orders WHERE status=?',
                          (status,)).fetchone()
    return int(row['c'])


# ─── копия и восстановление

def dump_all(uid: Optional[int] = None) -> Dict[str, list]:
    out: Dict[str, list] = {}
    who = _u(uid)
    with connect() as con:
        out['settings'] = [dict(r) for r in
                           con.execute('SELECT * FROM settings WHERE uid=?', (who,))]
        out['posts'] = [dict(r) for r in
                        con.execute('SELECT * FROM posts WHERE uid=?', (who,))]
        out['log'] = [dict(r) for r in
                      con.execute('SELECT * FROM log WHERE uid=? ORDER BY id DESC LIMIT 200',
                                  (who,))]
        if who == _owner_uid():
            out['users'] = [dict(r) for r in con.execute('SELECT * FROM users')]
            out['orders'] = [dict(r) for r in con.execute('SELECT * FROM orders')]
    return out


def load_all(snapshot: Dict) -> int:
    """Восстановить копию. Обычный пользователь может вернуть только свои данные."""
    who = _u()
    owner = (who == _owner_uid())
    tables = ('settings', 'posts', 'log', 'users', 'orders') if owner \
        else ('settings', 'posts', 'log')
    total = 0
    with connect() as con:
        for table in tables:
            rows = snapshot.get(table) or []
            if not rows:
                continue
            rows = [dict(row) for row in rows]
            if not owner:
                rows = [{**row, 'uid': who} for row in rows]
            columns = [r[1] for r in con.execute(f'PRAGMA table_info({table})').fetchall()]
            if 'uid' in columns:
                con.execute(f'DELETE FROM {table} WHERE uid=?',
                            (int(rows[0].get('uid') or who),))
            else:
                con.execute(f'DELETE FROM {table}')
            for row in rows:
                keys = [k for k in row if k in columns]
                if not keys:
                    continue
                marks = ','.join('?' * len(keys))
                con.execute(f'INSERT OR REPLACE INTO {table} '
                            f'({",".join(keys)}) VALUES ({marks})', [row[k] for k in keys])
                total += 1
    return total
