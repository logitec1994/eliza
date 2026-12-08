from pathlib import Path

from lisa.database.connection import Database
from lisa.database.migrations import apply_migrations
from lisa.database.repositories.identity import IdentityRepository
from lisa.memory.manager import MemoryManager


def test_memory_isolation_quarantine_supersedes_and_search(tmp_path: Path) -> None:
    db = Database(tmp_path / "lisa.sqlite3")
    with db.transaction() as conn:
        apply_migrations(conn)

    ident = IdentityRepository()
    with db.transaction() as conn:
        p1, _ = ident.get_or_create_for_external_user(
            conn, platform="telegram", external_user_id="100", display_name="Person 1"
        )
        p2, _ = ident.get_or_create_for_external_user(
            conn, platform="telegram", external_user_id="200", display_name="Person 2"
        )

    mem = MemoryManager(db)

    # Personal memory for p1 + global memory
    m1, _ = mem.remember_explicit(
        person_id=p1.id,
        content="Любимый редактор: neovim на NixOS",
        category="preference",
        scope="person",
    )
    mem.remember_explicit(
        person_id=p1.id,
        content="SQLite работает в режиме WAL",
        category="fact",
        scope="global",
    )

    visible_p2 = mem.search(person_id=p2.id)
    assert any("SQLite работает в режиме WAL" in r.content for r in visible_p2)
    assert all("neovim" not in r.content for r in visible_p2)

    # Candidate stays quarantined until approved; duplicates are caught
    proposal = mem.propose_candidate(
        person_id=p1.id,
        content="Предпочитает локальный llama.cpp",
        category="preference",
        reason="Упомянуто в разговоре",
    )
    assert proposal.candidate is not None
    assert mem.search(person_id=p1.id, query="llama") == []

    dup_check = mem.propose_candidate(
        person_id=p1.id,
        content="Предпочитает локальный llama.cpp",
        category="preference",
    )
    assert dup_check.candidate is None
    assert dup_check.duplicate_of is None  # still quarantined, not active yet

    approved = mem.approve_candidate(
        candidate_id=proposal.candidate.id, requester_person_id=p1.id
    )
    assert approved is not None
    assert approved.status == "active"

    # Correction archives old record and links supersedes_id
    m1_v2 = mem.correct_memory(
        person_id=p1.id,
        old_memory_id=m1.id,
        new_content="Любимый редактор: helix на NixOS",
    )
    assert m1_v2.supersedes_id == m1.id

    with db.connect() as conn:
        old_row = conn.execute("SELECT status FROM memory WHERE id = ?;", (m1.id,)).fetchone()
        hist_cnt = conn.execute(
            "SELECT COUNT(*) FROM memory_history WHERE memory_id IN (?, ?);", (m1.id, m1_v2.id)
        ).fetchone()[0]
    assert old_row["status"] == "superseded"
    assert hist_cnt >= 3

    found = mem.search(person_id=p1.id, query="helix")
    assert len(found) == 1
    assert found[0].id == m1_v2.id