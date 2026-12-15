"""Заглушки Telegram и Groq: тесты идут без сети и без ключей."""
from __future__ import annotations

import datetime as dt
import json
from typing import Dict, List, Optional

from aiogram import Bot
from aiogram.client.session.base import BaseSession
from aiogram.types import Chat, Message, User


class FakeSession(BaseSession):
    """Телеграм-заглушка: канал есть, бот админ, всё «уходит» в списки."""

    def __init__(self) -> None:
        super().__init__()
        self.calls: List[Dict] = []
        self.channel_posts: List[Dict] = []
        self.owner_messages: List[Dict] = []
        self.edited: List[Dict] = []
        self.admin_rights = True
        self.chat_exists = True
        self.fail_send: Optional[str] = None          # любое отправление
        self.fail_channel: Optional[str] = None       # только пост в канал
        self.counter = 1000

    # ── служебное
    def clear(self) -> None:
        self.calls.clear()
        self.channel_posts.clear()
        self.owner_messages.clear()
        self.edited.clear()

    def last(self, name: str) -> Optional[Dict]:
        for call in reversed(self.calls):
            if call['name'] == name:
                return call
        return None

    def names(self) -> List[str]:
        return [call['name'] for call in self.calls]

    def texts(self) -> str:
        return ' '.join(str(c.get('text') or c.get('question') or '')
                        for c in self.owner_messages + self.edited)

    def channel_text(self) -> str:
        return ' '.join(str(post.get('text') or post.get('question') or '')
                        for post in self.channel_posts)

    def buttons(self) -> List[str]:
        out: List[str] = []
        for item in self.owner_messages + self.edited:
            for row in (item.get('buttons') or []):
                out.extend(row)
        return out

    # ── сеть
    async def make_request(self, bot, method, timeout=None):
        name = type(method).__name__
        chat_id = getattr(method, 'chat_id', None)
        text = getattr(method, 'text', '') or ''
        question = getattr(method, 'question', '') or ''
        markup = getattr(method, 'reply_markup', None)
        buttons = []
        for row in getattr(markup, 'inline_keyboard', None) or []:
            buttons.append([b.text for b in row])
        record = {'name': name, 'chat_id': chat_id, 'text': text, 'question': question,
                  'buttons': buttons, 'method': method}
        self.calls.append(record)

        if name == 'GetMe':
            return User(id=42, is_bot=True, first_name='Автопостинг',
                        username='shtab_autopost_bot')
        if name == 'GetChat':
            if not self.chat_exists:
                raise RuntimeError('Bad Request: chat not found')
            return Chat(id=-1001234567890, type='channel',
                        title='Ну такое от Антона', username='nu_takoe_ot_antona')
        if name == 'GetChatMember':
            class Member:
                pass
            member = Member()
            member.status = 'administrator' if self.admin_rights else 'member'
            member.can_post_messages = bool(self.admin_rights)
            return member
        if name == 'GetWebhookInfo':
            class Info:
                url = 'https://example.onrender.com/webhook'
                pending_update_count = 0
                last_error_message = ''
                last_error_date = None
            return Info()
        if name == 'GetUpdates':
            return []
        if name == 'SetMyCommands' or name == 'SetWebhook' or name.startswith('SetMy') \
                or name == 'DeleteWebhook':
            return True
        if name in ('EditMessageText', 'EditMessageReplyMarkup'):
            self.edited.append(record)
            return Message(message_id=1, date=dt.datetime.now(),
                           chat=Chat(id=int(chat_id) if str(chat_id).lstrip('-').isdigit()
                                     else 777, type='private'),
                           text=text)
        if name.startswith('Send'):
            if self.fail_send:
                raise RuntimeError(self.fail_send)
            if self.fail_channel and isinstance(chat_id, str) and str(chat_id).startswith('@'):
                raise RuntimeError(self.fail_channel)
            self.counter += 1
            is_channel = isinstance(chat_id, str) and str(chat_id).startswith('@')
            if is_channel:
                self.channel_posts.append(record)
            else:
                self.owner_messages.append(record)
            return Message(message_id=self.counter, date=dt.datetime.now(),
                           chat=Chat(id=int(chat_id) if str(chat_id).lstrip('-').isdigit()
                                     else 777, type='private'), text=text or None)
        return True

    async def close(self) -> None:
        pass

    async def stream_content(self, *args, **kwargs):
        yield b''


