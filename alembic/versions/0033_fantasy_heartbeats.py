"""Do not invalidate forecasts for unchanged forward source heartbeats."""
from alembic import op
import sqlalchemy as sa

revision = '0033_fantasy_heartbeats'
down_revision = '0032_evidence_query_indexes'
branch_labels = None
depends_on = None
ANCHOR = "          IF TG_TABLE_NAME IN ('games','players','teams','sleeper_leagues') THEN"


def normalized(alias):
    # ESPN league timestamps also bind provider defense identity at read time;
    # keep full-row invalidation there. Unknown platforms remain conservative.
    return (f"to_jsonb({alias}) - CASE WHEN to_jsonb({alias})->>''platform'' IS NULL "
            f"OR to_jsonb({alias})->>''platform'' = ''sleeper'' "
            "THEN ARRAY[''synced_at''] ELSE ARRAY[]::text[] END")


BLOCK = """          -- 0033: Forward heartbeat alone cannot change a cached forecast.
          -- Its original expiry/input deadlines remain unchanged in readers.
          IF TG_OP='UPDATE' AND TG_TABLE_NAME IN
             ('sleeper_leagues','sleeper_rosters','sleeper_league_snapshots') THEN
            delta_sql := '(SELECT """ + normalized('n') + """ AS r FROM new_rows n
                          EXCEPT SELECT """ + normalized('o') + """ FROM old_rows o)
                         UNION ALL
                         (SELECT """ + normalized('o') + """ AS r FROM old_rows o
                          EXCEPT SELECT """ + normalized('n') + """ FROM new_rows n)
                         UNION ALL
                         SELECT to_jsonb(n) AS r FROM new_rows n JOIN old_rows o
                           ON (to_jsonb(n)-''synced_at'')=(to_jsonb(o)-''synced_at'')
                         WHERE n.synced_at < o.synced_at';
          END IF;
"""


def definition():
    return op.get_bind().scalar(sa.text("SELECT pg_get_functiondef('invalidate_fantasy_inputs()'::regprocedure)"))


def upgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute('LOCK TABLE sleeper_leagues, sleeper_rosters, sleeper_league_snapshots IN SHARE ROW EXCLUSIVE MODE')
    source = definition()
    if source.count(ANCHOR) != 1 or '0033: Forward heartbeat' in source:
        raise RuntimeError('Unexpected invalidation function; migration aborted')
    op.execute(source.replace(ANCHOR, BLOCK + ANCHOR))


def downgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute('LOCK TABLE sleeper_leagues, sleeper_rosters, sleeper_league_snapshots IN SHARE ROW EXCLUSIVE MODE')
    source = definition()
    if source.count(BLOCK) != 1:
        raise RuntimeError('Unexpected heartbeat function; rollback aborted')
    op.execute(source.replace(BLOCK, ''))
