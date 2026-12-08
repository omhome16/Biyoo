"""Create the bots, run history, approvals, and event log."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "0001_runtime"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "bots",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("role", sa.String(150), nullable=False),
        sa.Column("system_prompt", sa.Text, nullable=False),
        sa.Column("model_provider", sa.String(24), nullable=False),
        sa.Column("model_name", sa.String(160), nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default="IDLE"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "runs",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("bot_id", sa.Uuid, sa.ForeignKey("bots.id"), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("prompt", sa.Text, nullable=False),
        sa.Column("approval_id", sa.Uuid),
        sa.Column("answer", sa.Text),
        sa.Column("error", sa.Text),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_runs_status_created", "runs", ["status", "created_at"])
    op.create_index("ix_runs_active_bot", "runs", ["bot_id"], unique=True,
                    postgresql_where=sa.text("status IN ('QUEUED', 'RUNNING', 'WAITING_APPROVAL')"))
    op.create_table(
        "messages",
        sa.Column("id", sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column("bot_id", sa.Uuid, sa.ForeignKey("bots.id"), nullable=False),
        sa.Column("run_id", sa.Uuid, sa.ForeignKey("runs.id"), nullable=False),
        sa.Column("role", sa.String(12), nullable=False),
        sa.Column("content", sa.Text, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_messages_bot_id", "messages", ["bot_id", "id"])
    op.create_table(
        "approval_requests",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("bot_id", sa.Uuid, sa.ForeignKey("bots.id"), nullable=False),
        sa.Column("run_id", sa.Uuid, sa.ForeignKey("runs.id"), nullable=False),
        sa.Column("tool_name", sa.String(80), nullable=False),
        sa.Column("risk_tier", sa.String(24), nullable=False),
        sa.Column("reason", sa.Text, nullable=False),
        sa.Column("proposed_args", JSONB, nullable=False),
        sa.Column("modified_args", JSONB),
        sa.Column("editable_fields", JSONB, nullable=False),
        sa.Column("status", sa.String(12), nullable=False, server_default="PENDING"),
        sa.Column("note", sa.Text),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("resolved_at", sa.DateTime(timezone=True)),
    )
    op.create_foreign_key("fk_runs_approval_id", "runs", "approval_requests", ["approval_id"], ["id"])
    op.create_index("ix_approvals_run", "approval_requests", ["run_id"])
    op.create_table(
        "tool_executions",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("run_id", sa.Uuid, sa.ForeignKey("runs.id"), nullable=False),
        sa.Column("tool_name", sa.String(80), nullable=False),
        sa.Column("arguments", JSONB, nullable=False),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("result", JSONB),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_tool_executions_run", "tool_executions", ["run_id", "created_at"])
    op.create_table(
        "events",
        sa.Column("id", sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column("bot_id", sa.Uuid, sa.ForeignKey("bots.id"), nullable=False),
        sa.Column("run_id", sa.Uuid, sa.ForeignKey("runs.id"), nullable=False),
        sa.Column("kind", sa.String(30), nullable=False),
        sa.Column("payload", JSONB, nullable=False),
    )
    op.create_index("ix_events_bot_id", "events", ["bot_id", "id"])


def downgrade():
    op.drop_table("events")
    op.drop_table("tool_executions")
    op.drop_constraint("fk_runs_approval_id", "runs", type_="foreignkey")
    op.drop_table("approval_requests")
    op.drop_table("messages")
    op.drop_table("runs")
    op.drop_table("bots")
