"""Small YDB data-access layer shared by the REST API, bot and scheduler."""
import logging
import os
from datetime import datetime, timezone

import ydb
import ydb.iam

logger = logging.getLogger()
logger.setLevel(logging.INFO)

_driver = None
_pool = None

TYPES = {
    'str': ydb.PrimitiveType.Utf8,
    'str?': ydb.OptionalType(ydb.PrimitiveType.Utf8),
    'int': ydb.PrimitiveType.Int32,
    'int?': ydb.OptionalType(ydb.PrimitiveType.Int32),
    'int64': ydb.PrimitiveType.Int64,
    'bool': ydb.PrimitiveType.Bool,
    'bool?': ydb.OptionalType(ydb.PrimitiveType.Bool),
    'ts': ydb.PrimitiveType.Timestamp,
    'ts?': ydb.OptionalType(ydb.PrimitiveType.Timestamp),
}


def now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def to_iso(value):
    if value is None:
        return None
    if isinstance(value, str):
        return value
    if isinstance(value, int):
        value = datetime.fromtimestamp(value / 1_000_000, tz=timezone.utc)
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')


def pool():
    global _driver, _pool
    if _pool is None:
        driver = ydb.Driver(
            endpoint=os.environ['YDB_ENDPOINT'],
            database=os.environ['YDB_DATABASE'],
            credentials=ydb.iam.MetadataUrlCredentials(),
        )
        driver.wait(fail_fast=True, timeout=10)
        _driver = driver
        _pool = ydb.SessionPool(driver)
    return _pool


def execute(query, params=None):
    """Execute a parameterized YQL statement; params values are (value, type key)."""
    params = params or {}
    # Type keys map both to SDK objects and YQL declaration names.
    declarations = '\n'.join(f'DECLARE ${name} AS {SQL_TYPES[spec]};' for name, (_, spec) in params.items())
    full_query = (declarations + '\n\n' + query) if declarations else query
    # DECLARE statements preserve the YQL types. Current YDB SDK accepts native
    # Python values; passing (value, type) tuples makes it serialize the tuple
    # itself and raises "bad argument type for built-in operation".
    native_params = {f'${name}': value for name, (value, spec) in params.items()}

    def callee(session):
        prepared = session.prepare(full_query)
        return session.transaction(ydb.SerializableReadWrite()).execute(
            prepared,
            native_params,
            commit_tx=True,
            settings=ydb.BaseRequestSettings().with_timeout(8).with_operation_timeout(6),
        )

    return pool().retry_operation_sync(callee)


SQL_TYPES = {
    'str': 'Utf8',
    'str?': 'Utf8?',
    'int': 'Int32',
    'int?': 'Int32?',
    'int64': 'Int64',
    'bool': 'Bool',
    'bool?': 'Bool?',
    'ts': 'Timestamp',
    'ts?': 'Timestamp?',
}


def one(query, params=None):
    result = execute(query, params)
    return result[0].rows[0] if result and result[0].rows else None


def rows(query, params=None):
    result = execute(query, params)
    return list(result[0].rows) if result else []


def log_event(user_id, client, event_type, result='success', metadata=''):
    """Best-effort analytics: instrumentation must never break the user action."""
    import uuid
    try:
        execute(
            'UPSERT INTO service_events (id, user_id, client, event_type, result, metadata, created_at) '
            'VALUES ($id, $user_id, $client, $event_type, $result, $metadata, $created_at);',
            {
                'id': (str(uuid.uuid4()), 'str'),
                'user_id': (user_id, 'str?'),
                'client': (client, 'str'),
                'event_type': (event_type, 'str'),
                'result': (result, 'str'),
                'metadata': (metadata[:1000], 'str'),
                'created_at': (now(), 'ts'),
            },
        )
    except Exception:
        logger.exception('Could not write service event %s', event_type)
