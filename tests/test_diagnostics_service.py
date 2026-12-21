import contextlib
import datetime
import json
import sqlite3
from unittest.mock import MagicMock

import pytest

from proto import diagnostics_service_pb2
from tests.db_test_utils import set_context_var
from truescrub import db, rpc
from truescrub.interceptors import grpc_db_conn
from truescrub.models import SKILL_MEAN, SKILL_STDEV
from truescrub.updater.state_loader import DatabaseStateLoader
from truescrub.rpc import (
  DIAGNOSTICS_GAME_STATE_LIMIT, DIAGNOSTICS_ROUND_LIMIT,
  DiagnosticsServiceServicer)

UTC = datetime.timezone.utc


@pytest.fixture
def game_db():
  conn = sqlite3.connect(':memory:')
  db.initialize_game_db(conn)
  yield conn
  conn.close()


@pytest.fixture
def skill_db():
  conn = sqlite3.connect(':memory:')
  db.initialize_skill_db(conn)
  conn.execute("INSERT INTO maps (map_id, map_name) VALUES (1, 'de_dust2')")
  conn.executemany(
    'INSERT INTO players (player_id, steam_name) VALUES (?, ?)',
    [(1, 'winner'), (2, 'loser')])
  conn.executemany('INSERT INTO teams (team_id) VALUES (?)', [(1,), (2,)])
  conn.executemany(
    'INSERT INTO team_membership (player_id, team_id) VALUES (?, ?)',
    [(1, 1), (2, 2)])
  yield conn
  conn.close()


@pytest.fixture
def servicer(game_db, skill_db, monkeypatch):
  monkeypatch.setattr(
    rpc, 'state_loader_from_env',
    lambda: contextlib.nullcontext(DatabaseStateLoader(game_db)))
  with set_context_var(grpc_db_conn, skill_db):
    yield DiagnosticsServiceServicer()


def add_states(game_db, *game_state_ids):
  game_db.executemany(
    'INSERT INTO game_state (game_state_id, created_at, game_state) '
    'VALUES (?, ?, ?)',
    [(game_state_id, f'2022-01-15 10:{game_state_id // 60 % 60:02d}:'
                     f'{game_state_id % 60:02d}',
      json.dumps({'provider': {'timestamp': 1642240800 + game_state_id},
                  'round': {'phase': 'live'}}))
     for game_state_id in game_state_ids])


def add_round(skill_db, round_id, game_state_id, skills=None):
  """skills maps player_id to (mean, stdev) after this round."""
  skill_db.execute(
    'INSERT INTO rounds (round_id, season_id, game_state_id, created_at, '
    'map_id, winner, loser) VALUES (?, 1, ?, ?, 1, 1, 2)',
    (round_id, game_state_id, '2022-01-15 10:00:00'))
  for player_id in (1, 2):
    skill_db.execute(
      'INSERT INTO round_stats (round_id, player_id, kills, assists, damage, '
      'survived, headshots) VALUES (?, ?, 0, 0, 0, 1, 0)',
      (round_id, player_id))
    mean, stdev = (skills or {}).get(player_id, (SKILL_MEAN, SKILL_STDEV))
    skill_db.execute(
      'INSERT INTO overall_skill_history (player_id, round_id, skill_mean, '
      'skill_stdev) VALUES (?, ?, ?, ?)', (player_id, round_id, mean, stdev))


def get_status(servicer, last_game_state_id=0, last_processed_game_state_id=0):
  context = MagicMock()
  response = servicer.GetStatus(diagnostics_service_pb2.GetStatusRequest(
    last_game_state_id=last_game_state_id,
    last_processed_game_state_id=last_processed_game_state_id), context)
  assert not context.abort.called
  return response


def game_state_ids(response):
  return [summary.game_state_id for summary in response.game_states]


def round_game_state_ids(response):
  return [rated_round.game_state_id for rated_round in response.rounds]


class TestEmptyDatabases:
  def test_first_load(self, servicer):
    response = get_status(servicer)
    assert not response.HasField('game_state_log')
    assert response.updater.last_processed_game_state_id == 0
    assert not response.updater.HasField('progress_update_time')
    assert not response.updater.HasField('first_unprocessed_create_time')
    assert list(response.game_states) == []
    assert list(response.rounds) == []
    assert not response.game_states_reset
    assert not response.rounds_reset

  def test_client_ahead_of_empty_log_resets(self, servicer):
    response = get_status(servicer, last_game_state_id=5)
    assert response.game_states_reset

  def test_read_time_is_now(self, servicer):
    read_time = get_status(servicer).read_time.ToDatetime(tzinfo=UTC)
    assert abs(datetime.datetime.now(UTC) - read_time) < \
           datetime.timedelta(minutes=1)


