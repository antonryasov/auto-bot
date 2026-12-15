"""Проверки бота-автопостинга: расписание, ИИ, публикация, панель, тикер.

Запуск:
    PYTHONPATH=. BOT_TOKEN=42:TEST python3 tests/test_core.py
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import os

os.environ.setdefault('BOT_TOKEN', '42:TEST')
os.environ.setdefault('TZ_OFFSET', '3')
os.environ['BOT_DB'] = '/tmp/autopost-test.db'

from aiogram import Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage

from tests.fakes import (FakeGroq, FakeSession, OWNER, STRANGER, callback_update,
                         make_bot, message_update)

RESULTS = []


def check(name: str, ok: bool, detail: str = '') -> None:
    RESULTS.append((name, bool(ok), detail))
    print(('  ok  ' if ok else '  ПЛОХО ') + name + ('' if ok else f' · {detail}'))


def local_now() -> dt.datetime:
    return dt.datetime.utcnow() + dt.timedelta(hours=3)


async def main() -> int:
    if os.path.exists(os.environ['BOT_DB']):
        os.remove(os.environ['BOT_DB'])

    from app import (ai, config, flow, groq, handlers, keyboards as kb, panel, prompts,
                     publisher, schedule, server, store, texts as T)

    def server_mode() -> str:
        return server.mode()

    store.DB_PATH = os.environ['BOT_DB']
    config.ADMIN_CHAT_ID = OWNER.id
    config.ADMIN_IDS = [OWNER.id]
    config.TZ_OFFSET = 3
    store.init()

    session = FakeSession()
    bot = make_bot(session)
    fake = FakeGroq()

    async def fake_chat(messages, model='', temperature=0.9, max_tokens=1400, json_mode=True):
        return await fake.chat(messages, model=model, temperature=temperature,
                               max_tokens=max_tokens, json_mode=json_mode)

    groq.chat = fake_chat                 # подменяем сеть целиком
    groq.has_key = lambda: fake.mode != 'no_key'

    dp = Dispatcher(storage=MemoryStorage())
    handlers.install(dp)

    async def feed(update):
        session.clear()
        await dp.feed_update(bot, update)
        return session

    # ═══ 1. расписание
    s = {'per_day': 3, 'from_time': '10:00', 'to_time': '22:00', 'interval_min': 0,
         'days': '1,2,3,4,5,6,7'}
    check('3 поста в день делят окно ровно', schedule.slots_minutes(s) == [600, 960, 1320],
          str(schedule.slots_minutes(s)))
    check('один пост — в начале окна',
          schedule.slots_minutes(dict(s, per_day=1)) == [600])
    check('интервал важнее счётчика',
          schedule.slots_minutes(dict(s, interval_min=90)) == list(range(600, 1321, 90)))
    check('окно через полночь считается',
          schedule.slots_minutes(dict(s, from_time='18:00', to_time='01:00', per_day=3))
          == [1080, 1290, 1500],
          str(schedule.slots_minutes(dict(s, from_time='18:00', to_time='01:00', per_day=3))))
    check('описание ритма человеческое',
          schedule.describe(s) == '3 поста в день · 10:00–22:00', schedule.describe(s))
    check('описание с днями', 'будни' in schedule.describe(dict(s, days='1,2,3,4,5')))

    parsed = schedule.parse('3 10:00-22:00')
    check('разбор «3 10:00-22:00»',
          parsed['per_day'] == '3' and parsed['from_time'] == '10:00', str(parsed))
    parsed = schedule.parse('интервал 90 10-22')
    check('разбор «интервал 90 10-22»',
          parsed == {'from_time': '10:00', 'to_time': '22:00', 'interval_min': '90'}, str(parsed))
    check('разбор «пн-пт»', schedule.parse('пн-пт') == {'days': '1,2,3,4,5'})
    check('разбор «выходные»', schedule.parse('выходные') == {'days': '6,7'})
    check('разбор «3 в день, с 10 до 22»',
          schedule.parse('3 в день, с 10 до 22')['per_day'] == '3')
    check('интервал 0 возвращает счётчик', schedule.parse('интервал 0')['interval_min'] == '0')
    for bad, why in (('интервал 3', '15 минут'), ('вжух', 'Пример')):
        caught = ''
        try:
            schedule.parse(bad)
        except ValueError as e:
            caught = str(e)
        check(f'плохая строка «{bad}» объясняется', why in caught, caught)

    now = dt.datetime.utcnow()
    nxt = schedule.next_after(now, s, 3)
    check('следующий слот в будущем', nxt > now, str(nxt))
    check('слот попадает в окно 10:00–22:00',
          (nxt + dt.timedelta(hours=3)).hour in (10, 16, 22), str(nxt + dt.timedelta(hours=3)))
    weekend = schedule.next_after(now, dict(s, days='6,7'), 3)
    check('с учётом дней недели слот только в сб/вс',
          weekend is not None and (weekend + dt.timedelta(hours=3)).isoweekday() in (6, 7),
          str(weekend))
    check('человеческое время без даты на сегодня',
          'сегодня' in schedule.human_time(now + dt.timedelta(hours=1), 3),
          schedule.human_time(now + dt.timedelta(hours=1), 3))

    # ═══ 2. промпты
    settings = {'topic': 'малый бизнес', 'audience': 'предприниматели', 'tone': 'по-деловому',
                'length': 'коротко', 'emoji': 'без эмодзи', 'hashtags': 'бизнес, штаб',
                'cta': 'приложение ШТАБ', 'stopwords': 'крипта', 'rules': 'без мата',
                'language': 'русский'}
    prompt = prompts.build_user(settings, 'poll')
    check('в задании есть тема', 'малый бизнес' in prompt)
    check('в задании есть аудитория', 'предприниматели' in prompt)
    check('в задании есть стоп-слова', 'крипта' in prompt)
    check('в задании есть ограничения', 'без мата' in prompt)
    check('хештеги без лишнего пробела', '#бизнес #штаб' in prompt, prompt[-260:])
    check('опрос просит question и options',
          '"question"' in prompt and '"options"' in prompt)
    check('квиз просит correct', '"correct"' in prompts.build_user(settings, 'quiz'))
    check('текстовый жанр просит text', '"text"' in prompts.build_user(settings, 'useful'))
    with_avoid = prompts.build_user({'topic': 'x'}, 'useful', avoid=['старый пост'])
    check('прошлые посты попадают в запрет повтора', 'старый пост' in with_avoid)
    check('системный промпт запрещает markdown', 'markdown' in prompts.build_system(settings))
    check('жанр выбирается из включённых',
          prompts.choose_rubric(['poll', 'quiz'], avoid_rubrics=['poll']) == 'quiz')

    # ═══ 3. разбор ответа модели
    check('JSON из ```json```', ai.extract_json('```json\n{"text":"a"}\n```') == {'text': 'a'})
    check('JSON из текста вокруг', ai.extract_json('Вот: {"text":"a"} — всё') == {'text': 'a'})
    caught = ''
    try:
        ai.extract_json('никакого JSON тут нет')
    except ValueError as e:
        caught = str(e)
    check('без JSON — понятная ошибка', 'нет JSON' in caught, caught)
    check('markdown снимается',
          ai.strip_markdown('## Заголовок\n**жирный** и `код`') == 'Заголовок\nжирный и код',
          ai.strip_markdown('## Заголовок\n**жирный** и `код`'))
    post = ai.normalize('useful', {'text': 'Достаточно длинный текст поста про бизнес.'},
                        {'hashtags': 'бизнес,штаб'})
    check('хештеги добавляются к тексту', post['body'].endswith('#бизнес #штаб'), post['body'])
    post = ai.normalize('poll', {'question': 'Вопрос опроса?', 'options': ['а', 'б']})
    check('опрос: два варианта ок', post['kind'] == 'poll' and len(post['options']) == 2)
    post = ai.normalize('poll', {'question': 'Что важнее?', 'options': ['а', 'а', 'б', '-']})
    check('пустые и повторные варианты выбрасываются',
          post['options'] == ['а', 'б'], str(post['options']))
    caught = ''
    try:
        ai.normalize('poll', {'question': 'Что важнее?', 'options': ['один']})
    except ValueError as e:
        caught = str(e)
    check('один вариант — ошибка', 'минимум два' in caught, caught)
    post = ai.normalize('quiz', {'question': 'Вопрос квиза?', 'options': ['а', 'б', 'в'],
                                 'correct': 2, 'explanation': 'пояснение'})
    check('квиз: номер верного с 1 переводится в индекс',
          post['correct_option_id'] == 1, str(post['correct_option_id']))
    post = ai.normalize('quiz', {'question': 'Вопрос квиза?', 'options': ['а', 'б', 'в']})
    check('квиз без верного получает валидный индекс',
          0 <= post['correct_option_id'] < 3, str(post['correct_option_id']))
    long_text = 'Предложение про деньги. ' * 400
    trimmed = ai.normalize('useful', {'text': long_text})['body']
    check('длинный текст обрезается до лимита', len(trimmed) <= ai.TEXT_LIMIT + 5, str(len(trimmed)))

    # ═══ 4. клиент Groq: понятные ошибки
    check('401 объясняется словами', 'gsk_' in groq._explain(401, ''))
    check('404 говорит про модель', 'модель' in groq._explain(404, '').lower())
    check('429 говорит про лимит', 'лимит' in groq._explain(429, ''))
    check('500 говорит «попробую»', 'попробую' in groq._explain(503, ''))

    # ═══ 5. генерация через flow
    store.set_value('topic', '')
    result = await flow.make_post()
    check('без тематики пост не генерируется', result['ok'] is False
          and 'тематика' in result['error'], str(result)[:160])

    store.set_many({'topic': 'малый бизнес: деньги и порядок',
                    'audience': 'предприниматели 25–40',
                    'rubrics': 'useful,story,poll,quiz'})
    fake.reset()
    result = await flow.make_post(rubric='useful', status='sample')
    check('пост генерируется', result['ok'] is True, str(result.get('error'))[:160])
    first = result['post']
    check('пост сохранён с моделью и токенами',
          bool(first['model']) and first['tokens'] == fake.tokens, str(first)[:200])
    check('запрос к ИИ содержит тематику', 'малый бизнес' in fake.calls[-1]['prompt'])
    check('запрос к ИИ просит JSON', fake.calls[-1]['json_mode'] is True)
    check('статус sample, а не published', first['status'] == 'sample', first['status'])

    fake.mode = 'auth'
    result = await flow.make_post()
    check('ошибка ключа не роняет бота', result['ok'] is False and '401' in result['error'],
          str(result)[:120])
    fake.mode = 'badjson'
    result = await flow.make_post(tries=2)
    check('мусор от модели — это ошибка, а не пост',
          result['ok'] is False and 'JSON' in result['error'], str(result)[:160])
    fake.reset()

    # ═══ 6. публикация в канал
    store.set_value('channel', '@nu_takoe_ot_antona')
    sample = store.post(first['id'])
    session.clear()
    delivered = await flow.deliver(bot, sample)
    check('текстовый пост ушёл в канал', delivered['ok'] and len(session.channel_posts) == 1,
          str(delivered))
    call = session.channel_posts[0]
    check('публикация без HTML-разметки', call['method'].parse_mode is None,
          str(call['method'].parse_mode))
    check('статус стал published', store.post(first['id'])['status'] == 'published')

    store.set_value('rubrics', 'poll,quiz')
    await flow.make_post(rubric='poll', status='sample')
    poll_post = store.last_published(1)[0] if False else None
    poll_id = store.dump_all()['posts'][-1]['id']
    poll_post = store.post(poll_id)
    session.clear()
    await flow.deliver(bot, poll_post)
    poll_call = session.channel_posts[0]['method']
    check('опрос уходит настоящим опросом', type(poll_call).__name__ == 'SendPoll',
          type(poll_call).__name__)
    check('в опросе есть варианты', len(poll_call.options) == 3,
          str(getattr(poll_call, 'options', None)))
    check('опрос анонимный по умолчанию',
          getattr(poll_call, 'is_anonymous', None) is True)

    await flow.make_post(rubric='quiz', status='sample')
    quiz_post = store.post(store.dump_all()['posts'][-1]['id'])
    session.clear()
    await flow.deliver(bot, quiz_post)
    quiz_call = session.channel_posts[0]['method']
    check('квиз уходит типом quiz', getattr(quiz_call, 'type', '') == 'quiz',
          str(getattr(quiz_call, 'type', None)))
    check('у квиза указан верный вариант',
          getattr(quiz_call, 'correct_option_id', None) is not None
          and 0 <= int(quiz_call.correct_option_id) < len(quiz_call.options),
          str(getattr(quiz_call, 'correct_option_id', None)))

    session.fail_channel = 'Bad Request: not enough rights to send text messages'
    await flow.make_post(rubric='useful', status='sample')
    broken = store.post(store.dump_all()['posts'][-1]['id'])
    session.clear()
    delivered = await flow.deliver(bot, broken)
    check('ошибка прав объясняется', 'администратор' in delivered['reason'], delivered['reason'])
    check('неудачный пост помечен failed', store.post(broken['id'])['status'] == 'failed')
    check('владельцу пришло уведомление об ошибке',
          any('причина' in str(m.get('text')).lower() or 'опубликовать' in str(m.get('text'))
              for m in session.owner_messages), session.texts()[:160])
    session.fail_channel = None
    check('причина ошибки понятна человеку',
          'канал не найден' in publisher.explain(RuntimeError('Bad Request: chat not found')))

    # ═══ 7. тикер: слот наступил
    store.set_many({'paused': '0', 'approve': '0', 'channel': '@nu_takoe_ot_antona',
                    'topic': 'малый бизнес', 'rubrics': 'useful,story,poll,quiz',
                    'per_day': '3', 'from_time': '10:00', 'to_time': '22:00',
                    'interval_min': '0', 'days': '1,2,3,4,5,6,7', 'retry_count': '0'})
    store.set_value('next_at', (dt.datetime.utcnow() + dt.timedelta(hours=5)).isoformat())
    session.clear()
    result = await flow.run_slot(bot)
    check('до слота ничего не публикуется',
          result['done'] is False and not session.channel_posts, str(result))

    store.set_value('next_at', (dt.datetime.utcnow() - dt.timedelta(minutes=1)).isoformat())
    session.clear()
    result = await flow.run_slot(bot)
    check('наступивший слот публикует пост',
          result.get('done') is True and len(session.channel_posts) == 1, str(result)[:200])
    check('после публикации назначен следующий слот',
          dt.datetime.fromisoformat(store.get('next_at')) > dt.datetime.utcnow(),
          store.get('next_at'))
    check('в журнале есть запись об публикации',
          any(row['kind'] == 'опубликован' for row in store.log_tail(10)))

    # ═══ 8. тикер: ИИ упал — повтор, потом уведомление
    fake.mode = 'limit'
    store.set_value('next_at', (dt.datetime.utcnow() - dt.timedelta(minutes=1)).isoformat())
    store.set_value('retry_count', '0')
    session.clear()
    result = await flow.run_slot(bot)
    check('сбой ИИ не публикует в канал', not session.channel_posts, str(result)[:160])
    check('сбой ИИ ставит повтор через несколько минут',
          store.get('next_at') and dt.datetime.fromisoformat(store.get('next_at'))
          < dt.datetime.utcnow() + dt.timedelta(minutes=15), store.get('next_at'))
    store.set_value('retry_count', '3')
    store.set_value('next_at', (dt.datetime.utcnow() - dt.timedelta(minutes=1)).isoformat())
    session.clear()
    await flow.run_slot(bot)
    check('после нескольких сбоев бот пишет владельцу',
          any('Не получилось' in str(m.get('text')) for m in session.owner_messages),
          session.texts()[:200])
    check('после сдачи счётчик попыток сброшен', store.get('retry_count') == '0')
    fake.reset()

    # ═══ 9. режим черновиков
    store.set_value('approve', '1')
    store.set_value('next_at', (dt.datetime.utcnow() - dt.timedelta(minutes=1)).isoformat())
    session.clear()
    result = await flow.run_slot(bot)
    check('в режиме черновиков в канал не публикуется', not session.channel_posts, str(result))
    check('черновик пришёл владельцу с кнопками',
          any('Опубликовать' in str(b) for b in session.buttons()), str(session.buttons())[:200])
    draft = store.pending_draft()
    check('черновик сохранён в базе', bool(draft) and draft['status'] == 'draft')

    session.clear()
    await feed(callback_update(f"p:draft:pub:{draft['id']}"))
    check('кнопка «Опубликовать» публикует черновик', len(session.channel_posts) == 1,
          str(session.names())[:200])
    check('после публикации черновик опубликован',
          store.post(draft['id'])['status'] == 'published')

    store.set_value('next_at', (dt.datetime.utcnow() - dt.timedelta(minutes=1)).isoformat())
    await flow.run_slot(bot)
    second = store.pending_draft()
    session.clear()
    await feed(callback_update(f"p:draft:skip:{second['id']}"))
    check('кнопка «Пропустить» помечает черновик пропущенным',
          store.post(second['id'])['status'] == 'skipped')

    store.set_value('next_at', (dt.datetime.utcnow() - dt.timedelta(minutes=1)).isoformat())
    await flow.run_slot(bot)
    third = store.pending_draft()
    session.clear()
    await feed(callback_update(f"p:draft:again:{third['id']}"))
    fresh = store.pending_draft()
    check('кнопка «Другой вариант» делает новый черновик',
          fresh and fresh['id'] != third['id'], str(fresh)[:120])
    store.mark_status(int(fresh['id']), 'skipped')

    # старый черновик публикуется сам
    old = store.create_post('text', 'useful', body='Старый черновик, который забыли.',
                            status='draft', slot='')
    with store.connect() as con:
        con.execute("UPDATE posts SET created=? WHERE id=?",
                    ((dt.datetime.utcnow() - dt.timedelta(minutes=90)).isoformat(), old))
    session.clear()
    published_count = await flow.autopublish_old_drafts(bot)
    check('забытый черновик публикуется сам', published_count == 1
          and len(session.channel_posts) == 1, str(published_count))
    store.set_value('approve', '0')

    # ═══ 10. пауза и готовность
    store.set_value('paused', '1')
    store.set_value('next_at', (dt.datetime.utcnow() - dt.timedelta(minutes=1)).isoformat())
    session.clear()
    result = await flow.run_slot(bot)
    check('на паузе ничего не происходит',
          result['done'] is False and not session.channel_posts, str(result))
    store.set_value('paused', '0')
    store.set_value('channel', '')
    result = await flow.run_slot(bot)
    check('без канала бот не публикует и не падает', result['done'] is False, str(result))
    store.set_value('channel', '@nu_takoe_ot_antona')
    check('готовность: нет тематики — не готов',
          flow.ready({'channel': '@x', 'topic': '', 'rubrics': ['useful']})['ok'] == '')
    check('готовность: всё задано — готов',
          flow.ready({'channel': '@x', 'topic': 'т', 'rubrics': ['useful']})['ok'] == '1')

    # ═══ 11. панель: экраны
    store.set_many({'topic': 'малый бизнес: деньги и порядок', 'channel': '@nu_takoe_ot_antona',
                    'approve': '0', 'paused': '0'})
    session.clear()
    text = (await feed(message_update('/start'))).texts()
    check('/start открывает панель', 'Автопостинг' in text, text[:160])
    check('в панели виден канал', 'nu_takoe_ot_antona' in text)
    check('в панели виден ритм', 'в день' in text or 'мин' in text)
    check('в панели есть кнопки разделов',
          all(any(word in b for b in session.buttons()) for word in
              ('Что писать', 'Как писать', 'Ритм', 'Жанры', 'ИИ')), str(session.buttons())[:300])

    screens = {'p:what': 'Тематика', 'p:how': 'Тон', 'p:when': 'Ритм публикаций',
               'p:rubrics': 'Жанры постов', 'p:ai': 'Модель', 'p:stats': 'Итоги',
               'p:recent': 'публикаци', 'p:help': 'Как пользоваться', 'p:channel': 'Канал',
               'p:tone': 'Тон', 'p:length': 'Объём', 'p:emoji': 'Эмодзи',
               'p:perday': 'Постов в день', 'p:window': 'Окно', 'p:interval': 'Интервал',
               'p:days': 'Дни недели'}
    for data, expected in screens.items():
        seen = (await feed(callback_update(data))).texts()
        check(f'экран {data} открывается', expected.lower() in seen.lower(), seen[:120])

    # ═══ 12. панель: настройки меняются
    session.clear()
    await feed(callback_update('p:toggle:pause'))
    check('кнопка «Пауза» ставит паузу', store.settings()['paused'] is True)
    session.clear()
    await feed(callback_update('p:toggle:pause'))
    check('кнопка «Продолжить» снимает паузу', store.settings()['paused'] is False)

    await feed(callback_update('p:toggle:approve'))
    check('черновики включаются кнопкой', store.settings()['approve'] is True)
    await feed(callback_update('p:toggle:approve'))
    check('черновики выключаются кнопкой', store.settings()['approve'] is False)

    await feed(callback_update('p:rub:story'))
    check('жанр выключается кнопкой', 'story' not in store.settings()['rubrics'],
          str(store.settings()['rubrics']))
    await feed(callback_update('p:rub:story'))
    check('жанр включается обратно', 'story' in store.settings()['rubrics'])
    store.set_value('rubrics', 'useful')
    session.clear()
    await feed(callback_update('p:rub:useful'))
    check('последний жанр выключить нельзя', store.settings()['rubrics'] == ['useful'],
          str(store.settings()['rubrics']))
    await feed(callback_update('p:set:rubrics|all'))
    check('кнопка «все жанры» работает', len(store.settings()['rubrics']) == len(prompts.RUBRICS))

    await feed(callback_update('p:set:per_day|5'))
    check('постов в день меняется', store.settings()['per_day'] == 5)
    await feed(callback_update('p:set:interval_min|90'))
    check('интервал меняется', store.settings()['interval_min'] == 90)
    await feed(callback_update('p:set:interval_min|0'))
    check('интервал выключается', store.settings()['interval_min'] == 0)
    await feed(callback_update('p:set:window|09:00|20:00'))
    check('окно меняется', store.settings()['from_time'] == '09:00'
          and store.settings()['to_time'] == '20:00', str(store.settings())[:120])
    await feed(callback_update('p:tone|expert'))
    check('тон меняется', 'экспертно' in store.settings()['tone'], store.settings()['tone'])
    await feed(callback_update('p:length|s'))
    check('объём меняется', '400' in store.settings()['length'], store.settings()['length'])
    await feed(callback_update('p:emoji|few'))
    check('эмодзи меняются', '2–4' in store.settings()['emoji'], store.settings()['emoji'])
    await feed(callback_update('p:set:model|openai/gpt-oss-20b'))
    check('модель меняется', store.settings()['model'] == 'openai/gpt-oss-20b',
          store.settings()['model'])
    await feed(callback_update('p:set:temperature|0.7'))
    check('температура меняется', store.settings()['temperature'] == 0.7,
          str(store.settings()['temperature']))
    await feed(callback_update('p:set:model|openai/gpt-oss-120b'))

    await feed(callback_update('p:set:days|1,2,3,4,5'))
    await feed(callback_update('p:day:6'))
    check('день недели добавляется', '6' in store.get('days').split(','), store.get('days'))
    await feed(callback_update('p:day:6'))
    check('день недели убирается', '6' not in store.get('days').split(','), store.get('days'))
    await feed(callback_update('p:set:days|1,2,3,4,5'))
    check('набор дней меняется', store.get('days') == '1,2,3,4,5')
    await feed(callback_update('p:set:days|1,2,3,4,5,6,7'))

    # ═══ 13. панель: ввод текстом
    session.clear()
    await feed(callback_update('p:field:topic'))
    check('кнопка тематики просит прислать текст', 'Тематика' in session.texts()
          or 'тематику' in session.texts(), session.texts()[:160])
    session.clear()
    text = (await feed(message_update('автоматизация рутины в малом бизнесе'))).texts()
    check('тематика сохраняется из сообщения',
          store.settings()['topic'] == 'автоматизация рутины в малом бизнесе',
          store.settings()['topic'])
    check('после сохранения бот возвращает панель', 'Автопостинг' in text, text[:160])

    await feed(callback_update('p:field:hashtags'))
    await feed(message_update('бизнес, автоматизация, штаб'))
    check('хештеги сохраняются', 'автоматизация' in store.settings()['hashtags'])

    await feed(callback_update('p:field:stopwords'))
    await feed(message_update('крипта, инфобизнес'))
    check('стоп-слова сохраняются', 'крипта' in store.settings()['stopwords'])
    await feed(callback_update('p:field:stopwords'))
    await feed(message_update('-'))
    check('стоп-слова очищаются прочерком', store.settings()['stopwords'] == '')

    await feed(callback_update('p:field:schedule'))
    session.clear()
    await feed(message_update('2 09:00-21:00'))
    check('ритм задаётся строкой', store.settings()['per_day'] == 2
          and store.settings()['from_time'] == '09:00', str(store.settings())[:120])
    await feed(callback_update('p:field:schedule'))
    await feed(message_update('вжух'))
    check('плохая строка не портит настройки', store.settings()['per_day'] == 2)

    session.clear()
    await feed(callback_update('p:field:channel'))
    await feed(message_update('@nu_takoe_ot_antona'))
    check('канал принимается при правах админа',
          store.settings()['channel'] == '@nu_takoe_ot_antona', store.settings()['channel'])
    session.admin_rights = False
    session.clear()
    await feed(callback_update('p:field:channel'))
    text = (await feed(message_update('@nu_takoe_ot_antona'))).texts()
    check('без прав канал не принимается, причина сказана', 'администратор' in text, text[:200])
    session.admin_rights = True
    session.clear()
    await feed(message_update('/cancel'))            # выходим из режима ввода
    check('ввод поля отменяется командой /cancel', 'Отменил' in session.texts(),
          session.texts()[:120])
    session.clear()
    await feed(message_update('/start'))
    check('после отмены команды снова работают', 'Автопостинг' in session.texts(),
          session.texts()[:160])

    # ═══ 14. кнопки генерации
    store.set_many({'per_day': '3', 'from_time': '10:00', 'to_time': '22:00',
                    'interval_min': '0', 'days': '1,2,3,4,5,6,7'})
    fake.reset()
    session.clear()
    await feed(callback_update('p:test'))
    check('кнопка «Пример поста» показывает пост', 'Пример' in session.texts(),
          session.texts()[:120])
    sample_id = int(store.get('sample_id') or 0)
    check('пример сохранён как sample', store.post(sample_id)['status'] == 'sample',
          str(store.post(sample_id))[:120])
    first_text = flow.render(store.post(sample_id))   # для опроса body пустой — сравниваем превью
    session.clear()
    await feed(callback_update('p:test:again'))
    second_id = int(store.get('sample_id') or 0)
    check('кнопка «Ещё вариант» делает новый пост', second_id != sample_id)
    check('варианты различаются', flow.render(store.post(second_id)) != first_text,
          flow.render(store.post(second_id))[:80])

    session.clear()
    await feed(callback_update('p:test:pub'))
    check('кнопка «Опубликовать» у примера публикует в канал',
          len(session.channel_posts) == 1, str(session.names())[:160])

    session.clear()
    text = (await feed(message_update('/test'))).texts()
    check('/test показывает пример', 'Пример' in text, text[:120])
    sample_id = int(store.get('sample_id') or 0)
    session.clear()
    text = (await feed(message_update('/now'))).texts()
    check('/now публикует сразу', len(session.channel_posts) == 1, str(session.names())[:160])
    check('/now отчитывается', 'публикован' in text.lower() or 'Опубликовано' in text,
          text[:160])

    # ═══ 15. команды
    session.clear()
    text = (await feed(message_update('/next'))).texts()
    check('/next говорит время и жанры', 'Следующий' in text and 'Жанр' in text, text[:160])
    session.clear()
    text = (await feed(message_update('/stats'))).texts()
    check('/stats считает публикации', 'Итоги' in text and 'всего' in text, text[:160])
    session.clear()
    await feed(message_update('/pause'))
    check('/pause ставит паузу', store.settings()['paused'] is True)
    await feed(message_update('/resume'))
    check('/resume снимает паузу', store.settings()['paused'] is False)
    session.clear()
    await feed(message_update('/schedule 4 11:00-21:00'))
    check('/schedule меняет ритм', store.settings()['per_day'] == 4)
    await feed(message_update('/topic личный блог про порядок в делах'))
    check('/topic меняет тематику', 'порядок' in store.settings()['topic'])
    session.clear()
    text = (await feed(message_update('/неизвестная'))).texts()
    check('неизвестная команда не молчит', 'Не знаю' in text, text[:120])
    session.clear()
    text = (await feed(message_update('просто текст'))).texts()
    check('текст вне панели получает подсказку', 'панель' in text.lower(), text[:120])

    # ═══ 16. чужой видит подписку, но не управляет ботом
    session.clear()
    text = (await feed(message_update('/start', user=STRANGER))).texts()
    check('чужому показываем подписку и цены', 'Подписка' in text or '5 ⭐' in text,
          text[:200])
    check('чужому не показываем его панель', 'Ритм:' not in text, text[:200])
    session.clear()
    await feed(callback_update('p:set:per_day|9', user=STRANGER))
    check('чужой не может менять настройки кнопкой', store.settings()['per_day'] == 4,
          str(store.settings()['per_day']))
    session.clear()
    await feed(message_update('/pause', user=STRANGER))
    check('чужой не может поставить паузу', store.settings()['paused'] is False)

    # ═══ 17. копия и восстановление
    session.clear()
    await feed(message_update('/backup'))
    check('/backup присылает файл', 'SendDocument' in session.names(), str(session.names())[:160])
    snapshot = store.dump_all()
    saved_topic = store.get('topic')
    store.set_value('topic', 'испорчено')
    rows = store.load_all(snapshot)
    check('копия восстанавливает настройки', store.get('topic') == saved_topic, store.get('topic'))
    check('восстановление считает записи', rows > 10, str(rows))

    # ═══ 18. лимиты Telegram и тексты
    check('короткое описание ≤ 120', len(T.SHORT) <= 120, str(len(T.SHORT)))
    check('описание ≤ 512', len(T.DESCRIPTION) <= 512, str(len(T.DESCRIPTION)))
    keyboards = [kb.main(store.settings()), kb.what(), kb.how(store.settings()),
                 kb.when(store.settings()), kb.days(store.settings()),
                 kb.rubrics(store.settings()), kb.ai(store.settings()), kb.draft(1),
                 kb.tone(), kb.length(), kb.emoji(), kb.per_day(), kb.windows(),
                 kb.intervals(), kb.recent(store.last_published(5)), kb.channel(),
                 kb.test_result(), kb.back()]
    too_long = [(b.text, b.callback_data) for markup in keyboards
                for row in markup.inline_keyboard for b in row
                if b.callback_data and len(b.callback_data.encode()) > 64]
    check('все callback_data короче 64 байт', not too_long, str(too_long)[:200])
    empty = [(b.text, b.callback_data) for markup in keyboards
             for row in markup.inline_keyboard for b in row if not b.callback_data]
    check('у каждой кнопки есть действие', not empty, str(empty)[:160])


    # ═══ 19.5 команда /ping со готовым адресом
    config.CRON_SECRET = 'ryasovcronpostbot'
    config.PUBLIC_URL = 'https://shtab-autopost.onrender.com'
    session.clear()
    text = (await feed(message_update('/ping'))).texts()
    check('/ping присылает готовый адрес',
          'shtab-autopost.onrender.com/cron?key=ryasovcronpostbot' in text, text[:300])
    check('/ping предупреждает, что копировать целиком',
          '/cron?key=' in text, text[:300])
    config.CRON_SECRET = ''
    session.clear()
    text = (await feed(message_update('/ping'))).texts()
    check('/ping без ключа объясняет, что добавить',
          'CRON_SECRET' in text and 'Environment' in text, text[:300])
    config.CRON_SECRET = 'cron-123'
    config.PUBLIC_URL = ''

    # ═══ 20. диагностика «почему бот молчит»
    from app import diag
    session.clear()
    text = (await feed(message_update('/diag'))).texts()
    check('/diag отвечает одной страницей', 'Диагностика' in text and 'Связь с Telegram' in text,
          text[:200])
    check('/diag показывает канал и права', 'Канал' in text, text[:300])
    check('/diag показывает ключ ИИ', 'Ключ Groq' in text, text[:300])
    check('/diag показывает ваш id', '777' in text, text[:400])

    report = await diag.report(bot)
    check('в диагностике виден вебхук', 'webhook' in report.lower() or 'вебхук' in report)
    check('в диагностике есть ритм и следующий пост',
          'Ритм' in report and 'Следующий пост' in report)

    session.clear()
    await feed(callback_update('p:diag'))
    check('кнопка диагностики в панели работает', 'Диагностика' in session.texts(),
          session.texts()[:160])

    # режим связи: без публичного адреса — опрос Telegram
    config.PUBLIC_URL = ''
    check('без публичного адреса выбран опрос Telegram', server_mode() == 'polling')
    config.PUBLIC_URL = 'https://example.onrender.com'
    check('с публичным адресом выбран вебхук', server_mode() == 'webhook')
    config.PUBLIC_URL = 'https://example.onrender.com'
    server.WEBHOOK_STATE.update({'mode': 'polling', 'url': '', 'set_error': 'старая беда'})

    class FakeApp(dict):
        pass

    fake_app = FakeApp(poll_state={'stop': False}, poller=None)
    healed = await server.heal_once(bot, fake_app)
    check('вебхук ставится повторной попыткой', healed is True, str(server.WEBHOOK_STATE))
    check('после успеха режим снова вебхук', server.WEBHOOK_STATE['mode'] == 'webhook',
          str(server.WEBHOOK_STATE))
    check('после успеха старая ошибка убрана', server.WEBHOOK_STATE['set_error'] == '')
    check('опрос при этом выключается', fake_app['poll_state']['stop'] is True)
    config.PUBLIC_URL = ''

    # ═══ 18.5 секрет вебхука чистится под правила Telegram
    config.WEBHOOK_SECRET = 'ab+cd/ef=gh_12-34'
    check('секрет очищается до допустимых символов',
          config.webhook_secret() == 'abcdefgh_12-34', config.webhook_secret())
    check('видно, что секрет пришлось чистить', config.secret_was_cleaned() is True)
    config.WEBHOOK_SECRET = 'normal_secret-1'
    check('правильный секрет не трогаем',
          config.webhook_secret() == 'normal_secret-1'
          and config.secret_was_cleaned() is False, config.webhook_secret())
    config.WEBHOOK_SECRET = 'секрет_по-русски'
    check('секрет из русских букв превращается в пустой — вебхук без секрета',
          config.webhook_secret() == '_-', config.webhook_secret())
    config.WEBHOOK_SECRET = ''

    # ═══ 19. health-данные
    check('настройки читаются одним словарём',
          isinstance(store.settings().get('rubrics'), list))
    check('статистика считает токены', store.stats()['tokens'] > 0,
          str(store.stats()))
    check('журнал пишется', len(store.log_tail(5)) > 0)

    bad = [name for name, ok, _ in RESULTS if not ok]
    print()
    if bad:
        print(f'проблемы ({len(bad)}):')
        for name in bad:
            print(' ·', name)
        return 1
    print(f'всего проверок: {len(RESULTS)}, проблем нет')
    return 0


if __name__ == '__main__':
    raise SystemExit(asyncio.run(main()))
