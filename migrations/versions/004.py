"""Freeze purchased periods and add shared trial entitlement."""

from alembic import op

revision = "004"
down_revision = "003"


def upgrade():
    for statement in (
        "alter table consents add column channel text not null default 'bot'",
        "alter table users add column trial_used_at timestamptz",
        "alter table subscriptions add column trial boolean not null default false",
        """alter table tariffs drop constraint tariffs_id_check,
           add constraint tariff_positive check(id>0),
           add column extra_price int not null default 6000 check(extra_price>=0),
           add column max_devices int not null default 1000 check(max_devices between 1 and 1000),
           add column period_days int not null default 0 check(period_days>=0),
           add column period_months int not null default 0 check(period_months>=0),
           add column archived boolean not null default false""",
        "insert into tariffs(id) values(6) on conflict do nothing",
        "update tariffs set period_days=case when id=1 then 30 else 0 end,period_months=case when id=1 then 0 else id end",
        """update tariffs set enabled=true,price=case id when 1 then 15000 when 6 then 40000 when 12 then 70000 end
            where id in (1,6,12) and not enabled and price=0 and stars=0""",
        """alter table orders add column period_days int not null default 0,
            add column period_months int not null default 0,
            add column trial boolean not null default false,
            add column trial_hours int not null default 0,
            add column extra_devices int not null default 0,
            add column base_amount int not null default 0,
            add column reserve_until timestamptz not null default (now()+interval '30 minutes'),
            add column addon_until timestamptz,
            add column refund_requested_at timestamptz""",
        "update orders set period_months=months,base_amount=amount,reserve_until=created_at+interval '30 minutes'",
    ):
        op.execute(statement)


def downgrade():
    # Refuse lossy downgrades after the new features have been used.
    op.execute("""do $$ begin if exists(select from orders where trial or period_days>0 or extra_devices>0 or months not in (0,1,3,12))
      or exists(select from tariffs where id not in (1,3,6,12))
      then raise exception 'Restore the pre-upgrade backup'; end if; end $$""")
    op.execute("delete from tariffs where id=6")
    op.execute(
        "alter table tariffs drop constraint tariff_positive, add constraint tariffs_id_check check(id in (1,3,12)), drop extra_price, drop max_devices, drop period_days, drop period_months, drop archived"
    )
    op.execute(
        "alter table orders drop period_days, drop period_months, drop trial, drop trial_hours, drop extra_devices, drop base_amount, drop reserve_until, drop addon_until, drop refund_requested_at"
    )
    op.execute("alter table subscriptions drop trial")
    op.execute("alter table users drop trial_used_at")
    op.execute("alter table consents drop channel")
