"""FabVocab REST API and entry point for Telegram and the daily timer."""
import base64
import json
import logging
import os
import random
import re
import uuid

import ai
import db
import security

logger = logging.getLogger()
logger.setLevel(logging.INFO)

COLORS = ('white', 'gray', 'black', 'red', 'yellow', 'green', 'blue', 'pink')
PARTS = ('noun', 'verb', 'adjective', 'adverb', 'idiom', 'expression')
STATUSES = ('new', 'learning', 'mastered')
WORD_COLUMNS = (
    'id, user_id, word, pos, color, definition, translation, example, status, streak, '
    'times_practiced, correct_count, is_draft, date_added, last_practiced, mastered_date'
)


def response(status, body):
    origin = os.environ.get('WEB_ORIGIN', 'https://app.fab-vocab.ru')
    return {
        'statusCode': status,
        'headers': {
            'Access-Control-Allow-Origin': origin,
            'Access-Control-Allow-Methods': 'GET, POST, PUT, PATCH, DELETE, OPTIONS',
            'Access-Control-Allow-Headers': 'Content-Type, Authorization, X-Telegram-Secret',
            'Access-Control-Max-Age': '86400',
            'Content-Type': 'application/json; charset=utf-8',
            'Vary': 'Origin',
        },
        'body': json.dumps(body, ensure_ascii=False),
        'isBase64Encoded': False,
    }


def error(status, message):
    return response(status, {'error': message})


def body(event):
    raw = event.get('body')
    if not raw:
        return None
    if event.get('isBase64Encoded'):
        try:
            raw = base64.b64decode(raw).decode()
        except Exception:
            return None
    try:
        value = json.loads(raw) if isinstance(raw, str) else raw
        return value if isinstance(value, dict) else None
    except (json.JSONDecodeError, TypeError):
        return None


def token(event):
    headers = {str(k).lower(): v for k, v in (event.get('headers') or {}).items()}
    value = headers.get('authorization', '')
    return value[7:].strip() if value.lower().startswith('bearer ') else None


def current_user(event):
    return security.user_for_token(token(event))


def path_parts(event):
    path = event.get('path') or event.get('rawPath') or ''
    return [part for part in path.strip('/').split('/') if part]


def word_dict(row):
    return {
        'id': row[0],
        'word': row.word,
        'pos': row.pos or '',
        'color': row.color or '',
        'definition': row.definition or '',
        'translation': row.translation or '',
        'example': row.example or '',
        'status': row.status or 'new',
        'streak': row.streak or 0,
        'timesPracticed': row.times_practiced or 0,
        'correctCount': row.correct_count or 0,
        'isDraft': bool(row.is_draft),
        'dateAdded': db.to_iso(row.date_added),
        'lastPracticed': db.to_iso(row.last_practiced),
        'masteredDate': db.to_iso(row.mastered_date),
    }


def get_word(user_id, word_id):
    return db.one(
        f'SELECT {WORD_COLUMNS} FROM words WHERE id = $id AND user_id = $user_id;',
        {'id': (word_id, 'str'), 'user_id': (user_id, 'str')},
    )


def clean_text(data, name, required=False, maximum=1000):
    value = data.get(name)
    if value is None and not required:
        return ''
    if not isinstance(value, str):
        raise ValueError(f'{name} must be a string')
    value = value.strip()
    if required and not value:
        raise ValueError(f'{name} is required')
    if len(value) > maximum:
        raise ValueError(f'{name} is too long (maximum {maximum} characters)')
    return value


def validate_word(data, partial=False):
    result = {}
    for field, maximum in (('word', 160), ('definition', 1500), ('translation', 500), ('example', 1500)):
        if not partial or field in data:
            result[field] = clean_text(data, field, required=(field == 'word' or (field == 'definition' and not data.get('isDraft'))), maximum=maximum)
    if not partial or 'pos' in data:
        result['pos'] = clean_text(data, 'pos', required=not data.get('isDraft'), maximum=30)
        if result['pos'] and result['pos'] not in PARTS:
            raise ValueError('Unknown part of speech')
    if not partial or 'color' in data:
        result['color'] = clean_text(data, 'color', required=not data.get('isDraft'), maximum=20)
        if result['color'] and result['color'] not in COLORS:
            raise ValueError('Unknown color')
    return result


