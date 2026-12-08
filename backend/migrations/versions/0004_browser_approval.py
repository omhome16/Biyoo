"""Allow explicitly scoped repeat browser approvals on the same run."""

from alembic import op

revision = "0004_browser_approval"
down_revision = "0003_handoffs"


def upgrade():
    op.execute("ALTER TABLE approval_requests ADD COLUMN repeat_for_run boolean NOT NULL DEFAULT false")


def downgrade():
    op.drop_column("approval_requests", "repeat_for_run")