class FakeGroq:
    """Заглушка Groq: отвечает JSON нужного вида по названию жанра в задании."""

    def __init__(self) -> None:
        self.mode = 'ok'          # ok | no_key | auth | limit | badjson | wrongkind
        self.calls: List[Dict] = []
        self.tokens = 321
        self.counter = 0

    def reset(self) -> None:
        self.mode = 'ok'
        self.calls.clear()
        self.counter = 0

    def _rubric_kind(self, prompt: str) -> str:
        if 'Жанр поста: Опрос' in prompt:
            return 'poll'
        if 'Жанр поста: Квиз' in prompt:
            return 'quiz'
        return 'text'

    async def chat(self, messages, model='', temperature=0.9, max_tokens=1400,
                   json_mode=True) -> Dict:
        prompt = ' '.join(str(m.get('content') or '') for m in messages)
        self.calls.append({'prompt': prompt, 'model': model,
                           'temperature': temperature, 'json_mode': json_mode})
        if self.mode == 'no_key':
            return {'ok': False, 'error': 'нет ключа Groq: добавьте GROQ_API_KEY',
                    'text': '', 'model': model, 'tokens': 0, 'level': 'setup'}
        if self.mode == 'auth':
            return {'ok': False, 'error': 'ключ Groq не принят (401)', 'text': '',
                    'model': model, 'tokens': 0, 'level': 'error'}
        if self.mode == 'limit':
            return {'ok': False, 'error': 'уперлись в лимит Groq (429)', 'text': '',
                    'model': model, 'tokens': 0, 'level': 'limit'}
        if self.mode == 'badjson':
            return {'ok': True, 'text': 'Конечно! Вот пост: (без JSON)',
                    'model': model, 'tokens': 12, 'error': ''}
        self.counter += 1
        kind = self._rubric_kind(prompt)
        if kind == 'poll':
            payload = {'question': 'Что чаще всего съедает время в вашем деле?',
                       'options': ['Переписки', 'Согласования', 'Отчёты'],
                       'note': 'Короткий опрос для читателей'}
        elif kind == 'quiz':
            payload = {'question': 'Сколько задач реально успеть за день без спешки?',
                       'options': ['Одна', 'Три', 'Десять'], 'correct': 2,
                       'explanation': 'Три — рабочий предел без потери качества',
                       'note': ''}
        else:
            payload = {'text': f'Пост номер {self.counter} про деньги и порядок.\n\n'
                               f'Конкретика: считайте маржу раз в неделю, а не раз в год.\n'
                               f'{self.counter} — так выглядит номер попытки.',
                       'note': 'проверка'}
        return {'ok': True, 'text': json.dumps(payload, ensure_ascii=False),
                'model': model or 'openai/gpt-oss-120b', 'tokens': self.tokens, 'error': ''}


OWNER = User(id=777, is_bot=False, first_name='Антон', username='anton')
STRANGER = User(id=999, is_bot=False, first_name='Чужой', username='nobody')
PRIVATE = Chat(id=777, type='private')


def make_bot(session: FakeSession) -> Bot:
    return Bot('42:TEST', session=session)


def message_update(text: str, user=OWNER, message_id: int = 1, document=None):
    from aiogram.types import Document, Update
    return Update(update_id=message_id, message=Message(
        message_id=message_id, date=dt.datetime.now(), chat=Chat(id=user.id, type='private'),
        from_user=user, text=text, document=document))


def callback_update(data: str, user=OWNER) -> 'Update':
    from aiogram.types import CallbackQuery, Update
    return Update(update_id=1, callback_query=CallbackQuery(
        id='1', from_user=user, chat_instance='x', data=data,
        message=Message(message_id=1, date=dt.datetime.now(), chat=Chat(id=user.id, type='private'), text='панель')))


def photo_update(user=OWNER, caption: str = '', file_id: str = 'PHOTO1',
                 message_id: int = 7):
    from aiogram.types import PhotoSize, Update
    return Update(update_id=message_id, message=Message(
        message_id=message_id, date=dt.datetime.now(), chat=Chat(id=user.id, type='private'),
        from_user=user, caption=caption,
        photo=[PhotoSize(file_id=file_id, file_unique_id='u' + file_id, width=800,
                         height=600)]))


def document_update(user=OWNER, caption: str = '', file_id: str = 'DOC1',
                    message_id: int = 8, name: str = 'чек.pdf'):
    from aiogram.types import Document, Update
    return Update(update_id=message_id, message=Message(
        message_id=message_id, date=dt.datetime.now(), chat=Chat(id=user.id, type='private'),
        from_user=user, caption=caption,
        document=Document(file_id=file_id, file_unique_id='u' + file_id, file_name=name)))


def payment_update(user=OWNER, amount: int = 5, charge: str = 'CHG1',
                   payload: str = 'sub:30', message_id: int = 9):
    from aiogram.types import SuccessfulPayment, Update
    payment = SuccessfulPayment(currency='XTR', total_amount=amount,
                               invoice_payload=payload,
                               telegram_payment_charge_id=charge,
                               provider_payment_charge_id='prov-' + charge)
    return Update(update_id=message_id, message=Message(
        message_id=message_id, date=dt.datetime.now(), chat=Chat(id=user.id, type='private'),
        from_user=user, successful_payment=payment))


def precheckout_update(user=OWNER, amount: int = 5, payload: str = 'sub:30'):
    from aiogram.types import PreCheckoutQuery, Update
    query = PreCheckoutQuery(id='pc1', from_user=user, currency='XTR', total_amount=amount,
                             invoice_payload=payload)
    return Update(update_id=10, pre_checkout_query=query)
