"""Initial Phase 1 schema with 7 core and 4 supporting tables.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-11
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001_initial_schema"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSONB_VARIANT = postgresql.JSONB(astext_type=sa.Text()).with_variant(sa.JSON(), "sqlite")


def upgrade() -> None:
    # 1. users (core)
    op.create_table(
        "users",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column("full_name", sa.String(length=150), nullable=False),
        sa.Column("role", sa.String(length=32), nullable=False, server_default="candidate"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "role IN ('admin', 'recruiter', 'interviewer', 'candidate')",
            name=op.f("ck_users_users_role_valid"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_users")),
        sa.UniqueConstraint("email", name=op.f("uq_users_email")),
    )
    op.create_index("ix_users_role_active", "users", ["role", "is_active"], unique=False)
    op.create_index("uq_users_email_lower", "users", [sa.text("lower(email)")], unique=True)

    # 2. refresh_tokens (supporting)
    op.create_table(
        "refresh_tokens",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("family_id", sa.Uuid(), nullable=False),
        sa.Column("token_hash", sa.CHAR(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("replaced_by_id", sa.Uuid(), nullable=True),
        sa.Column("ip_address", sa.String(length=45), nullable=True),
        sa.Column("user_agent", sa.String(length=512), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(
            ["replaced_by_id"],
            ["refresh_tokens.id"],
            name=op.f("fk_refresh_tokens_replaced_by_id_refresh_tokens"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_refresh_tokens_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_refresh_tokens")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_refresh_tokens_token_hash")),
    )
    op.create_index("ix_refresh_tokens_family_id", "refresh_tokens", ["family_id"], unique=False)
    op.create_index(
        "ix_refresh_tokens_user_revoked",
        "refresh_tokens",
        ["user_id", "revoked_at"],
        unique=False,
    )

    # 3. interviews (core)
    op.create_table(
        "interviews",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("session_id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("candidate_id", sa.Uuid(), nullable=True),
        sa.Column("candidate_name", sa.String(length=150), nullable=True),
        sa.Column("candidate_email", sa.String(length=320), nullable=True),
        sa.Column(
            "job_role",
            sa.String(length=150),
            nullable=False,
            server_default="Software Engineer",
        ),
        sa.Column("experience_level", sa.String(length=32), nullable=False, server_default="mid"),
        sa.Column("media_type", sa.String(length=16), nullable=False),
        sa.Column("s3_bucket", sa.String(length=128), nullable=False),
        sa.Column("s3_key", sa.String(length=512), nullable=False),
        sa.Column("original_filename", sa.String(length=255), nullable=False),
        sa.Column("content_type", sa.String(length=128), nullable=False),
        sa.Column("file_size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("file_sha256", sa.CHAR(length=64), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="pending_upload"),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "experience_level IN ('junior', 'mid', 'senior', 'lead')",
            name=op.f("ck_interviews_interviews_experience_level_valid"),
        ),
        sa.CheckConstraint(
            "media_type IN ('audio', 'video')",
            name=op.f("ck_interviews_interviews_media_type_valid"),
        ),
        sa.CheckConstraint(
            "file_size_bytes > 0",
            name=op.f("ck_interviews_interviews_file_size_positive"),
        ),
        sa.CheckConstraint(
            "status IN ('pending_upload', 'uploaded', 'queued', "
            "'processing', 'completed', 'failed', 'deleted')",
            name=op.f("ck_interviews_interviews_status_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["candidate_id"],
            ["users.id"],
            name=op.f("fk_interviews_candidate_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"],
            ["users.id"],
            name=op.f("fk_interviews_owner_id_users"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_interviews")),
        sa.UniqueConstraint("s3_key", name=op.f("uq_interviews_s3_key")),
        sa.UniqueConstraint("session_id", name=op.f("uq_interviews_session_id")),
    )
    op.create_index(
        "ix_interviews_candidate_active",
        "interviews",
        ["candidate_id"],
        unique=False,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.create_index(
        "ix_interviews_owner_status_created",
        "interviews",
        ["owner_id", "status", "created_at"],
        unique=False,
    )

    # 4. interview_assignments (supporting)
    op.create_table(
        "interview_assignments",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("interview_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("assignment_role", sa.String(length=32), nullable=False),
        sa.Column("assigned_by", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "assignment_role IN ('lead_interviewer', 'panelist', 'reviewer')",
            name=op.f("ck_interview_assignments_interview_assignments_role_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["assigned_by"],
            ["users.id"],
            name=op.f("fk_interview_assignments_assigned_by_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["interview_id"],
            ["interviews.id"],
            name=op.f("fk_interview_assignments_interview_id_interviews"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_interview_assignments_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_interview_assignments")),
        sa.UniqueConstraint(
            "interview_id",
            "user_id",
            name="uq_interview_assignments_interview_user",
        ),
    )

    # 5. transcripts (core)
    op.create_table(
        "transcripts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("interview_id", sa.Uuid(), nullable=False),
        sa.Column("full_text", sa.Text(), nullable=False),
        sa.Column("segments_json", JSONB_VARIANT, nullable=False),
        sa.Column("language", sa.String(length=16), nullable=False, server_default="en"),
        sa.Column("provider", sa.String(length=32), nullable=False, server_default="groq"),
        sa.Column(
            "model_name",
            sa.String(length=64),
            nullable=False,
            server_default="whisper-large-v3",
        ),
        sa.Column("word_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("duration_seconds", sa.Float(), nullable=False, server_default="0"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(
            ["interview_id"],
            ["interviews.id"],
            name=op.f("fk_transcripts_interview_id_interviews"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_transcripts")),
        sa.UniqueConstraint("interview_id", name=op.f("uq_transcripts_interview_id")),
    )

    # 6. metrics (core)
    op.create_table(
        "metrics",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("interview_id", sa.Uuid(), nullable=False),
        sa.Column("speech_pace_wpm", sa.Float(), nullable=False, server_default="0"),
        sa.Column("filler_rate_pct", sa.Float(), nullable=False, server_default="0"),
        sa.Column("total_filler_words", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("pause_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("total_pause_seconds", sa.Float(), nullable=False, server_default="0"),
        sa.Column("vocabulary_ttr", sa.Float(), nullable=False, server_default="0"),
        sa.Column(
            "primary_emotion",
            sa.String(length=64),
            nullable=False,
            server_default="neutral",
        ),
        sa.Column(
            "confidence_signal",
            sa.String(length=32),
            nullable=False,
            server_default="medium",
        ),
        sa.Column("filler_breakdown_json", JSONB_VARIANT, nullable=False),
        sa.Column("audio_metrics_json", JSONB_VARIANT, nullable=False),
        sa.Column("emotion_profile_json", JSONB_VARIANT, nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(
            ["interview_id"],
            ["interviews.id"],
            name=op.f("fk_metrics_interview_id_interviews"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_metrics")),
        sa.UniqueConstraint("interview_id", name=op.f("uq_metrics_interview_id")),
    )
    op.create_index("ix_metrics_speech_pace_wpm", "metrics", ["speech_pace_wpm"], unique=False)

    # 7. reports (core)
    op.create_table(
        "reports",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("interview_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("overall_score", sa.Integer(), nullable=False),
        sa.Column(
            "recommended_for_role",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.Column("model_name", sa.String(length=64), nullable=False),
        sa.Column("prompt_version", sa.String(length=32), nullable=False, server_default="v1"),
        sa.Column("summary_text", sa.Text(), nullable=False),
        sa.Column("dimension_scores_json", JSONB_VARIANT, nullable=False),
        sa.Column("strengths_json", JSONB_VARIANT, nullable=False),
        sa.Column("weaknesses_json", JSONB_VARIANT, nullable=False),
        sa.Column("improvement_tips_json", JSONB_VARIANT, nullable=False),
        sa.Column("full_payload_json", JSONB_VARIANT, nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "overall_score BETWEEN 0 AND 100",
            name=op.f("ck_reports_reports_overall_score_range"),
        ),
        sa.ForeignKeyConstraint(
            ["interview_id"],
            ["interviews.id"],
            name=op.f("fk_reports_interview_id_interviews"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_reports")),
        sa.UniqueConstraint("interview_id", "version", name="uq_reports_interview_version"),
    )
    op.create_index(
        "ix_reports_dimension_scores_gin",
        "reports",
        ["dimension_scores_json"],
        unique=False,
        postgresql_using="gin",
    )
    op.create_index("ix_reports_overall_score", "reports", ["overall_score"], unique=False)

    # 8. resumes (core)
    op.create_table(
        "resumes",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("interview_id", sa.Uuid(), nullable=True),
        sa.Column("uploaded_by", sa.Uuid(), nullable=False),
        sa.Column("s3_bucket", sa.String(length=128), nullable=False),
        sa.Column("s3_key", sa.String(length=512), nullable=False),
        sa.Column("original_filename", sa.String(length=255), nullable=False),
        sa.Column("job_role", sa.String(length=150), nullable=False),
        sa.Column("job_description", sa.Text(), nullable=True),
        sa.Column("extracted_text", sa.Text(), nullable=True),
        sa.Column("match_score", sa.Float(), nullable=True),
        sa.Column("matched_skills_json", JSONB_VARIANT, nullable=False),
        sa.Column("missing_skills_json", JSONB_VARIANT, nullable=False),
        sa.Column("recommendations_json", JSONB_VARIANT, nullable=False),
        sa.Column("evaluation_json", JSONB_VARIANT, nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "match_score IS NULL OR (match_score >= 0 AND match_score <= 100)",
            name=op.f("ck_resumes_resumes_match_score_range"),
        ),
        sa.ForeignKeyConstraint(
            ["interview_id"],
            ["interviews.id"],
            name=op.f("fk_resumes_interview_id_interviews"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["uploaded_by"],
            ["users.id"],
            name=op.f("fk_resumes_uploaded_by_users"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_resumes")),
    )
    op.create_index("ix_resumes_interview_id", "resumes", ["interview_id"], unique=False)
    op.create_index(
        "ix_resumes_uploaded_by_created",
        "resumes",
        ["uploaded_by", "created_at"],
        unique=False,
    )

    # 9. tasks (core)
    op.create_table(
        "tasks",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("interview_id", sa.Uuid(), nullable=True),
        sa.Column("triggered_by", sa.Uuid(), nullable=True),
        sa.Column("task_type", sa.String(length=48), nullable=False),
        sa.Column("celery_task_id", sa.String(length=128), nullable=True),
        sa.Column("idempotency_key", sa.String(length=128), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="queued"),
        sa.Column("current_stage", sa.String(length=64), nullable=True),
        sa.Column("progress_pct", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_attempts", sa.Integer(), nullable=False, server_default="3"),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("metadata_json", JSONB_VARIANT, nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "task_type IN ('interview_analysis', 'resume_match', 'email_report', 's3_purge')",
            name=op.f("ck_tasks_tasks_type_valid"),
        ),
        sa.CheckConstraint(
            "status IN ('queued', 'processing', 'completed', "
            "'failed', 'dead_lettered', 'cancelled')",
            name=op.f("ck_tasks_tasks_status_valid"),
        ),
        sa.CheckConstraint(
            "progress_pct BETWEEN 0 AND 100",
            name=op.f("ck_tasks_tasks_progress_range"),
        ),
        sa.ForeignKeyConstraint(
            ["interview_id"],
            ["interviews.id"],
            name=op.f("fk_tasks_interview_id_interviews"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["triggered_by"],
            ["users.id"],
            name=op.f("fk_tasks_triggered_by_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tasks")),
        sa.UniqueConstraint("celery_task_id", name=op.f("uq_tasks_celery_task_id")),
        sa.UniqueConstraint("idempotency_key", name=op.f("uq_tasks_idempotency_key")),
    )
    op.create_index(
        "ix_tasks_interview_created",
        "tasks",
        ["interview_id", "created_at"],
        unique=False,
    )
    op.create_index("ix_tasks_status_updated", "tasks", ["status", "updated_at"], unique=False)

    # 10. audit_logs (supporting)
    op.create_table(
        "audit_logs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("actor_id", sa.Uuid(), nullable=True),
        sa.Column("actor_role", sa.String(length=32), nullable=True),
        sa.Column("action", sa.String(length=64), nullable=False),
        sa.Column("resource_type", sa.String(length=48), nullable=False),
        sa.Column("resource_id", sa.Uuid(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="success"),
        sa.Column("ip_address", sa.String(length=45), nullable=True),
        sa.Column("request_id", sa.String(length=64), nullable=True),
        sa.Column("details_json", JSONB_VARIANT, nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "status IN ('success', 'denied', 'failure')",
            name=op.f("ck_audit_logs_audit_logs_status_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["actor_id"],
            ["users.id"],
            name=op.f("fk_audit_logs_actor_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_audit_logs")),
    )
    op.create_index(
        "ix_audit_logs_action_created",
        "audit_logs",
        ["action", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_audit_logs_actor_created",
        "audit_logs",
        ["actor_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_audit_logs_resource",
        "audit_logs",
        ["resource_type", "resource_id"],
        unique=False,
    )

    # 11. outbox_events (supporting)
    op.create_table(
        "outbox_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("aggregate_type", sa.String(length=48), nullable=False),
        sa.Column("aggregate_id", sa.Uuid(), nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("queue_name", sa.String(length=32), nullable=False),
        sa.Column("payload_json", JSONB_VARIANT, nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="pending"),
        sa.Column("retry_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column(
            "available_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'dispatched', 'failed')",
            name=op.f("ck_outbox_events_outbox_events_status_valid"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_outbox_events")),
    )
    op.create_index(
        "ix_outbox_events_pending",
        "outbox_events",
        ["available_at", "created_at"],
        unique=False,
        postgresql_where=sa.text("status = 'pending'"),
    )


def downgrade() -> None:
    op.drop_index("ix_outbox_events_pending", table_name="outbox_events")
    op.drop_table("outbox_events")

    op.drop_index("ix_audit_logs_resource", table_name="audit_logs")
    op.drop_index("ix_audit_logs_actor_created", table_name="audit_logs")
    op.drop_index("ix_audit_logs_action_created", table_name="audit_logs")
    op.drop_table("audit_logs")

    op.drop_index("ix_tasks_status_updated", table_name="tasks")
    op.drop_index("ix_tasks_interview_created", table_name="tasks")
    op.drop_table("tasks")

    op.drop_index("ix_resumes_uploaded_by_created", table_name="resumes")
    op.drop_index("ix_resumes_interview_id", table_name="resumes")
    op.drop_table("resumes")

    op.drop_index("ix_reports_overall_score", table_name="reports")
    op.drop_index("ix_reports_dimension_scores_gin", table_name="reports")
    op.drop_table("reports")

    op.drop_index("ix_metrics_speech_pace_wpm", table_name="metrics")
    op.drop_table("metrics")

    op.drop_table("transcripts")
    op.drop_table("interview_assignments")

    op.drop_index("ix_interviews_owner_status_created", table_name="interviews")
    op.drop_index("ix_interviews_candidate_active", table_name="interviews")
    op.drop_table("interviews")

    op.drop_index("ix_refresh_tokens_user_revoked", table_name="refresh_tokens")
    op.drop_index("ix_refresh_tokens_family_id", table_name="refresh_tokens")
    op.drop_table("refresh_tokens")

    op.drop_index("uq_users_email_lower", table_name="users")
    op.drop_index("ix_users_role_active", table_name="users")
    op.drop_table("users")
