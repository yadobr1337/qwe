from alembic import op

revision = "002"
down_revision = "001"


def upgrade():
    op.execute("alter table orders add column refund_seen_at timestamptz")


def downgrade():
    op.execute("alter table orders drop column refund_seen_at")
