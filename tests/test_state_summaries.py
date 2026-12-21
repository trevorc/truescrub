"""Both StateLoader backends summarize the same game states identically.

Parity rules, chosen where the stores can differ:
- allplayers_present means at least one player. The proto cannot tell an
  empty allplayers object from an absent one, so SQLite counts entries too.
- Enum zero values (an absent phase or team) and an empty map name are None,
  as an absent JSON field is.
- Times are whole seconds, SQLite's resolution.
- A present section's absent scalars (map.round, a team's score) read as 0 in
  the proto but NULL in SQLite. GSI always sends them, so these states are
  not covered here.
- Unknown enum strings cannot be stored in Riegeli at all (parsing rejects
  them), so they have no parity case.
"""
import datetime
import json
import sqlite3

import pytest

from truescrub import db
from truescrub.proto.game_state_pb2 import GameStateEntry
from truescrub.statewriter import GameStateLog
from truescrub.statewriter.state_parsing import parse_game_state
from truescrub.updater.state_loader import (
  DatabaseStateLoader, RiegeliStateLoader)

UTC = datetime.timezone.utc
CREATED_AT = datetime.datetime(2022, 1, 15, 10, 0, 0, tzinfo=UTC)


def provider(timestamp):
  return {'name': 'Counter-Strike: Global Offensive', 'appid': 730,
          'version': 13694, 'steamid': '76561198000000000',
          'timestamp': timestamp}


def player(team, name='someone', observer_slot=1):
  return {'team': team, 'name': name, 'observer_slot': observer_slot}


ROUND_END = {
  'provider': provider(1642240800),
  'map': {'mode': 'competitive', 'name': 'de_mirage', 'phase': 'gameover',
          'round': 16, 'team_ct': {'score': 9}, 'team_t': {'score': 7}},
  'round': {'phase': 'over', 'win_team': 'CT'},
  'allplayers': {
    '76561198000000001': player('CT'),
    '76561198000000002': player('CT', name='unconnected'),
    '76561198000000003': player('T'),
    '76561198000000004': player('T'),
  },
  'previously': {'round': {'phase': 'live'}},
}

MENU = {
  'provider': provider(1642240801),
  'player': {'steamid': '76561198000000000', 'name': 'spectator',
             'activity': 'menu'},
}

EMPTY_ALLPLAYERS = {
  'provider': provider(1642240802),
  'map': {'mode': 'competitive', 'name': 'de_dust2', 'phase': 'warmup',
          'round': 0, 'team_ct': {'score': 0}, 'team_t': {'score': 0}},
  'round': {'phase': 'freezetime'},
  'allplayers': {},
}

ROUND_PRESENT_ONLY = {
  'provider': provider(1642240803),
  'map': {'mode': 'competitive', 'name': 'de_dust2', 'phase': 'live',
          'round': 4, 'team_ct': {'score': 3}, 'team_t': {'score': 1}},
  'round': {'phase': 'over', 'win_team': 'T'},
  'previously': {'round': True},
}

EMPTY_ROUND = {
  'provider': provider(1642240804),
  'map': {'mode': 'competitive', 'name': 'de_dust2', 'phase': 'live',
          'round': 5, 'team_ct': {'score': 3}, 'team_t': {'score': 2}},
  'round': {},
}

# Ids with gaps, as SQLite's are.
STATES = {
  1: ROUND_END,
  2: MENU,
  5: EMPTY_ALLPLAYERS,
  6: ROUND_PRESENT_ONLY,
  9: EMPTY_ROUND,
}


def created_at(game_state_id):
  return CREATED_AT + datetime.timedelta(seconds=game_state_id)


def write_sqlite(states):
  with sqlite3.connect(db.DATA_DIR / db.GAME_DB_NAME) as game_db:
    db.initialize_game_db(game_db)
    for game_state_id, state in states.items():
      game_db.execute(
        'INSERT INTO game_state (game_state_id, created_at, game_state) '
        'VALUES (?, ?, ?)',
        (game_state_id,
         created_at(game_state_id).strftime('%Y-%m-%d %H:%M:%S'),
         json.dumps(state)))
  game_db.close()


def write_riegeli(log, states):
  with log.writer() as writer:
    for game_state_id, state in states.items():
      entry = GameStateEntry(
        game_state_id=game_state_id, game_state=parse_game_state(state))
      entry.created_at.FromDatetime(created_at(game_state_id))
      writer.append(entry)


@pytest.fixture
def loaders(tmp_path, monkeypatch):
  def make(states):
    monkeypatch.setattr(db, 'DATA_DIR', tmp_path)
    write_sqlite(states)
    log = GameStateLog(tmp_path / 'game_states')
    if states:
      write_riegeli(log, states)
    return DatabaseStateLoader(), RiegeliStateLoader(log)

  return make


@pytest.mark.parametrize('game_state_range', [
  (1, 9), (3, 6), (2, 2), (3, 4), (10, 20)])
def test_summaries_match(loaders, game_state_range):
  sqlite_loader, riegeli_loader = loaders(STATES)
  with sqlite_loader, riegeli_loader:
    assert list(sqlite_loader.fetch_summaries(*game_state_range)) == \
           list(riegeli_loader.fetch_summaries(*game_state_range))


def test_last_summary_matches(loaders):
  sqlite_loader, riegeli_loader = loaders(STATES)
  with sqlite_loader, riegeli_loader:
    last = sqlite_loader.fetch_last_summary()
    assert last == riegeli_loader.fetch_last_summary()
    assert last.game_state_id == 9


def test_empty_log(loaders):
  sqlite_loader, riegeli_loader = loaders({})
  with sqlite_loader, riegeli_loader:
    assert sqlite_loader.fetch_last_summary() is None
    assert riegeli_loader.fetch_last_summary() is None
    assert list(sqlite_loader.fetch_summaries(1, 10)) == []
    assert list(riegeli_loader.fetch_summaries(1, 10)) == []


def test_parity_cases_are_what_they_claim(loaders):
  """Guards the fixtures: each state exercises the edge it is named for."""
  _, riegeli_loader = loaders(STATES)
  with riegeli_loader:
    summaries = {s.game_state_id: s
                 for s in riegeli_loader.fetch_summaries(1, 9)}

  round_end = summaries[1]
  assert round_end.ends_round
  assert (round_end.ct_player_count, round_end.t_player_count) == (1, 2)
  assert round_end.create_time == created_at(1)
  assert round_end.provider_time == \
         datetime.datetime.fromtimestamp(1642240800, tz=UTC)

  menu = summaries[2]
  assert (menu.map_name, menu.map_phase, menu.map_round, menu.round_phase,
          menu.win_team, menu.ct_score, menu.t_score) == (None,) * 7
  assert not menu.allplayers_present

  assert not summaries[5].allplayers_present
  assert not summaries[6].ends_round
  assert (summaries[9].round_phase, summaries[9].win_team) == (None, None)


if __name__ == '__main__':
  raise SystemExit(pytest.main(['-xvs', __file__]))
