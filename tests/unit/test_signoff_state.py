from datetime import UTC, datetime, timedelta

import pytest

from services.common.signoff import (
    InvalidTransition,
    RunProgress,
    RunStatus,
    dq_status,
    is_overdue,
    manual_transition,
    next_status,
    signoff_mode,
)

S = RunStatus


@pytest.mark.parametrize("current, progress, expected", [
    (S.OPEN, RunProgress(expected=3, received=1), S.OPEN),
    (S.OPEN, RunProgress(expected=3, received=3), S.PROCESSING),
    (S.OPEN, RunProgress(expected=3, received=3, processed=3), S.AUTO_SIGNED_OFF),
    (S.PROCESSING, RunProgress(expected=3, received=3, processed=2), S.PROCESSING),
    (S.PROCESSING, RunProgress(expected=3, received=3, processed=3), S.AUTO_SIGNED_OFF),
    (S.PROCESSING, RunProgress(expected=3, received=3, processed=3, flagged=1), S.PENDING_MANUAL),
    (S.PROCESSING, RunProgress(expected=3, received=3, processed=2, failed=1), S.PENDING_MANUAL),
    # blocks processed while the last one is still in flight: stay open
    (S.OPEN, RunProgress(expected=3, received=2, processed=2), S.OPEN),
])
def test_automatic_transitions(current, progress, expected):
    assert next_status(current, progress) == expected


@pytest.mark.parametrize("terminal", [S.PENDING_MANUAL, S.AUTO_SIGNED_OFF, S.APPROVED, S.REJECTED])
def test_decided_or_waiting_runs_never_move_automatically(terminal):
    done = RunProgress(expected=1, received=1, processed=1)
    assert next_status(terminal, done) == terminal
    assert next_status(terminal.value, done) == terminal


def test_manual_transitions_only_from_pending():
    assert manual_transition(S.PENDING_MANUAL, "approve") == S.APPROVED
    assert manual_transition("pending_manual", "reject") == S.REJECTED
    for status in (S.OPEN, S.PROCESSING, S.AUTO_SIGNED_OFF, S.APPROVED, S.REJECTED):
        with pytest.raises(InvalidTransition):
            manual_transition(status, "approve")
    with pytest.raises(InvalidTransition):
        manual_transition(S.PENDING_MANUAL, "delete")


def test_rucio_labels():
    assert dq_status(S.AUTO_SIGNED_OFF) == "good" and signoff_mode(S.AUTO_SIGNED_OFF) == "auto"
    assert dq_status(S.APPROVED) == "good" and signoff_mode(S.APPROVED) == "manual"
    assert dq_status(S.REJECTED) == "bad" and signoff_mode(S.REJECTED) == "manual"


def test_progress_properties():
    p = RunProgress(expected=4, received=4, processed=3, failed=1, registered=3)
    assert p.done == 4 and p.complete and p.needs_review and not p.fully_registered


def test_overdue_only_for_pending_runs_past_the_timeout():
    now = datetime(2026, 1, 1, 12, tzinfo=UTC)
    old = now - timedelta(minutes=90)
    assert is_overdue(S.PENDING_MANUAL, old, now, timedelta(hours=1))
    assert not is_overdue(S.PENDING_MANUAL, now - timedelta(minutes=10), now, timedelta(hours=1))
    assert not is_overdue(S.APPROVED, old, now, timedelta(hours=1))
