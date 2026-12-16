"""Future source timestamps must not qualify as harmless heartbeats."""
from alembic import op
import sqlalchemy as sa

revision = '0034_future_heartbeat_guard'
down_revision = '0033_fantasy_heartbeats'
branch_labels = None
depends_on = None
OLD = "WHERE n.synced_at < o.synced_at';"
NEW = "WHERE n.synced_at < o.synced_at OR n.synced_at > clock_timestamp()';"


def replace(old, new):
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute('LOCK TABLE sleeper_leagues, sleeper_rosters, sleeper_league_snapshots IN SHARE ROW EXCLUSIVE MODE')
    source = op.get_bind().scalar(sa.text("SELECT pg_get_functiondef('invalidate_fantasy_inputs()'::regprocedure)"))
    if source.count(old) != 1:
        raise RuntimeError('Unexpected heartbeat function; migration aborted')
    op.execute(source.replace(old, new))


def upgrade():
    replace(OLD, NEW)


def downgrade():
    replace(NEW, OLD)
