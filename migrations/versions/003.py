from alembic import op

revision = "003"
down_revision = "002"


def upgrade():
    op.execute("alter table tariffs alter column devices set default 1")
    op.execute(
        "update tariffs set devices=1 where devices=5 and not enabled and price=0 and stars=0"
    )
    op.execute("alter table orders add column demo boolean not null default false")
    op.execute(
        "alter table orders add constraint demo_free check(not demo or (currency='MANUAL' and amount=0))"
    )


def downgrade():
    op.execute("alter table orders drop column demo")
    op.execute("alter table tariffs alter column devices set default 5")
