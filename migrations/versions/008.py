"""Account promo selection, checkout snapshot and private legal drafts."""

from alembic import op

revision = "008"
down_revision = "007"


def upgrade():
    op.execute(
        """create table promos(code text primary key check(code ~ '^[A-Z0-9_-]{3,24}$'), pct smallint not null check(pct between 1 and 99), enabled boolean not null default true, created_at timestamptz not null default now())"""
    )
    op.execute("alter table users add column promo_code text references promos")
    op.execute("""alter table orders add column promo_code text references promos,
        add column discount_pct smallint not null default 0,
        add column discount_amount int not null default 0,
        add check ((promo_code is null and discount_pct=0 and discount_amount=0)
        or (promo_code is not null and discount_pct between 1 and 99 and discount_amount>0 and amount>0 and months>0 and currency in ('XTR','RUB')))""")
    op.execute(
        "create index promo_use on orders(uid,promo_code) where promo_code is not null"
    )
    op.execute(
        "create table legal_drafts(kind text primary key, body text not null, updated_at timestamptz not null default now())"
    )


def downgrade():
    op.execute("drop table legal_drafts")
    op.execute(
        "alter table orders drop promo_code,drop discount_pct,drop discount_amount"
    )
    op.execute("alter table users drop promo_code")
    op.execute("drop table promos")
