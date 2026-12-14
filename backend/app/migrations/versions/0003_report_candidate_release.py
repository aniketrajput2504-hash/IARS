"""Add candidate report release state, audit timestamps, and allowlisted feedback JSON.

Revision ID: 0003_report_candidate_release
Revises: 0002_phase4_tasks_leases
Create Date: 2026-12-13
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003_report_candidate_release"
down_revision: str | Sequence[str] | None = "0002_phase4_tasks_leases"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_JSONB_VARIANT = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")
_RELEASE_STATUS_CK = "release_status IN ('pending', 'released', 'revoked')"


def upgrade() -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name

    with op.batch_alter_table("reports", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column(
                "release_status",
                sa.String(length=24),
                nullable=False,
                server_default="pending",
            )
        )
        batch_op.add_column(
            sa.Column("released_at", sa.DateTime(timezone=True), nullable=True)
        )
        batch_op.add_column(sa.Column("released_by", sa.Uuid(), nullable=True))
        batch_op.add_column(
            sa.Column("candidate_feedback_json", _JSONB_VARIANT, nullable=True)
        )
        batch_op.add_column(
            sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True)
        )
        batch_op.add_column(sa.Column("revoked_by", sa.Uuid(), nullable=True))
        batch_op.create_foreign_key(
            op.f("fk_reports_released_by_users"),
            "users",
            ["released_by"],
            ["id"],
            ondelete="SET NULL",
        )
        batch_op.create_foreign_key(
            op.f("fk_reports_revoked_by_users"),
            "users",
            ["revoked_by"],
            ["id"],
            ondelete="SET NULL",
        )
        if dialect != "sqlite":
            batch_op.create_check_constraint(
                op.f("ck_reports_reports_release_status_valid"),
                _RELEASE_STATUS_CK,
            )

    op.create_index(
        "ix_reports_interview_release_status",
        "reports",
        ["interview_id", "release_status"],
        unique=False,
    )


def downgrade() -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name

    op.drop_index("ix_reports_interview_release_status", table_name="reports")
    with op.batch_alter_table("reports", schema=None) as batch_op:
        if dialect != "sqlite":
            batch_op.drop_constraint(
                op.f("ck_reports_reports_release_status_valid"),
                type_="check",
            )
        batch_op.drop_constraint(op.f("fk_reports_revoked_by_users"), type_="foreignkey")
        batch_op.drop_constraint(op.f("fk_reports_released_by_users"), type_="foreignkey")
        batch_op.drop_column("revoked_by")
        batch_op.drop_column("revoked_at")
        batch_op.drop_column("candidate_feedback_json")
        batch_op.drop_column("released_by")
        batch_op.drop_column("released_at")
        batch_op.drop_column("release_status")
