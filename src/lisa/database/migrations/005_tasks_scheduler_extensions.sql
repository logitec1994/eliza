ALTER TABLE tasks ADD COLUMN timeout_seconds REAL NOT NULL DEFAULT 60.0;
ALTER TABLE tasks ADD COLUMN next_run_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'));

CREATE INDEX IF NOT EXISTS idx_tasks_ready_queue
    ON tasks(status, next_run_at ASC, priority ASC, id ASC);