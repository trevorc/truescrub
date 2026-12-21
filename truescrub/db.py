import datetime
import itertools
import json
import logging
import operator
import sqlite3
from typing import FrozenSet, Iterator, Optional, Tuple, List, Dict, Set

import trueskill

from truescrub.envconfig import DATA_DIR, SQLITE_TIMEOUT
from truescrub.models import Player, RoundRow, SkillHistory, PlayerRoundStats
from truescrub.models import GameStateSummary, RatedRound, RatedRoundPlayer
from truescrub.models import SKILL_MEAN, SKILL_STDEV


def adapt_datetime(dt):
    if dt.tzinfo is not None:
        dt = dt.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return dt.isoformat(sep=" ")

def adapt_date(d):
    return d.isoformat()

sqlite3.register_adapter(datetime.datetime, adapt_datetime)
sqlite3.register_adapter(datetime.date, adapt_date)


GAME_DB_NAME = 'games.db'
SKILL_DB_NAME = 'skill.db'

KILL_COEFF = 0.2778
DEATH_COEFF = 0.2559
DAMAGE_COEFF = 0.00651
KAS_COEFF = 0.00633
INTERCEPT = 0.18377
COEFFICIENTS = KILL_COEFF, DEATH_COEFF, DAMAGE_COEFF, KAS_COEFF, INTERCEPT
COEFFICIENTS_DICT = {
    'kill_coeff': KILL_COEFF,
    'death_coeff': DEATH_COEFF,
    'damage_coeff': DAMAGE_COEFF,
    'kas_coeff': KAS_COEFF,
    'intercept': INTERCEPT,
}

logger = logging.getLogger(__name__)


#################
### Utilities ###
#################

def execute(connection: sqlite3.Connection, query: str, params=()) \
        -> Iterator[tuple]:
    cursor = connection.cursor()
    cursor.execute(query, params)
    return cursor


def execute_one(connection: sqlite3.Connection, query: str, params=()) \
        -> tuple:
    return next(execute(connection, query, params))


##########################
### Game DB Operations ###
##########################

def get_game_db():
    db_path = DATA_DIR.joinpath(GAME_DB_NAME)
    return sqlite3.connect(db_path, timeout=SQLITE_TIMEOUT)


def insert_game_state(game_db, state):
    cursor = game_db.cursor()
    cursor.execute('INSERT INTO game_state (game_state) VALUES (?)',
                   (state,))
    return cursor.lastrowid


def get_game_state_count(game_db) -> int:
    return execute_one(game_db, '''
    SELECT COUNT(*) FROM game_state
    ''')[0]


def get_raw_game_states(game_db) -> \
      Iterator[Tuple[int, int, dict]]:
    for game_state_id, created_at, game_state in execute(game_db, '''
    SELECT game_state_id
         , CAST(strftime('%s', created_at) AS INTEGER) AS created_at_unixtime
         , game_state
    FROM game_state 
    '''):
        yield game_state_id, created_at, json.loads(game_state)


def get_round_end_game_states(game_db, game_state_range) -> \
        Iterator[Tuple[int, int, dict]]:
    if game_state_range is None:
        where_clause = ''
        params = ()
    else:
        where_clause = 'AND game_state_id BETWEEN ? AND ?'
        params = game_state_range

    for game_state_id, created_at, game_state in execute(game_db, '''
    SELECT game_state_id
         , CAST(strftime('%s', created_at) AS INTEGER)
         , game_state
    FROM game_state
    WHERE json_extract(game_state, '$.round.phase') = 'over'
      AND json_extract(game_state, '$.previously.round.phase') = 'live'
      {}
    ORDER BY game_state_id
    '''.format(where_clause), params):
        yield game_state_id, created_at, json.loads(game_state)


GAME_STATE_SUMMARY_COLUMNS = '''
    gs.game_state_id
  , CAST(strftime('%s', gs.created_at) AS INTEGER)
  , json_extract(gs.game_state, '$.provider.timestamp')
  , json_extract(gs.game_state, '$.map.name')
  , json_extract(gs.game_state, '$.map.phase')
  , json_extract(gs.game_state, '$.map.round')
  , json_extract(gs.game_state, '$.round.phase')
  , json_extract(gs.game_state, '$.round.win_team')
  , json_extract(gs.game_state, '$.map.team_ct.score')
  , json_extract(gs.game_state, '$.map.team_t.score')
  , json_extract(gs.game_state, '$.round.phase') IS 'over'
    AND json_extract(gs.game_state, '$.previously.round.phase') IS 'live'
  , EXISTS (SELECT 1 FROM json_each(gs.game_state, '$.allplayers'))
  , (SELECT COUNT(*)
     FROM json_each(gs.game_state, '$.allplayers')
     WHERE json_extract(value, '$.team') = 'CT'
       AND json_extract(value, '$.name') IS NOT 'unconnected')
  , (SELECT COUNT(*)
     FROM json_each(gs.game_state, '$.allplayers')
     WHERE json_extract(value, '$.team') = 'T'
       AND json_extract(value, '$.name') IS NOT 'unconnected')
'''


