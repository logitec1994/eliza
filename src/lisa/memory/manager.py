from __future__ import annotations

from dataclasses import dataclass
import sqlite3
from typing import Any

from lisa.database.connection import Database
from lisa.memory.repository import (
    CandidateStatus,
    MemoryCandidateRecord,
    MemoryRecord,
    MemoryRepository,
    MemoryScope,
)

ALLOWED_CATEGORIES: set[str] = {
    "profile",
    "preference",
    "fact",
    "decision",
    "project",
    "routine",
    "relationship",
    "temporary",
}


@dataclass(frozen=True)
class CandidateIntakeResult:
    candidate: MemoryCandidateRecord | None
    duplicate_of: MemoryRecord | None
    contradicts: list[MemoryRecord]


class MemoryManager:
    def __init__(
        self,
        db: Database,
        repo: MemoryRepository | None = None,
        allowed_categories: set[str] | None = None,
    ) -> None:
        self._db = db
        self._repo = repo or MemoryRepository()
        self._categories = allowed_categories or ALLOWED_CATEGORIES

    def _validate_category(self, category: str) -> None:
        if category not in self._categories:
            raise ValueError(f"Unsupported memory category: {category}")

    def find_duplicate(
        self,
        conn: sqlite3.Connection,
        *,
        person_id: int,
        content: str,
        scope: MemoryScope = "person",
    ) -> MemoryRecord | None:
        normalized = " ".join(content.lower().split())
        if not normalized:
            return None
        for rec in self._repo.search_visible(conn, person_id=person_id, limit=50):
            if rec.scope != scope:
                continue
            existing_norm = " ".join(rec.content.lower().split())
            if existing_norm == normalized or (
                len(normalized) >= 12 and (normalized in existing_norm or existing_norm in normalized)
            ):
                return rec
        return None

    def find_contradictions(
        self,
        conn: sqlite3.Connection,
        *,
        person_id: int,
        content: str,
        category: str,
    ) -> list[MemoryRecord]:
        lower = content.lower()
        negation_markers = ("не ", "больше не", "отменил", "перестал", "вместо")
        has_negation = any(m in lower for m in negation_markers)
        if not has_negation:
            return []

        tokens = [
            t
            for t in lower.replace("не", " ").split()
            if len(t) >= 4 and t not in ("больше", "вместо", "теперь", "очень")
        ]
        if not tokens:
            return []

        matches: list[MemoryRecord] = []
        for rec in self._repo.search_visible(conn, person_id=person_id, category=category, limit=30):
            rec_lower = rec.content.lower()
            if any(tok in rec_lower for tok in tokens):
                matches.append(rec)
        return matches

    def remember_explicit(
        self,
        *,
        person_id: int,
        content: str,
        category: str = "fact",
        scope: MemoryScope = "person",
        subject_person_id: int | None = None,
        importance: int = 4,
        confidence: float = 1.0,
        supersedes_id: int | None = None,
        expires_at: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> tuple[MemoryRecord, list[MemoryRecord]]:
        self._validate_category(category)
        owner_id = person_id if scope == "person" else None
        with self._db.transaction() as conn:
            contradictions = self.find_contradictions(
                conn, person_id=person_id, content=content, category=category
            )
            record = self._repo.insert_memory(
                conn,
                content=content.strip(),
                category=category,
                source="explicit_user",
                scope=scope,
                owner_person_id=owner_id,
                subject_person_id=subject_person_id,
                importance=importance,
                confidence=confidence,
                supersedes_id=supersedes_id,
                expires_at=expires_at,
                metadata=metadata,
                actor_type="user",
                actor_id=str(person_id),
            )
        return record, contradictions

    def propose_candidate(
        self,
        *,
        person_id: int,
        content: str,
        category: str = "fact",
        source: str = "reflection",
        scope: MemoryScope = "person",
        subject_person_id: int | None = None,
        importance: int = 3,
        confidence: float = 0.75,
        reason: str | None = None,
    ) -> CandidateIntakeResult:
        self._validate_category(category)
        owner_id = person_id if scope == "person" else None
        with self._db.transaction() as conn:
            dup = self.find_duplicate(
                conn, person_id=person_id, content=content, scope=scope
            )
            contradictions = self.find_contradictions(
                conn, person_id=person_id, content=content, category=category
            )
            if dup is not None:
                return CandidateIntakeResult(
                    candidate=None, duplicate_of=dup, contradicts=contradictions
                )

            normalized = " ".join(content.lower().split())
            q_rows = conn.execute(
                """
                SELECT * FROM memory_candidates
                WHERE status = 'quarantined'
                  AND scope = ?
                  AND (? IS NULL OR owner_person_id = ?)
                ORDER BY id DESC
                LIMIT 50;
                """,
                (scope, owner_id, owner_id),
            ).fetchall()
            for q_row in q_rows:
                q_cand = self._repo._row_to_candidate(q_row)
                q_norm = " ".join(q_cand.content.lower().split())
                if q_norm == normalized:
                    return CandidateIntakeResult(
                        candidate=None, duplicate_of=None, contradicts=contradictions
                    )

            cand = self._repo.create_candidate(
                conn,
                content=content.strip(),
                category=category,
                source=source,
                scope=scope,
                owner_person_id=owner_id,
                subject_person_id=subject_person_id,
                importance=importance,
                confidence=confidence,
                reason=reason,
            )
            return CandidateIntakeResult(
                candidate=cand, duplicate_of=None, contradicts=contradictions
            )

    def approve_candidate(
        self,
        *,
        candidate_id: int,
        requester_person_id: int,
        supersedes_id: int | None = None,
    ) -> MemoryRecord | None:
        with self._db.transaction() as conn:
            return self._repo.review_candidate(
                conn,
                candidate_id=candidate_id,
                approve=True,
                requester_person_id=requester_person_id,
                supersedes_id=supersedes_id,
            )

    def reject_candidate(self, *, candidate_id: int, requester_person_id: int) -> None:
        with self._db.transaction() as conn:
            self._repo.review_candidate(
                conn,
                candidate_id=candidate_id,
                approve=False,
                requester_person_id=requester_person_id,
            )

    def correct_memory(
        self,
        *,
        person_id: int,
        old_memory_id: int,
        new_content: str,
        category: str | None = None,
        importance: int = 4,
    ) -> MemoryRecord:
        with self._db.transaction() as conn:
            existing = self._repo.get_memory(
                conn, memory_id=old_memory_id, requester_person_id=person_id
            )
            if existing is None:
                raise KeyError(f"Memory #{old_memory_id} not found for person {person_id}")
            resolved_cat = category or existing.category
            self._validate_category(resolved_cat)
            return self._repo.insert_memory(
                conn,
                content=new_content.strip(),
                category=resolved_cat,
                source="user_correction",
                scope=existing.scope,
                owner_person_id=existing.owner_person_id,
                subject_person_id=existing.subject_person_id,
                importance=importance,
                confidence=1.0,
                supersedes_id=existing.id,
                actor_type="user",
                actor_id=str(person_id),
            )

    def delete_memory(self, *, person_id: int, memory_id: int) -> bool:
        with self._db.transaction() as conn:
            return self._repo.set_status(
                conn,
                memory_id=memory_id,
                status="deleted",
                requester_person_id=person_id,
                actor_type="user",
                actor_id=str(person_id),
            )

    def search(
        self,
        *,
        person_id: int,
        query: str | None = None,
        category: str | None = None,
        limit: int = 15,
    ) -> list[MemoryRecord]:
        with self._db.connect() as conn:
            return self._repo.search_visible(
                conn, person_id=person_id, query=query, category=category, limit=limit
            )