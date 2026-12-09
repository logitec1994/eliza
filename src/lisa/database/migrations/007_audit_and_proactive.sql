CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    actor_type TEXT NOT NULL,
    actor_id TEXT,
    person_id INTEGER REFERENCES persons(id) ON DELETE SET NULL,
    action TEXT NOT NULL,
    entity_type TEXT,
    entity_id TEXT,
    task_id INTEGER REFERENCES tasks(id) ON DELETE SET NULL,
    session_id INTEGER REFERENCES agent_sessions(id) ON DELETE SET NULL,
    details_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_audit_log_created_id
    ON audit_log(created_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_audit_log_action
    ON audit_log(action, id DESC);

CREATE TABLE IF NOT EXISTS proactive_notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    person_id INTEGER NOT NULL REFERENCES persons(id) ON DELETE RESTRICT,
    conversation_id INTEGER REFERENCES conversations(id) ON DELETE SET NULL,
    topic_key TEXT NOT NULL,
    message_text TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'sent' CHECK (status IN ('sent', 'suppressed', 'failed')),
    reason TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_proactive_person_topic_created
    ON proactive_notifications(person_id, topic_key, created_at DESC, id DESC);