def from_unixtime(seconds: Optional[int]) -> Optional[datetime.datetime]:
    if seconds is None:
        return None
    return datetime.datetime.fromtimestamp(seconds, tz=datetime.timezone.utc)


def make_game_state_summary(row: tuple) -> GameStateSummary:
    (game_state_id, create_time, provider_time, map_name, map_phase,
     map_round, round_phase, win_team, ct_score, t_score, ends_round,
     allplayers_present, ct_player_count, t_player_count) = row
    return GameStateSummary(
        game_state_id=game_state_id,
        create_time=from_unixtime(create_time),
        provider_time=from_unixtime(provider_time),
        map_name=map_name,
        map_phase=map_phase,
        map_round=map_round,
        round_phase=round_phase,
        win_team=win_team,
        ct_score=ct_score,
        t_score=t_score,
        ends_round=bool(ends_round),
        allplayers_present=bool(allplayers_present),
        ct_player_count=ct_player_count,
        t_player_count=t_player_count,
    )


def get_game_state_summaries(game_db, game_state_range: Tuple[int, int]) \
        -> Iterator[GameStateSummary]:
    """Summarizes the game states in an inclusive id range, oldest first.

    Rows are read lazily, so taking only the first costs one row.
    """
    rows = execute(game_db, '''
    SELECT {}
    FROM game_state gs
    WHERE gs.game_state_id BETWEEN ? AND ?
    ORDER BY gs.game_state_id
    '''.format(GAME_STATE_SUMMARY_COLUMNS), game_state_range)
    return map(make_game_state_summary, rows)


def get_last_game_state_summary(game_db) -> Optional[GameStateSummary]:
    try:
        row = execute_one(game_db, '''
        SELECT {}
        FROM game_state gs
        WHERE gs.game_state_id = (SELECT MAX(game_state_id) FROM game_state)
        '''.format(GAME_STATE_SUMMARY_COLUMNS))
    except StopIteration:
        return None
    return make_game_state_summary(row)


def initialize_game_db(game_db):
    logger.debug('Initializing game_db')
    cursor = game_db.cursor()
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS game_state(
      game_state_id  INTEGER PRIMARY KEY
    , created_at     DATETIME DEFAULT CURRENT_TIMESTAMP
    , game_state     TEXT NOT NULL
    );
    ''')
    cursor.execute('''
    CREATE INDEX IF NOT EXISTS ix_game_state_round_phase_transition
    ON game_state (
      json_extract(game_state, '$.round.phase')
    , json_extract(game_state, '$.previously.round.phase')
    );
    ''')
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS seasons(
      season_id  INTEGER PRIMARY KEY
    , start_date DATETIME NOT NULL
    )''')
    cursor.execute('''
    REPLACE INTO seasons (season_id, start_date)
    VALUES (1, '2019-01-01')
    ''')


###########################
### Skill DB Operations ###
###########################

def get_skill_db(name: str = SKILL_DB_NAME):
    connection = sqlite3.connect(DATA_DIR.joinpath(name), timeout=SQLITE_TIMEOUT)
    cursor = connection.cursor()
    cursor.execute('PRAGMA foreign_keys = ON')
    cursor.execute('PRAGMA defer_foreign_keys = ON')
    return connection


def replace_skill_db(new_db_name: str):
    DATA_DIR.joinpath(new_db_name).rename(
        DATA_DIR.joinpath(SKILL_DB_NAME))


def replace_seasons(skill_db, season_rows):
    skill_db.executemany('''
    REPLACE INTO seasons (season_id, start_date)
    VALUES (?, ?)
    ''', season_rows)


def upsert_player_names(skill_db, players: {int: str}):
    skill_db.executemany('''
    INSERT INTO players (player_id, steam_name)
    VALUES (?, ?)
    ON CONFLICT (player_id)
    DO UPDATE SET steam_name = excluded.steam_name
    ''', players.items())


def get_map_names_to_ids(skill_db) -> {str: int}:
    return {
        map_name: map_id
        for map_name, map_id
        in execute(skill_db, '''
        SELECT map_name, map_id
        FROM maps
        ''')
    }


def replace_maps(skill_db, map_names: {str}):
    skill_db.executemany('''
    INSERT INTO maps (map_name)
    VALUES (?)
    ON CONFLICT (map_name) DO NOTHING
    ''', [(name,) for name in map_names])


def insert_rounds(skill_db, rounds: List[Dict]) -> (int, int):
    if len(rounds) == 0:
        raise ValueError

    map_names_to_id = get_map_names_to_ids(skill_db)

    cursor = skill_db.cursor()
    for rnd in rounds:
        cursor.execute('''
        INSERT INTO rounds (
          season_id, game_state_id, created_at, map_id, winner, loser, mvp
        )
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ''', (
            rnd['season_id'],
            rnd['game_state_id'],
            rnd['created_at'],
            map_names_to_id[rnd['map_name']],
            rnd['winner'],
            rnd['loser'],
            rnd['mvp'],
        ))

    max_round_id = cursor.lastrowid
    return max_round_id - len(rounds) + 1, max_round_id


