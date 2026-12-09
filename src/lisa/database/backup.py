from __future__ import annotations

import argparse
import logging
import sys
from collections.abc import Sequence
from pathlib import Path

from lisa.core.config import load_settings
from lisa.database.connection import Database
from lisa.monitoring.logging import setup_logging
from lisa.observability.audit import AuditLogger

logger = logging.getLogger("lisa.database.backup")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Create, validate, and restore Lisa SQLite backups"
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    create = subparsers.add_parser("create", help="Create an online backup of the configured DB")
    create.add_argument("--directory", type=Path, default=Path("data/backups"))

    check = subparsers.add_parser("check", help="Run integrity and schema checks on a database")
    check.add_argument("path", type=Path)

    restore = subparsers.add_parser("restore", help="Restore a backup into a new database file")
    restore.add_argument("--source", type=Path, required=True)
    restore.add_argument("--destination", type=Path, required=True)
    restore.add_argument(
        "--confirm-app-stopped",
        action="store_true",
        help="Acknowledge Telegram polling, Worker, and Dispatcher are stopped",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        settings = load_settings(require_bot_token=False)
    except Exception as exc:
        print(f"[CONFIG ERROR] {exc}", file=sys.stderr)
        return 2

    setup_logging(settings.app.log_path)
    database = Database(settings.app.database_path)
    audit = AuditLogger(database)
    try:
        if args.command == "create":
            result = database.create_backup(args.directory)
            audit.record(
                action="database.backup.succeeded",
                entity_type="database_backup",
                entity_id=str(result),
                details={"schema_version": database.schema_version()},
            )
        elif args.command == "check":
            result = args.path.expanduser().resolve()
            Database.integrity_check(result)
            schema_version = Database(result).schema_version()
            if schema_version <= 0:
                raise ValueError("Database contains no applied schema migrations")
            audit.record(
                action="database.backup.checked",
                entity_type="database_backup",
                entity_id=str(result),
                details={"schema_version": schema_version},
            )
        else:
            if not args.confirm_app_stopped:
                raise ValueError(
                    "Stop the app and pass --confirm-app-stopped before restoring a database"
                )
            result = Database.restore_from(args.source, args.destination)
            restored_db = Database(result)
            audit.record(
                action="database.restore.succeeded",
                entity_type="database_restore",
                entity_id=str(result),
                details={"schema_version": restored_db.schema_version()},
            )
    except Exception as exc:
        logger.exception(
            "Database backup operation failed",
            extra={"component": "database", "event_type": f"database.{args.command}.failed"},
        )
        try:
            audit.record(
                action=f"database.{args.command}.failed",
                entity_type="database_backup",
                details={"error_type": type(exc).__name__},
            )
        except Exception:
            logger.exception(
                "Failed to write database operation failure to audit log",
                extra={"component": "database", "event_type": "database.audit.failed"},
            )
        print(f"[DATABASE ERROR] {exc}", file=sys.stderr)
        return 1

    print(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
