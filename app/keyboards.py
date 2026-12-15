"""Клавиатуры панели. Все callback_data короче 64 байт — лимит Telegram."""
from __future__ import annotations

from typing import Dict, List

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from . import presets, prompts


def _btn(text: str, data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=data)


def main(settings: Dict, rubrics_count: int = 0, paused: bool = False,
         approve: bool = False) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.row(_btn('🧠 Что писать', 'p:what'), _btn('🎨 Как писать', 'p:how'))
    b.row(_btn('🗓 Ритм', 'p:when'), _btn('📣 Канал', 'p:channel'))
    b.row(_btn(f'🎛 Жанры · {rubrics_count}', 'p:rubrics'), _btn('🤖 ИИ', 'p:ai'))
    b.row(_btn('▶️ Продолжить' if paused else '⏸ Пауза', 'p:toggle:pause'),
          _btn('✍️ Черновики: вкл' if approve else '✍️ Черновики: выкл', 'p:toggle:approve'))
    b.row(_btn('🧪 Пример поста', 'p:test'), _btn('📊 Итоги', 'p:stats'))
    b.row(_btn('🗂 Последние посты', 'p:recent'))
    b.row(_btn('🩺 Диагностика', 'p:diag'), _btn('❓ Как это работает', 'p:help'))
    b.row(_btn('💳 Подписка', 's:sub'))
    return b.as_markup()


def back(to: str = 'p:home') -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.row(_btn('← В меню', to))
    return b.as_markup()


def what() -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.row(_btn('✏️ Тематика', 'p:field:topic'), _btn('👥 Аудитория', 'p:field:audience'))
    b.row(_btn('🎛 Жанры постов', 'p:rubrics'))
    b.row(_btn('🚫 Стоп-слова', 'p:field:stopwords'), _btn('📏 Ограничения', 'p:field:rules'))
    b.row(_btn('← В меню', 'p:home'))
    return b.as_markup()


def how(settings: Dict) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.row(_btn('🎭 Тон', 'p:tone'), _btn('📐 Объём', 'p:length'))
    b.row(_btn('😀 Эмодзи', 'p:emoji'), _btn('#️⃣ Хештеги', 'p:field:hashtags'))
    b.row(_btn('🔗 CTA', 'p:field:cta'), _btn('🌍 Язык', 'p:field:language'))
    b.row(_btn('← В меню', 'p:home'))
    return b.as_markup()


def _preset_buttons(group: str, back_to: str) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    for code, label in presets.LABELS[group].items():
        b.row(_btn(label, f'p:{group}|{code}'))
    b.row(_btn('← Назад', back_to))
    return b.as_markup()


def tone() -> InlineKeyboardMarkup:
    return _preset_buttons('tone', 'p:how')


def length() -> InlineKeyboardMarkup:
    return _preset_buttons('length', 'p:how')


def emoji() -> InlineKeyboardMarkup:
    return _preset_buttons('emoji', 'p:how')


def when(settings: Dict) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.row(_btn('🔢 Постов в день', 'p:perday'), _btn('⏰ Окно', 'p:window'))
    b.row(_btn('⏱ Интервал', 'p:interval'), _btn('📅 Дни недели', 'p:days'))
    b.row(_btn('⌨️ Ввести строкой', 'p:field:schedule'))
    b.row(_btn('← В меню', 'p:home'))
    return b.as_markup()


def per_day() -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.row(*[_btn(str(n), f'p:set:per_day|{n}') for n in (1, 2, 3)])
    b.row(*[_btn(str(n), f'p:set:per_day|{n}') for n in (4, 5, 6)])
    b.row(_btn('← К ритму', 'p:when'))
    return b.as_markup()


def windows() -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    for text, value in (('09:00–21:00', '09:00|21:00'), ('10:00–22:00', '10:00|22:00'),
                        ('12:00–23:00', '12:00|23:00'), ('08:00–20:00', '08:00|20:00'),
                        ('18:00–01:00', '18:00|01:00')):
        b.row(_btn(text, 'p:set:window|' + value))
    b.row(_btn('⌨️ Ввести строкой', 'p:field:schedule'))
    b.row(_btn('← К ритму', 'p:when'))
    return b.as_markup()


