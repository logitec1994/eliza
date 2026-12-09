from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

from lisa.core.config import LLMRolesConfig
from lisa.database.connection import Database
from lisa.database.repositories.conversations import ConversationRepository
from lisa.database.repositories.identity import IdentityRepository
from lisa.dialogue.context_builder import ContextBuilder
from lisa.llm.base import LLMError, LLMProvider
from lisa.llm.router import LLMRouter
from lisa.tools.router import ToolRouter

logger = logging.getLogger("lisa.dialogue.manager")


@dataclass(frozen=True)
class ConfirmationPrompt:
    confirmation_id: int
    summary: str


@dataclass(frozen=True)
class DialogueResult:
    person_id: int
    conversation_id: int
    reply_text: str
    llm_ok: bool
    confirmation_prompts: tuple[ConfirmationPrompt, ...] = ()


class DialogueManager:
    def __init__(
            self,
            *,
            db: Database,
            llm: LLMProvider | LLMRouter,
            context_builder: ContextBuilder,
            tool_router: ToolRouter | None = None,
            agent_id: str = "lisa",
            max_tool_rounds: int = 3,
            identity_repo: IdentityRepository | None = None,
            conv_repo: ConversationRepository | None = None,
        ) -> None:
            if not agent_id.strip():
                raise ValueError("agent_id must be non-empty")
            self._db = db
            self._router = llm if isinstance(llm, LLMRouter) else LLMRouter(llm, LLMRolesConfig())
            self._context_builder = context_builder
            self._tool_router = tool_router
            self._agent_id = agent_id
            self._max_tool_rounds = max_tool_rounds
            self._identity_repo = identity_repo or IdentityRepository()
            self._conv_repo = conv_repo or ConversationRepository()

    def resolve_sender(
        self,
        *,
        platform: str,
        external_user_id: str,
        display_name: str | None = None,
    ) -> tuple[int, int]:
        with self._db.transaction() as conn:
            person, user = self._identity_repo.get_or_create_for_external_user(
                conn,
                platform=platform,
                external_user_id=external_user_id,
                display_name=display_name,
            )
        return person.id, user.id

    async def handle_message(
        self,
        *,
        platform: str,
        external_user_id: str,
        text: str,
        display_name: str | None = None,
        platform_message_id: str | None = None,
        reply_to_platform_message_id: str | None = None,
    ) -> DialogueResult:
        with self._db.transaction() as conn:
            person, user = self._identity_repo.get_or_create_for_external_user(
                conn,
                platform=platform,
                external_user_id=external_user_id,
                display_name=display_name,
            )
            conv = self._conv_repo.get_or_create_active(
                conn, person_id=person.id, user_id=user.id
            )
            self._conv_repo.append_message(
                conn,
                conversation_id=conv.id,
                person_id=person.id,
                user_id=user.id,
                role="user",
                content=text,
                platform_message_id=platform_message_id,
                reply_to_platform_message_id=reply_to_platform_message_id,
            )
            history = self._conv_repo.list_messages_for_person(
                conn, person_id=person.id, limit=self._context_builder.max_history_messages
            )

        prompt_messages: list[dict[str, Any]] = self._context_builder.build(
            history=history, user_message=text
        )
        if self._router.is_role_enabled("surface"):
            try:
                await self._router.complete_role(
                    "surface",
                    [{"role": "user", "content": text}],
                    max_tokens=128,
                )
            except LLMError:
                pass

        tools_schema = (
            self._tool_router.openai_schemas(agent_id=self._agent_id)
            if self._tool_router is not None
            else None
        )
        try:
            llm_resp = await self._router.complete_role(
                "deep", prompt_messages, tools=tools_schema or None
            )
            if llm_resp is None:
                raise LLMError("ROLE_DISABLED", "Deep role is disabled", retryable=False)
        except LLMError as exc:
            logger.warning(
                "LLM unavailable during message handling",
                extra={
                    "component": "dialogue_manager",
                    "event_type": "llm.error",
                    "conversation_id": conv.id,
                    "person_id": person.id,
                    "error": exc.code,
                },
            )
            fallback_text = (
                "Локальная модель сейчас недоступна. Попробуйте повторить запрос позже — "
                "сообщение сохранено в истории."
            )
            
            with self._db.transaction() as conn:
                self._conv_repo.append_message(
                    conn,
                    conversation_id=conv.id,
                    person_id=person.id,
                    user_id=None,
                    role="assistant",
                    content=fallback_text,
                )
            return DialogueResult(
                person_id=person.id,
                conversation_id=conv.id,
                reply_text=fallback_text,
                llm_ok=False,
            )

        rounds = 0
        confirmation_prompts: list[ConfirmationPrompt] = []
        while (
            llm_resp.tool_calls
            and self._tool_router is not None
            and rounds < self._max_tool_rounds
        ):
            rounds += 1
            prompt_messages.append(
                {
                    "role": "assistant",
                    "content": llm_resp.content or "",
                    "tool_calls": llm_resp.tool_calls,
                }
            )
            for tc in llm_resp.tool_calls:
                tc_id = str(tc.get("id") or f"call_{rounds}")
                fn = tc.get("function") if isinstance(tc, dict) else {}
                fn_name = str(fn.get("name") or "") if isinstance(fn, dict) else ""
                raw_args = fn.get("arguments") if isinstance(fn, dict) else {}
                if isinstance(raw_args, str):
                    try:
                        parsed_args = json.loads(raw_args)
                    except json.JSONDecodeError:
                        parsed_args = {}
                elif isinstance(raw_args, dict):
                    parsed_args = raw_args
                else:
                    parsed_args = {}

                envelope = await self._tool_router.call(
                    fn_name,
                    parsed_args,
                    agent_id=self._agent_id,
                    person_id=person.id,
                )
                metadata = envelope.get("metadata", {})
                confirmation_id = metadata.get("confirmation_id")
                confirmation_summary = metadata.get("confirmation_summary")
                if isinstance(confirmation_id, int) and isinstance(confirmation_summary, str):
                    confirmation_prompts.append(
                        ConfirmationPrompt(confirmation_id, confirmation_summary)
                    )
                prompt_messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc_id,
                        "content": json.dumps(envelope, ensure_ascii=False),
                    }
                )

            next_resp = await self._router.complete_role(
                "deep", prompt_messages, tools=tools_schema or None
            )
            if next_resp is None:
                break
            llm_resp = next_resp

        with self._db.transaction() as conn:
            self._conv_repo.append_message(
                conn,
                conversation_id=conv.id,
                person_id=person.id,
                user_id=None,
                role="assistant",
                content=llm_resp.content,
            )

        return DialogueResult(
            person_id=person.id,
            conversation_id=conv.id,
            reply_text=llm_resp.content,
            llm_ok=True,
            confirmation_prompts=tuple(confirmation_prompts),
        )

    async def stream_message(
        self,
        *,
        platform: str,
        external_user_id: str,
        text: str,
        display_name: str | None = None,
        platform_message_id: str | None = None,
    ) -> AsyncIterator[str]:
        with self._db.transaction() as conn:
            person, user = self._identity_repo.get_or_create_for_external_user(
                conn,
                platform=platform,
                external_user_id=external_user_id,
                display_name=display_name,
            )
            conv = self._conv_repo.get_or_create_active(
                conn, person_id=person.id, user_id=user.id
            )
            self._conv_repo.append_message(
                conn,
                conversation_id=conv.id,
                person_id=person.id,
                user_id=user.id,
                role="user",
                content=text,
                platform_message_id=platform_message_id,
            )
            history = self._conv_repo.list_messages_for_person(
                conn, person_id=person.id, limit=self._context_builder.max_history_messages
            )

        prompt_messages = self._context_builder.build(history=history, user_message=text)
        chunks: list[str] = []
        try:
            async for delta in self._llm.stream(prompt_messages, role="deep"):
                chunks.append(delta)
                yield delta
        except LLMError as exc:
            err_msg = f"Ошибка генерации ({exc.code}). Попробуйте ещё раз."
            with self._db.transaction() as conn:
                self._conv_repo.append_message(
                    conn,
                    conversation_id=conv.id,
                    person_id=person.id,
                    user_id=None,
                    role="assistant",
                    content=err_msg,
                )
            yield err_msg
            return

        full_text = "".join(chunks)
        with self._db.transaction() as conn:
            self._conv_repo.append_message(
                conn,
                conversation_id=conv.id,
                person_id=person.id,
                user_id=None,
                role="assistant",
                content=full_text,
            )