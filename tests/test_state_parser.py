"""
Unit tests for truescrub.updater.state_parser.

Tests the core game-state → round-data parsing logic without any database
interaction.
"""
import datetime

import pytest

from truescrub.statewriter.state_parsing import parse_game_state_entry
from truescrub.updater.state_parser import (
  parse_round_stats,
  parse_mvp,
  parse_roundover_transition,
  parse_game_states,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_player(name, team, kills=0, assists=0, deaths=0, damage=0,
                 health=100, mvps=0):
  """Build a single allplayers entry."""
  return {
    'name': name,
    'team': team,
    'observer_slot': 1,
    'match_stats': {
      'kills': kills,
      'assists': assists,
      'deaths': deaths,
      'mvps': mvps,
      'score': kills * 2 + assists,
    },
    'state': {
      'health': health,
      'armor': 100,
      'helmet': False,
      'flashed': 0,
      'burning': 0,
      'money': 800,
      'round_kills': kills,
      'round_killhs': 0,
      'round_totaldmg': damage,
      'equip_value': 200,
    },
  }


SEASON_IDS = {datetime.date(2020, 1, 1): 1}

# A round in June 2022, well after the only season start
_TS = int(datetime.datetime(2022, 6, 15, 12, 0, 0,
                            tzinfo=datetime.timezone.utc).timestamp())


def _roundover_state(allplayers, previous_allplayers=None, win_team='CT',
                     map_phase='live', game_state_id=1):
  """Build a GameStateEntry that represents a round-over transition."""
  previously = {'round': {'phase': 'live'}}
  if previous_allplayers is not None:
    previously['allplayers'] = previous_allplayers
  return parse_game_state_entry(game_state_id, _TS, {
    'provider': {'name': 'Counter-Strike: Global Offensive', 'appid': 730,
                 'version': 13694, 'steamid': '76561198413889827',
                 'timestamp': _TS},
    'map': {'name': 'de_dust2', 'phase': map_phase},
    'round': {'phase': 'over', 'win_team': win_team},
    'allplayers': allplayers,
    'previously': previously,
  })


# ---------------------------------------------------------------------------
# parse_round_stats
# ---------------------------------------------------------------------------

class TestParseRoundStats:
  def test_extracts_kills_damage_survived(self):
    allplayers = {
      '111': _make_player('A', 'CT', kills=3, damage=200, health=50),
      '222': _make_player('B', 'T', kills=0, damage=30, health=0),
    }
    stats = parse_round_stats(_roundover_state(allplayers).game_state.allplayers)

    assert stats[111]['kills'] == 3
    assert stats[111]['damage'] == 200
    assert stats[111]['survived'] is True
    assert stats[222]['kills'] == 0
    assert stats[222]['damage'] == 30
    assert stats[222]['survived'] is False

  def test_match_assists_captured(self):
    allplayers = {
      '111': _make_player('A', 'CT', assists=5),
    }
    stats = parse_round_stats(_roundover_state(allplayers).game_state.allplayers)
    assert stats[111]['match_assists'] == 5


# ---------------------------------------------------------------------------
# parse_mvp
# ---------------------------------------------------------------------------

class TestParseMvp:
  def test_identifies_mvp_by_delta(self):
    allplayers = {
      '111': _make_player('A', 'CT', mvps=2),
      '222': _make_player('B', 'CT', mvps=1),
    }
    previous = {
      '111': _make_player('A', 'CT', mvps=1),
      '222': _make_player('B', 'CT', mvps=1),
    }
    state = _roundover_state(allplayers, previous)
    assert parse_mvp(state.game_state) == 111

  def test_returns_none_when_no_previous_data(self):
    allplayers = {
      '111': _make_player('A', 'CT', mvps=1),
    }
    state = _roundover_state(allplayers, previous_allplayers={})
    assert parse_mvp(state.game_state) is None

  def test_returns_none_when_no_delta(self):
    allplayers = {
      '111': _make_player('A', 'CT', mvps=1),
    }
    previous = {
      '111': _make_player('A', 'CT', mvps=1),
    }
    state = _roundover_state(allplayers, previous)
    assert parse_mvp(state.game_state) is None


  def test_unreported_previous_mvps_are_unchanged(self):
    allplayers = {
      '111': _make_player('A', 'CT', mvps=5),
      '222': _make_player('B', 'CT', mvps=3),
    }
    previous = {
      '111': {'match_stats': {'deaths': 2}},
      '222': {'match_stats': {'mvps': 2}},
    }
    state = _roundover_state(allplayers, previous)
    assert parse_mvp(state.game_state) == 222

  def test_reported_zero_mvps_count(self):
    allplayers = {'111': _make_player('A', 'CT', mvps=1)}
    previous = {'111': {'match_stats': {'mvps': 0}}}
    state = _roundover_state(allplayers, previous)
    assert parse_mvp(state.game_state) == 111


# ---------------------------------------------------------------------------
# parse_roundover_transition
# ---------------------------------------------------------------------------

class TestParseRoundoverTransition:
  def _two_team_players(self):
    return {
      '100': _make_player('P1', 'CT', kills=2, damage=100),
      '200': _make_player('P2', 'CT', kills=1, damage=80),
      '300': _make_player('P3', 'T', kills=0, damage=50, health=0),
    }

  def test_basic_round_parsing(self):
    allplayers = self._two_team_players()
    previous = {
      '100': _make_player('P1', 'CT', mvps=0),
      '200': _make_player('P2', 'CT', mvps=0),
      '300': _make_player('P3', 'T', mvps=0),
    }
    state = _roundover_state(allplayers, previous, win_team='CT')
    result = parse_roundover_transition(SEASON_IDS, state)
    assert result is not None

    new_round, player_states = result
    assert new_round['winner'] == tuple(sorted([100, 200]))
    assert new_round['loser'] == (300,)
    assert new_round['map_name'] == 'de_dust2'
    assert new_round['season_id'] == 1
    assert len(player_states) == 3

  def test_returns_none_with_single_team(self):
    """If all players are on one team, the round should be skipped."""
    allplayers = {
      '100': _make_player('P1', 'CT'),
      '200': _make_player('P2', 'CT'),
    }
    state = _roundover_state(allplayers, {}, win_team='CT')
    assert parse_roundover_transition(SEASON_IDS, state) is None

  def test_filters_unconnected_players(self):
    allplayers = {
      '100': _make_player('P1', 'CT', kills=1),
      '200': _make_player('unconnected', 'T'),
      '300': _make_player('P3', 'T', kills=0),
    }
    state = _roundover_state(allplayers, {}, win_team='CT')
    result = parse_roundover_transition(SEASON_IDS, state)
    assert result is not None
    new_round, player_states = result
    # 'unconnected' should be filtered out
    player_ids = {ps['steam_id'] for ps in player_states}
    assert 200 not in player_ids

  def test_last_round_flag_gameover(self):
    allplayers = self._two_team_players()
    state = _roundover_state(allplayers, {}, win_team='CT',
                             map_phase='gameover')
    result = parse_roundover_transition(SEASON_IDS, state)
    assert result[0]['last_round'] is True

  def test_last_round_flag_live(self):
    allplayers = self._two_team_players()
    state = _roundover_state(allplayers, {}, win_team='CT',
                             map_phase='live')
    result = parse_roundover_transition(SEASON_IDS, state)
    assert result[0]['last_round'] is False


# ---------------------------------------------------------------------------
# parse_game_states (integration of above)
# ---------------------------------------------------------------------------

class TestParseGameStates:
  def test_processes_multiple_rounds(self):
    allplayers = {
      '100': _make_player('P1', 'CT', kills=1),
      '200': _make_player('P2', 'T', kills=0, health=0),
    }
    states = [
      _roundover_state(allplayers, {}, win_team='CT', game_state_id=1),
      _roundover_state(allplayers, {}, win_team='CT', game_state_id=2),
      _roundover_state(allplayers, {}, win_team='CT', game_state_id=3),
    ]
    result = parse_game_states(states, SEASON_IDS)
    assert len(result.rounds) == 3
    assert result.max_game_state_id == 3
    # 2 players × 3 rounds = 6 player-state records
    assert len(result.player_states) == 6

  def test_skips_invalid_rounds(self):
    """Single-team rounds are filtered out."""
    one_team = {
      '100': _make_player('P1', 'CT'),
      '200': _make_player('P2', 'CT'),
    }
    two_teams = {
      '100': _make_player('P1', 'CT', kills=1),
      '300': _make_player('P3', 'T', kills=0, health=0),
    }
    states = [
      _roundover_state(one_team, {}, win_team='CT', game_state_id=1),
      _roundover_state(two_teams, {}, win_team='CT', game_state_id=2),
    ]
    result = parse_game_states(states, SEASON_IDS)
    assert len(result.rounds) == 1
    assert result.rounds[0]['game_state_id'] == 2


if __name__ == '__main__':
  raise SystemExit(pytest.main(['-xvs', __file__]))
