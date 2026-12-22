"""Only store node names and countries reported as accessible by Remnawave."""

from alembic import op

revision = "006"
down_revision = "005"


def upgrade():
    op.execute("alter table squads add column nodes jsonb")


def downgrade():
    op.execute("alter table squads drop column nodes")