def save_word(user_id, data, word_id=None):
    values = validate_word(data, partial=word_id is not None)
    is_draft = bool(data.get('isDraft', False))
    if not is_draft:
        for field in ('word', 'pos', 'definition', 'color'):
            if word_id is None or field in values:
                if not values.get(field):
                    raise ValueError(f'{field} is required for a complete word')
    if word_id:
        existing = get_word(user_id, word_id)
        if not existing:
            raise LookupError('Word not found')
        # Completing a draft also validates fields already stored in YDB.
        merged = {key: values.get(key, getattr(existing, key) or '') for key in ('word', 'pos', 'definition', 'color')}
        if not is_draft and any(not merged[key] for key in merged):
            raise ValueError('word, pos, definition and color are required')
        values['is_draft'] = is_draft
        sets = []
        params = {'id': (word_id, 'str'), 'user_id': (user_id, 'str')}
        for key, value in values.items():
            sets.append(f'{key} = ${key}')
            params[key] = (value, 'bool' if key == 'is_draft' else 'str')
        if 'word' in values:
            sets.append('word_key = $word_key')
            params['word_key'] = (values['word'].casefold(), 'str')
        db.execute(f'UPDATE words SET {", ".join(sets)} WHERE id = $id AND user_id = $user_id;', params)
        return get_word(user_id, word_id)

    word_key = values['word'].casefold()
    duplicate = db.one(
        'SELECT id FROM words WHERE user_id = $user_id AND word_key = $word_key;',
        {'user_id': (user_id, 'str'), 'word_key': (word_key, 'str')},
    )
    if duplicate:
        raise FileExistsError('This word is already in your dictionary')
    new_id = str(uuid.uuid4())
    timestamp = db.now()
    db.execute(
        'UPSERT INTO words (id, user_id, word, word_key, pos, color, definition, translation, example, '
        'status, streak, times_practiced, correct_count, is_draft, date_added, last_practiced, mastered_date) '
        'VALUES ($id, $user_id, $word, $word_key, $pos, $color, $definition, $translation, $example, '
        "'new', 0, 0, 0, $is_draft, $date_added, NULL, NULL);",
        {
            'id': (new_id, 'str'), 'user_id': (user_id, 'str'), 'word': (values['word'], 'str'),
            'word_key': (word_key, 'str'), 'pos': (values.get('pos') or None, 'str?'),
            'color': (values.get('color') or None, 'str?'), 'definition': (values.get('definition') or None, 'str?'),
            'translation': (values.get('translation') or None, 'str?'), 'example': (values.get('example') or None, 'str?'),
            'is_draft': (is_draft, 'bool'), 'date_added': (timestamp, 'ts'),
        },
    )
    return get_word(user_id, new_id)


def record_answer(user_id, word_id, data):
    if not isinstance(data.get('isCorrect'), bool):
        raise ValueError('isCorrect must be boolean')
    word = get_word(user_id, word_id)
    if not word or word.is_draft:
        raise LookupError('Word not found')
    direction = data.get('direction', 'word')
    mode = data.get('mode', 'regular')
    client = data.get('client', 'web')
    if direction not in ('word', 'definition') or mode not in ('regular', 'hard', 'quick') or client not in ('web', 'telegram'):
        raise ValueError('Invalid practice metadata')
    correct = data['isCorrect']
    streak = (word.streak or 0) + 1 if correct else 0
    status = 'mastered' if streak >= 5 else 'learning'
    mastered_date = word.mastered_date
    if status == 'mastered' and word.status != 'mastered':
        mastered_date = db.now()
    timestamp = db.now()
    db.execute(
        'UPDATE words SET status = $status, streak = $streak, times_practiced = $times, '
        'correct_count = $correct, last_practiced = $last, mastered_date = $mastered '
        'WHERE id = $id AND user_id = $user_id;',
        {
            'status': (status, 'str'), 'streak': (streak, 'int'),
            'times': ((word.times_practiced or 0) + 1, 'int'),
            'correct': ((word.correct_count or 0) + (1 if correct else 0), 'int'),
            'last': (timestamp, 'ts'), 'mastered': (mastered_date, 'ts?'),
            'id': (word_id, 'str'), 'user_id': (user_id, 'str'),
        },
    )
    db.execute(
        'UPSERT INTO practice_answers (id, user_id, word_id, client, direction, mode, is_correct, created_at) '
        'VALUES ($id, $user_id, $word_id, $client, $direction, $mode, $is_correct, $created_at);',
        {
            'id': (str(uuid.uuid4()), 'str'), 'user_id': (user_id, 'str'), 'word_id': (word_id, 'str'),
            'client': (client, 'str'), 'direction': (direction, 'str'), 'mode': (mode, 'str'),
            'is_correct': (correct, 'bool'), 'created_at': (timestamp, 'ts'),
        },
    )
    return get_word(user_id, word_id)


