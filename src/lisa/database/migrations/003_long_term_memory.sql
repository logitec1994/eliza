CREATE TABLE IF NOT EXISTS memory (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    content TEXT NOT NULL,
    category TEXT NOT NULL,
    importance INTEGER NOT NULL DEFAULT 3 CHECK (importance BETWEEN 1 AND 5),
    confidence REAL NOT NULL DEFAULT 0.8 CHECK (confidence >= 0.0 AND confidence <= 1.0),
    source TEXT NOT NULL,
    scope TEXT NOT NULL DEFAULT 'person' CHECK (scope IN ('global', 'person')),
    owner_person_id INTEGER REFERENCES persons(id) ON DELETE RESTRICT,
    subject_person_id INTEGER REFERENCES persons(id) ON DELETE SET NULL,
    supersedes_id INTEGER REFERENCES memory(id) ON DELETE RESTRICT,
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'superseded', 'archived', 'deleted')),
    metadata_json TEXT NOT NULL DEFAULT '{}',
    expires_at TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    CHECK (
        (scope = 'person' AND owner_person_id IS NOT NULL)
        OR (scope = 'global' AND owner_person_id IS NULL)
    )
);

CREATE INDEX IF NOT EXISTS idx_memory_owner_status
    ON memory(owner_person_id, status, id DESC);
CREATE INDEX IF NOT EXISTS idx_memory_scope_status
    ON memory(scope, status, id DESC);
CREATE INDEX IF NOT EXISTS idx_memory_supersedes
    ON memory(supersedes_id);

CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts USING fts5(
    content,
    category,
    content='memory',
    content_rowid='id'
);

CREATE TRIGGER IF NOT EXISTS trg_memory_ai AFTER INSERT ON memory BEGIN
    INSERT INTO memory_fts(rowid, content, category)
    VALUES (new.id, new.content, new.category);
END;

CREATE TRIGGER IF NOT EXISTS trg_memory_au AFTER UPDATE ON memory BEGIN
    INSERT INTO memory_fts(memory_fts, rowid, content, category)
    VALUES ('delete', old.id, old.content, old.category);
    INSERT INTO memory_fts(rowid, content, category)
    VALUES (new.id, new.content, new.category);
END;

CREATE TRIGGER IF NOT EXISTS trg_memory_ad AFTER DELETE ON memory BEGIN
    INSERT INTO memory_fts(memory_fts, rowid, content, category)
    VALUES ('delete', old.id, old.content, old.category);
END;

CREATE TABLE IF NOT EXISTS memory_candidates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    content TEXT NOT NULL,
    category TEXT NOT NULL,
    importance INTEGER NOT NULL DEFAULT 3 CHECK (importance BETWEEN 1 AND 5),
    confidence REAL NOT NULL DEFAULT 0.7 CHECK (confidence >= 0.0 AND confidence <= 1.0),
    source TEXT NOT NULL DEFAULT 'reflection',
    scope TEXT NOT NULL DEFAULT 'person' CHECK (scope IN ('global', 'person')),
    owner_person_id INTEGER REFERENCES persons(id) ON DELETE RESTRICT,
    subject_person_id INTEGER REFERENCES persons(id) ON DELETE SET NULL,
    status TEXT NOT NULL DEFAULT 'quarantined' CHECK (
        status IN ('quarantined', 'approved', 'rejected')
    ),
    reason TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    reviewed_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_memory_candidates_status
    ON memory_candidates(owner_person_id, status, id DESC);

CREATE TABLE IF NOT EXISTS memory_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    memory_id INTEGER NOT NULL REFERENCES memory(id) ON DELETE CASCADE,
    action TEXT NOT NULL CHECK (action IN ('created', 'superseded', 'archived', 'deleted', 'restored')),
    old_content TEXT,
    new_content TEXT,
    actor_type TEXT NOT NULL DEFAULT 'system',
    actor_id TEXT,
    reason TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_memory_history_memory_id
    ON memory_history(memory_id, id ASC);