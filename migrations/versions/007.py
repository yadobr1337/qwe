"""Persist the selected YooKassa method and the encrypted store configuration."""

from alembic import op

revision = "007"
down_revision = "006"


def upgrade():
    op.execute("""alter table orders add column yoo_method text
        check (yoo_method is null or (currency='RUB' and yoo_method in ('sbp','bank_card')))""")
    op.execute("""create table yoo_store (
        singleton boolean primary key default true check(singleton),
        credentials text not null,
        updated_at timestamptz not null default now())""")


def downgrade():
    op.execute("drop table yoo_store")
    op.execute("alter table orders drop column yoo_method")
