from __future__ import annotations

from typing import Any

from lisa.tools.base import Tool


class BackgroundDemoTool(Tool):
    """A no-op background task for manually verifying Worker persistence."""

    name = "background_demo"
    description = "Queue a harmless background-processing demo"
    risk_level = "LOW"
    execution_mode = "background"
    task_type = "internal"
    required_args = ("note",)
    parameters_schema = {
        "type": "object",
        "properties": {"note": {"type": "string", "maxLength": 120}},
        "required": ["note"],
        "additionalProperties": False,
    }

    async def execute(self, arguments: dict[str, Any]) -> dict[str, str]:
        return {"result": f"Background demo completed: {arguments['note']}"}
