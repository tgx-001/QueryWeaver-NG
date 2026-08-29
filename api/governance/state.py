"""Small state container for repeated SQL attempts and governance evidence."""
# Pydantic's class-level Field is narrowed by the runtime model validator.
# pylint: disable=no-member

from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, Field


class SqlGovernanceState(BaseModel):
    """State that can be attached to a future multi-attempt orchestrator."""

    attempts: int = 0
    accepted_attempts: int = 0
    rejected_attempts: int = 0
    last_signature: Optional[str] = None
    last_core_signature: Optional[str] = None
    frozen_core_signature: Optional[str] = None
    violation_codes: list[str] = Field(default_factory=list)

    def record(self, *, signature: str, core_signature: str, accepted: bool, violations: list[str] = None) -> None:
        """Record one generated/healed SQL candidate."""

        self.attempts += 1
        self.last_signature = signature
        self.last_core_signature = core_signature
        if accepted:
            self.accepted_attempts += 1
        else:
            self.rejected_attempts += 1
        for code in violations or []:
            if code not in self.violation_codes:
                self.violation_codes.append(code)

    def freeze(self) -> None:
        """Freeze the latest semantic skeleton for future milestones."""

        self.frozen_core_signature = self.last_core_signature
