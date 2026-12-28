-- FabVocab Serverless YDB schema. Run these statements once in the YDB SQL editor.
CREATE TABLE users (
    id Utf8 NOT NULL,
    email Utf8,
    password_hash Utf8,
    password_salt Utf8,
    daily_enabled Bool,
    timezone Utf8,
    created_at Timestamp,
    PRIMARY KEY (id)
);

CREATE TABLE sessions (
    token_hash Utf8 NOT NULL,
    user_id Utf8,
    expires_at Timestamp,
    created_at Timestamp,
    PRIMARY KEY (token_hash)
);

CREATE TABLE telegram_users (
    telegram_id Int64 NOT NULL,
    chat_id Int64,
    user_id Utf8,
    username Utf8,
    state Utf8,
    state_payload Utf8,
    PRIMARY KEY (telegram_id)
);

CREATE TABLE link_codes (
    code_hash Utf8 NOT NULL,
    user_id Utf8,
    expires_at Timestamp,
    PRIMARY KEY (code_hash)
);

CREATE TABLE words (
    id Utf8 NOT NULL,
    user_id Utf8,
    word Utf8,
    word_key Utf8,
    pos Utf8,
    color Utf8,
    definition Utf8,
    translation Utf8,
    example Utf8,
    status Utf8,
    streak Int32,
    times_practiced Int32,
    correct_count Int32,
    is_draft Bool,
    date_added Timestamp,
    last_practiced Timestamp,
    mastered_date Timestamp,
    PRIMARY KEY (id)
);

CREATE TABLE practice_answers (
    id Utf8 NOT NULL,
    user_id Utf8,
    word_id Utf8,
    client Utf8,
    direction Utf8,
    mode Utf8,
    is_correct Bool,
    created_at Timestamp,
    PRIMARY KEY (id)
);

CREATE TABLE service_events (
    id Utf8 NOT NULL,
    user_id Utf8,
    client Utf8,
    event_type Utf8,
    result Utf8,
    metadata Utf8,
    created_at Timestamp,
    PRIMARY KEY (id)
);

CREATE TABLE daily_deliveries (
    user_id Utf8 NOT NULL,
    delivery_date Utf8 NOT NULL,
    word_id Utf8,
    created_at Timestamp,
    PRIMARY KEY (user_id, delivery_date)
);
