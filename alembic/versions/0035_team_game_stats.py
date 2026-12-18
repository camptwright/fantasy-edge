"""Team box scores per game, and the provider's event note (tournament round/region).

Added for men's college basketball (research sport "ncaab"): efficiency
ratings need each team's possessions, which only team box scores give
(offensive rebounds, turnovers, free-throw attempts). `games.event_note`
keeps ESPN's game note, e.g. "NCAA Men's Basketball Championship - West
Region - 1st Round", so tournament games and rounds are queryable.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

revision = '0035_team_game_stats'
down_revision = '0034_future_heartbeat_guard'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('games', sa.Column('event_note', sa.String(160), nullable=True))
    op.create_table(
        'team_game_stats',
        sa.Column('id', UUID(as_uuid=True), primary_key=True),
        sa.Column('game_id', UUID(as_uuid=True), sa.ForeignKey('games.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('team_id', UUID(as_uuid=True), sa.ForeignKey('teams.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('stat_type', sa.String(48), nullable=False),
        sa.Column('value', sa.Float, nullable=False),
        sa.Column('source', sa.String(32), nullable=False),
        sa.Column('observed_at', sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint('game_id', 'team_id', 'stat_type', name='uq_team_game_stat'),
    )
    op.create_index('ix_team_game_stats_team', 'team_game_stats', ['team_id'])


def downgrade():
    op.drop_index('ix_team_game_stats_team', table_name='team_game_stats')
    op.drop_table('team_game_stats')
    op.drop_column('games', 'event_note')
