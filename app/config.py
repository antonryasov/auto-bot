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


def cron_secret() -> str:
    """Ключ пинга в том виде, в котором его ждём в адресе.

    Срезаем пробелы и случайные кавычки: их легко притащить копированием из Render,
    а потом полчаса ловить 403.
    """
    return (CRON_SECRET or '').strip().strip('"').strip("'").strip()


def ping_url() -> str:
    """Готовый адрес для cron-job.org (пустая строка, если собрать нечего)."""
    secret = cron_secret()
    if not PUBLIC_URL or not secret:
        return ''
    return f'{PUBLIC_URL}/cron?key={secret}'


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

DRAFT_WAIT_MIN = int(os.environ.get('DRAFT_WAIT_MIN', '45') or 45)

# ─── подписка: цены и реквизиты (меняются переменными, без правки кода)
SUB_STARS = int(os.environ.get('SUB_STARS', '5') or 5)          # звёзд в месяц
SUB_RUB = int(os.environ.get('SUB_RUB', '99') or 99)            # рублей в месяц
SUB_DAYS = int(os.environ.get('SUB_DAYS', '30') or 30)          # длина периода
PAY_PHONE = (os.environ.get('PAY_PHONE') or '+79035582231').strip()
PAY_NAME = (os.environ.get('PAY_NAME') or 'Антон Сергеевич Р').strip()
PAY_BANK = (os.environ.get('PAY_BANK') or '').strip()           # необязательно
SUPPORT_CONTACT = (os.environ.get('SUPPORT_CONTACT') or '').strip()   # ждём решения по черновику
TICK_SECONDS = int(os.environ.get('TICK_SECONDS', '30') or 30)

BUILD = 'v2.0 · 2026-12-15 · Автопостинг: подписки, оплата звёздами и по чеку, кабинет владельца'


def is_owner(user_id: int) -> bool:
    uid = int(user_id)
    ids = {int(x) for x in ADMIN_IDS if x}
    if ADMIN_CHAT_ID:
        ids.add(int(ADMIN_CHAT_ID))
    return uid in ids
