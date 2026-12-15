"""Настройки: только переменные окружения, ни одного ключа в коде."""
from __future__ import annotations

import os
import re

BOT_TOKEN = (os.environ.get('BOT_TOKEN') or '').strip()

GROQ_API_KEY = (os.environ.get('GROQ_API_KEY') or '').strip()
GROQ_MODEL = (os.environ.get('GROQ_MODEL') or 'openai/gpt-oss-120b').strip()
GROQ_URL = (os.environ.get('GROQ_URL') or 'https://api.groq.com/openai/v1/chat/completions').strip()
GROQ_TIMEOUT = int(os.environ.get('GROQ_TIMEOUT', '90') or 90)

# если основная модель отключится — пробуем по очереди эти
# (llama-3.3-70b-versatile Groq выключил 16.08.2026 для бесплатных ключей — не предлагаем)
FALLBACK_MODELS = [m.strip() for m in
                   (os.environ.get('GROQ_FALLBACK') or 'openai/gpt-oss-20b').split(',')
                   if m.strip()]

MODEL_CHOICES = ['openai/gpt-oss-120b', 'openai/gpt-oss-20b', 'qwen/qwen3.8-27b']

# gpt-oss — «думающие» модели: рассуждения съедают лимит ответа, поэтому просим
# минимальные. Пустое значение — параметр не отправляем.
GROQ_REASONING = (os.environ.get('GROQ_REASONING') or 'low').strip()


def webhook_secret() -> str:
    """Секрет вебхука в том виде, который примет Telegram.

    Telegram разрешает в secret_token только A-Z, a-z, 0-9, «_» и «-». Render при
    автогенерации может выдать значение с «+», «/» или «=» — тогда setWebhook падает
    с 400 и бот остаётся без вебхука. Поэтому чистим значение сами и используем
    ровно его и при установке, и при проверке входящих запросов.
    """
    raw = WEBHOOK_SECRET or ''
    clean = re.sub(r'[^A-Za-z0-9_-]', '', raw)[:256]
    return clean


def secret_was_cleaned() -> bool:
    return bool(WEBHOOK_SECRET) and webhook_secret() != WEBHOOK_SECRET


def _ids(*names: str) -> list[int]:
    out: list[int] = []
    for name in names:
        for chunk in (os.environ.get(name) or '').replace(';', ',').split(','):
            chunk = chunk.strip().lstrip('+')
            if chunk.isdigit() and int(chunk) not in out:
                out.append(int(chunk))
    return out


ADMIN_IDS = _ids('ADMIN_CHAT_ID', 'OWNER_ID')
ADMIN_CHAT_ID = ADMIN_IDS[0] if ADMIN_IDS else 0

CHANNEL = (os.environ.get('POST_CHANNEL') or '@nu_takoe_ot_antona').strip()
PUBLIC_URL = (os.environ.get('RENDER_EXTERNAL_URL') or os.environ.get('PUBLIC_URL') or '').rstrip('/')
WEBHOOK_SECRET = (os.environ.get('WEBHOOK_SECRET') or '').strip()
CRON_SECRET = (os.environ.get('CRON_SECRET') or '').strip()

TZ_OFFSET = int(os.environ.get('TZ_OFFSET', '3') or 3)
DB_PATH = os.environ.get('BOT_DB', 'autopost.db')

DEFAULT_PER_DAY = int(os.environ.get('POSTS_PER_DAY', '3') or 3)
DEFAULT_FROM = (os.environ.get('POSTS_FROM') or '10:00').strip()
DEFAULT_TO = (os.environ.get('POSTS_TO') or '22:00').strip()

DRAFT_WAIT_MIN = int(os.environ.get('DRAFT_WAIT_MIN', '45') or 45)   # ждём решения по черновику
TICK_SECONDS = int(os.environ.get('TICK_SECONDS', '30') or 30)

BUILD = 'v1.2 · 2026-12-15 · Автопостинг: вебхук или опрос, диагностика, чистка секрета'


def is_owner(user_id: int) -> bool:
    uid = int(user_id)
    ids = {int(x) for x in ADMIN_IDS if x}
    if ADMIN_CHAT_ID:
        ids.add(int(ADMIN_CHAT_ID))
    return uid in ids
