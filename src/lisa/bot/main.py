from __future__ import annotations

import asyncio
import logging
import sys

from aiogram import Bot

from lisa.application.outbox import OutboxDispatcher
from lisa.core.config import Settings, load_settings
from lisa.core.exceptions import ConfigurationError
from lisa.database.connection import Database
from lisa.database.migrations import apply_migrations
from lisa.dialogue.context_builder import ContextBuilder
from lisa.dialogue.manager import DialogueManager
from lisa.llm.openai_compatible import OpenAICompatibleProvider
from lisa.llm.router import LLMRouter
from lisa.memory.manager import MemoryManager
from lisa.monitoring.logging import setup_logging as setup_rotating_logging
from lisa.observability.audit import AuditLogger
from lisa.observability.logging import configure_logging
from lisa.reflection.engine import ReflectionEngine
from lisa.security.confirmations import ConfirmationManager
from lisa.tasks.manager import TaskManager
from lisa.tasks.scheduler import ScheduledJobSpec, TaskScheduler
from lisa.tasks.worker import TaskWorker
from lisa.telegram.bot import create_telegram_dispatcher
from lisa.telegram.status_view import RuntimeServiceStatus
from lisa.tools.background_demo import BackgroundDemoTool
from lisa.tools.confirmation_demo import ConfirmationDemoTool
from lisa.tools.router import ToolRegistry, ToolRouter, UtcTimeTool


def create_tool_registry(
    *,
    enable_confirmation_demo: bool = False,
    enable_background_demo: bool = False,
) -> ToolRegistry:
    registry = ToolRegistry()
    registry.register(UtcTimeTool(), agent_id="lisa")
    if enable_confirmation_demo:
        registry.register(ConfirmationDemoTool(), agent_id="lisa")
    if enable_background_demo:
        registry.register(BackgroundDemoTool(), agent_id="lisa")
    return registry


async def run_dispatcher_loop(
    dispatcher: OutboxDispatcher,
    scheduler: TaskScheduler,
    stop_event: asyncio.Event,
    status: RuntimeServiceStatus,
    *,
    poll_interval_seconds: float = 0.5,
) -> None:
    logger = logging.getLogger("lisa.runtime")
    status.outbox = "running"
    status.scheduler = "running"
    try:
        while not stop_event.is_set():
            try:
                scheduler.tick()
                status.scheduler = "running"
            except Exception:
                status.scheduler = "error"
                logger.exception(
                    "Scheduler iteration failed",
                    extra={"component": "runtime", "event_type": "scheduler_iteration_failed"},
                )
            try:
                await dispatcher.process_pending()
                status.outbox = "running"
            except Exception:
                status.outbox = "error"
                logger.exception(
                    "Outbox iteration failed",
                    extra={"component": "runtime", "event_type": "outbox_iteration_failed"},
                )
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=poll_interval_seconds)
            except TimeoutError:
                pass
    finally:
        status.outbox = "stopped"
        status.scheduler = "stopped"


async def run_worker_loop(
    worker: TaskWorker,
    stop_event: asyncio.Event,
    status: RuntimeServiceStatus,
) -> None:
    logger = logging.getLogger("lisa.runtime")
    try:
        while not stop_event.is_set():
            status.worker = "running"
            try:
                await worker.run_loop()
                if not stop_event.is_set():
                    raise RuntimeError("Worker loop stopped unexpectedly")
            except Exception:
                status.worker = "error"
                logger.exception(
                    "Worker loop failed; restarting",
                    extra={"component": "runtime", "event_type": "worker_loop_failed"},
                )
                try:
                    await asyncio.wait_for(stop_event.wait(), timeout=1.0)
                except TimeoutError:
                    pass
    finally:
        status.worker = "stopped"


async def run_bot(settings: Settings) -> None:
    if not settings.telegram_bot_token:
        raise ConfigurationError("Environment variable TELEGRAM_BOT_TOKEN is required")
    setup_rotating_logging(settings.app.log_path)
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
    llm_router = LLMRouter(llm, settings.llm.roles)
    task_manager = TaskManager(db)
    confirmation_manager = ConfirmationManager(db, audit)
    tool_registry = create_tool_registry(
        enable_confirmation_demo=settings.app.confirmation_demo_tool_enabled,
        enable_background_demo=settings.app.background_demo_tool_enabled,
    )
    tool_router = ToolRouter(
        tool_registry,
        task_manager=task_manager,
        confirmation_manager=confirmation_manager,
        audit_logger=audit,
    )
    dialogue = DialogueManager(
        db=db,
        llm=llm_router,
        context_builder=ContextBuilder(
            max_context_tokens=settings.llm.max_context_tokens,
            reserve_for_response=settings.llm.reserve_for_response,
        ),
        tool_router=tool_router,
    )

    reflection = ReflectionEngine(
        db=db,
        router=llm_router,
        memory_manager=MemoryManager(db),
        completion_mode=settings.app.conversation_completion_mode,
        idle_timeout_minutes=settings.app.conversation_idle_timeout_minutes or 30,
    )
    worker = TaskWorker(db=db, worker_id="lisa-worker")
    worker.register_handler("reflection", reflection.execute_reflection_task)
    worker.register_handler(
        "maintenance",
        lambda payload: reflection.sweep_idle_conversations(),
    )
    registered_task_types: set[str] = set()
    for _, tool in tool_registry.iter_tools():
        if tool.execution_mode == "background" and tool.task_type not in registered_task_types:
            worker.register_handler(tool.task_type, tool_router.execute_background_task)
            registered_task_types.add(tool.task_type)

    outbox = OutboxDispatcher(db)
    outbox.subscribe("conversation.completed", reflection.handle_conversation_completed_event)
    outbox.recover_stuck_events()
    scheduler = TaskScheduler(task_manager)
    scheduler.register(
        ScheduledJobSpec(
            job_name="reflection_idle_conversations",
            task_type="maintenance",
            title="Scan idle conversations for reflection",
            interval_minutes=5,
        )
    )

    runtime_status = RuntimeServiceStatus()
    stop_event = asyncio.Event()
    worker_task = asyncio.create_task(
        run_worker_loop(worker, stop_event, runtime_status), name="lisa-worker"
    )
    dispatcher_task = asyncio.create_task(
        run_dispatcher_loop(outbox, scheduler, stop_event, runtime_status), name="lisa-outbox"
    )
    bot = Bot(token=settings.telegram_bot_token)
    dp = create_telegram_dispatcher(
        allowed_user_ids=set(settings.telegram.allowed_user_ids),
        db=db,
        llm=llm,
        dialogue=dialogue,
        confirmation_manager=confirmation_manager,
        tool_router=tool_router,
        runtime_status=runtime_status,
    )
    dp.workflow_data.update(
        {
            "db": db,
            "audit": audit,
            "task_manager": task_manager,
            "worker": worker,
            "outbox": outbox,
            "scheduler": scheduler,
            "reflection": reflection,
        }
    )

    try:
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        stop_event.set()
        worker.stop()
        await asyncio.gather(worker_task, dispatcher_task, return_exceptions=True)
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