def insert_round_stats(skill_db, round_stats_by_game_state_id: Dict[int, Dict[int, PlayerRoundStats]]):
    min_game_state_id = min(round_stats_by_game_state_id.keys())
    max_game_state_id = max(round_stats_by_game_state_id.keys())

    round_mappings = execute(skill_db, '''
    SELECT game_state_id, round_id
    FROM rounds
    WHERE game_state_id BETWEEN ? AND ?
    ''', (min_game_state_id, max_game_state_id))

    game_state_id_to_round_id = {
        row[0]: row[1]
        for row in round_mappings
        if row[0] in round_stats_by_game_state_id
    }

    skill_db.executemany('''
    INSERT INTO round_stats (round_id, player_id, kills, assists, damage, survived, headshots)
    VALUES (?, ?, ?, ?, ?, ?, ?)
    ''', [
        (
            game_state_id_to_round_id[game_state_id],
            player_id,
            player_stats.kills,
            player_stats.assists,
            player_stats.damage,
            player_stats.survived,
            player_stats.headshots,
        )
        for game_state_id, round_stats in round_stats_by_game_state_id.items()
        for player_id, player_stats in round_stats.items()
    ])


def get_all_players(skill_db) -> List[Player]:
    player_rows = execute(skill_db, '''
    SELECT player_id
         , steam_name
         , skill_mean
         , skill_stdev
         , impact_rating
    FROM players
    ''')

    return [
        Player(int(player_id), steam_name,
               skill_mean, skill_stdev, impact_rating)
        for player_id, steam_name, skill_mean, skill_stdev, impact_rating
        in player_rows
    ]


def get_overall_skills(skill_db) -> Dict[int, trueskill.Rating]:
    return {
        player.player_id: player.skill
        for player in get_all_players(skill_db)
    }


def get_player_round_stat_averages(skill_db, player_id) -> dict:
    (
        average_mvps,
        average_kills,
        average_deaths,
        average_damage,
        average_kas,
    ) = execute_one(skill_db, '''
    SELECT AVG(mvp_rating)
         , AVG(kill_rating)
         , -AVG(death_rating)
         , AVG(damage_rating)
         , AVG(kas_rating)
    FROM rating_components
    WHERE player_id = ?
    GROUP BY player_id
    ''', (player_id,))

    return {
        'average_mvps': average_mvps,
        'average_kills': average_kills,
        'average_deaths': average_deaths,
        'average_damage': average_damage,
        'average_kas': average_kas,
    }


def get_player_round_stat_averages_by_season(
        skill_db, player_id) -> Dict[int, dict]:
    # Call me when SQLite supports WITH ROLLUP
    stat_rows = execute(skill_db, '''
    SELECT r.season_id
         , AVG(rc.mvp_rating)
         , AVG(rc.kill_rating)
         , -AVG(rc.death_rating)
         , AVG(rc.damage_rating)
         , AVG(rc.kas_rating)
    FROM rating_components rc
    JOIN rounds r
      ON rc.round_id = r.round_id
    WHERE rc.player_id = ?
    GROUP BY r.season_id
           , rc.player_id
    ORDER BY season_id
    ''', (player_id,))

    return {
        season_id: {
            'average_mvps': average_mvps,
            'average_kills': average_kills,
            'average_deaths': average_deaths,
            'average_damage': average_damage,
            'average_kas': average_kas,
        }
        for (
            season_id,
            average_mvps,
            average_kills,
            average_deaths,
            average_damage,
            average_kas,
        ) in stat_rows
    }


def get_overall_impact_ratings(skill_db) -> Dict[int, float]:
    return dict(execute(skill_db, '''
    SELECT rc.player_id
         , :kill_coeff * AVG(rc.kill_rating)
         + :death_coeff * AVG(rc.death_rating)
         + :damage_coeff * AVG(rc.damage_rating)
         + :kas_coeff * AVG(rc.kas_rating)
         + :intercept
         AS rating
     FROM rating_components rc
     GROUP BY rc.player_id
     ''', COEFFICIENTS_DICT))


def get_impact_ratings_by_season(skill_db) -> {int: {int: float}}:
    rating_rows = execute(skill_db, '''
    SELECT r.season_id
         , rc.player_id
         , :kill_coeff * AVG(rc.kill_rating)
         + :death_coeff * AVG(rc.death_rating)
         + :damage_coeff * AVG(rc.damage_rating)
         + :kas_coeff * AVG(rc.kas_rating)
         + :intercept
         AS rating
     FROM rating_components rc
     JOIN rounds r ON r.round_id = rc.round_id
     GROUP BY r.season_id
            , rc.player_id
     ORDER BY r.season_id
     ''', COEFFICIENTS_DICT)

    return {
        season_id: {
            row[1]: row[2]
            for row in season_ratings
        }
        for season_id, season_ratings
        in itertools.groupby(rating_rows, operator.itemgetter(0))
    }


