import datetime
import json
import sqlite3

import pytest

from truescrub import db
from truescrub.models import SKILL_MEAN, SKILL_STDEV

UTC = datetime.timezone.utc


def make_state(round_phase='live', previous_round_phase=None, win_team=None,
               players=None, map_name='de_dust2', provider_timestamp=1000):
  state = {
    'provider': {'timestamp': provider_timestamp},
    'map': {
      'name': map_name,
      'phase': 'live',
      'round': 3,
      'team_ct': {'score': 2},
      'team_t': {'score': 1},
    },
    'round': {'phase': round_phase},
  }
  if win_team is not None:
    state['round']['win_team'] = win_team
  if players is not None:
    state['allplayers'] = players
  if previous_round_phase is not None:
    state['previously'] = {'round': {'phase': previous_round_phase}}
  return state


def player(team, name='someone'):
  return {'team': team, 'name': name}


@pytest.fixture
def game_db():
  conn = sqlite3.connect(':memory:')
  db.initialize_game_db(conn)
  yield conn
  conn.close()


def insert_state(game_db, game_state_id, state,
                 created_at='2022-01-15 10:00:00'):
  game_db.execute(
    'INSERT INTO game_state (game_state_id, created_at, game_state) '
    'VALUES (?, ?, ?)', (game_state_id, created_at, json.dumps(state)))


class TestGameStateSummaries:
  def test_inclusive_range_skips_gaps(self, game_db):
    for game_state_id in (1, 2, 5, 6):
      insert_state(game_db, game_state_id, make_state())
    summaries = list(db.get_game_state_summaries(game_db, (2, 5)))
    assert [s.game_state_id for s in summaries] == [2, 5]

  def test_lazy_first_row(self, game_db):
    for game_state_id in (3, 4, 5):
      insert_state(game_db, game_state_id, make_state())
    summaries = db.get_game_state_summaries(game_db, (2, 10))
    assert next(summaries).game_state_id == 3

  def test_empty_range(self, game_db):
    insert_state(game_db, 1, make_state())
    assert list(db.get_game_state_summaries(game_db, (2, 1))) == []

  def test_fields(self, game_db):
    insert_state(game_db, 7, make_state(
      round_phase='over', previous_round_phase='live', win_team='CT',
      players={'1': player('CT'), '2': player('T')},
      provider_timestamp=1642240790), created_at='2022-01-15 10:00:00')
    summary, = db.get_game_state_summaries(game_db, (7, 7))
    assert summary.create_time == datetime.datetime(2022, 1, 15, 10, tzinfo=UTC)
    assert summary.provider_time == datetime.datetime(
      2022, 1, 15, 9, 59, 50, tzinfo=UTC)
    assert summary.map_name == 'de_dust2'
    assert summary.map_phase == 'live'
    assert summary.map_round == 3
    assert summary.round_phase == 'over'
    assert summary.win_team == 'CT'
    assert (summary.ct_score, summary.t_score) == (2, 1)

  @pytest.mark.parametrize('round_phase,previous_round_phase,ends_round', [
    ('over', 'live', True),
    ('over', None, False),
    ('over', 'over', False),
    ('live', 'freezetime', False),
  ])
  def test_ends_round(self, game_db, round_phase, previous_round_phase,
                      ends_round):
    insert_state(game_db, 1, make_state(
      round_phase=round_phase, previous_round_phase=previous_round_phase))
    summary, = db.get_game_state_summaries(game_db, (1, 1))
    assert summary.ends_round is ends_round

  def test_allplayers_absent(self, game_db):
    insert_state(game_db, 1, make_state(players=None))
    summary, = db.get_game_state_summaries(game_db, (1, 1))
    assert summary.allplayers_present is False
    assert (summary.ct_player_count, summary.t_player_count) == (0, 0)

  def test_team_counts_exclude_unconnected(self, game_db):
    insert_state(game_db, 1, make_state(players={
      '1': player('CT'),
      '2': player('CT'),
      '3': player('CT', name='unconnected'),
      '4': player('T'),
    }))
    summary, = db.get_game_state_summaries(game_db, (1, 1))
    assert summary.allplayers_present is True
    assert (summary.ct_player_count, summary.t_player_count) == (2, 1)


class TestLastGameStateSummary:
  def test_empty(self, game_db):
    assert db.get_last_game_state_summary(game_db) is None

  def test_newest(self, game_db):
    for game_state_id in (1, 4, 9):
      insert_state(game_db, game_state_id, make_state())
    assert db.get_last_game_state_summary(game_db).game_state_id == 9


@pytest.fixture
def skill_db():
  conn = sqlite3.connect(':memory:')
  db.initialize_skill_db(conn)
  yield conn
  conn.close()


