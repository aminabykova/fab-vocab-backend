"""Telegram conversations, quick practice and the personalised daily delivery."""
import html
import json
import logging
import random
import uuid
from datetime import datetime
from zoneinfo import ZoneInfo

import ai
import db
import security
import telegram_api as tg

logger = logging.getLogger()
HEARTS = {'white': '🤍', 'gray': '🩶', 'black': '🖤', 'red': '❤️', 'yellow': '💛', 'green': '💚', 'blue': '💙', 'pink': '🩷'}
PARTS = ('noun', 'verb', 'adjective', 'adverb', 'idiom', 'expression')
WORD_COLUMNS = (
    'id, user_id, word, word_key, pos, color, definition, translation, example, status, streak, '
    'times_practiced, correct_count, is_draft, date_added, last_practiced, mastered_date'
)
COLORS = tuple(HEARTS)
HELP = '''<b>FabVocab commands</b>
Send any word to save it as a draft.
/define WORD — generate a definition and optionally save the word
/draft — open one random draft
/complete — complete one random draft
/find QUERY — search your dictionary
/example WORD — generate an example with a same-color word
/today — get today's personalised word
/practice — start a five-question adaptive quiz
/progress — see your vocabulary statistics
/daily — turn the noon word delivery on or off
/link CODE — connect this chat to your web account
/cancel — stop the current action
/help — show this list'''


def ok():
    from index import response
    return response(200, {'ok': True})


def esc(value):
    return html.escape(str(value or ''))


def payload_of(row):
    try:
        return json.loads(row.state_payload) if row and row.state_payload else {}
    except (TypeError, json.JSONDecodeError):
        return {}


def set_state(telegram_id, state='', payload=None):
    db.execute(
        'UPDATE telegram_users SET state = $state, state_payload = $payload WHERE telegram_id = $id;',
        {'state': (state, 'str'), 'payload': (json.dumps(payload or {}, ensure_ascii=False), 'str'), 'id': (telegram_id, 'int64')},
    )


def ensure_user(message):
    sender = message.get('from') or {}
    telegram_id = sender.get('id')
    chat_id = (message.get('chat') or {}).get('id')
    if not telegram_id or chat_id is None:
        return None
    row = db.one('SELECT * FROM telegram_users WHERE telegram_id = $id;', {'id': (telegram_id, 'int64')})
    if row:
        if row.chat_id != chat_id or row.username != sender.get('username'):
            db.execute(
                'UPDATE telegram_users SET chat_id = $chat_id, username = $username WHERE telegram_id = $id;',
                {'chat_id': (chat_id, 'int64'), 'username': (sender.get('username'), 'str?'), 'id': (telegram_id, 'int64')},
            )
        return row
    user_id = str(uuid.uuid4())
    db.execute(
        "UPSERT INTO users (id, email, password_hash, password_salt, daily_enabled, timezone, created_at) "
        "VALUES ($id, NULL, NULL, NULL, true, 'Europe/Moscow', $created_at);",
        {'id': (user_id, 'str'), 'created_at': (db.now(), 'ts')},
    )
    db.execute(
        "UPSERT INTO telegram_users (telegram_id, chat_id, user_id, username, state, state_payload) "
        "VALUES ($telegram_id, $chat_id, $user_id, $username, '', '{}');",
        {
            'telegram_id': (telegram_id, 'int64'), 'chat_id': (chat_id, 'int64'), 'user_id': (user_id, 'str'),
            'username': (sender.get('username'), 'str?'),
        },
    )
    return db.one('SELECT * FROM telegram_users WHERE telegram_id = $id;', {'id': (telegram_id, 'int64')})


def color_keyboard(prefix='color'):
    return [[{'text': HEARTS[color], 'callback_data': f'{prefix}:{color}'} for color in COLORS[:4]], [{'text': HEARTS[color], 'callback_data': f'{prefix}:{color}'} for color in COLORS[4:]]]


def card(word, include_example=True):
    text = f"{HEARTS.get(word.color, '')} <b>{esc(word.word)}</b> <i>({esc(word.pos)})</i>\n{esc(word.definition)}"
    if word.translation:
        text += f'\n{esc(word.translation)}'
    if include_example and word.example:
        text += f'\n\n<i>{esc(word.example)}</i>'
    return text


def create_draft(user_id, text):
    from index import save_word
    return save_word(user_id, {'word': text.strip(), 'isDraft': True})