def get_player_skills_by_season(skill_db, player_id: int) -> {int: Player}:
    skill_rows = execute(skill_db, '''
    SELECT skills.season_id
         , skills.player_id
         , players.steam_name
         , skills.mean
         , skills.stdev
         , skills.impact_rating
    FROM players
    JOIN skills
    ON players.player_id = skills.player_id
    WHERE players.player_id = ?
    ''', (player_id,))
    return {
        season_id: Player(int(player_id), steam_name,
                          skill_mean, skill_stdev, impact_rating)
        for (
            season_id,
            player_id,
            steam_name,
            skill_mean,
            skill_stdev,
            impact_rating,
        ) in skill_rows
    }


def get_player_rows_by_season(skill_db, seasons):
    if seasons is None:
        where_clause = ''
        params = ()
    else:
        where_clause = 'WHERE skills.season_id IN ({})'.format(
                ', '.join('?' * len(seasons)))
        params = seasons

    player_rows = execute(skill_db, '''
    SELECT skills.season_id
         , players.player_id
         , players.steam_name
         , skills.mean
         , skills.stdev
         , skills.impact_rating
    FROM players
    JOIN skills
    ON   players.player_id = skills.player_id
    {}
    ORDER BY skills.season_id
    '''.format(where_clause), params)

    return itertools.groupby(player_rows, operator.itemgetter(0))


def get_skills_by_season(skill_db, seasons: List[int]) \
        -> Dict[int, Dict[int, trueskill.Rating]]:
    return {
        season_id: {
            player_row[1]: trueskill.Rating(player_row[3], player_row[4])
            for player_row in season_players
        }
        for season_id, season_players
        in get_player_rows_by_season(skill_db, seasons)
    }


def get_season_players(skill_db, season: int):
    return [
        Player(int(player_id), steam_name,
               skill_mean, skill_stdev, impact_rating)
        for season_id, player_rows
        in get_player_rows_by_season(skill_db, [season])
        for season_id_, player_id, steam_name,
            skill_mean, skill_stdev, impact_rating
        in player_rows
    ]


def get_player_profile(skill_db, player_id: int):
    (
        steam_name,
        skill_mean,
        skill_stdev,
        impact_rating,
        rounds_won,
        rounds_lost,
    ) = execute_one(skill_db, '''
    SELECT p.steam_name
         , skill_mean
         , skill_stdev
         , impact_rating
         , IFNULL(rounds_won.num_rounds, 0)
         , IFNULL(rounds_lost.num_rounds, 0)
    FROM players p
    LEFT JOIN ( SELECT m.player_id, COUNT(*) AS num_rounds
                FROM rounds r
                JOIN team_membership m ON r.winner = m.team_id
                GROUP BY m.player_id
              ) rounds_won
    ON p.player_id = rounds_won.player_id
    LEFT JOIN ( SELECT m.player_id, COUNT(*) AS num_rounds
                FROM rounds r
                JOIN team_membership m ON r.loser = m.team_id
                GROUP BY m.player_id
              ) rounds_lost
    ON p.player_id = rounds_lost.player_id
    WHERE p.player_id = ?
    ''', (player_id,))
    player = Player(player_id, steam_name,
                    skill_mean, skill_stdev, impact_rating)
    overall_record = {
        'rounds_won': rounds_won,
        'rounds_lost': rounds_lost,
    }
    return player, overall_record


def get_last_round_season(skill_db) -> Optional[int]:
    """The season of the most recent round, or None when there are no rounds.

    Pairs with get_players_in_last_round so the player pool and the season
    are taken from the same round instead of being resolved independently.
    """
    try:
        return execute_one(skill_db, '''
        SELECT season_id
        FROM rounds
        WHERE round_id = (SELECT MAX(round_id) FROM rounds)
        ''')[0]
    except StopIteration:
        return None


def get_players_in_last_round(skill_db) -> Set[int]:
    player_ids = execute(skill_db, '''
    SELECT player_id
    FROM round_players
    WHERE round_id = (SELECT MAX(round_id) FROM rounds)
    ''')
    return {row[0] for row in player_ids}


def get_match_days(skill_db, tz: datetime.timezone) -> List[datetime.date]:
    tz_offset = adapt_timezone(tz)
    days = execute(skill_db, '''
    SELECT DISTINCT date(created_at, ?) AS match_day
    FROM rounds
    ORDER BY match_day DESC
    ''', (tz_offset,))
    return [datetime.date.fromisoformat(day) for day, in days]


def get_all_rounds(skill_db, round_range: Tuple[int, int]) -> List[RoundRow]:
    if round_range is not None:
        where_clause = 'WHERE round_id BETWEEN ? AND ?'
        params = round_range
    else:
        where_clause = ''
        params = []

    rounds = execute(skill_db, '''
    SELECT round_id, created_at, season_id, winner, loser, mvp
    FROM rounds
    {}
    '''.format(where_clause), params)
    return [
        RoundRow(round_id, created_at, season_id, winner, loser, mvp)
        for round_id, created_at, season_id, winner, loser, mvp
        in rounds
    ]