def generate_example(user_id, data):
    word_id = data.get('wordId')
    if not isinstance(word_id, str):
        raise ValueError('wordId is required')
    word = get_word(user_id, word_id)
    if not word or word.is_draft:
        raise LookupError('Word not found')
    partners = db.rows(
        'SELECT word, pos FROM words WHERE user_id = $user_id AND color = $color AND id != $id '
        'AND is_draft = false;',
        {'user_id': (user_id, 'str'), 'color': (word.color, 'str'), 'id': (word_id, 'str')},
    )
    partner = random.choice(partners) if partners else None
    if not partner:
        raise ValueError('Add another complete word of the same color first')
    example = ai.generate_example(word.word, word.pos, partner.word, partner.pos)
    return {'example': example, 'partner': {'word': partner.word, 'pos': partner.pos}}


def auth_route(method, parts, event):
    data = body(event) or {}
    action = parts[1] if len(parts) > 1 else ''
    if method == 'POST' and action == 'signup':
        email = clean_text(data, 'email', True, 254).casefold()
        password = data.get('password')
        if not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', email):
            return error(400, 'Enter a valid email address')
        if not isinstance(password, str) or len(password) < 8 or len(password) > 128:
            return error(400, 'Password must contain 8–128 characters')
        if db.one('SELECT id FROM users WHERE email = $email;', {'email': (email, 'str')}):
            return error(409, 'An account with this email already exists')
        user_id = str(uuid.uuid4())
        password_hash, salt = security.hash_password(password)
        db.execute(
            'UPSERT INTO users (id, email, password_hash, password_salt, daily_enabled, timezone, created_at) '
            "VALUES ($id, $email, $password_hash, $password_salt, true, 'Europe/Moscow', $created_at);",
            {
                'id': (user_id, 'str'), 'email': (email, 'str'), 'password_hash': (password_hash, 'str'),
                'password_salt': (salt, 'str'), 'created_at': (db.now(), 'ts'),
            },
        )
        return response(201, {'token': security.create_session(user_id), 'user': {'id': user_id, 'email': email}})
    if method == 'POST' and action == 'login':
        email = clean_text(data, 'email', True, 254).casefold()
        user = db.one('SELECT * FROM users WHERE email = $email;', {'email': (email, 'str')})
        if not user or not user.password_hash or not security.verify_password(str(data.get('password', '')), user.password_hash, user.password_salt):
            return error(401, 'Incorrect email or password')
        return response(200, {'token': security.create_session(user.id), 'user': {'id': user.id, 'email': user.email}})
    if method == 'POST' and action == 'logout':
        security.delete_session(token(event))
        return response(200, {'success': True})
    user = current_user(event)
    if not user:
        return error(401, 'Authentication required')
    if method == 'GET' and action == 'me':
        telegram = db.one('SELECT telegram_id, username FROM telegram_users WHERE user_id = $user_id;', {'user_id': (user.id, 'str')})
        return response(200, {
            'user': {'id': user.id, 'email': user.email, 'dailyEnabled': user.daily_enabled, 'timezone': user.timezone},
            'telegram': {'connected': bool(telegram), 'username': telegram.username if telegram else None},
        })
    if method == 'POST' and action == 'link-code':
        return response(201, {'code': security.create_link_code(user.id), 'expiresInMinutes': 10})
    return error(404, 'Unknown auth endpoint')


