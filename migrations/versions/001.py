from alembic import op
from pathlib import Path

revision = "001"
down_revision = None


def upgrade():
    for statement in (
        Path(__file__).with_suffix(".sql").read_text(encoding="utf-8").split(";")
    ):
        if statement.strip():
            op.execute(statement)


def downgrade():
    raise RuntimeError("Restore a verified backup to roll back the initial schema")