def get_rated_rounds(skill_db, game_state_range: Tuple[int, int],
                     limit: int) -> Tuple[List[RatedRound], bool]:
    """The newest rated rounds whose round-end state is in an inclusive range.

    Returns at most `limit` rounds, newest first, and whether the range holds
    more. Rounds are inserted in game state order, so round_id and
    game_state_id sort alike and the range is always a run of the newest
    rows: reading them backwards by primary key needs no index on
    game_state_id.
    """
    start, end = game_state_range
    window = [round_id for round_id, in execute(skill_db, '''
    SELECT round_id
    FROM (SELECT round_id, game_state_id
          FROM rounds
          WHERE game_state_id <= ?
          ORDER BY round_id DESC
          LIMIT ?)
    WHERE game_state_id >= ?
    ''', (end, limit + 1, start))]
    has_more = len(window) > limit
    window = window[:limit]
    if not window:
        return [], has_more

    rows = execute(skill_db, '''
    SELECT r.round_id
         , r.game_state_id
         , r.season_id
         , CAST(strftime('%s', r.created_at) AS INTEGER)
         , m.map_name
         , rs.player_id
         , p.steam_name
         , EXISTS (SELECT 1 FROM team_membership tm
                   WHERE tm.player_id = rs.player_id
                     AND tm.team_id = r.winner)
         , r.mvp IS rs.player_id
         , rs.kills
         , rs.assists
         , rs.headshots
         , rs.damage
         , rs.survived
         , COALESCE(before.skill_mean, ?)
         , COALESCE(before.skill_stdev, ?)
         , after.skill_mean
         , after.skill_stdev
    FROM rounds r
    JOIN maps m
    ON   m.map_id = r.map_id
    JOIN round_stats rs
    ON   rs.round_id = r.round_id
    JOIN players p
    ON   p.player_id = rs.player_id
    JOIN overall_skill_history after
    ON   after.player_id = rs.player_id
    AND  after.round_id = r.round_id
    LEFT JOIN overall_skill_history before
    ON   before.player_id = rs.player_id
    AND  before.round_id = (SELECT MAX(round_id)
                            FROM overall_skill_history
                            WHERE player_id = rs.player_id
                              AND round_id < r.round_id)
    WHERE r.round_id BETWEEN ? AND ?
    ORDER BY r.round_id DESC, 8 DESC, rs.player_id
    ''', (SKILL_MEAN, SKILL_STDEV, window[-1], window[0]))

    rounds = []
    for (round_id, game_state_id, season_id, created_at, map_name), players \
            in itertools.groupby(rows, operator.itemgetter(0, 1, 2, 3, 4)):
        rounds.append(RatedRound(
            round_id=round_id,
            game_state_id=game_state_id,
            season_id=season_id,
            created_at=from_unixtime(created_at),
            map_name=map_name,
            players=tuple(
                RatedRoundPlayer(
                    player_id=player_id,
                    steam_name=steam_name,
                    won=bool(won),
                    mvp=bool(mvp),
                    kills=kills,
                    assists=assists,
                    headshots=headshots,
                    damage=damage,
                    survived=bool(survived),
                    skill_mean_before=mean_before,
                    skill_stdev_before=stdev_before,
                    skill_mean_after=mean_after,
                    skill_stdev_after=stdev_after,
                )
                for (_, _, _, _, _, player_id, steam_name, won, mvp, kills,
                     assists, headshots, damage, survived, mean_before,
                     stdev_before, mean_after, stdev_after) in players
            ),
        ))
    return rounds, has_more


def get_all_teams(skill_db) -> Dict[int, FrozenSet[int]]:
    memberships = execute(skill_db, '''
    SELECT team_id, player_id
    FROM team_membership
    ORDER BY team_id
    ''')
    return {
        team_id: frozenset(team[1] for team in teams)
        for team_id, teams
        in itertools.groupby(memberships, operator.itemgetter(0))
    }


def get_game_state_progress(skill_db) -> Tuple[int, Optional[int]]:
    try:
        return execute_one(skill_db, '''
        SELECT last_processed_game_state
             , CAST(strftime('%s', updated_at) AS INTEGER) AS updated_at_unixtime
        FROM game_state_progress
        ''')
    except StopIteration:
        return 0, None


def save_game_state_progress(skill_db, max_game_state_id):
    cursor = skill_db.cursor()
    cursor.execute('''
    REPLACE INTO game_state_progress (
      game_state_progress_id
    , updated_at
    , last_processed_game_state
    ) VALUES (1, CURRENT_TIMESTAMP, ?)
    ''', [max_game_state_id])


def update_player_skills(skill_db, ratings: Dict[int, trueskill.Rating],
                         impact_ratings: Dict[int, float]):
    skill_db.executemany('''
    UPDATE players
    SET skill_mean = ?
      , skill_stdev = ?
      , impact_rating = ?
    WHERE player_id = ?
    ''', [
        (rating.mu, rating.sigma, impact_ratings[player_id], player_id)
        for player_id, rating in ratings.items()
    ])


def replace_overall_skill_history(skill_db, skill_history: List[SkillHistory]):
    skill_db.executemany('''
    REPLACE INTO overall_skill_history (
        player_id
      , round_id
      , skill_mean
      , skill_stdev
    )
    VALUES (?, ?, ?, ?)
    ''', [
        (h.player_id, h.round_id, h.skill.mu, h.skill.sigma)
        for h in skill_history
    ])