def intervals() -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.row(_btn('Каждые 60 мин', 'p:set:interval_min|60'),
          _btn('Каждые 90 мин', 'p:set:interval_min|90'))
    b.row(_btn('Каждые 120 мин', 'p:set:interval_min|120'),
          _btn('Каждые 180 мин', 'p:set:interval_min|180'))
    b.row(_btn('Выключить · по счётчику', 'p:set:interval_min|0'))
    b.row(_btn('← К ритму', 'p:when'))
    return b.as_markup()


def days(settings: Dict) -> InlineKeyboardMarkup:
    from .schedule import DAY_NAMES
    active = {int(x) for x in str(settings.get('days') or '').split(',') if x.isdigit()}
    b = InlineKeyboardBuilder()
    b.row(*[_btn(('✅ ' if d in active else '⬜ ') + DAY_NAMES[d], f'p:day:{d}')
            for d in (1, 2, 3, 4)])
    b.row(*[_btn(('✅ ' if d in active else '⬜ ') + DAY_NAMES[d], f'p:day:{d}')
            for d in (5, 6, 7)])
    b.row(_btn('Будни', 'p:set:days|1,2,3,4,5'), _btn('Выходные', 'p:set:days|6,7'))
    b.row(_btn('Каждый день', 'p:set:days|1,2,3,4,5,6,7'))
    b.row(_btn('← К ритму', 'p:when'))
    return b.as_markup()


def rubrics(settings: Dict) -> InlineKeyboardMarkup:
    active = set(settings.get('rubrics') or [])
    b = InlineKeyboardBuilder()
    for key, info in prompts.RUBRICS.items():
        mark = '✅ ' if key in active else '⬜ '
        b.row(_btn(mark + info['label'], f'p:rub:{key}'))
    b.row(_btn('Включить все', 'p:set:rubrics|all'), _btn('Только текст', 'p:set:rubrics|text'))
    b.row(_btn('← В меню', 'p:home'))
    return b.as_markup()


def ai(settings: Dict) -> InlineKeyboardMarkup:
    from . import config
    MODEL_CHOICES = config.MODEL_CHOICES
    b = InlineKeyboardBuilder()
    current = settings.get('model') or ''
    for name in MODEL_CHOICES:
        mark = '✅ ' if (current or config.GROQ_MODEL) == name else ''
        label = name + (' · preview' if name.startswith('qwen/') else '')
        b.row(_btn(mark + label, 'p:set:model|' + name))
    b.row(_btn('🌡 0.7 спокойнее', 'p:set:temperature|0.7'),
          _btn('0.9', 'p:set:temperature|0.9'))
    b.row(_btn('1.1 смелее', 'p:set:temperature|1.1'))
    b.row(_btn('🔑 Проверить ключ', 'p:check_key'), _btn('🧪 Пример', 'p:test'))
    b.row(_btn('← В меню', 'p:home'))
    return b.as_markup()


def test_result() -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.row(_btn('✅ Опубликовать', 'p:test:pub'))
    b.row(_btn('🔄 Ещё вариант', 'p:test:again'), _btn('← В меню', 'p:home'))
    return b.as_markup()


def draft(post_id: int) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.row(_btn('✅ Опубликовать', f'p:draft:pub:{post_id}'))
    b.row(_btn('🔄 Другой вариант', f'p:draft:again:{post_id}'),
          _btn('🗑 Пропустить', f'p:draft:skip:{post_id}'))
    b.row(_btn('← В меню', 'p:home'))
    return b.as_markup()


def recent(posts: List[Dict]) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    for index, post in enumerate(posts[:5], start=1):
        b.row(_btn(f'#{post["id"]} · {post["kind"]}', f'p:open:{post["id"]}'))
    b.row(_btn('← В меню', 'p:home'))
    return b.as_markup()


