"""Run sign-off state machine (pure logic, no I/O).

    open ──all blocks received──► processing ──all blocks done──► auto_signed_off   (nothing flagged)
                                                              └──► pending_manual    (flagged or failed)
    pending_manual ──approve──► approved
                   └─reject───► rejected
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum


class RunStatus(StrEnum):
    OPEN = "open"
    PROCESSING = "processing"
    AUTO_SIGNED_OFF = "auto_signed_off"
    PENDING_MANUAL = "pending_manual"
    APPROVED = "approved"
    REJECTED = "rejected"


FINAL = frozenset({RunStatus.AUTO_SIGNED_OFF, RunStatus.APPROVED, RunStatus.REJECTED})
ACTIONS = {"approve": RunStatus.APPROVED, "reject": RunStatus.REJECTED}


class InvalidTransition(ValueError):
    pass


@dataclass(frozen=True)
class RunProgress:
    expected: int
    received: int = 0
    processed: int = 0
    failed: int = 0
    flagged: int = 0
    registered: int = 0

    @property
    def done(self) -> int:
        return self.processed + self.failed

    @property
    def complete(self) -> bool:
        return self.done >= self.expected

    @property
    def needs_review(self) -> bool:
        return self.flagged > 0 or self.failed > 0

    @property
    def fully_registered(self) -> bool:
        return self.registered >= self.expected


def next_status(current: RunStatus | str, progress: RunProgress) -> RunStatus:
    """Automatic transition; decided runs and runs waiting for a human do not move by themselves."""
    current = RunStatus(current)
    if current in FINAL or current == RunStatus.PENDING_MANUAL:
        return current
    if progress.complete:
        return RunStatus.PENDING_MANUAL if progress.needs_review else RunStatus.AUTO_SIGNED_OFF
    if progress.received >= progress.expected:
        return RunStatus.PROCESSING
    return RunStatus.OPEN


def manual_transition(current: RunStatus | str, action: str) -> RunStatus:
    current = RunStatus(current)
    if action not in ACTIONS:
        raise InvalidTransition(f"unknown action {action!r}")
    if current != RunStatus.PENDING_MANUAL:
        raise InvalidTransition(f"run is {current}, only pending_manual runs can be approved or rejected")
    return ACTIONS[action]


def dq_status(status: RunStatus | str) -> str:
    """Label written to the Rucio dataset."""
    return "bad" if RunStatus(status) == RunStatus.REJECTED else "good"


def signoff_mode(status: RunStatus | str) -> str:
    return "auto" if RunStatus(status) == RunStatus.AUTO_SIGNED_OFF else "manual"


def is_overdue(status: RunStatus | str, waiting_since: datetime, now: datetime, timeout: timedelta) -> bool:
    return RunStatus(status) == RunStatus.PENDING_MANUAL and now - waiting_since > timeout