def replace_season_skills(
        skill_db, season_skills: Dict[Tuple[int, int], trueskill.Rating],
        season_impact_ratings: Dict[int, Dict[int, float]]):
    skill_db.executemany('''
    REPLACE INTO skills (
      player_id
    , season_id
    , mean
    , stdev
    , impact_rating
    ) VALUES (?, ?, ?, ?, ?)
    ''', [
        (
            player_id,
            season_id,
            skill.mu,
            skill.sigma,
            season_impact_ratings[season_id][player_id],
        )
        for (player_id, season_id), skill in season_skills.items()
    ])


def replace_season_skill_history(
        skill_db, history_by_season: Dict[int, SkillHistory]):
    skill_history = list(itertools.chain(*history_by_season.values()))

    skill_db.executemany('''
    REPLACE INTO season_skill_history (
        player_id
      , round_id
      , skill_mean
      , skill_stdev
    )
    VALUES (?, ?, ?, ?)
    ''', [
        (h.player_id, h.round_id, h.skill.mu, h.skill.sigma)
        for h in skill_history
    ])


def make_skill_history(player_id: int, skill_history):
    return {
        date: Player(player_id, '', skill_mean, skill_stdev, 0.0)
        for date, skill_mean, skill_stdev
        in skill_history
    }


def adapt_timezone(tz: datetime.timezone) -> str:
    offset = int(tz.utcoffset(None).total_seconds())
    sign = '+' if offset >= 0 else '-'
    offset = abs(offset)
    hours = offset // 3600
    minutes = (offset % 3600) // 60
    return f'{sign}{hours:02d}:{minutes:02d}'


def get_impact_ratings_by_day(
        skill_db, player_id: int, tz: datetime.timezone,
        season_id: Optional[int] = None) \
        -> Dict[str, float]:
    tz_offset = adapt_timezone(tz)

    params = {**COEFFICIENTS_DICT, 'tz_offset': tz_offset, 'player_id': player_id}
    if season_id is not None:
        season_clause = 'AND r.season_id = :season_id'
        params['season_id'] = season_id
    else:
        season_clause = ''

    ratings = execute(skill_db, f'''
    SELECT date(r.created_at, :tz_offset) as round_date
         , :kill_coeff * AVG(rc.kill_rating)
         + :death_coeff * AVG(rc.death_rating)
         + :damage_coeff * AVG(rc.damage_rating)
         + :kas_coeff * AVG(rc.kas_rating)
         + :intercept AS rating
     FROM rating_components rc
     JOIN rounds r on rc.round_id = r.round_id
     WHERE rc.player_id = :player_id
     {season_clause}
     GROUP BY round_date
     ''', params)
    return {date: rating for date, rating in ratings}


def get_overall_skill_history(skill_db, player_id: int, tz: datetime.timezone) \
        -> {str: Player}:
    tz_offset = adapt_timezone(tz)
    skill_history = execute(skill_db, '''
    SELECT DISTINCT date(created_at, ?) AS skill_date
         , LAST_VALUE(osh.skill_mean) OVER (
             PARTITION BY date(created_at, ?)
             ORDER BY osh.round_id
             RANGE BETWEEN CURRENT ROW AND UNBOUNDED FOLLOWING
         ) AS skill_mean
         , LAST_VALUE(osh.skill_stdev) OVER (
             PARTITION BY date(created_at, ?)
             ORDER BY osh.round_id
             RANGE BETWEEN CURRENT ROW AND UNBOUNDED FOLLOWING
        ) AS skill_stdev
    FROM overall_skill_history osh
    JOIN rounds
    ON osh.round_id = rounds.round_id
    WHERE osh.player_id = ?
    ''', (tz_offset, tz_offset, tz_offset, player_id))
    return make_skill_history(player_id, skill_history)


def get_season_skill_history(skill_db, season: int, player_id: int,
                             tz: datetime.timezone) \
        -> {str: Player}:
    tz_offset = adapt_timezone(tz)
    skill_history = execute(skill_db, '''
    SELECT DISTINCT date(created_at, ?) AS skill_date
         , LAST_VALUE(ssh.skill_mean) OVER (
             PARTITION BY date(created_at, ?)
             ORDER BY ssh.round_id
             RANGE BETWEEN CURRENT ROW AND UNBOUNDED FOLLOWING
         ) AS skill_mean
         , LAST_VALUE(ssh.skill_stdev) OVER (
             PARTITION BY date(created_at, ?)
             ORDER BY ssh.round_id
             RANGE BETWEEN CURRENT ROW AND UNBOUNDED FOLLOWING
        ) AS skill_stdev
    FROM season_skill_history ssh
    JOIN rounds
    ON ssh.round_id = rounds.round_id
    AND season_id = ?
    WHERE ssh.player_id = ?
    ''', (tz_offset, tz_offset, tz_offset, season, player_id))
    return make_skill_history(player_id, skill_history)


def get_season_range(skill_db) -> List[int]:
    [season_count] = execute_one(skill_db, 'SELECT COUNT(*) FROM seasons')
    return list(range(1, season_count + 1))


