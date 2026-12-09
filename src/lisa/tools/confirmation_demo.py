from __future__ import annotations

from typing import Any

from lisa.tools.base import Tool


class ConfirmationDemoTool(Tool):
    """A no-op HIGH-risk tool for manually exercising Telegram confirmations."""

    name = "confirmation_demo"
    description = "Run a confirmation-flow demo; this performs no external action"
    risk_level = "HIGH"
    required_args = ("note",)
    parameters_schema = {
        "type": "object",
        "properties": {"note": {"type": "string", "maxLength": 120}},
        "required": ["note"],
        "additionalProperties": False,
    }

    def confirmation_summary(self, arguments: dict[str, Any]) -> str:
        return "Run the no-op confirmation demo (no external action will be performed)"

    async def execute(self, arguments: dict[str, Any]) -> dict[str, str]:
        return {"result": "Confirmation approved; no external action was performed."}
