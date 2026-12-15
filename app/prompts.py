"""Промпты и рубрики: что именно ИИ пишет и в каком виде возвращает.

Рубрика — это не тема, а жанр поста. Тема одна (её задаёт владелец), жанры
перемешиваются, поэтому канал не выглядит однообразным.
"""
from __future__ import annotations

import random
from typing import Dict, List, Optional

RUBRICS: Dict[str, Dict[str, str]] = {
    'useful': {
        'label': 'Польза',
        'kind': 'text',
        'what': 'практический разбор: одна конкретная проблема читателя и решение по шагам',
    },
    'story': {
        'label': 'История',
        'kind': 'text',
        'what': 'короткая история или кейс: было — что сделали — что получилось — вывод',
    },
    'insight': {
        'label': 'Мысль',
        'kind': 'text',
        'what': 'неочевидная мысль или мнение: тезис, 2–3 аргумента, вывод одной строкой',
    },
    'checklist': {
        'label': 'Чек-лист',
        'kind': 'text',
        'what': 'чек-лист из 5–7 пунктов, каждый пункт — одно действие, без воды',
    },
    'poll': {
        'label': 'Опрос',
        'kind': 'poll',
        'what': 'опрос для читателей: короткий вопрос и 2–4 варианта ответа, по которым '
                'интересно увидеть результаты',
    },
    'quiz': {
        'label': 'Квиз',
        'kind': 'quiz',
        'what': 'квиз-вопрос с 3–4 вариантами, ровно один правильный, и короткое пояснение',
    },
    'promo': {
        'label': 'Про приложение',
        'kind': 'text',
        'what': 'мягкое упоминание приложения или доступа к нему: через пользу, без '
                'давления и без обещаний дохода',
    },
    'digest': {
        'label': 'Итоги',
        'kind': 'text',
        'what': 'подборка-дайджест: 3–5 коротких пунктов по теме, каждый с одной мыслью',
    },
}

DEFAULT_RUBRICS = ['useful', 'story', 'insight', 'checklist', 'poll', 'quiz', 'promo']

SYSTEM = (
    'Ты — автор и редактор Telegram-канала на языке: {language}.\n'
    'Твои посты дочитывают до конца: живой язык, конкретика, без канцелярита и без воды.\n'
    'Жёсткие правила:\n'
    '1. Никаких выдуманных фактов, цифр, исследований и цитат. Если факт нужен, а его нет — '
    'переформулируй мысль без цифр.\n'
    '2. Никаких обещаний дохода, «гарантированных» результатов, медицинских и юридических '
    'советов как истины.\n'
    '3. Без политики, без агрессии, без оскорблений и без чужих имён без необходимости.\n'
    '4. Пиши обычным текстом. Никакого markdown: без **, без ##, без таблиц. '
    'Разрешены обычные переносы строк и дефисы в списках.\n'
    '5. Первая строка — цепляющая, но честная: без «шок», «вы не поверите» и без CAPS.\n'
    '6. Заканчивай так, чтобы читателю было что ответить или попробовать.\n'
    '7. Отвечай ТОЛЬКО валидным JSON без пояснений и без markdown-обёртки.'
)


def build_system(settings: dict) -> str:
    return SYSTEM.format(language=settings.get('language') or 'русский')


def _clean(value: str, limit: int = 400) -> str:
    return ' '.join(str(value or '').split())[:limit]


def build_user(settings: dict, rubric_key: str, avoid: Optional[List[str]] = None,
               extra: str = '') -> str:
    """Собрать задание для модели: тема, аудитория, стиль, жанр и чего избегать."""
    rubric = RUBRICS.get(rubric_key) or RUBRICS['useful']
    kind = rubric['kind']
    parts: List[str] = []
    topic = settings.get('topic') or 'личный блог автора'
    parts.append(f'Тема канала: {topic}.')
    if settings.get('audience'):
        parts.append(f'Аудитория: {_clean(settings["audience"], 200)}.')
    if settings.get('tone'):
        parts.append(f'Тон: {_clean(settings["tone"], 120)}.')
    if settings.get('emoji'):
        parts.append(f'Эмодзи: {_clean(settings["emoji"], 80)}.')
    parts.append(f'Жанр поста: {rubric["label"]} — {rubric["what"]}.')
    if settings.get('length'):
        parts.append(f'Объём: {_clean(settings["length"], 80)}.')
    if settings.get('cta'):
        parts.append(f'В конце уместно упомянуть: {_clean(settings["cta"], 200)}.')
    if settings.get('hashtags'):
        tags = [str(h).strip().lstrip('#') for h in
                str(settings['hashtags']).replace(';', ',').split(',')]
        parts.append('Хештеги в конце: ' + ' '.join('#' + h for h in tags if h))
    common = [w.strip() for w in str(settings.get('stopwords') or '')
              .replace(';', ',').split(',') if w.strip()]
    if common:
        parts.append('Не использовать слова и темы: ' + ', '.join(common) + '.')
    if settings.get('rules'):
        parts.append('Дополнительные ограничения: ' + _clean(settings['rules'], 300) + '.')
    if extra:
        parts.append(extra)
    if avoid:
        parts.append('Эти посты уже выходили — не повторяй их мысли и первые строки:\n- '
                     + '\n- '.join(avoid[:8]))

    if kind == 'poll':
        parts.append(
            'Верни JSON строго такого вида:\n'
            '{"question": "вопрос до 200 знаков, без точки в конце", '
            '"options": ["вариант 1", "вариант 2", "вариант 3"], '
            '"note": "одна строка-подводка к опросу или пустая строка"}\n'
            'Вариантов 2–4, каждый до 60 знаков, варианты не пересекаются по смыслу.')
    elif kind == 'quiz':
        parts.append(
            'Верни JSON строго такого вида:\n'
            '{"question": "вопрос викторины до 200 знаков", '
            '"options": ["вариант 1", "вариант 2", "вариант 3"], '
            '"correct": 1, "explanation": "пояснение до 150 знаков", '
            '"note": "подводка или пустая строка"}\n'
            'correct — номер правильного варианта, начиная с 1. Вариантов 3–4.')
    else:
        parts.append(
            'Верни JSON строго такого вида:\n'
            '{"text": "текст поста готовый к публикации, с переносами строк \\n", '
            '"note": "служебная пометка для автора поста, до 60 знаков"}')
    return '\n\n'.join(parts)


def choose_rubric(enabled: List[str], avoid_rubrics: Optional[List[str]] = None) -> str:
    """Выбрать жанр: из включённых, по возможности не тот же, что был только что."""
    keys = [key for key in enabled if key in RUBRICS] or DEFAULT_RUBRICS
    avoid = set(avoid_rubrics or [])
    pool = [key for key in keys if key not in avoid] or keys
    return random.choice(pool)