class TestGameStates:
  def test_first_load_newest_first(self, servicer, game_db):
    add_states(game_db, 1, 2, 4)
    response = get_status(servicer)
    assert game_state_ids(response) == [4, 2, 1]
    assert not response.game_states_reset
    assert response.game_state_log.last_game_state_id == 4
    assert response.game_state_log.last_create_time.ToDatetime(tzinfo=UTC) \
           == datetime.datetime(2022, 1, 15, 10, 0, 4, tzinfo=UTC)

  def test_delta(self, servicer, game_db):
    add_states(game_db, 1, 2, 3, 4, 5)
    response = get_status(servicer, last_game_state_id=3)
    assert game_state_ids(response) == [5, 4]
    assert not response.game_states_reset

  def test_nothing_new(self, servicer, game_db):
    add_states(game_db, 1, 2)
    response = get_status(servicer, last_game_state_id=2)
    assert game_state_ids(response) == []
    assert not response.game_states_reset

  def test_gap_larger_than_a_page_resets(self, servicer, game_db):
    last = DIAGNOSTICS_GAME_STATE_LIMIT + 50
    add_states(game_db, *range(1, last + 1))
    response = get_status(servicer, last_game_state_id=10)
    assert response.game_states_reset
    assert game_state_ids(response) == \
           list(range(last, last - DIAGNOSTICS_GAME_STATE_LIMIT, -1))

  def test_exactly_one_page_behind_does_not_reset(self, servicer, game_db):
    last = DIAGNOSTICS_GAME_STATE_LIMIT + 10
    add_states(game_db, *range(1, last + 1))
    response = get_status(servicer, last_game_state_id=10)
    assert not response.game_states_reset
    assert len(response.game_states) == DIAGNOSTICS_GAME_STATE_LIMIT

  def test_client_ahead_of_log_resets_to_newest_page(self, servicer, game_db):
    add_states(game_db, 1, 2, 3)
    response = get_status(servicer, last_game_state_id=99)
    assert response.game_states_reset
    assert game_state_ids(response) == [3, 2, 1]


class TestUpdaterStatus:
  def test_first_unprocessed(self, servicer, game_db, skill_db):
    add_states(game_db, 1, 2, 5, 6)
    db.save_game_state_progress(skill_db, 2)
    response = get_status(servicer)
    assert response.updater.last_processed_game_state_id == 2
    assert response.updater.HasField('progress_update_time')
    assert response.updater.first_unprocessed_create_time.ToDatetime(
      tzinfo=UTC) == datetime.datetime(2022, 1, 15, 10, 0, 5, tzinfo=UTC)

  def test_caught_up(self, servicer, game_db, skill_db):
    add_states(game_db, 1, 2)
    db.save_game_state_progress(skill_db, 2)
    response = get_status(servicer)
    assert not response.updater.HasField('first_unprocessed_create_time')


class TestRounds:
  def test_first_load_overflow_resets(self, servicer, skill_db):
    count = DIAGNOSTICS_ROUND_LIMIT + 5
    for round_id in range(1, count + 1):
      add_round(skill_db, round_id, game_state_id=round_id * 10)
    db.save_game_state_progress(skill_db, count * 10)
    response = get_status(servicer)
    assert response.rounds_reset
    assert round_game_state_ids(response) == \
           [round_id * 10
            for round_id in range(count, count - DIAGNOSTICS_ROUND_LIMIT, -1)]

  def test_delta(self, servicer, skill_db):
    for round_id in range(1, 5):
      add_round(skill_db, round_id, game_state_id=round_id * 10)
    db.save_game_state_progress(skill_db, 40)
    response = get_status(servicer, last_processed_game_state_id=20)
    assert round_game_state_ids(response) == [40, 30]
    assert not response.rounds_reset

  def test_rounds_beyond_progress_are_withheld(self, servicer, skill_db):
    for round_id in range(1, 4):
      add_round(skill_db, round_id, game_state_id=round_id * 10)
    db.save_game_state_progress(skill_db, 20)
    response = get_status(servicer, last_processed_game_state_id=10)
    assert round_game_state_ids(response) == [20]

  def test_processed_going_backwards_resets(self, servicer, skill_db):
    for round_id in range(1, 4):
      add_round(skill_db, round_id, game_state_id=round_id * 10)
    db.save_game_state_progress(skill_db, 30)
    response = get_status(servicer, last_processed_game_state_id=50)
    assert response.rounds_reset
    assert round_game_state_ids(response) == [30, 20, 10]

  def test_skill_info(self, servicer, skill_db):
    add_round(skill_db, 1, game_state_id=10,
              skills={1: (1100.0, 200.0), 2: (900.0, 200.0)})
    db.save_game_state_progress(skill_db, 10)
    rated_round, = get_status(servicer).rounds
    winner = next(p for p in rated_round.players if p.player_id == 1)
    assert winner.won
    assert (winner.skill_before.mu, winner.skill_before.sigma) == \
           (SKILL_MEAN, SKILL_STDEV)
    assert winner.skill_before.mmr == float(int(SKILL_MEAN - 2 * SKILL_STDEV))
    assert (winner.skill_after.mu, winner.skill_after.sigma,
            winner.skill_after.mmr) == (1100.0, 200.0, 700.0)


if __name__ == '__main__':
  raise SystemExit(pytest.main(['-xvs', __file__]))
