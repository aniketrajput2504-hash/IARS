from app.core.exceptions import BadRequestError

VALID_TASK_TRANSITIONS: dict[str, set[str]] = {
    "queued": {"processing", "cancelled"},
    "processing": {"completed", "retrying", "failed", "dead_lettered", "cancelled"},
    "retrying": {"queued", "processing", "failed", "dead_lettered", "cancelled"},
    "failed": {"queued"},
    "dead_lettered": {"queued"},
    "completed": set(),
    "cancelled": set(),
}

ACTIVE_TASK_STATUSES = ("queued", "processing", "retrying")
TERMINAL_RETRYABLE_STATUSES = {"failed", "dead_lettered"}


def validate_task_transition(current_status: str, target_status: str) -> None:
    """Enforce valid lifecycle state transitions for background tasks."""
    allowed = VALID_TASK_TRANSITIONS.get(current_status, set())
    if target_status not in allowed:
        raise BadRequestError(
            f"Cannot transition task from '{current_status}' to '{target_status}'.",
            code="INVALID_STATE_TRANSITION",
        )
