"""Генерация поста: выбрать жанр → попросить у Groq JSON → проверить и почистить.

Всё, что приходит от модели, проверяется как чужой ввод: длины, число вариантов,
номер правильного ответа. Плохой ответ — это ошибка с понятным текстом, а не пост в канал.
"""
from __future__ import annotations

import json
import logging
import random
import re
from typing import Dict, List, Optional

from . import config, groq, prompts

log = logging.getLogger(__name__)

TEXT_LIMIT = 3900          # у Telegram 4096, оставляем запас
QUESTION_LIMIT = 250       # у опроса 300
OPTION_LIMIT = 90          # у варианта 100
MAX_OPTIONS = 6
EXPLANATION_LIMIT = 180    # у квиза 200


def extract_json(raw: str) -> Dict:
    """Достать JSON из ответа модели: без ```json, без пояснений вокруг."""
    text = str(raw or '').strip()
    if not text:
        raise ValueError('модель вернула пустой ответ')
    text = re.sub(r'^```(?:json)?\s*', '', text)
    text = re.sub(r'\s*```$', '', text).strip()
    try:
        data = json.loads(text)
        if isinstance(data, dict):
            return data
    except ValueError:
        pass
    start = text.find('{')
    end = text.rfind('}')
    if start != -1 and end > start:
        chunk = text[start:end + 1]
        try:
            data = json.loads(chunk)
            if isinstance(data, dict):
                return data
        except ValueError:
            pass
    raise ValueError('в ответе модели нет JSON — попробую перегенерировать')


def strip_markdown(text: str) -> str:
    """Модель иногда всё равно ставит ** и ##: убираем, канал должен быть чистым."""
    out = str(text or '').replace('\r\n', '\n')
    out = re.sub(r'\*\*(.+?)\*\*', r'\1', out, flags=re.S)
    out = re.sub(r'__(.+?)__', r'\1', out, flags=re.S)
    out = re.sub(r'(?m)^\s{0,3}#{1,6}\s*', '', out)
    out = re.sub(r'(?m)^\s*[*+]\s+', '• ', out)
    out = out.replace('**', '').replace('`', '')
    out = re.sub(r'\n{3,}', '\n\n', out)
    return out.strip()


def _trim(text: str, limit: int) -> str:
    text = text.strip()
    if len(text) <= limit:
        return text
    cut = text[:limit]
    for mark in ('.', '!', '?', '\n'):
        pos = cut.rfind(mark)
        if pos > limit * 0.6:
            return cut[:pos + 1].strip()
    return cut.rsplit(' ', 1)[0].strip() + '…'


def _to_int(value) -> int:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return 0


def normalize(rubric_key: str, data: Dict, settings: Optional[Dict] = None) -> Dict:
    """Проверить ответ модели и превратить в поля поста."""
    settings = settings or {}
    rubric = prompts.RUBRICS.get(rubric_key) or prompts.RUBRICS['useful']
    kind = rubric['kind']

    if kind in ('poll', 'quiz'):
        question = strip_markdown(str(data.get('question') or '')).strip()
        options_raw = data.get('options')
        if not isinstance(options_raw, list):
            raise ValueError('в ответе модели нет списка вариантов')
        options: List[str] = []
        for option in options_raw:
            clean = strip_markdown(str(option or '')).strip().lstrip('-•').strip()
            if clean and clean not in options:
                options.append(_trim(clean, OPTION_LIMIT))
        if len(options) < 2:
            raise ValueError('нужно минимум два разных варианта ответа')
        options = options[:MAX_OPTIONS]
        if len(question) < 5:
            raise ValueError('вопрос слишком короткий')
        question = _trim(question, QUESTION_LIMIT)
        correct = -1
        explanation = ''
        if kind == 'quiz':
            raw = _to_int(data.get('correct', data.get('correct_option_id')))
            if 1 <= raw <= len(options):
                correct = raw - 1          # модель считает с единицы, как в задании
            elif raw == 0:
                correct = 0
            else:
                correct = random.randrange(len(options))   # не поняли — не роняем квиз
            explanation = _trim(strip_markdown(str(data.get('explanation') or '')), EXPLANATION_LIMIT)
        return {'kind': kind, 'rubric': rubric_key, 'question': question,
                'body': '', 'options': options, 'correct_option_id': correct,
                'explanation': explanation}

    body = strip_markdown(str(data.get('text') or data.get('body') or '')).strip()
    if len(body) < 20:
        raise ValueError('текст поста слишком короткий — модель не справилась')
    body = _trim(body, TEXT_LIMIT)
    tags = [str(h).strip().lstrip('#') for h in
            str(settings.get('hashtags') or '').replace(';', ',').split(',')]
    tags = [t for t in tags if t]
    if tags and not all(('#' + t) in body for t in tags):
        missing = ' '.join('#' + t for t in tags if ('#' + t) not in body)
        body = (body + '\n\n' + missing).strip()
    return {'kind': 'text', 'rubric': rubric_key, 'question': '', 'body': body,
            'options': [], 'correct_option_id': -1, 'explanation': ''}


async def generate(settings: Dict, rubric_key: Optional[str] = None,
                   avoid: Optional[List[str]] = None, extra: str = '',
                   tries: int = 2) -> Dict[str, object]:
    """Сгенерировать пост. Возвращает {ok, post, rubric, model, tokens, error}."""
    enabled = settings.get('rubrics') or prompts.DEFAULT_RUBRICS
    rubric_key = rubric_key or prompts.choose_rubric(list(enabled))
    model = settings.get('model') or config.GROQ_MODEL
    temperature = float(settings.get('temperature') or 0.9)
    messages = [{'role': 'system', 'content': prompts.build_system(settings)},
                {'role': 'user', 'content': prompts.build_user(settings, rubric_key,
                                                               avoid=avoid, extra=extra)}]
    last_error = ''
    for attempt in range(max(1, tries)):
        result = await groq.ask(messages, model=model, temperature=temperature,
                                max_tokens=2400, fallbacks=config.FALLBACK_MODELS)
        if not result['ok']:
            return {'ok': False, 'error': str(result['error']), 'post': None,
                    'rubric': rubric_key, 'model': result.get('model') or model,
                    'tokens': 0, 'tried': result.get('tried') or []}
        try:
            data = extract_json(str(result['text']))
            post = normalize(rubric_key, data, settings)
            return {'ok': True, 'post': post, 'rubric': rubric_key,
                    'model': result['model'], 'tokens': int(result['tokens']), 'error': ''}
        except ValueError as e:
            last_error = str(e)
            log.warning('модель вернула неподходящий JSON (%s), попытка %s',
                        last_error, attempt + 1)
            messages = messages[:1] + [{
                'role': 'user',
                'content': prompts.build_user(settings, rubric_key, avoid=avoid, extra=extra)
                + '\n\nПрошлый ответ не подошёл: ' + last_error
                + '. Верни только валидный JSON нужной структуры.'}]
    return {'ok': False, 'error': f'модель не дала подходящий пост: {last_error}',
            'post': None, 'rubric': rubric_key, 'model': model, 'tokens': 0}