def complete_word(user_id, word_id, color, state_payload):
    from index import save_word
    word = save_word(user_id, {
        'pos': state_payload['pos'], 'definition': state_payload['definition'], 'color': color, 'isDraft': False,
    }, word_id)
    db.log_event(user_id, 'telegram', 'draft_completed', metadata=json.dumps({'wordId': word_id}))
    return word


def choose_draft(user_id):
    drafts = db.rows(
        f'SELECT {WORD_COLUMNS} FROM words WHERE user_id = $user_id AND is_draft = true;',
        {'user_id': (user_id, 'str')},
    )
    return random.choice(drafts) if drafts else None


def start_completion(row, word=None):
    word = word or choose_draft(row.user_id)
    if not word:
        tg.send(row.chat_id, 'No drafts waiting. Send me a new word first.')
        return
    set_state(row.telegram_id, 'complete_pos', {'wordId': word[0]})
    keyboard = [[{'text': pos, 'callback_data': f'pos:{pos}'} for pos in PARTS[i:i + 2]] for i in range(0, len(PARTS), 2)]
    tg.send(row.chat_id, f'Complete <b>{esc(word.word)}</b>.\nChoose its part of speech:', keyboard)


def define(row, text, draft_id=None):
    word = text.strip()
    if not word:
        tg.send(row.chat_id, 'Usage: /define serendipity')
        return
    tg.send(row.chat_id, 'Looking for a concise definition…')
    result = ai.generate_definition(word)
    set_state(row.telegram_id, 'define_save', {'word': word, 'wordId': draft_id, **result})
    tg.send(
        row.chat_id,
        f'<b>{esc(word)}</b> <i>({esc(result["pos"])})</i>\n{esc(result["definition"])}\n\nSave it with a color:',
        color_keyboard('define'),
    )
    db.log_event(row.user_id, 'telegram', 'ai_definition_generated')


def find_word(row, query):
    query = query.strip().casefold()
    if not query:
        tg.send(row.chat_id, 'Usage: /find serendipity')
        return
    words = db.rows(f'SELECT {WORD_COLUMNS} FROM words WHERE user_id = $user_id;', {'user_id': (row.user_id, 'str')})
    matches = [word for word in words if query in (word.word_key or '').casefold()]
    if not matches:
        tg.send(row.chat_id, 'Nothing found in your dictionary.')
    elif len(matches) == 1:
        tg.send(row.chat_id, card(matches[0]))
    else:
        tg.send(row.chat_id, 'Matching words:\n' + '\n'.join(f'• {esc(word.word)}' for word in matches[:20]))


def make_example(row, word_id):
    from index import generate_example
    result = generate_example(row.user_id, {'wordId': word_id})
    set_state(row.telegram_id, 'example_preview', {'wordId': word_id, 'example': result['example']})
    tg.send(
        row.chat_id,
        f'<i>{esc(result["example"])}</i>\n\nUses <b>{esc(result["partner"]["word"])}</b> too. Save this example?',
        [[{'text': 'Save', 'callback_data': 'example:save'}, {'text': 'Regenerate', 'callback_data': 'example:regenerate'}]],
    )
    db.log_event(row.user_id, 'telegram', 'ai_example_generated', metadata=json.dumps({'wordId': word_id}))


def example_command(row, text):
    name = text.strip().casefold()
    if not name:
        tg.send(row.chat_id, 'Usage: /example serendipity')
        return
    word = db.one(f'SELECT {WORD_COLUMNS} FROM words WHERE user_id = $user_id AND word_key = $word_key AND is_draft = false;', {'user_id': (row.user_id, 'str'), 'word_key': (name, 'str')})
    if not word:
        tg.send(row.chat_id, 'Add this word to your dictionary first.')
        return
    make_example(row, word[0])


def candidates(user_id):
    return db.rows(f'SELECT {WORD_COLUMNS} FROM words WHERE user_id = $user_id AND is_draft = false;', {'user_id': (user_id, 'str')})


