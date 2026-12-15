"""Копия базы в приватный репозиторий GitHub — на случай пересборки сервиса.

Без переменных GH_BACKUP_* модуль молчит и ничего не делает.
"""
from __future__ import annotations

import asyncio
import base64
import datetime as dt
import json
import logging
import os
from typing import Dict, Optional

import aiohttp

from . import store

log = logging.getLogger(__name__)
API = 'https://api.github.com/repos/{repo}/contents/{path}'

REPO = (os.environ.get('GH_BACKUP_REPO') or '').strip()
TOKEN = (os.environ.get('GH_BACKUP_TOKEN') or '').strip()
PATH = (os.environ.get('GH_BACKUP_PATH') or 'autopost-data.json').strip()
BRANCH = (os.environ.get('GH_BACKUP_BRANCH') or 'main').strip()
MIN_GAP = 300
STATE: Dict[str, object] = {'pushed_at': '', 'last_error': ''}
_lock = asyncio.Lock()


def enabled() -> bool:
    return bool(REPO and TOKEN)


def status() -> Dict[str, object]:
    return {'enabled': enabled(), 'repo': REPO, 'path': PATH,
            'pushed_at': STATE['pushed_at'], 'last_error': STATE['last_error']}


def _headers() -> Dict[str, str]:
    return {'Authorization': f'Bearer {TOKEN}', 'Accept': 'application/vnd.github+json',
            'Content-Type': 'application/json'}


async def _get_remote() -> Optional[dict]:
    if not enabled():
        return None
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=25)) as s:
            async with s.get(API.format(repo=REPO, path=PATH), headers=_headers(),
                             params={'ref': BRANCH}) as resp:
                if resp.status == 404:
                    return None
                if resp.status != 200:
                    STATE['last_error'] = f'GitHub ответил {resp.status}'
                    return None
                return await resp.json()
    except Exception as e:  # noqa: BLE001
        STATE['last_error'] = f'нет связи: {str(e)[:120]}'
        return None


async def push(reason: str = '', force: bool = False) -> bool:
    if not enabled():
        return False
    async with _lock:
        now = dt.datetime.utcnow()
        if not force and STATE['pushed_at']:
            try:
                last = dt.datetime.fromisoformat(str(STATE['pushed_at']))
                if (now - last).total_seconds() < MIN_GAP:
                    return False
            except ValueError:
                pass
        payload = json.dumps(store.dump_all(), ensure_ascii=False).encode()
        body = {'message': f'автопостинг: снимок ({reason or "по расписанию"})',
                'content': base64.b64encode(payload).decode(), 'branch': BRANCH}
        remote = await _get_remote()
        if remote and remote.get('sha'):
            body['sha'] = remote['sha']
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as s:
                async with s.put(API.format(repo=REPO, path=PATH), headers=_headers(),
                                 data=json.dumps(body)) as resp:
                    if resp.status in (200, 201):
                        STATE['pushed_at'] = now.isoformat(timespec='seconds')
                        STATE['last_error'] = ''
                        return True
                    STATE['last_error'] = f'GitHub ответил {resp.status}'
                    return False
        except Exception as e:  # noqa: BLE001
            STATE['last_error'] = f'нет связи: {str(e)[:120]}'
            return False


async def restore_if_empty() -> Dict[str, object]:
    if not enabled():
        return {'restored': False, 'reason': 'не настроено'}
    if store.get('topic') or store.stats()['published_all']:
        return {'restored': False, 'reason': 'база не пустая'}
    remote = await _get_remote()
    if not remote or not remote.get('content'):
        return {'restored': False, 'reason': 'снимка нет'}
    try:
        snapshot = json.loads(base64.b64decode(remote['content']).decode())
        rows = store.load_all(snapshot)
        return {'restored': rows > 0, 'rows': rows}
    except Exception as e:  # noqa: BLE001
        return {'restored': False, 'reason': f'снимок битый: {str(e)[:80]}'}