def initialize_skill_db(skill_db):
    logger.debug('Initializing skill_db')
    cursor = skill_db.cursor()
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS seasons(
      season_id  INTEGER PRIMARY KEY
    , start_date DATETIME NOT NULL
    );
    ''')

    cursor.execute('''
    CREATE TABLE IF NOT EXISTS players(
      player_id     INTEGER PRIMARY KEY
    , steam_name    TEXT    NOT NULL
    , skill_mean    DOUBLE  NOT NULL DEFAULT {skill_mean}
    , skill_stdev   DOUBLE  NOT NULL DEFAULT {skill_stdev}
    , impact_rating DOUBLE
    );
    '''.format(skill_mean=SKILL_MEAN, skill_stdev=SKILL_STDEV))

    cursor.execute('''
    CREATE TABLE IF NOT EXISTS skills(
      player_id     INTEGER NOT NULL
    , season_id     INTEGER NOT NULL
    , mean          DOUBLE  NOT NULL
    , stdev         DOUBLE  NOT NULL
    , impact_rating DOUBLE  NOT NULL
    , PRIMARY KEY (player_id, season_id)
    , FOREIGN KEY (player_id) REFERENCES players (player_id)
    , FOREIGN KEY (season_id) REFERENCES seasons (season_id)
    );
    ''')

    cursor.execute('''
    CREATE TABLE IF NOT EXISTS teams(
      team_id    INTEGER PRIMARY KEY
    , created_at DATETIME DEFAULT CURRENT_TIMESTAMP
    );
    ''')

    cursor.execute('''
    CREATE TABLE IF NOT EXISTS team_membership(
      player_id INTEGER NOT NULL
    , team_id   INTEGER NOT NULL
    , PRIMARY KEY (player_id, team_id)
    , FOREIGN KEY (player_id) REFERENCES players (player_id)
    , FOREIGN KEY (team_id) REFERENCES teams (team_id)
    );
    ''')

    cursor.execute('''
    CREATE TABLE IF NOT EXISTS maps(
      map_id     INTEGER PRIMARY KEY
    , map_name   TEXT NOT NULL UNIQUE
    );
    ''')

    cursor.execute('''
    CREATE TABLE IF NOT EXISTS rounds(
      round_id      INTEGER PRIMARY KEY
    , season_id     INTEGER NOT NULL
    , game_state_id INTEGER NOT NULL
    , created_at    DATETIME DEFAULT CURRENT_TIMESTAMP
    , map_id        INTEGER NOT NULL
    , winner        INTEGER NOT NULL
    , loser         INTEGER NOT NULL
    , mvp           INTEGER
    , FOREIGN KEY (season_id) REFERENCES seasons (season_id)
    , FOREIGN KEY (map_id) REFERENCES maps (map_id)
    , FOREIGN KEY (winner) REFERENCES teams (team_id)
    , FOREIGN KEY (loser) REFERENCES teams (team_id)
    , FOREIGN KEY (mvp) REFERENCES players (player_id)
    );
    ''')

    cursor.execute('''
    CREATE INDEX IF NOT EXISTS ix_rounds_winner ON rounds (winner);
    ''')

    cursor.execute('''
    CREATE INDEX IF NOT EXISTS ix_rounds_loser ON rounds (loser);
    ''')

    cursor.execute('''
    CREATE TABLE IF NOT EXISTS player_weapons(
      player_id        INTEGER NOT NULL
    , round_id         INTEGER NOT NULL
    , primary_weapon   TEXT
    , secondary_weapon TEXT
    , taser            BOOLEAN NOT NULL
    , flashbang        BOOLEAN NOT NULL
    , smokegrenade     BOOLEAN NOT NULL
    , hegrenade        BOOLEAN NOT NULL
    , decoy            BOOLEAN NOT NULL
    , molotov          BOOLEAN NOT NULL
    , PRIMARY KEY (player_id, round_id)
    , FOREIGN KEY (player_id) REFERENCES players (player_id)
    , FOREIGN KEY (round_id) REFERENCES rounds (round_id)
    );
    ''')

    cursor.execute('''
    CREATE TABLE IF NOT EXISTS player_roles(
      player_id INTEGER NOT NULL
    , role      TEXT NOT NULL
    , PRIMARY KEY (player_id, role)
    );
    ''')

    cursor.execute('''
    CREATE TABLE IF NOT EXISTS overall_skill_history(
      player_id   INTEGER NOT NULL
    , round_id    INTEGER NOT NULL
    , skill_mean  DOUBLE NOT NULL
    , skill_stdev DOUBLE NOT NULL
    , PRIMARY KEY (player_id, round_id)
    , FOREIGN KEY (player_id) REFERENCES players (player_id)
    , FOREIGN KEY (round_id) REFERENCES rounds (round_id)
    );
    ''')

    cursor.execute('''
    CREATE TABLE IF NOT EXISTS season_skill_history(
      player_id   INTEGER NOT NULL
    , round_id    INTEGER NOT NULL
    , skill_mean  DOUBLE NOT NULL
    , skill_stdev DOUBLE NOT NULL
    , PRIMARY KEY (player_id, round_id)
    , FOREIGN KEY (player_id) REFERENCES players (player_id)
    , FOREIGN KEY (round_id) REFERENCES rounds (round_id)
    );
    ''')

    cursor.execute('''
    CREATE TABLE IF NOT EXISTS round_stats(
      round_id   INTEGER NOT NULL
    , player_id  INTEGER NOT NULL
    , kills      INTEGER NOT NULL
    , assists    INTEGER NOT NULL
    , damage     INTEGER NOT NULL
    , survived   BOOLEAN NOT NULL
    , headshots  INTEGER NOT NULL DEFAULT 0
    , PRIMARY KEY (round_id, player_id)
    , FOREIGN KEY (round_id) REFERENCES rounds (round_id)
    , FOREIGN KEY (player_id) REFERENCES players (player_id)
    );
    ''')

    cursor.execute('''
    CREATE VIEW IF NOT EXISTS rating_components AS
    SELECT rs.round_id
         , rs.player_id
         , ((r.mvp = rs.player_id) * 1.0) AS mvp_rating
         , rs.kills AS kill_rating
         , (rs.survived - 1.0) AS death_rating
         , rs.damage AS damage_rating
         , ((rs.kills OR rs.survived OR rs.assists) * 1.0) AS kas_rating
         , rs.assists AS assists_rating
    FROM round_stats rs
    JOIN rounds r ON rs.round_id = r.round_id;
    ''')

    cursor.execute('''
    CREATE VIEW IF NOT EXISTS round_teams AS
    SELECT round_id, winner AS team_id FROM rounds
    UNION ALL
    SELECT round_id, loser AS team_id FROM rounds;
    ''')

    cursor.execute('''
    CREATE VIEW IF NOT EXISTS round_players AS
    SELECT rt.round_id, m.player_id
    FROM round_teams rt
    JOIN team_membership m ON rt.team_id = m.team_id;
    ''')
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS game_state_progress(
      game_state_progress_id    INTEGER PRIMARY KEY
    , updated_at                DATETIME DEFAULT CURRENT_TIMESTAMP
    , last_processed_game_state INTEGER NOT NULL
    );
    ''')


