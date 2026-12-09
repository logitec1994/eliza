from __future__ import annotations

import asyncio
import logging
import sys

from aiogram import Bot

from lisa.core.config import Settings, load_settings
from lisa.core.exceptions import ConfigurationError
from lisa.database.connection import Database
from lisa.database.migrations import apply_migrations
from lisa.dialogue.context_builder import ContextBuilder
from lisa.dialogue.manager import DialogueManager
from lisa.llm.openai_compatible import OpenAICompatibleProvider
from lisa.observability.audit import AuditLogger
from lisa.observability.logging import configure_logging
from lisa.security.confirmations import ConfirmationManager
from lisa.telegram.bot import create_telegram_dispatcher
from lisa.tools.confirmation_demo import ConfirmationDemoTool
from lisa.tools.router import ToolRegistry, ToolRouter, UtcTimeTool


def create_tool_registry(*, enable_confirmation_demo: bool = False) -> ToolRegistry:
    registry = ToolRegistry()
    registry.register(UtcTimeTool(), agent_id="lisa")
    if enable_confirmation_demo:
        registry.register(ConfirmationDemoTool(), agent_id="lisa")
    return registry


async def run_bot(settings: Settings) -> None:
    if not settings.telegram_bot_token:
        raise ConfigurationError("Environment variable TELEGRAM_BOT_TOKEN is required")
    configure_logging(json_logs=True)
    db = Database(settings.app.database_path)
    with db.transaction() as conn:
        version = apply_migrations(conn)
    audit = AuditLogger(db)
    audit.record(
        action="bot.startup",
        actor_type="process",
        details={"schema_version": version},
    )
    logger = logging.getLogger("lisa.bot")
    logger.info("Bot started on schema v%s", version)

    llm = OpenAICompatibleProvider(
        settings.llm,
        api_key=settings.llm_api_key,
        db=db,
    )
    confirmation_manager = ConfirmationManager(db, audit)
    tool_registry = create_tool_registry(
        enable_confirmation_demo=settings.app.confirmation_demo_tool_enabled
    )
    tool_router = ToolRouter(
        tool_registry,
        confirmation_manager=confirmation_manager,
        audit_logger=audit,
    )
    dialogue = DialogueManager(
        db=db,
        llm=llm,
        context_builder=ContextBuilder(
            max_context_tokens=settings.llm.max_context_tokens,
            reserve_for_response=settings.llm.reserve_for_response,
        ),
        tool_router=tool_router,
    )
    bot = Bot(token=settings.telegram_bot_token)
    dp = create_telegram_dispatcher(
        allowed_user_ids=set(settings.telegram.allowed_user_ids),
        db=db,
        llm=llm,
        dialogue=dialogue,
        confirmation_manager=confirmation_manager,
        tool_router=tool_router,
    )
    dp.workflow_data.update({"db": db, "audit": audit})

    try:
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        audit.record(action="bot.shutdown", actor_type="process")
        await llm.aclose()
        await bot.session.close()


def main() -> int:
    try:
        settings = load_settings(require_bot_token=True)
    except ConfigurationError as exc:
        print(f"[CONFIG ERROR] {exc}", file=sys.stderr)
        return 1
    asyncio.run(run_bot(settings))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())