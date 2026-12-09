from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from lisa.database.connection import Database
from lisa.database.migrations import apply_migrations
from lisa.database.repositories.identity import IdentityRepository
from lisa.observability.audit import AuditLogger
from lisa.security.confirmations import ConfirmationManager
from lisa.tools.base import Tool
from lisa.tools.router import ToolRegistry, ToolRouter


def _person_id(db: Database, external_id: str) -> int:
    repo = IdentityRepository()
    with db.transaction() as conn:
        person, _ = repo.get_or_create_for_external_user(
            conn,
            platform="telegram",
            external_user_id=external_id,
        )
    return person.id


def test_confirmation_is_owner_bound_expiring_single_use_and_audited(tmp_path: Path) -> None:
    db = Database(tmp_path / "lisa.sqlite3")
    with db.transaction() as conn:
        apply_migrations(conn)
    owner = _person_id(db, "101")
    other_person = _person_id(db, "202")
    audit = AuditLogger(db)
    manager = ConfirmationManager(db, audit, ttl_seconds=60)
    now = datetime(2026, 12, 9, 12, tzinfo=UTC)

    confirmation_id = manager.request(
        person_id=owner,
        action_type="send_message",
        risk_level="HIGH",
        summary="Send the message to the specified recipient",
        payload={"recipient": "Alex", "text": "Hello"},
        now=now,
    )

    assert manager.decide(
        confirmation_id=confirmation_id,
        person_id=other_person,
        approve=True,
        now=now,
    ).status == "not_found"

    approved = manager.decide(
        confirmation_id=confirmation_id,
        person_id=owner,
        approve=True,
        now=now + timedelta(seconds=1),
    )
    assert approved.status == "approved"
    assert approved.payload == {"recipient": "Alex", "text": "Hello"}
    assert manager.decide(
        confirmation_id=confirmation_id,
        person_id=owner,
        approve=True,
        now=now + timedelta(seconds=2),
    ).status == "already_decided"

    expired_id = manager.request(
        person_id=owner,
        action_type="modify_file",
        risk_level="HIGH",
        summary="Modify a specific file",
        now=now,
    )
    assert manager.decide(
        confirmation_id=expired_id,
        person_id=owner,
        approve=True,
        now=now + timedelta(seconds=60),
    ).status == "expired"
    cancelled_id = manager.request(
        person_id=owner,
        action_type="delete_data",
        risk_level="HIGH",
        summary="Delete selected data",
        now=now,
    )
    assert manager.cancel(
        confirmation_id=cancelled_id,
        person_id=owner,
        now=now + timedelta(seconds=2),
    ).status == "cancelled"

    actions = [entry.action for entry in audit.recent(limit=20)]
    assert "confirmation.requested" in actions
    assert "confirmation.approved" in actions
    assert "confirmation.expired" in actions
    assert "confirmation.cancelled" in actions


class DangerousTool(Tool):
    name = "send_message"
    description = "Send an external message"
    risk_level = "HIGH"
    required_args = ("recipient", "text")
    parameters_schema = {
        "type": "object",
        "properties": {"recipient": {"type": "string"}, "text": {"type": "string"}},
        "required": ["recipient", "text"],
        "additionalProperties": False,
    }

    def __init__(self) -> None:
        self.executed: list[dict[str, Any]] = []

    async def execute(self, arguments: dict[str, Any]) -> dict[str, bool]:
        self.executed.append(arguments)
        return {"sent": True}


@pytest.mark.asyncio
async def test_tool_execution_requires_matching_one_time_confirmation(tmp_path: Path) -> None:
    db = Database(tmp_path / "router.sqlite3")
    with db.transaction() as conn:
        apply_migrations(conn)
    person_id = _person_id(db, "303")
    audit = AuditLogger(db)
    confirmation_manager = ConfirmationManager(db, audit)
    tool = DangerousTool()
    registry = ToolRegistry()
    registry.register(tool, agent_id="sender")
    other_agent_tool = DangerousTool()
    registry.register(other_agent_tool, agent_id="other")
    router = ToolRouter(
        registry,
        confirmation_manager=confirmation_manager,
        audit_logger=audit,
    )
    args = {"recipient": "Alex", "text": "Hello"}

    pending = await router.call(
        "send_message", args, agent_id="sender", person_id=person_id
    )
    assert pending["error"]["code"] == "CONFIRMATION_REQUIRED"
    confirmation_id = pending["metadata"]["confirmation_id"]
    assert tool.executed == []

    premature = await router.call(
        "send_message",
        args,
        agent_id="sender",
        person_id=person_id,
        confirmation_id=confirmation_id,
    )
    assert premature["error"]["code"] == "CONFIRMATION_INVALID"
    confirmation_manager.decide(
        confirmation_id=confirmation_id,
        person_id=person_id,
        approve=True,
    )
    cross_agent = await router.call(
        "send_message",
        args,
        agent_id="other",
        person_id=person_id,
        confirmation_id=confirmation_id,
    )
    assert cross_agent["error"]["code"] == "CONFIRMATION_INVALID"
    assert other_agent_tool.executed == []

    changed_args = {"recipient": "Alex", "text": "Different message"}
    mismatch = await router.call(
        "send_message",
        changed_args,
        agent_id="sender",
        person_id=person_id,
        confirmation_id=confirmation_id,
    )
    assert mismatch["error"]["code"] == "CONFIRMATION_INVALID"
    assert tool.executed == []

    done = await router.call(
        "send_message",
        args,
        agent_id="sender",
        person_id=person_id,
        confirmation_id=confirmation_id,
    )
    assert done["ok"] is True
    assert tool.executed == [args]

    replay = await router.call(
        "send_message",
        args,
        agent_id="sender",
        person_id=person_id,
        confirmation_id=confirmation_id,
    )
    assert replay["error"]["code"] == "CONFIRMATION_INVALID"
    assert len(tool.executed) == 1

    class ForbiddenTool(DangerousTool):
        name = "forbidden_tool"
        forbidden = True

    forbidden_tool = ForbiddenTool()
    registry.register(forbidden_tool, agent_id="sender")
    forbidden = await router.call(
        "forbidden_tool",
        args,
        agent_id="sender",
        person_id=person_id,
        confirmation_id=confirmation_id,
    )
    assert forbidden["error"]["code"] == "ACTION_FORBIDDEN"
    assert forbidden_tool.executed == []
    assert any(entry.action == "tool.permission_denied" for entry in audit.recent(limit=20))
