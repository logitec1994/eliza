from __future__ import annotations

from dataclasses import dataclass
import json
import re
import sqlite3
from typing import Any, Literal

MemoryScope = Literal["global", "person"]
MemoryStatus = Literal["active", "superseded", "archived", "deleted"]
CandidateStatus = Literal["quarantined", "approved", "rejected"]


@dataclass(frozen=True)
class MemoryRecord:
    id: int
    content: str
    category: str
    importance: int
    confidence: float
    source: str
    scope: MemoryScope
    owner_person_id: int | None
    subject_person_id: int | None
    supersedes_id: int | None
    status: MemoryStatus
    metadata: dict[str, Any]
    expires_at: str | None
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class MemoryCandidateRecord:
    id: int
    content: str
    category: str
    importance: int
    confidence: float
    source: str
    scope: MemoryScope
    owner_person_id: int | None
    subject_person_id: int | None
    status: CandidateStatus
    reason: str | None
    created_at: str
    reviewed_at: str | None


class MemoryRepository:
    def _row_to_memory(self, row: sqlite3.Row) -> MemoryRecord:
        try:
            meta = json.loads(str(row["metadata_json"] or "{}"))
        except json.JSONDecodeError:
            meta = {}
        return MemoryRecord(
            id=int(row["id"]),
            content=str(row["content"]),
            category=str(row["category"]),
            importance=int(row["importance"]),
            confidence=float(row["confidence"]),
            source=str(row["source"]),
            scope=str(row["scope"]),  # type: ignore[arg-type]
            owner_person_id=int(row["owner_person_id"])
            if row["owner_person_id"] is not None
            else None,
            subject_person_id=int(row["subject_person_id"])
            if row["subject_person_id"] is not None
            else None,
            supersedes_id=int(row["supersedes_id"])
            if row["supersedes_id"] is not None
            else None,
            status=str(row["status"]),  # type: ignore[arg-type]
            metadata=meta if isinstance(meta, dict) else {},
            expires_at=str(row["expires_at"]) if row["expires_at"] is not None else None,
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        )

    def _row_to_candidate(self, row: sqlite3.Row) -> MemoryCandidateRecord:
        return MemoryCandidateRecord(
            id=int(row["id"]),
            content=str(row["content"]),
            category=str(row["category"]),
            importance=int(row["importance"]),
            confidence=float(row["confidence"]),
            source=str(row["source"]),
            scope=str(row["scope"]),  # type: ignore[arg-type]
            owner_person_id=int(row["owner_person_id"])
            if row["owner_person_id"] is not None
            else None,
            subject_person_id=int(row["subject_person_id"])
            if row["subject_person_id"] is not None
            else None,
            status=str(row["status"]),  # type: ignore[arg-type]
            reason=str(row["reason"]) if row["reason"] is not None else None,
            created_at=str(row["created_at"]),
            reviewed_at=str(row["reviewed_at"]) if row["reviewed_at"] is not None else None,
        )

    def _log_history(
        self,
        conn: sqlite3.Connection,
        *,
        memory_id: int,
        action: str,
        old_content: str | None,
        new_content: str | None,
        actor_type: str,
        actor_id: str | None = None,
        reason: str | None = None,
    ) -> None:
        conn.execute(
            """
            INSERT INTO memory_history (
                memory_id, action, old_content, new_content, actor_type, actor_id, reason
            ) VALUES (?, ?, ?, ?, ?, ?, ?);
            """,
            (memory_id, action, old_content, new_content, actor_type, actor_id, reason),
        )

    def _has_cycle(
        self, conn: sqlite3.Connection, *, start_id: int, target_supersedes_id: int
    ) -> bool:
        visited: set[int] = {start_id}
        current: int | None = target_supersedes_id
        while current is not None:
            if current in visited:
                return True
            visited.add(current)
            row = conn.execute(
                "SELECT supersedes_id FROM memory WHERE id = ?;", (current,)
            ).fetchone()
            if row is None or row["supersedes_id"] is None:
                break
            current = int(row["supersedes_id"])
        return False

    def insert_memory(
        self,
        conn: sqlite3.Connection,
        *,
        content: str,
        category: str,
        source: str,
        scope: MemoryScope = "person",
        owner_person_id: int | None = None,
        subject_person_id: int | None = None,
        importance: int = 3,
        confidence: float = 0.85,
        supersedes_id: int | None = None,
        expires_at: str | None = None,
        metadata: dict[str, Any] | None = None,
        actor_type: str = "user",
        actor_id: str | None = None,
    ) -> MemoryRecord:
        if scope == "person" and owner_person_id is None:
            raise ValueError("owner_person_id is required when scope='person'")
        if scope == "global" and owner_person_id is not None:
            raise ValueError("owner_person_id must be None when scope='global'")

        if supersedes_id is not None:
            prev = conn.execute(
                "SELECT id, content, scope, owner_person_id, status FROM memory WHERE id = ?;",
                (supersedes_id,),
            ).fetchone()
            if prev is None:
                raise KeyError(f"Superseded memory record {supersedes_id} not found")
            if str(prev["scope"]) != scope or prev["owner_person_id"] != owner_person_id:
                raise ValueError("supersedes_id must belong to the same scope and owner_person_id")

        cur = conn.execute(
            """
            INSERT INTO memory (
                content, category, importance, confidence, source,
                scope, owner_person_id, subject_person_id, supersedes_id,
                status, metadata_json, expires_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?);
            """,
            (
                content,
                category,
                importance,
                confidence,
                source,
                scope,
                owner_person_id,
                subject_person_id,
                supersedes_id,
                json.dumps(metadata or {}, ensure_ascii=False),
                expires_at,
            ),
        )
        new_id = int(cur.lastrowid)

        if supersedes_id is not None:
            if self._has_cycle(conn, start_id=new_id, target_supersedes_id=supersedes_id):
                raise ValueError("Cycle detected in supersedes_id chain")
            prev_row = conn.execute(
                "SELECT content FROM memory WHERE id = ?;", (supersedes_id,)
            ).fetchone()
            assert prev_row is not None
            conn.execute(
                """
                UPDATE memory
                SET status = 'superseded',
                    updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                WHERE id = ?;
                """,
                (supersedes_id,),
            )
            self._log_history(
                conn,
                memory_id=supersedes_id,
                action="superseded",
                old_content=str(prev_row["content"]),
                new_content=content,
                actor_type=actor_type,
                actor_id=actor_id,
                reason=f"Superseded by memory #{new_id}",
            )

        self._log_history(
            conn,
            memory_id=new_id,
            action="created",
            old_content=None,
            new_content=content,
            actor_type=actor_type,
            actor_id=actor_id,
            reason=f"source={source}",
        )

        row = conn.execute("SELECT * FROM memory WHERE id = ?;", (new_id,)).fetchone()
        assert row is not None
        return self._row_to_memory(row)

    def get_memory(
        self,
        conn: sqlite3.Connection,
        *,
        memory_id: int,
        requester_person_id: int | None = None,
    ) -> MemoryRecord | None:
        row = conn.execute("SELECT * FROM memory WHERE id = ?;", (memory_id,)).fetchone()
        if row is None:
            return None
        rec = self._row_to_memory(row)
        if rec.scope == "person":
            if requester_person_id is None or rec.owner_person_id != requester_person_id:
                return None
        return rec

    def set_status(
        self,
        conn: sqlite3.Connection,
        *,
        memory_id: int,
        status: Literal["archived", "deleted"],
        requester_person_id: int | None = None,
        actor_type: str = "user",
        actor_id: str | None = None,
    ) -> bool:
        rec = self.get_memory(conn, memory_id=memory_id, requester_person_id=requester_person_id)
        if rec is None:
            return False
        conn.execute(
            """
            UPDATE memory
            SET status = ?,
                updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
            WHERE id = ?;
            """,
            (status, memory_id),
        )
        self._log_history(
            conn,
            memory_id=memory_id,
            action=status,
            old_content=rec.content,
            new_content=rec.content,
            actor_type=actor_type,
            actor_id=actor_id,
        )
        return True

    def search_visible(
        self,
        conn: sqlite3.Connection,
        *,
        person_id: int,
        query: str | None = None,
        category: str | None = None,
        limit: int = 15,
    ) -> list[MemoryRecord]:
        base_filter = """
            status = 'active'
            AND (expires_at IS NULL OR expires_at > strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
            AND (
                (scope = 'person' AND owner_person_id = ?)
                OR (scope = 'global' AND owner_person_id IS NULL)
            )
        """
        params: list[Any] = [person_id]
        if category:
            base_filter += " AND category = ?"
            params.append(category)

        if query and query.strip():
            tokens = re.findall(r"[\w\u0400-\u04ff]+", query.lower())
            if tokens:
                fts_expr = " OR ".join(f'"{t}"' for t in tokens[:8])
                try:
                    fts_rows = conn.execute(
                        f"""
                        SELECT m.*
                        FROM memory m
                        JOIN memory_fts ON memory_fts.rowid = m.id
                        WHERE memory_fts MATCH ?
                          AND {base_filter}
                        ORDER BY m.importance DESC, m.id DESC
                        LIMIT ?;
                        """,
                        [fts_expr, *params, limit],
                    ).fetchall()
                    if fts_rows:
                        return [self._row_to_memory(r) for r in fts_rows]
                except sqlite3.OperationalError:
                    pass

            like_clauses = " OR ".join("LOWER(content) LIKE ?" for _ in tokens[:8])
            if like_clauses:
                base_filter += f" AND ({like_clauses})"
                params.extend(f"%{t}%" for t in tokens[:8])

        sql = f"""
            SELECT * FROM memory
            WHERE {base_filter}
            ORDER BY importance DESC, id DESC
            LIMIT ?;
        """
        params.append(limit)
        rows = conn.execute(sql, params).fetchall()
        return [self._row_to_memory(r) for r in rows]

    def create_candidate(
        self,
        conn: sqlite3.Connection,
        *,
        content: str,
        category: str,
        source: str = "reflection",
        scope: MemoryScope = "person",
        owner_person_id: int | None = None,
        subject_person_id: int | None = None,
        importance: int = 3,
        confidence: float = 0.7,
        reason: str | None = None,
    ) -> MemoryCandidateRecord:
        if scope == "person" and owner_person_id is None:
            raise ValueError("owner_person_id is required when scope='person'")
        if scope == "global" and owner_person_id is not None:
            raise ValueError("owner_person_id must be None when scope='global'")

        cur = conn.execute(
            """
            INSERT INTO memory_candidates (
                content, category, importance, confidence, source,
                scope, owner_person_id, subject_person_id, status, reason
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'quarantined', ?);
            """,
            (
                content,
                category,
                importance,
                confidence,
                source,
                scope,
                owner_person_id,
                subject_person_id,
                reason,
            ),
        )
        row = conn.execute(
            "SELECT * FROM memory_candidates WHERE id = ?;", (int(cur.lastrowid),)
        ).fetchone()
        assert row is not None
        return self._row_to_candidate(row)

    def review_candidate(
        self,
        conn: sqlite3.Connection,
        *,
        candidate_id: int,
        approve: bool,
        requester_person_id: int | None = None,
        supersedes_id: int | None = None,
    ) -> MemoryRecord | None:
        row = conn.execute(
            "SELECT * FROM memory_candidates WHERE id = ?;", (candidate_id,)
        ).fetchone()
        if row is None:
            raise KeyError(f"Candidate {candidate_id} not found")
        cand = self._row_to_candidate(row)
        if cand.status != "quarantined":
            raise ValueError(f"Candidate {candidate_id} is already {cand.status}")
        if (
            cand.scope == "person"
            and requester_person_id is not None
            and cand.owner_person_id != requester_person_id
        ):
            raise PermissionError("Cannot review candidate belonging to another person")

        new_status = "approved" if approve else "rejected"
        conn.execute(
            """
            UPDATE memory_candidates
            SET status = ?,
                reviewed_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
            WHERE id = ?;
            """,
            (new_status, candidate_id),
        )
        if not approve:
            return None

        return self.insert_memory(
            conn,
            content=cand.content,
            category=cand.category,
            source=cand.source,
            scope=cand.scope,
            owner_person_id=cand.owner_person_id,
            subject_person_id=cand.subject_person_id,
            importance=cand.importance,
            confidence=cand.confidence,
            supersedes_id=supersedes_id,
            actor_type="user_confirmation",
            actor_id=str(requester_person_id) if requester_person_id is not None else None,
        )