def initialize_dbs():
    if not DATA_DIR.exists():
        DATA_DIR.mkdir()
    with get_skill_db() as skill_db, get_game_db() as game_db:
        initialize_skill_db(skill_db)
        initialize_game_db(game_db)
        skill_db.commit()
        game_db.commit()

def get_player_team_records(skill_db, player_id: int):
    team_rows = skill_db.execute('''
    SELECT participants.team_id, players.steam_name
    FROM team_membership m
    JOIN team_membership participants
    ON   participants.team_id = m.team_id
    JOIN players
    ON   players.player_id = participants.player_id
    WHERE m.player_id = ?
    ORDER BY participants.team_id
    ''', (player_id,)).fetchall()

    teams = {team_id: list(val[1] for val in group)
             for team_id, group in itertools.groupby(team_rows, operator.itemgetter(0))}

    team_record_rows = skill_db.execute('''
    SELECT m.team_id
         , ifnull(rounds_won.num_rounds, 0)
         , ifnull(rounds_lost.num_rounds, 0)
    FROM team_membership m
    LEFT JOIN ( SELECT r.winner AS team_id, COUNT(*) AS num_rounds
                FROM rounds r
                GROUP BY r.winner
              ) rounds_won
    ON m.team_id = rounds_won.team_id
    LEFT JOIN ( SELECT r.loser AS team_id, COUNT(*) AS num_rounds
                FROM rounds r
                GROUP BY r.loser
              ) rounds_lost
    ON m.team_id = rounds_lost.team_id
    WHERE m.player_id = ?
    ''', (player_id,)).fetchall()

    return [{
        'team_members': teams[row[0]],
        'rounds_won': row[1],
        'rounds_lost': row[2],
    } for row in team_record_rows]

def get_player_rounds(skill_db, player_id: int):
    team_rows = skill_db.execute('''
    SELECT participants.team_id, players.steam_name
    FROM (
        SELECT DISTINCT team_id FROM round_teams
        WHERE round_id IN (SELECT round_id FROM round_players WHERE player_id = ?)
    ) match_teams
    JOIN team_membership participants
    ON   participants.team_id = match_teams.team_id
    JOIN players
    ON   players.player_id = participants.player_id
    ORDER BY participants.team_id
    ''', (player_id,)).fetchall()

    teams = {
      team_id: list(val[1] for val in group)
      for team_id, group in itertools.groupby(
        team_rows, operator.itemgetter(0))
    }

    round_rows = skill_db.execute('''
    SELECT created_at, winner, loser
    FROM rounds
    WHERE round_id IN (SELECT round_id FROM round_players WHERE player_id = ?)
    ORDER BY created_at DESC
    LIMIT 50
    ''', (player_id,)).fetchall()

    return [{
        'created_at': row[0],
        'winning_team': teams[row[1]],
        'losing_team': teams[row[2]],
    } for row in round_rows]

