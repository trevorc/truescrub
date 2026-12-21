import datetime
import json
import sqlite3

import pytest

from truescrub import db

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
