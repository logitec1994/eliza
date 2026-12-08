from __future__ import annotations

from dataclasses import dataclass
import sqlite3


@dataclass(frozen=True)
class PersonRecord:
    id: int
    display_name: str
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class UserIdentityRecord:
    id: int
    person_id: int
    platform: str
    external_user_id: str
    is_active: bool
    created_at: str


class IdentityRepository:
    def get_or_create_for_external_user(
        self,
        conn: sqlite3.Connection,
        *,
        platform: str,
        external_user_id: str,
        display_name: str | None = None,
    ) -> tuple[PersonRecord, UserIdentityRecord]:
        row = conn.execute(
            """
            SELECT u.id AS user_id, u.person_id, u.platform, u.external_user_id,
                   u.is_active, u.created_at AS user_created_at,
                   p.display_name, p.created_at AS person_created_at, p.updated_at
            FROM users u
            JOIN persons p ON p.id = u.person_id
            WHERE u.platform = ? AND u.external_user_id = ?;
            """,
            (platform, external_user_id),
        ).fetchone()

        if row is not None:
            person = PersonRecord(
                id=int(row["person_id"]),
                display_name=str(row["display_name"]),
                created_at=str(row["person_created_at"]),
                updated_at=str(row["updated_at"]),
            )
            user = UserIdentityRecord(
                id=int(row["user_id"]),
                person_id=int(row["person_id"]),
                platform=str(row["platform"]),
                external_user_id=str(row["external_user_id"]),
                is_active=bool(row["is_active"]),
                created_at=str(row["user_created_at"]),
            )
            return person, user

        resolved_name = display_name or f"{platform}:{external_user_id}"
        person_cur = conn.execute(
            "INSERT INTO persons (display_name) VALUES (?);",
            (resolved_name,),
        )
        person_id = int(person_cur.lastrowid)

        user_cur = conn.execute(
            "INSERT INTO users (person_id, platform, external_user_id, is_active) VALUES (?, ?, ?, 1);",
            (person_id, platform, external_user_id),
        )
        user_id = int(user_cur.lastrowid)

        person_row = conn.execute("SELECT * FROM persons WHERE id = ?;", (person_id,)).fetchone()
        user_row = conn.execute("SELECT * FROM users WHERE id = ?;", (user_id,)).fetchone()
        assert person_row is not None and user_row is not None

        return (
            PersonRecord(
                id=int(person_row["id"]),
                display_name=str(person_row["display_name"]),
                created_at=str(person_row["created_at"]),
                updated_at=str(person_row["updated_at"]),
            ),
            UserIdentityRecord(
                id=int(user_row["id"]),
                person_id=int(user_row["person_id"]),
                platform=str(user_row["platform"]),
                external_user_id=str(user_row["external_user_id"]),
                is_active=bool(user_row["is_active"]),
                created_at=str(user_row["created_at"]),
            ),
        )

    def link_external_user(
        self,
        conn: sqlite3.Connection,
        *,
        person_id: int,
        platform: str,
        external_user_id: str,
    ) -> UserIdentityRecord:
        cur = conn.execute(
            "INSERT INTO users (person_id, platform, external_user_id, is_active) VALUES (?, ?, ?, 1);",
            (person_id, platform, external_user_id),
        )
        row = conn.execute("SELECT * FROM users WHERE id = ?;", (int(cur.lastrowid),)).fetchone()
        assert row is not None
        return UserIdentityRecord(
            id=int(row["id"]),
            person_id=int(row["person_id"]),
            platform=str(row["platform"]),
            external_user_id=str(row["external_user_id"]),
            is_active=bool(row["is_active"]),
            created_at=str(row["created_at"]),
        )