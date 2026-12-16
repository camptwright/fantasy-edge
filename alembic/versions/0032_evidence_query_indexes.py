"""Indexes for actual typed evidence and game-leading statistics queries.

Concurrent builds avoid blocking result corrections. JSON evidence bytes and
the existing player/game/stat uniqueness constraint remain untouched.
"""
from alembic import op

revision='0032_evidence_query_indexes'
down_revision='0031_never_drop'
branch_labels=None
depends_on=None

INDEXES={
    'ix_forecast_archives_kind_created':'ON forecast_archives (kind, created_at DESC, digest DESC)',
    'ix_player_game_stats_game_player_stat':'ON player_game_stats (game_id, player_id, stat_type)',
    'ix_shadow_entries_id':"ON forecast_archives ((payload->>'id')) WHERE kind='shadow_entries'",
    'ix_shadow_closes_entry_id':"ON forecast_archives ((payload->>'entry_id')) WHERE kind='shadow_closes'",
    'ix_fantasy_decision_league_created':"ON forecast_archives ((payload->>'league_id'), created_at DESC, digest) WHERE kind='fantasy_decision'",
}


def upgrade():
    with op.get_context().autocommit_block():
        for name,definition in INDEXES.items():
            op.execute('CREATE INDEX CONCURRENTLY IF NOT EXISTS '+name+' '+definition)


def downgrade():
    with op.get_context().autocommit_block():
        for name in reversed(INDEXES):op.execute('DROP INDEX CONCURRENTLY IF EXISTS '+name)
