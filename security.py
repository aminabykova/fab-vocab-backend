"""Password hashing and opaque bearer-session helpers."""
import base64
import hashlib
import hmac
import secrets
from datetime import timedelta

import db

SESSION_DAYS = 30
LINK_CODE_MINUTES = 10


def hash_password(password, salt=None):
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac('sha256', password.encode(), salt, 210_000)
    return base64.b64encode(digest).decode(), base64.b64encode(salt).decode()


def verify_password(password, expected_hash, salt):
    actual, _ = hash_password(password, base64.b64decode(salt))
    return hmac.compare_digest(actual, expected_hash)


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def create_session(user_id):
    token = secrets.token_urlsafe(32)
    timestamp = db.now()
    db.execute(
        'UPSERT INTO sessions (token_hash, user_id, expires_at, created_at) '
        'VALUES ($token_hash, $user_id, $expires_at, $created_at);',
        {
            'token_hash': (digest(token), 'str'),
            'user_id': (user_id, 'str'),
            'expires_at': (timestamp + timedelta(days=SESSION_DAYS), 'ts'),
            'created_at': (timestamp, 'ts'),
        },
    )
    return token


def user_for_token(token):
    if not token:
        return None
    session = db.one(
        'SELECT user_id FROM sessions WHERE token_hash = $token_hash AND expires_at > CurrentUtcTimestamp();',
        {'token_hash': (digest(token), 'str')},
    )
    if not session:
        return None
    # Avoid qualified JOIN column names: some YDB SDK/result-set versions do
    # not expose u.id under the plain key "id" expected by the API handlers.
    return db.one(
        'SELECT id, email, daily_enabled, timezone FROM users WHERE id = $user_id;',
        {'user_id': (session.user_id, 'str')},
    )


def delete_session(token):
    if token:
        db.execute('DELETE FROM sessions WHERE token_hash = $token_hash;', {'token_hash': (digest(token), 'str')})


def create_link_code(user_id):
    code = '-'.join(secrets.token_hex(2).upper() for _ in range(2))
    db.execute(
        'DELETE FROM link_codes WHERE user_id = $user_id;',
        {'user_id': (user_id, 'str')},
    )
    db.execute(
        'UPSERT INTO link_codes (code_hash, user_id, expires_at) VALUES ($code_hash, $user_id, $expires_at);',
        {
            'code_hash': (digest(code), 'str'),
            'user_id': (user_id, 'str'),
            'expires_at': (db.now() + timedelta(minutes=LINK_CODE_MINUTES), 'ts'),
        },
    )
    return code
