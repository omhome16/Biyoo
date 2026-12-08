"""Create teams and durable specialist handoffs."""

from alembic import op

revision = "0003_handoffs"
down_revision = "0002_routines"


def upgrade():
    op.execute("""
        ALTER TABLE bots ADD COLUMN team_role varchar(16) NOT NULL DEFAULT 'assistant'
            CHECK (team_role IN ('assistant', 'coordinator', 'researcher', 'writer')),
            ADD COLUMN researcher_id uuid REFERENCES bots(id),
            ADD COLUMN writer_id uuid REFERENCES bots(id)
    """)
    op.execute("DROP INDEX ix_runs_active_bot")
    op.execute("""
        CREATE UNIQUE INDEX ix_runs_active_bot ON runs (bot_id)
        WHERE status IN ('QUEUED', 'RUNNING', 'WAITING_APPROVAL', 'WAITING_HANDOFF')
    """)
    op.execute("""
        CREATE TABLE handoffs (
            id uuid PRIMARY KEY, parent_run_id uuid NOT NULL REFERENCES runs(id),
            specialist_id uuid NOT NULL REFERENCES bots(id), child_run_id uuid UNIQUE REFERENCES runs(id),
            task text NOT NULL, input_ids jsonb NOT NULL, state varchar(12) NOT NULL DEFAULT 'QUEUED'
                CHECK (state IN ('QUEUED', 'WORKING', 'COMPLETED', 'FAILED')),
            artifact_id uuid REFERENCES artifacts(id), summary text,
            created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("CREATE INDEX ix_handoffs_parent ON handoffs (parent_run_id, created_at)")
    op.execute("CREATE INDEX ix_handoffs_queue ON handoffs (created_at) WHERE state = 'QUEUED'")


def downgrade():
    op.drop_table("handoffs")
    op.execute("UPDATE runs SET status = 'FAILED', error = 'Team handoffs are unavailable.' WHERE status = 'WAITING_HANDOFF'")
    op.execute("UPDATE bots SET status = 'ERROR' WHERE status = 'WAITING_HANDOFF'")
    op.execute("DROP INDEX ix_runs_active_bot")
    op.execute("""
        CREATE UNIQUE INDEX ix_runs_active_bot ON runs (bot_id)
        WHERE status IN ('QUEUED', 'RUNNING', 'WAITING_APPROVAL')
    """)
    op.drop_column("bots", "writer_id")
    op.drop_column("bots", "researcher_id")
    op.drop_column("bots", "team_role")
