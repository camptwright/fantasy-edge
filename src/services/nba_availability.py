"""Official NBA report revisions, conservatively bound to one event and player."""
import hashlib
import re
import subprocess
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo
from functools import lru_cache
import httpx
from sqlalchemy import select
from config.settings import get_settings
from src.models.facts import Game
from src.models.identity import Player, Team
from src.services.roster_stat_prospective import publish
from src.utils import archive_io

PAGE = 'https://official.nba.com/nba-injury-report-{season}-{end}-season/'
DIRECTORY = 'nba-official-availability'
STATUSES = {'Out', 'Doubtful', 'Questionable', 'Probable', 'Available'}
ET = ZoneInfo('America/New_York')


async def public_report(fetch,page,now):
    """Prefer the index; a denied index may use five recent public PDF URLs.

    No authentication, challenge solving, or denied PDF retry. Every retrieved
    PDF still passes the same content/header timestamp checks in collect().
    """
    prefix='https://ak-static.cms.nba.com/referee/injury/Injury-Report_'
    try:
        html=(await fetch(page)).decode()
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code!=403:raise
        at=now.astimezone(ET).replace(second=0,microsecond=0)
        at=at.replace(minute=at.minute//15*15)
        for offset in range(5):
            reported=at-timedelta(minutes=15*offset)
            source=prefix+reported.strftime('%Y-%m-%d_%I_%M%p')+'.pdf'
            try:return reported,source,await fetch(source)
            except httpx.HTTPStatusError as error:
                if error.response.status_code!=404:raise
        return None
    links=set(re.findall(re.escape(prefix)+r'(\d{4}-\d{2}-\d{2}_\d{2}_\d{2}[AP]M)\.pdf',html))
    stamped=[(datetime.strptime(s,'%Y-%m-%d_%I_%M%p').replace(tzinfo=ET),s) for s in links]
    current=[(at,s) for at,s in stamped if timedelta(0)<=now-at<=timedelta(days=1)]
    if not current:return None
    reported,stamp=max(current);source=prefix+stamp+'.pdf'
    return reported,source,await fetch(source)


def name(value):
    if ',' in value:
        parts = [p.strip() for p in value.split(',')]
        if len(parts) == 3 and parts[1].lower().strip('.') in {'jr', 'sr', 'ii', 'iii', 'iv', 'v'}:
            value = parts[2] + ' ' + parts[0] + ' ' + parts[1]
        else:
            last, first = value.split(',', 1)
            value = first + ' ' + last
    return re.sub(r'[^a-z0-9]', '', unicodedata.normalize('NFKD', value).encode('ascii', 'ignore').decode().lower())


def parse_layout(text):
    """Parse Poppler's fixed-column layout, preserving continuation context."""
    rows, columns, date, matchup, team, time = [], None, None, None, None, None
    for line in text.splitlines():
        if all(h in line for h in ('Game Date', 'Game Time', 'Matchup', 'Player Name', 'Current Status', 'Reason')):
            headers = ('Game Date', 'Game Time', 'Matchup', 'Team', 'Player Name', 'Current Status', 'Reason')
            columns = [line.index(h) for h in headers]
            if columns != sorted(columns):
                raise ValueError('unexpected report columns')
            continue
        if not columns or not line.strip() or 'Injury Report:' in line or re.search(r'Page \d+ of \d+', line):
            continue
        cells = [line[a:b].strip() for a, b in zip(columns, columns[1:] + [max(len(line), columns[-1] + 1)])]
        d, t, match, tm, player, status, reason = cells
        if d:
            if not re.fullmatch(r'\d{2}/\d{2}/\d{4}', d):
                continue
            date = d
        if t: time = t
        if match:
            if not re.fullmatch(r'[A-Z]{2,3}@[A-Z]{2,3}', match):
                continue
            matchup, team = match, None
        if tm: team = tm
        if 'NOT YET SUBMITTED' in ' '.join((player, status, reason)):
            if date and matchup and team:
                rows.append({'date': date, 'time': time, 'matchup': matchup, 'team': team,
                             'player': None, 'status': 'NOT_YET_SUBMITTED', 'reason': None})
        elif status in STATUSES and date and matchup and team and player:
            rows.append({'date': date, 'time': time, 'matchup': matchup, 'team': team,
                         'player': player, 'status': status.upper(), 'reason': reason})
        elif reason and rows and not player and not status:
            rows[-1]['reason'] = ((rows[-1].get('reason') or '') + ' ' + reason).strip()
    if columns is None:
        raise ValueError('missing official report header')
    return rows


def bind(rows, games, teams, players):
    by_code = {str(t.nflverse_abbr or '').upper(): t for t in teams if t.nflverse_abbr}
    # Official NBA matchup codes differ from the ESPN aliases already in
    # config/team_aliases/nba.yaml. These are explicit crosswalks, not fuzzy matches.
    for official, espn in {'GSW':'GS', 'NOP':'NO', 'NYK':'NY', 'SAS':'SA', 'UTA':'UTAH', 'WAS':'WSH'}.items():
        if official not in by_code and espn in by_code: by_code[official] = by_code[espn]
    result, unresolved = [], 0
    for row in rows:
        away, home = row['matchup'].split('@')
        a, h = by_code.get(away), by_code.get(home)
        matches = [g for g in games if a and h and g.away_team_id == a.id and g.home_team_id == h.id
                   and g.game_time and g.game_time.astimezone(ET).strftime('%m/%d/%Y') == row['date']]
        team = next((t for t in (a, h) if t and name(t.name) == name(row['team'])), None)
        if len(matches) != 1 or team is None:
            unresolved += 1
            continue
        athletes = [p for p in players if p.current_team_id == team.id and row['player'] and name(p.full_name) == name(row['player'])]
        if row['player'] and len(athletes) != 1:
            unresolved += 1
            continue
        result.append({**row, 'game_id': str(matches[0].id), 'kickoff': matches[0].game_time.isoformat(),
                       'team_id': str(team.id), 'player_id': str(athletes[0].id) if athletes else None,
                       'binding': 'unique_current_team_player_and_event_date_matchup'})
    return result, unresolved


async def collect(db, *, now=None, fetcher=None, extractor=None):
    now = now or datetime.now(timezone.utc)
    root = Path(get_settings().raw_archive_dir) / DIRECTORY
    paths = archive_io.files(root / 'reports')
    if paths:
        try:
            if timedelta(0) <= now - datetime.fromisoformat(archive_io.read_json(paths[-1])['observed_at']) < timedelta(minutes=15):
                return {'status': 'fresh_archive'}
        except (ValueError, KeyError, OSError): pass
    season = now.year if now.month >= 7 else now.year - 1
    page = PAGE.format(season=season, end=str(season + 1)[-2:])
    async with httpx.AsyncClient(timeout=8, follow_redirects=True) as client:
        async def fetch(url):
            response = await client.get(url)
            response.raise_for_status()
            if len(response.content) > 8_000_000: raise ValueError('oversized official report')
            return response.content
        fetch = fetcher or fetch
        report=await public_report(fetch,page,now)
        if report is None:return {'status':'no_current_official_report'}
        reported,source,pdf=report
    if not pdf.startswith(b'%PDF-'): raise ValueError('official report is not PDF')
    if extractor:
        text = extractor(pdf)
    else:
        try:
            text = subprocess.run(['pdftotext', '-layout', '-', '-'], input=pdf, capture_output=True, check=True, timeout=30).stdout.decode()
        except FileNotFoundError:
            return {'status': 'parser_unavailable'}
    raw = parse_layout(text)
    heading = re.search(r'Injury Report:\s*(\d{2}/\d{2}/\d{2}\s+\d{1,2}:\d{2}\s+[AP]M)', text)
    if not heading or datetime.strptime(heading.group(1), '%m/%d/%y %I:%M %p').replace(tzinfo=ET) != reported:
        raise ValueError('official report revision timestamp mismatch')
    games = (await db.scalars(select(Game).where(Game.sport == 'nba', Game.status == 'scheduled',
        Game.game_time.is_not(None), Game.game_time > now, Game.game_time < now + timedelta(days=3)))).all()
    teams = (await db.scalars(select(Team).where(Team.sport == 'nba'))).all()
    players = (await db.scalars(select(Player).where(Player.sport == 'nba'))).all()
    rows, unresolved = bind(raw, games, teams, players)
    sha = hashlib.sha256(pdf).hexdigest()
    (root / 'sources').mkdir(parents=True, exist_ok=True)
    try:
        with (root / 'sources' / (sha + '.pdf')).open('xb') as stream: stream.write(pdf)
    except FileExistsError: pass
    payload = {'status': 'observed_official_report', 'observed_at': now.isoformat(), 'reported_at': reported.isoformat(),
               'source': source, 'source_sha256': sha, 'rows': rows, 'unresolved_rows': unresolved,
               'note': 'Not listed and not yet submitted do not establish availability. No medical return time is inferred.'}
    publish(root / 'reports' / (now.strftime('%Y%m%dT%H%M%S%f') + '.json'), payload)
    return {'status': payload['status'], 'bound_rows': len(rows), 'unresolved_rows': unresolved}


@lru_cache(maxsize=4)
def _report(path):
    return archive_io.read_json(path)


def for_player(game, player, now, *, root=None):
    paths = archive_io.files(Path(root or get_settings().raw_archive_dir) / DIRECTORY / 'reports')
    base = {'status': 'missing_official_game_report', 'used_for_numeric_adjustment': False}
    if not paths: return base
    try:
        report = _report(paths[-1])
        if not timedelta(0) <= now - datetime.fromisoformat(report['observed_at']) <= timedelta(minutes=60):
            return {**base, 'status': 'stale_official_report'}
        if not timedelta(0) <= now - datetime.fromisoformat(report['reported_at']) <= timedelta(hours=6):
            return {**base, 'status': 'stale_official_report'}
        rows = [r for r in report['rows'] if r['game_id'] == str(game.id) and r.get('kickoff') == game.game_time.isoformat()]
        mine = [r for r in rows if r['player_id'] == str(player.id) and r['team_id'] == str(player.current_team_id)]
        status = mine[0]['status'] if len(mine) == 1 else 'conflicting_official_reports' if mine else 'NOT_YET_SUBMITTED' if any(r['team_id'] == str(player.current_team_id) and r['status'] == 'NOT_YET_SUBMITTED' for r in rows) else 'no_player_report'
        return {**base, 'status': status, 'reports': mine, 'source': report['source'],
                'source_sha256': report['source_sha256'], 'reported_at': report['reported_at'], 'observed_at': report['observed_at']}
    except (ValueError, KeyError, TypeError, OSError): return {**base, 'status': 'invalid_official_report'}


def minute_scenarios(projection, stat, line, probability, availability=None, *, restriction=None):
    """Conditional sensitivity, never an estimated chance of being available."""
    minutes, mean = projection.get('minutes'), projection.get(stat)
    if not isinstance(minutes, (int, float)) or minutes <= 0 or mean is None: return []
    out = []
    for label, multiplier in (('reduced_minutes_sensitivity', .75), ('historical_role', 1), ('expanded_role_sensitivity', 1.15)):
        target = min(48., minutes * multiplier)
        if restriction is not None: target = min(target, restriction)
        conditional = mean * target / minutes
        out.append({'scenario': label, 'minutes': target, 'projection': conditional,
                    'over_probability': probability(stat, conditional, line),
                    'assumption': 'Rate held constant; no role-change or injury-return probability fitted.',
                    'conditional_on_playing': True})
    return out