def channel() -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.row(_btn('🔎 Проверить права', 'p:check_channel'))
    b.row(_btn('⌨️ Сменить канал', 'p:field:channel'))
    b.row(_btn('← В меню', 'p:home'))
    return b.as_markup()


def cancel() -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.row(_btn('✖️ Отмена', 'p:home'))
    return b.as_markup()


# ─── подписка (для внешних пользователей)

def guest() -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.row(_btn('💳 Оформить подписку', 's:sub'))
    b.row(_btn('❓ Что умеет бот', 's:about'))
    return b.as_markup()


def sub(active: bool = False) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    if not active:
        b.row(_btn('⭐ Оплатить звёздами', 's:stars'))
        b.row(_btn('🏦 Карта или СБП', 's:rub'))
        b.row(_btn('✅ Я оплатил — прислать чек', 's:paid'))
    else:
        b.row(_btn('🔁 Продлить', 's:sub'))
    b.row(_btn('🧾 Мои платежи', 's:orders'))
    b.row(_btn('← В меню', 'p:home'))
    return b.as_markup()


def pay_methods() -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.row(_btn('✅ Я оплатил — прислать чек', 's:paid'))
    b.row(_btn('← Назад', 's:sub'))
    return b.as_markup()


# ─── кабинет владельца

def owner_main(pending: int = 0) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.row(_btn('👥 Подписчики', 'a:subs'), _btn(f'📥 Заявки · {pending}', 'a:orders'))
    b.row(_btn('📤 Выгрузка в CSV', 'a:export'), _btn('📊 Сводка', 'a:stats'))
    b.row(_btn('← В свой канал', 'p:home'))
    return b.as_markup()


def owner_subs(rows, page: int = 0, per_page: int = 6) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    chunk = rows[page * per_page:(page + 1) * per_page]
    for row in chunk:
        mark = '🟢' if row.get('_active') else ('🔴' if row.get('_blocked') else '⚪️')
        name = (row.get('first_name') or str(row['uid']))[:18]
        b.row(_btn(f'{mark} {name}', f'a:u:{row["uid"]}'))
    nav = []
    if page > 0:
        nav.append(('←', f'a:subs:{page - 1}'))
    if len(rows) > (page + 1) * per_page:
        nav.append(('→', f'a:subs:{page + 1}'))
    nav.append(('← Кабинет', 'a:home'))
    b.row(*[_btn(text, data) for text, data in nav])
    return b.as_markup()


def owner_user(uid: int, blocked: bool = False) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.row(_btn('+30 дней', f'a:give:{uid}:30'), _btn('+90 дней', f'a:give:{uid}:90'))
    b.row(_btn('+365 дней', f'a:give:{uid}:365'), _btn('Свой срок', f'a:days:{uid}'))
    b.row(_btn('🔓 Разблокировать' if blocked else '🚫 Заблокировать',
               f'a:unblock:{uid}' if blocked else f'a:block:{uid}'))
    b.row(_btn('✉️ Написать', f'a:msg:{uid}'), _btn('🗑 Удалить', f'a:del:{uid}'))
    b.row(_btn('← Подписчики', 'a:subs'))
    return b.as_markup()


def owner_order(order_id: int) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.row(_btn('✅ Одобрить · 30 дней', f'o:ok:{order_id}'))
    b.row(_btn('✅ Одобрить · 365 дней', f'o:ok365:{order_id}'))
    b.row(_btn('❌ Отклонить', f'o:no:{order_id}'))
    b.row(_btn('👤 Пользователь', f'o:user:{order_id}'), _btn('← Заявки', 'a:orders'))
    return b.as_markup()


def owner_orders(rows) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    for row in rows[:8]:
        b.row(_btn(f'#{row["id"]} · {row["amount"]} {row["currency"]} · {row["method"]}',
                   f'o:open:{row["id"]}'))
    b.row(_btn('← Кабинет', 'a:home'))
    return b.as_markup()


def owner_confirm_delete(uid: int) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.row(_btn('🗑 Да, удалить', f'a:delok:{uid}'))
    b.row(_btn('← Отмена', f'a:u:{uid}'))
    return b.as_markup()
