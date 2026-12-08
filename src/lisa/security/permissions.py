from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

RiskLevel = Literal["LOW", "MEDIUM", "HIGH"]


@dataclass(frozen=True)
class PolicyDecision:
    allowed: bool
    requires_confirmation: bool
    reason: str


class PermissionManager:
    """MVP permission check: blocks forbidden actions and requires confirmation for MEDIUM/HIGH."""

    def evaluate(
        self,
        *,
        risk_level: RiskLevel,
        explicit_user_command: bool = False,
        forbidden: bool = False,
    ) -> PolicyDecision:
        if forbidden:
            return PolicyDecision(
                allowed=False,
                requires_confirmation=False,
                reason="Action is forbidden by security policy",
            )
        if risk_level == "LOW":
            return PolicyDecision(
                allowed=True,
                requires_confirmation=False,
                reason="LOW risk read operation allowed",
            )
        if risk_level == "MEDIUM":
            if explicit_user_command:
                return PolicyDecision(
                    allowed=True,
                    requires_confirmation=False,
                    reason="Explicit user command for MEDIUM risk action",
                )
            return PolicyDecision(
                allowed=False,
                requires_confirmation=True,
                reason="Confirmation required for MEDIUM risk state change",
            )
        return PolicyDecision(
            allowed=False,
            requires_confirmation=True,
            reason="Confirmation required for HIGH risk action",
        )