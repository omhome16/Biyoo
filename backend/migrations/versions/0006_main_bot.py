"""Add one main bot and the specialists it creates."""

from alembic import op

revision = "0006_main_bot"
down_revision = "0005_chat_coordination"


def upgrade():
    op.execute("""
        ALTER TABLE bots ADD COLUMN is_main boolean NOT NULL DEFAULT false,
        ADD COLUMN owner_id uuid REFERENCES bots(id),
        ADD CONSTRAINT main_bot_has_no_owner CHECK (NOT is_main OR owner_id IS NULL)
    """)
    op.execute("CREATE UNIQUE INDEX ix_one_main_bot ON bots (is_main) WHERE is_main")
    op.execute("CREATE UNIQUE INDEX ix_named_specialists ON bots (owner_id, lower(name)) WHERE owner_id IS NOT NULL")


def downgrade():
    op.drop_index("ix_named_specialists")
    op.drop_index("ix_one_main_bot")
    op.drop_column("bots", "owner_id")
    op.drop_column("bots", "is_main")
