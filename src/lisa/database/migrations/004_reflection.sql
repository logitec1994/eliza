CREATE TABLE IF NOT EXISTS conversation_summaries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    version INTEGER NOT NULL DEFAULT 1,
    from_message_id INTEGER NOT NULL,
    to_message_id INTEGER NOT NULL,
    summary_text TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE (conversation_id, version)
);

CREATE INDEX IF NOT EXISTS idx_conversation_summaries_conv
    ON conversation_summaries(conversation_id, version DESC);

CREATE TABLE IF NOT EXISTS reflection_results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id INTEGER NOT NULL UNIQUE REFERENCES tasks(id) ON DELETE CASCADE,
    conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    person_id INTEGER NOT NULL REFERENCES persons(id) ON DELETE RESTRICT,
    from_message_id INTEGER NOT NULL,
    to_message_id INTEGER NOT NULL,
    idempotency_key TEXT NOT NULL UNIQUE,
    conversation_summary TEXT NOT NULL,
    result_json TEXT NOT NULL,
    requires_attention INTEGER NOT NULL DEFAULT 0 CHECK (requires_attention IN (0, 1)),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_reflection_results_conv
    ON reflection_results(conversation_id, id DESC);