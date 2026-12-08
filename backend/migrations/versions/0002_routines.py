"""Add routine triggers, searchable bot memories, and chat artifacts."""

from alembic import op

revision = "0002_routines"
down_revision = "0001_runtime"


def upgrade():
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.execute("""
        CREATE TABLE routines (
            id uuid PRIMARY KEY, bot_id uuid NOT NULL REFERENCES bots(id),
            name varchar(100) NOT NULL, prompt text NOT NULL, skill varchar(32),
            trigger varchar(8) NOT NULL CHECK (trigger IN ('cron', 'webhook')),
            cron varchar(100), timezone varchar(100) NOT NULL, next_at timestamptz,
            webhook_secret text, enabled boolean NOT NULL DEFAULT true,
            created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("CREATE INDEX ix_routines_due ON routines (next_at) WHERE enabled")
    op.execute("CREATE INDEX ix_routines_bot ON routines (bot_id)")
    op.execute("ALTER TABLE runs ADD COLUMN skill varchar(32), ADD COLUMN routine_id uuid REFERENCES routines(id)")
    op.execute("""
        CREATE TABLE routine_triggers (
            id uuid PRIMARY KEY, routine_id uuid NOT NULL REFERENCES routines(id),
            source varchar(8) NOT NULL, trigger_key varchar(128) NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(), run_id uuid REFERENCES runs(id),
            UNIQUE (routine_id, source, trigger_key)
        )
    """)
    op.execute("CREATE INDEX ix_pending_triggers ON routine_triggers (created_at) WHERE run_id IS NULL")
    op.execute("""
        CREATE TABLE memories (
            id uuid PRIMARY KEY, bot_id uuid NOT NULL REFERENCES bots(id),
            content text NOT NULL, source_tag varchar(64) NOT NULL,
            embedding vector(384) NOT NULL, created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("CREATE INDEX ix_memories_bot_tag ON memories (bot_id, source_tag)")
    op.execute("""
        CREATE TABLE artifacts (
            id uuid PRIMARY KEY, bot_id uuid NOT NULL REFERENCES bots(id), run_id uuid NOT NULL REFERENCES runs(id),
            filename varchar(90) NOT NULL, path text NOT NULL, size_bytes integer NOT NULL
        )
    """)


def downgrade():
    op.drop_table("artifacts")
    op.drop_table("memories")
    op.drop_table("routine_triggers")
    op.drop_column("runs", "routine_id")
    op.drop_column("runs", "skill")
    op.drop_table("routines")
