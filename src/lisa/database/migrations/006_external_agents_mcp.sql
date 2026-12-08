CREATE TABLE IF NOT EXISTS agent_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_key TEXT NOT NULL UNIQUE,
    task_id INTEGER REFERENCES tasks(id) ON DELETE SET NULL,
    person_id INTEGER NOT NULL REFERENCES persons(id) ON DELETE RESTRICT,
    adapter_name TEXT NOT NULL,
    external_session_id TEXT,
    state TEXT NOT NULL DEFAULT 'RUNNING' CHECK (
        state IN ('RUNNING', 'WAITING_USER', 'COMPLETED', 'FAILED', 'CANCELLED')
    ),
    last_question_id INTEGER,
    context_json TEXT NOT NULL DEFAULT '{}',
    result_json TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_agent_sessions_person_state
    ON agent_sessions(person_id, state, id DESC);
CREATE INDEX IF NOT EXISTS idx_agent_sessions_task
    ON agent_sessions(task_id);

ALTER TABLE pending_questions ADD COLUMN session_id INTEGER REFERENCES agent_sessions(id) ON DELETE SET NULL;
ALTER TABLE pending_questions ADD COLUMN question_type TEXT NOT NULL DEFAULT 'general';
ALTER TABLE pending_questions ADD COLUMN context_json TEXT NOT NULL DEFAULT '{}';
ALTER TABLE pending_questions ADD COLUMN platform_message_id TEXT;

CREATE INDEX IF NOT EXISTS idx_pending_questions_session
    ON pending_questions(session_id);