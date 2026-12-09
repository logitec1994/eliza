from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from lisa.database.connection import Database
from lisa.observability.audit import AuditLogger
from lisa.database.migrations import apply_migrations


def collect_diagnostics(db: Database, *, recent_audit_limit: int = 10) -> dict[str, Any]:
    with db.transaction() as conn:
        apply_migrations(conn)
        tables = {
            str(r["name"])
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table';"
            ).fetchall()
        }
        schema_version = 0
        if "schema_migrations" in tables:
            cols = [
                str(r["name"])
                for r in conn.execute("PRAGMA table_info(schema_migrations);").fetchall()
            ]
            for col in ("version", "migration_id", "id"):
                if col in cols:
                    row = conn.execute(
                        f"SELECT COALESCE(MAX({col}), 0) AS ver FROM schema_migrations;"
                    ).fetchone()
                    schema_version = int(row["ver"]) if row else 0
                    break
        if schema_version == 0:
            schema_version = int(conn.execute("PRAGMA user_version;").fetchone()[0])

        journal_mode = str(conn.execute("PRAGMA journal_mode;").fetchone()[0])

        task_counts = {
            str(r["status"]): int(r["cnt"])
            for r in conn.execute(
                "SELECT status, COUNT(*) AS cnt FROM tasks GROUP BY status;"
            ).fetchall()
        }
        event_counts = {
            str(r["status"]): int(r["cnt"])
            for r in conn.execute(
                "SELECT status, COUNT(*) AS cnt FROM events GROUP BY status;"
            ).fetchall()
        }
        session_counts = {
            str(r["state"]): int(r["cnt"])
            for r in conn.execute(
                "SELECT state, COUNT(*) AS cnt FROM agent_sessions GROUP BY state;"
            ).fetchall()
        }
        pending_q_row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM pending_questions WHERE status = 'pending';"
        ).fetchone()
        pending_questions = int(pending_q_row["cnt"]) if pending_q_row else 0

    recent_audit = [
        {
            "id": e.id,
            "action": e.action,
            "actor_type": e.actor_type,
            "person_id": e.person_id,
            "task_id": e.task_id,
            "session_id": e.session_id,
            "details": e.details,
            "created_at": e.created_at,
        }
        for e in AuditLogger(db).recent(limit=recent_audit_limit)
    ]

    return {
        "schema_version": schema_version,
        "journal_mode": journal_mode,
        "tasks_by_status": task_counts,
        "events_by_status": event_counts,
        "agent_sessions_by_state": session_counts,
        "pending_questions_count": pending_questions,
        "recent_audit": recent_audit,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Lisa diagnostics CLI")
    parser.add_argument("--db", required=True, type=Path, help="Path to SQLite database")
    parser.add_argument("--audit-limit", type=int, default=10, help="Recent audit entries")
    args = parser.parse_args(argv)

    db = Database(args.db)
    report = collect_diagnostics(db, recent_audit_limit=args.audit_limit)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())