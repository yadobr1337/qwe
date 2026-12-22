"""Operator actions with durable absolute renewal targets."""

from alembic import op

revision = "005"
down_revision = "004"


def upgrade():
    op.execute(
        "alter table users add column ban_until timestamptz, add column ban_reason text, add column ban_sync boolean not null default false"
    )
    op.execute("create index due_bans on users(ban_until) where blocked")
    op.execute("""create function vpn_manual_block() returns trigger language plpgsql as $$
    begin
        new.ban_until=null;
        new.ban_reason=null;
        new.ban_sync=false;
        return new;
    end $$""")
    op.execute("""create trigger vpn_manual_block before update of blocked on users
    for each row execute function vpn_manual_block()""")
    op.execute("""create table day_jobs(
    id text primary key, actor bigint not null, audience text not null,
    days integer not null check(days between 1 and 3650), reason text not null,
    send boolean not null, created_at timestamptz not null default now(), confirmed_at timestamptz)""")
    op.execute("""create table day_targets(
    job text references day_jobs, uid bigint references users, primary key(job,uid),
    state text not null default 'queued' check(state in ('queued','failed','done')),
    before_at timestamptz, target_at timestamptz, error text)""")
    op.execute("create index day_queue on day_targets(uid) where state='queued'")


def downgrade():
    op.execute("drop table day_targets,day_jobs")
    op.execute("drop trigger vpn_manual_block on users")
    op.execute("drop function vpn_manual_block()")
    op.execute(
        "alter table users drop column ban_until,drop column ban_reason,drop column ban_sync"
    )
