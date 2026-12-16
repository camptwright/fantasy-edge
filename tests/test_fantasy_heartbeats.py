from datetime import timedelta
from src.models.base import utcnow
from src.models.sleeper import SleeperLeague, SleeperRoster, SleeperLeagueSnapshot
from src.services.fantasy_read_model import revision
from src.services import fantasy_decision_models, fantasy_read_model, workspace_checkpoints
import pytest


async def seed(db):
    at = utcnow() - timedelta(seconds=10)
    rows = [SleeperLeague(league_id='a', platform='sleeper', sport='nfl', name='Test', season='2026',
             status='in_season', roster_positions=['QB'], settings={}, scoring_settings={},raw={},synced_at=at),
            SleeperRoster(league_id='a', roster_id=1, starters=['one'],players=['one'],settings={},synced_at=at),
            SleeperLeagueSnapshot(league_id='a',week=8,kind='projections',payload={'one':10},synced_at=at)]
    db.add_all(rows)
    await db.commit()
    return rows


async def test_forward_heartbeat_keeps_checkpoint_but_not_beyond_its_expiry(db, monkeypatch):
    rows = await seed(db)
    async def build(*args):
        return {'status':'candidate','generated_at':utcnow().isoformat(),'players':[], 'input_timestamps':{}}
    monkeypatch.setattr(fantasy_decision_models,'build',build)
    await fantasy_read_model.refresh(db,'a')
    original = await workspace_checkpoints.read(db,'a')
    before = await revision(db)
    for row in rows:
        row.synced_at += timedelta(seconds=1)
    await db.commit()
    assert await revision(db) == before
    current = await workspace_checkpoints.read(db,'a')
    assert current['read_model'] == original['read_model']
    # Heartbeats never extend a cached decision's validity.
    from src.models.governance import DerivedCheckpoint
    from src.services.forecast_evidence import digest
    checkpoint = await db.get(DerivedCheckpoint,'fantasy:a')
    checkpoint.payload = {**checkpoint.payload,'expires_at':(utcnow()-timedelta(seconds=1)).isoformat()}
    checkpoint.digest = digest(checkpoint.payload)
    await db.commit()
    assert await workspace_checkpoints.read(db,'a') is None


@pytest.mark.parametrize('index', [0,1,2])
async def test_backdated_timestamps_still_invalidate(db,index):
    rows=await seed(db)
    before=await revision(db)
    rows[index].synced_at-=timedelta(seconds=1)
    await db.flush()
    assert await revision(db)>before


async def test_actual_content_changes_still_invalidate_each_source(db):
    league,roster,snapshot=await seed(db)
    for row,attribute,value in [(league,'scoring_settings',{'pass_td':6}),
                                (roster,'reserve',['one']), (snapshot,'payload',{'one':11})]:
        before=await revision(db)
        setattr(row,attribute,value)
        row.synced_at+=timedelta(seconds=1)
        await db.flush()
        assert await revision(db)>before


async def test_espn_league_timestamp_still_invalidates_identity_binding(db):
    rows=await seed(db)
    rows[0].platform='espn'
    await db.flush()
    before=await revision(db)
    rows[0].synced_at+=timedelta(seconds=1)
    await db.flush()
    assert await revision(db)>before


@pytest.mark.parametrize('index', [0,1,2])
async def test_future_timestamp_is_not_a_harmless_heartbeat(db,index):
    rows=await seed(db)
    before=await revision(db)
    rows[index].synced_at=utcnow()+timedelta(hours=1)
    await db.flush()
    assert await revision(db)>before