class RoundBuilder:
  """Writes rounds and overall skill history directly, as the updater would."""

  def __init__(self, skill_db):
    self.skill_db = skill_db
    self.next_round_id = 1
    self.next_team_id = 1
    skill_db.execute(
      "INSERT INTO maps (map_id, map_name) VALUES (1, 'de_dust2')")

  def team(self, *player_ids):
    team_id = self.next_team_id
    self.next_team_id += 1
    self.skill_db.execute('INSERT INTO teams (team_id) VALUES (?)', (team_id,))
    for player_id in player_ids:
      self.skill_db.execute(
        'INSERT OR IGNORE INTO players (player_id, steam_name) VALUES (?, ?)',
        (player_id, f'player{player_id}'))
      self.skill_db.execute(
        'INSERT INTO team_membership (player_id, team_id) VALUES (?, ?)',
        (player_id, team_id))
    return team_id

  def round(self, game_state_id, winners, losers, mvp=None, skills=None):
    """skills maps player_id to (mean, stdev) after this round."""
    round_id = self.next_round_id
    self.next_round_id += 1
    winner, loser = self.team(*winners), self.team(*losers)
    self.skill_db.execute(
      'INSERT INTO rounds (round_id, season_id, game_state_id, created_at, '
      'map_id, winner, loser, mvp) VALUES (?, 1, ?, ?, 1, ?, ?, ?)',
      (round_id, game_state_id, '2022-01-15 10:00:00', winner, loser, mvp))
    for player_id in winners + losers:
      self.skill_db.execute(
        'INSERT INTO round_stats (round_id, player_id, kills, assists, '
        'damage, survived, headshots) VALUES (?, ?, ?, 0, ?, ?, 0)',
        (round_id, player_id, 1 if player_id in winners else 0,
         100 if player_id in winners else 0, player_id in winners))
      mean, stdev = (skills or {}).get(player_id, (SKILL_MEAN, SKILL_STDEV))
      self.skill_db.execute(
        'INSERT INTO overall_skill_history (player_id, round_id, skill_mean, '
        'skill_stdev) VALUES (?, ?, ?, ?)', (player_id, round_id, mean, stdev))
    return round_id


@pytest.fixture
def rounds(skill_db):
  builder = RoundBuilder(skill_db)
  for game_state_id in (10, 20, 30, 40):
    builder.round(game_state_id, winners=(1,), losers=(2,))
  return builder


def game_state_ids(rated_rounds):
  return [rnd.game_state_id for rnd in rated_rounds]


class TestRatedRounds:
  def test_inclusive_window_newest_first(self, skill_db, rounds):
    rated, has_more = db.get_rated_rounds(skill_db, (20, 30), limit=20)
    assert game_state_ids(rated) == [30, 20]
    assert has_more is False

  def test_rounds_above_window_excluded(self, skill_db, rounds):
    rated, has_more = db.get_rated_rounds(skill_db, (15, 30), limit=2)
    assert game_state_ids(rated) == [30, 20]
    assert has_more is False

  def test_overflow(self, skill_db, rounds):
    rated, has_more = db.get_rated_rounds(skill_db, (5, 30), limit=2)
    assert game_state_ids(rated) == [30, 20]
    assert has_more is True

  def test_exactly_limit_is_not_overflow(self, skill_db, rounds):
    rated, has_more = db.get_rated_rounds(skill_db, (5, 40), limit=4)
    assert game_state_ids(rated) == [40, 30, 20, 10]
    assert has_more is False

  def test_nothing_new(self, skill_db, rounds):
    assert db.get_rated_rounds(skill_db, (41, 40), limit=20) == ([], False)

  def test_empty_table(self, skill_db):
    assert db.get_rated_rounds(skill_db, (1, 100), limit=20) == ([], False)

  def test_players(self, skill_db):
    builder = RoundBuilder(skill_db)
    builder.round(10, winners=(1, 2), losers=(3,), mvp=2)
    (rnd,), _ = db.get_rated_rounds(skill_db, (1, 10), limit=20)
    assert rnd.map_name == 'de_dust2'
    assert rnd.season_id == 1
    assert rnd.created_at == datetime.datetime(2022, 1, 15, 10, tzinfo=UTC)
    assert [(p.player_id, p.won, p.mvp) for p in rnd.players] == [
      (1, True, False), (2, True, True), (3, False, False)]
    assert rnd.players[0].steam_name == 'player1'
    assert rnd.players[0].kills == 1
    assert rnd.players[2].survived is False

  def test_first_round_uses_default_prior(self, skill_db):
    builder = RoundBuilder(skill_db)
    builder.round(10, winners=(1,), losers=(2,),
                  skills={1: (1100.0, 200.0), 2: (900.0, 200.0)})
    (rnd,), _ = db.get_rated_rounds(skill_db, (1, 10), limit=20)
    winner = rnd.players[0]
    assert (winner.skill_mean_before, winner.skill_stdev_before) == \
           (SKILL_MEAN, SKILL_STDEV)
    assert (winner.skill_mean_after, winner.skill_stdev_after) == (1100.0, 200.0)

  def test_before_is_players_previous_round(self, skill_db):
    builder = RoundBuilder(skill_db)
    builder.round(10, winners=(1,), losers=(2,), skills={1: (1100.0, 200.0)})
    builder.round(20, winners=(3,), losers=(2,), skills={3: (1050.0, 210.0)})
    builder.round(30, winners=(1,), losers=(3,),
                  skills={1: (1150.0, 190.0), 3: (1000.0, 205.0)})
    rated, _ = db.get_rated_rounds(skill_db, (30, 30), limit=20)
    players = {p.player_id: p for p in rated[0].players}
    assert (players[1].skill_mean_before, players[1].skill_stdev_before) == \
           (1100.0, 200.0)
    assert (players[1].skill_mean_after, players[1].skill_stdev_after) == \
           (1150.0, 190.0)
    assert (players[3].skill_mean_before, players[3].skill_stdev_before) == \
           (1050.0, 210.0)


if __name__ == '__main__':
  raise SystemExit(pytest.main(['-xvs', __file__]))
