"""Support chat deletion and explicit specialist assignments."""

from alembic import op

revision = "0005_chat_coordination"
down_revision = "0004_browser_approval"


def upgrade():
    op.execute("""
        ALTER TABLE runs ADD COLUMN chat_deleted_at timestamptz,
        ADD COLUMN assignee varchar(16) CHECK (assignee IN ('researcher', 'writer'))
    """)
    op.execute("ALTER TABLE events ALTER COLUMN run_id DROP NOT NULL")


def downgrade():
    op.execute("DELETE FROM events WHERE run_id IS NULL")
    op.execute("ALTER TABLE events ALTER COLUMN run_id SET NOT NULL")
    op.drop_column("runs", "assignee")
    op.drop_column("runs", "chat_deleted_at")