def handler(event, context):
    # A timer invokes the same function without an HTTP method.
    if not (event.get('httpMethod') or (event.get('requestContext') or {}).get('httpMethod')):
        import bot
        return bot.run_daily()
    method = (event.get('httpMethod') or event['requestContext']['httpMethod']).upper()
    if method == 'OPTIONS':
        return response(200, {'success': True})
    parts = path_parts(event)
    try:
        if parts and parts[0] == 'telegram':
            import bot
            headers = {str(k).lower(): v for k, v in (event.get('headers') or {}).items()}
            if headers.get('x-telegram-secret') != os.environ.get('WEBHOOK_SECRET'):
                return error(401, 'Invalid webhook secret')
            return bot.handle_update(body(event) or {})
        if parts and parts[0] == 'auth':
            return auth_route(method, parts, event)
        user = current_user(event)
        if not user:
            return error(401, 'Authentication required')
        user_id = user.id
        data = body(event) or {}
        if parts == ['account', 'daily'] and method == 'PATCH':
            if not isinstance(data.get('enabled'), bool):
                return error(400, 'enabled must be boolean')
            db.execute('UPDATE users SET daily_enabled = $enabled WHERE id = $id;', {'enabled': (data['enabled'], 'bool'), 'id': (user_id, 'str')})
            return response(200, {'dailyEnabled': data['enabled']})
        if parts == ['words'] and method == 'GET':
            return response(200, [word_dict(row) for row in db.rows(f'SELECT {WORD_COLUMNS} FROM words WHERE user_id = $user_id ORDER BY date_added DESC;', {'user_id': (user_id, 'str')})])
        if parts == ['words'] and method == 'POST':
            word = save_word(user_id, data)
            db.log_event(user_id, 'web', 'draft_created' if word.is_draft else 'word_created')
            return response(201, word_dict(word))
        if len(parts) == 2 and parts[0] == 'words':
            word_id = parts[1]
            if method == 'PUT':
                word = save_word(user_id, data, word_id)
                db.log_event(user_id, 'web', 'word_updated')
                return response(200, word_dict(word))
            if method == 'DELETE':
                if not get_word(user_id, word_id):
                    return error(404, 'Word not found')
                db.execute('DELETE FROM words WHERE id = $id AND user_id = $user_id;', {'id': (word_id, 'str'), 'user_id': (user_id, 'str')})
                db.log_event(user_id, 'web', 'word_deleted')
                return response(200, {'success': True})
        if len(parts) == 3 and parts[0] == 'words' and parts[2] == 'answer' and method == 'POST':
            word = record_answer(user_id, parts[1], data)
            db.log_event(user_id, 'web', 'quiz_answered', metadata=json.dumps({'wordId': parts[1], 'correct': data['isCorrect']}))
            return response(200, word_dict(word))
        if parts == ['ai', 'define'] and method == 'POST':
            word = clean_text(data, 'word', True, 160)
            result = ai.generate_definition(word)
            db.log_event(user_id, 'web', 'ai_definition_generated')
            return response(200, result)
        if parts == ['ai', 'example'] and method == 'POST':
            result = generate_example(user_id, data)
            db.log_event(user_id, 'web', 'ai_example_generated', metadata=json.dumps({'wordId': data.get('wordId')}))
            return response(200, result)
        return error(404, 'Endpoint not found')
    except FileExistsError as exc:
        return error(409, str(exc))
    except KeyError:
        logger.exception('Unexpected result shape: %s %s', method, parts)
        return error(500, 'Unexpected database record')
    except LookupError as exc:
        return error(404, str(exc))
    except ValueError as exc:
        return error(400, str(exc))
    except Exception:
        logger.exception('Request failed: %s %s', method, parts)
        return error(500, 'Internal server error')
