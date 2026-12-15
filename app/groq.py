"""Клиент Groq: один POST на /chat/completions, ответ — человеческими словами при ошибке.

Ключ берётся только из переменной окружения `GROQ_API_KEY`; в боте он не хранится
и в архив не попадает.
"""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Dict, List, Optional

import aiohttp

from . import config

log = logging.getLogger(__name__)


def has_key() -> bool:
    return bool(config.GROQ_API_KEY)


def _explain(status: int, body: str) -> str:
    text = (body or '')[:300]
    if status == 401:
        return ('ключ Groq не принят (401). Проверьте GROQ_API_KEY в переменных сервера: '
                'ключ должен начинаться с gsk_')
    if status == 403:
        return 'Groq закрыл доступ (403): ключ отозван или нет прав на модель'
    if status == 404:
        return ('модель не найдена (404): выберите другую модель в панели бота — '
                'старая могла быть отключена')
    if status == 429:
        return 'уперлись в лимит Groq (429): попробую позже, либо уменьшите частоту постов'
    if status == 413:
        return 'слишком длинный запрос (413): сократите ограничения и список старых постов'
    if status >= 500:
        return f'Groq временно недоступен ({status}), попробую ещё раз'
    return f'Groq ответил {status}: {text}'


async def chat(messages: List[Dict[str, str]], model: str = '',
               temperature: float = 0.9, max_tokens: int = 1400,
               json_mode: bool = True) -> Dict[str, object]:
    """Один запрос к модели. Возвращает {ok, text, model, tokens, error}."""
    if not has_key():
        return {'ok': False, 'error': 'нет ключа Groq: добавьте GROQ_API_KEY в переменные '
                                      'сервера и перезапустите', 'text': '', 'model': '',
                'tokens': 0, 'level': 'setup'}
    model = model or config.GROQ_MODEL
    payload: Dict[str, object] = {'model': model, 'messages': messages,
                                  'temperature': max(0.0, min(1.6, float(temperature))),
                                  'max_tokens': int(max_tokens)}
    if json_mode:
        payload['response_format'] = {'type': 'json_object'}
    if config.GROQ_REASONING and str(model).startswith('openai/gpt-oss'):
        # «думающие» модели тратят лимит ответа на рассуждения — просим покороче
        payload['reasoning_effort'] = config.GROQ_REASONING
    headers = {'Authorization': f'Bearer {config.GROQ_API_KEY}',
               'Content-Type': 'application/json'}
    try:
        timeout = aiohttp.ClientTimeout(total=config.GROQ_TIMEOUT)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            for attempt in range(3):
                async with session.post(config.GROQ_URL, headers=headers,
                                        data=json.dumps(payload)) as resp:
                    body = await resp.text()
                    if resp.status == 200:
                        data = json.loads(body)
                        choice = (data.get('choices') or [{}])[0]
                        text = (choice.get('message') or {}).get('content') or ''
                        usage = data.get('usage') or {}
                        return {'ok': True, 'text': text.strip(),
                                'model': data.get('model') or model,
                                'tokens': int(usage.get('total_tokens') or 0), 'error': ''}
                    if resp.status in (429, 500, 502, 503, 504) and attempt < 2:
                        await asyncio.sleep(2 + attempt * 3)
                        continue
                    return {'ok': False, 'error': _explain(resp.status, body), 'text': '',
                            'model': model, 'tokens': 0,
                            'level': 'limit' if resp.status == 429 else 'error'}
    except asyncio.TimeoutError:
        return {'ok': False, 'error': 'Groq не ответил за отведённое время — попробую позже',
                'text': '', 'model': model, 'tokens': 0, 'level': 'timeout'}
    except aiohttp.ClientError as e:
        return {'ok': False, 'error': f'нет связи с Groq: {str(e)[:120]}', 'text': '',
                'model': model, 'tokens': 0, 'level': 'network'}
    return {'ok': False, 'error': 'не удалось получить ответ от Groq', 'text': '',
            'model': model, 'tokens': 0, 'level': 'error'}


async def ask(messages: List[Dict[str, str]], model: str = '', temperature: float = 0.9,
              max_tokens: int = 1400, json_mode: bool = True,
              fallbacks: Optional[List[str]] = None) -> Dict[str, object]:
    """Запрос с подстраховкой: если модель отключена — следующая из списка."""
    tried = []
    models = [model or config.GROQ_MODEL] + [m for m in (fallbacks or [])
                                             if m and m != (model or config.GROQ_MODEL)]
    last: Dict[str, object] = {'ok': False, 'error': 'нет модели'}
    for name in models:
        result = await chat(messages, model=name, temperature=temperature,
                            max_tokens=max_tokens, json_mode=json_mode)
        tried.append(f'{name}: {"ок" if result["ok"] else result["error"][:60]}')
        if result['ok']:
            result['tried'] = tried
            return result
        last = result
        if result.get('level') in ('setup', 'limit', 'network', 'timeout'):
            break                      # ключ/лимит/сеть — другими моделями не лечится
    last['tried'] = tried
    return last


async def check() -> Dict[str, object]:
    """Живая проверка ключа — для кнопки «Проверить ИИ»."""
    result = await chat([{'role': 'user',
                          'content': 'Ответь JSON: {"ok": true, "echo": "на связи"}'}],
                        temperature=0, max_tokens=40)
    if not result['ok']:
        return {'ok': False, 'reason': result['error']}
    return {'ok': True, 'model': result['model'], 'tokens': result['tokens'],
            'reply': str(result['text'])[:120]}
