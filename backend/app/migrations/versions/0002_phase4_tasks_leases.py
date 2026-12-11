"""Add Phase 4 task heartbeats/leases, retrying state, and outbox claim fields.

Revision ID: 0002_phase4_tasks_leases
Revises: 0001_initial_schema
Create Date: 2026-12-11
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002_phase4_tasks_leases"
down_revision: str | Sequence[str] | None = "0001_initial_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD_TASK_STATUS_CK = (
    "status IN ('queued', 'processing', 'completed', 'failed', 'dead_lettered', 'cancelled')"
)
_NEW_TASK_STATUS_CK = (
    "status IN ('queued', 'processing', 'retrying', 'completed', "
    "'failed', 'dead_lettered', 'cancelled')"
)
_OLD_OUTBOX_STATUS_CK = "status IN ('pending', 'dispatched', 'failed')"
_NEW_OUTBOX_STATUS_CK = "status IN ('pending', 'claimed', 'dispatched', 'failed')"


def upgrade() -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name

    with op.batch_alter_table("tasks", schema=None) as batch_op:
        batch_op.add_column(sa.Column("worker_id", sa.String(length=128), nullable=True))
        batch_op.add_column(sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(
            sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True)
        )
        if dialect != "sqlite":
            batch_op.drop_constraint(op.f("ck_tasks_tasks_status_valid"), type_="check")
            batch_op.create_check_constraint(
                op.f("ck_tasks_tasks_status_valid"), _NEW_TASK_STATUS_CK
            )

    op.create_index(
        "ix_tasks_processing_lease",
        "tasks",
        ["lease_expires_at"],
        unique=False,
        postgresql_where=sa.text("status = 'processing'"),
    )
    op.create_index(
        "uq_tasks_active_interview_type",
        "tasks",
        ["interview_id", "task_type"],
        unique=True,
        postgresql_where=sa.text(
            "interview_id IS NOT NULL AND status IN ('queued', 'processing', 'retrying')"
        ),
    )

    with op.batch_alter_table("outbox_events", schema=None) as batch_op:
        batch_op.add_column(sa.Column("claimed_by", sa.String(length=128), nullable=True))
        batch_op.add_column(sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(
            sa.Column("claim_expires_at", sa.DateTime(timezone=True), nullable=True)
        )
        if dialect != "sqlite":
            batch_op.drop_constraint(
                op.f("ck_outbox_events_outbox_events_status_valid"), type_="check"
            )
            batch_op.create_check_constraint(
                op.f("ck_outbox_events_outbox_events_status_valid"), _NEW_OUTBOX_STATUS_CK
            )

    op.create_index(
        "ix_outbox_events_claimed_expires",
        "outbox_events",
        ["claim_expires_at"],
        unique=False,
        postgresql_where=sa.text("status = 'claimed'"),
    )


def downgrade() -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name

    op.drop_index("ix_outbox_events_claimed_expires", table_name="outbox_events")
    with op.batch_alter_table("outbox_events", schema=None) as batch_op:
        if dialect != "sqlite":
            batch_op.drop_constraint(
                op.f("ck_outbox_events_outbox_events_status_valid"), type_="check"
            )
            batch_op.create_check_constraint(
                op.f("ck_outbox_events_outbox_events_status_valid"), _OLD_OUTBOX_STATUS_CK
            )
        batch_op.drop_column("claim_expires_at")
        batch_op.drop_column("claimed_at")
        batch_op.drop_column("claimed_by")

    op.drop_index("uq_tasks_active_interview_type", table_name="tasks")
    op.drop_index("ix_tasks_processing_lease", table_name="tasks")
    with op.batch_alter_table("tasks", schema=None) as batch_op:
        if dialect != "sqlite":
            batch_op.drop_constraint(op.f("ck_tasks_tasks_status_valid"), type_="check")
            batch_op.create_check_constraint(
                op.f("ck_tasks_tasks_status_valid"), _OLD_TASK_STATUS_CK
            )
        batch_op.drop_column("lease_expires_at")
        batch_op.drop_column("heartbeat_at")
        batch_op.drop_column("worker_id")