def todays_word(user_id):
    words = candidates(user_id)
    if not words:
        return None
    def priority(word):
        last = db.to_iso(word.last_practiced)
        age_days = 0
        if last:
            age_days = (datetime.now(ZoneInfo('UTC')) - datetime.fromisoformat(last.replace('Z', '+00:00'))).days
        if word.status == 'mastered':
            rank = 0 if age_days >= 30 else 3
        else:
            rank = 1 if word.status == 'learning' else 2
        return (rank, word.streak or 0, last or '')
    pool = sorted(words, key=priority)
    # Choose among the highest-priority third, retaining some variety.
    return random.choice(pool[:max(1, (len(pool) + 2) // 3)])


def today(row):
    word = todays_word(row.user_id)
    if not word:
        if row.chat_id:
            tg.send(row.chat_id, 'Your dictionary has no complete words yet.')
        return False
    generated = None
    if not word.example:
        partners = db.rows(
            'SELECT word, pos FROM words WHERE user_id = $user_id AND color = $color AND id != $id AND is_draft = false;',
            {'user_id': (row.user_id, 'str'), 'color': (word.color, 'str'), 'id': (word[0], 'str')},
        )
        partner = random.choice(partners) if partners else None
        if partner:
            try:
                generated = ai.generate_example(word.word, word.pos, partner.word, partner.pos)
                db.log_event(row.user_id, 'telegram', 'ai_example_generated')
            except Exception:
                logger.exception('Daily example generation failed')
    tg.send(row.chat_id, '<b>Today’s word</b>\n\n' + card(word) + (f'\n\n<i>{esc(generated)}</i>' if generated else ''))
    return True


def start_practice(row, question=1):
    words = candidates(row.user_id)
    if len(words) < 4:
        tg.send(row.chat_id, 'You need at least four complete words to practise in Telegram.')
        return
    weighted = []
    for word in words:
        weight = 3 if word.status != 'mastered' else 1
        weighted.extend([word] * weight)
    target = random.choice(weighted)
    distractors = random.sample([word for word in words if word[0] != target[0]], 3)
    options = distractors + [target]
    random.shuffle(options)
    set_state(row.telegram_id, 'practice', {'targetId': target[0], 'options': [word[0] for word in options], 'question': question})
    keyboard = [[{'text': option.definition[:60], 'callback_data': f'answer:{index}'}] for index, option in enumerate(options)]
    tg.send(row.chat_id, f'<b>Question {question}/5</b>\nWhat does <b>{esc(target.word)}</b> mean?', keyboard)


def progress(row):
    words = db.rows('SELECT status, is_draft, correct_count, times_practiced FROM words WHERE user_id = $user_id;', {'user_id': (row.user_id, 'str')})
    complete = [word for word in words if not word.is_draft]
    drafts = len(words) - len(complete)
    mastered = sum(word.status == 'mastered' for word in complete)
    answers = sum(word.times_practiced or 0 for word in complete)
    correct = sum(word.correct_count or 0 for word in complete)
    accuracy = round(correct / answers * 100) if answers else 0
    tg.send(row.chat_id, f'<b>Your FabVocab</b>\nComplete words: {len(complete)}\nDrafts: {drafts}\nMastered: {mastered}\nPractice answers: {answers}\nAccuracy: {accuracy}%')


def daily(row, argument):
    current = db.one('SELECT daily_enabled FROM users WHERE id = $id;', {'id': (row.user_id, 'str')})
    enabled = not current.daily_enabled if not argument else argument.strip().lower() == 'on'
    if argument and argument.strip().lower() not in ('on', 'off'):
        tg.send(row.chat_id, 'Usage: /daily, /daily on or /daily off')
        return
    db.execute('UPDATE users SET daily_enabled = $enabled WHERE id = $id;', {'enabled': (enabled, 'bool'), 'id': (row.user_id, 'str')})
    tg.send(row.chat_id, f'Daily word at 12:00 (Europe/Moscow): {"on" if enabled else "off"}.')


def link(row, code):
    code = code.strip().upper()
    match = db.one(
        'SELECT user_id FROM link_codes WHERE code_hash = $hash AND expires_at > CurrentUtcTimestamp();',
        {'hash': (security.digest(code), 'str')},
    )
    if not match:
        tg.send(row.chat_id, 'This code is invalid or expired. Generate a new one in the web account.')
        return
    if match.user_id == row.user_id:
        tg.send(row.chat_id, 'This chat is already connected to your web account.')
        return
    old_id = row.user_id
    new_id = match.user_id
    # Move prior Telegram data instead of silently discarding the first dictionary.
    for table in ('words', 'practice_answers', 'service_events'):
        db.execute(f'UPDATE {table} SET user_id = $new_id WHERE user_id = $old_id;', {'new_id': (new_id, 'str'), 'old_id': (old_id, 'str')})
    db.execute('UPDATE telegram_users SET user_id = $new_id WHERE telegram_id = $id;', {'new_id': (new_id, 'str'), 'id': (row.telegram_id, 'int64')})
    db.execute('DELETE FROM link_codes WHERE code_hash = $hash;', {'hash': (security.digest(code), 'str')})
    old = db.one('SELECT email FROM users WHERE id = $id;', {'id': (old_id, 'str')})
    if old and not old.email:
        db.execute('DELETE FROM users WHERE id = $id;', {'id': (old_id, 'str')})
    tg.send(row.chat_id, 'Connected. Your Telegram words and web dictionary now belong to one account.')


def handle_message(message):
    row = ensure_user(message)
    if not row:
        return
    text = (message.get('text') or '').strip()
    if not text:
        tg.send(row.chat_id, 'Please send a word or a text command. /help shows everything I can do.')
        return
    command, _, argument = text.partition(' ')
    command = command.casefold().split('@')[0]
    if command == '/start':
        set_state(row.telegram_id)
        tg.send(row.chat_id, 'Welcome to <b>FabVocab</b>.\nSend me any word and I’ll save it as a draft. Use /help to explore.')
    elif command == '/help':
        tg.send(row.chat_id, HELP)
    elif command == '/cancel':
        set_state(row.telegram_id)
        tg.send(row.chat_id, 'Cancelled. Nothing was changed.')
    elif command == '/define':
        set_state(row.telegram_id)
        define(row, argument)
    elif command in ('/draft', '/complete'):
        start_completion(row)
    elif command == '/find':
        find_word(row, argument)
    elif command == '/example':
        example_command(row, argument)
    elif command == '/today':
        today(row)
    elif command == '/practice':
        start_practice(row)
    elif command == '/progress':
        progress(row)
    elif command == '/daily':
        daily(row, argument)
    elif command == '/link':
        link(row, argument)
    elif command.startswith('/'):
        tg.send(row.chat_id, 'I don’t know that command. Try /help.')
    elif row.state == 'complete_definition':
        payload = payload_of(row)
        if len(text) > 1500:
            tg.send(row.chat_id, 'Please keep the definition under 1500 characters.')
            return
        payload['definition'] = text
        set_state(row.telegram_id, 'complete_color', payload)
        tg.send(row.chat_id, 'Now choose its color:', color_keyboard('complete'))
    else:
        try:
            word = create_draft(row.user_id, text)
            set_state(row.telegram_id, 'draft_saved', {'wordId': word[0]})
            tg.send(
                row.chat_id,
                f'Saved <b>{esc(word.word)}</b> as a draft.',
                [[{'text': 'Define with AI', 'callback_data': 'draft:define'}, {'text': 'Complete now', 'callback_data': 'draft:complete'}]],
            )
            db.log_event(row.user_id, 'telegram', 'draft_created')
        except FileExistsError:
            tg.send(row.chat_id, 'This word is already in your dictionary. Use /find to open it.')


def handle_callback(callback):
    telegram_id = (callback.get('from') or {}).get('id')
    row = db.one('SELECT * FROM telegram_users WHERE telegram_id = $id;', {'id': (telegram_id, 'int64')})
    if not row:
        tg.acknowledge(callback['id'], 'Send /start first')
        return
    message = callback.get('message') or {}
    # YDB rows are immutable attribute views; attach current chat through a lightweight proxy.
    class Context:
        pass
    context = Context()
    for name in ('telegram_id', 'chat_id', 'user_id', 'state', 'state_payload', 'username'):
        setattr(context, name, getattr(row, name))
    context.chat_id = message.get('chat', {}).get('id', row.chat_id)
    data = callback.get('data', '')
    state_payload = payload_of(row)
    try:
        if data == 'draft:define':
            word = db.one('SELECT word FROM words WHERE id = $id AND user_id = $user_id;', {'id': (state_payload.get('wordId'), 'str'), 'user_id': (row.user_id, 'str')})
            define(context, word.word if word else '', state_payload.get('wordId'))
        elif data == 'draft:complete':
            word = db.one(f'SELECT {WORD_COLUMNS} FROM words WHERE id = $id AND user_id = $user_id;', {'id': (state_payload.get('wordId'), 'str'), 'user_id': (row.user_id, 'str')})
            start_completion(context, word)
        elif data.startswith('pos:') and row.state == 'complete_pos':
            pos = data.split(':', 1)[1]
            if pos not in PARTS:
                raise ValueError('Unknown part of speech')
            state_payload['pos'] = pos
            set_state(telegram_id, 'complete_definition', state_payload)
            tg.send(context.chat_id, 'Send a concise English definition.')
        elif data.startswith('define:') and row.state == 'define_save':
            color = data.split(':', 1)[1]
            if color not in COLORS:
                raise ValueError('Unknown color')
            from index import save_word
            if state_payload.get('wordId'):
                word = save_word(row.user_id, {**state_payload, 'color': color, 'isDraft': False}, state_payload['wordId'])
            else:
                word = save_word(row.user_id, {**state_payload, 'color': color, 'isDraft': False})
            set_state(telegram_id)
            tg.edit(context.chat_id, message['message_id'], 'Saved:\n' + card(word, False))
            db.log_event(row.user_id, 'telegram', 'word_created')
        elif data.startswith('complete:') and row.state == 'complete_color':
            color = data.split(':', 1)[1]
            if color not in COLORS:
                raise ValueError('Unknown color')
            word = complete_word(row.user_id, state_payload['wordId'], color, state_payload)
            set_state(telegram_id)
            tg.edit(context.chat_id, message['message_id'], 'Completed:\n' + card(word, False))
        elif data in ('example:save', 'example:regenerate') and row.state == 'example_preview':
            if data.endswith('regenerate'):
                make_example(context, state_payload['wordId'])
            else:
                from index import save_word
                word = save_word(row.user_id, {'example': state_payload['example']}, state_payload['wordId'])
                set_state(telegram_id)
                tg.edit(context.chat_id, message['message_id'], 'Example saved:\n' + card(word))
        elif data.startswith('answer:') and row.state == 'practice':
            index = int(data.split(':')[1])
            options = state_payload['options']
            if not 0 <= index < len(options):
                raise ValueError('Unknown answer')
            from index import record_answer
            correct = options[index] == state_payload['targetId']
            word = record_answer(row.user_id, state_payload['targetId'], {'isCorrect': correct, 'client': 'telegram', 'direction': 'word', 'mode': 'quick'})
            question = state_payload.get('question', 1)
            set_state(telegram_id, 'practice_finished', {'question': question})
            tg.edit(context.chat_id, message['message_id'], ('Correct. ' if correct else 'Not this time. ') + f'Current streak: {word.streak}/5.')
            if question < 5:
                tg.send(context.chat_id, 'Keep going?', [[{'text': 'Next question', 'callback_data': 'practice:next'}]])
            else:
                tg.send(context.chat_id, 'Practice complete: 5/5 questions. Your progress is saved.')
            db.log_event(row.user_id, 'telegram', 'quiz_answered')
        elif data == 'practice:next' and row.state == 'practice_finished':
            start_practice(context, state_payload.get('question', 1) + 1)
        else:
            tg.send(context.chat_id, 'This action has expired. Send the command again.')
        tg.acknowledge(callback['id'])
    except (ValueError, LookupError, FileExistsError) as exc:
        tg.acknowledge(callback['id'], str(exc)[:180])
        tg.send(context.chat_id, str(exc))


def handle_update(update):
    try:
        if update.get('message'):
            handle_message(update['message'])
        elif update.get('callback_query'):
            handle_callback(update['callback_query'])
    except Exception:
        logger.exception('Telegram update failed')
        chat_id = ((update.get('message') or update.get('callback_query', {}).get('message') or {}).get('chat') or {}).get('id')
        if chat_id:
            try:
                tg.send(chat_id, 'Something went wrong. Your previous data is safe — please try again.')
            except Exception:
                logger.exception('Could not send Telegram error message')
    return ok()


def run_daily():
    """Called by a five-minute timer; the delivery table makes retries idempotent."""
    users = db.rows('SELECT id, timezone FROM users WHERE daily_enabled = true;')
    delivered = 0
    for user in users:
        timezone = ZoneInfo(user.timezone or 'Europe/Moscow')
        local_now = datetime.now(timezone)
        if local_now.hour < 12:
            continue
        date = local_now.date().isoformat()
        if db.one('SELECT user_id FROM daily_deliveries WHERE user_id = $user_id AND delivery_date = $date;', {'user_id': (user.id, 'str'), 'date': (date, 'str')}):
            continue
        telegram = db.one('SELECT * FROM telegram_users WHERE user_id = $user_id;', {'user_id': (user.id, 'str')})
        if not telegram:
            continue
        try:
            if not today(telegram):
                continue
            db.execute(
                'UPSERT INTO daily_deliveries (user_id, delivery_date, word_id, created_at) VALUES ($user_id, $date, NULL, $created_at);',
                {'user_id': (user.id, 'str'), 'date': (date, 'str'), 'created_at': (db.now(), 'ts')},
            )
            db.log_event(user.id, 'telegram', 'daily_delivered')
            delivered += 1
        except Exception:
            logger.exception('Daily delivery failed for %s', user.id)
            db.log_event(user.id, 'telegram', 'daily_delivered', result='error')
    return {'statusCode': 200, 'body': json.dumps({'delivered': delivered})}
