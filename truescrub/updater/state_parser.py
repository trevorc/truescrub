import bisect
import datetime
import itertools
import operator
from typing import Iterable, Optional

from truescrub.proto.game_state_pb2 import (
  GameState, GameStateEntry, MAP_PHASE_GAMEOVER, Round, TEAM_CT, TEAM_T,
  TEAM_UNSPECIFIED, ThinPlayer)

TEAM_NAMES = {TEAM_T: 'T', TEAM_CT: 'CT'}


class RoundsAndPlayers:
    def __init__(self, rounds, player_states, max_game_state_id: int):
        self.rounds = rounds
        self.player_states = player_states
        self.max_game_state_id = max_game_state_id


def is_round_end(game_state: GameState) -> bool:
    return (game_state.round.phase == Round.ROUND_PHASE_OVER
            and game_state.round.win_team != TEAM_UNSPECIFIED
            and game_state.previously.round.phase == Round.ROUND_PHASE_LIVE)


def parse_round_stats(players: Iterable[ThinPlayer]) -> {int: dict}:
    return {
        player.steam_id: {
            'kills': player.state.round_kills,
            'headshots': player.state.round_killhs,
            'match_assists': player.match_stats.assists,
            'survived': player.state.health > 0,
            'damage': player.state.round_totaldmg,
        }
        for player in players
    }


def parse_mvp(game_state: GameState) -> Optional[int]:
    previous_mvps = {
        player.steam_id: player.match_stats.mvps
        for player in game_state.previously.allplayers.allplayers
        if player.match_stats.HasField('mvps')
    }
    return next(
        (player.steam_id for player in game_state.allplayers
         if player.steam_id in previous_mvps
         and player.match_stats.mvps > previous_mvps[player.steam_id]),
        None)


def parse_roundover_transition(
        season_ids: {datetime.date: int},
        entry: GameStateEntry):
    game_state = entry.game_state
    if game_state.round.phase != Round.ROUND_PHASE_OVER:
        raise ValueError('Expected round_phase "over"')

    players = [player for player in game_state.allplayers
               if player.name != 'unconnected']

    win_team = TEAM_NAMES[game_state.round.win_team]
    team_steamids = sorted((TEAM_NAMES[player.team], player.steam_id)
                           for player in players)
    team_members = {
        team: tuple(sorted(item[1] for item in group))
        for team, group in itertools.groupby(
                team_steamids, operator.itemgetter(0))}
    if len(team_members) != 2:
        return None
    lose_team = next(
            team_name
            for team_name in team_members
            if team_name != win_team)

    mvp = parse_mvp(game_state)

    new_player_states = [
        {
            'teammates': team_members[TEAM_NAMES[player.team]],
            'team': TEAM_NAMES[player.team],
            'steam_id': player.steam_id,
            'steam_name': player.name,
            'round_won': TEAM_NAMES[player.team] == win_team,
        }
        for player in players
    ]

    created_at = datetime.datetime.fromtimestamp(
        game_state.provider.timestamp.seconds, tz=datetime.timezone.utc)

    season_starts = [datetime.datetime.combine(
        start_date, datetime.time.min, tzinfo=datetime.timezone.utc)
                      for start_date in season_ids]
    season_index = max(0, bisect.bisect_right(season_starts, created_at) - 1)
    season_id = season_ids[season_starts[season_index].date()]

    round_stats = parse_round_stats(players)

    new_round = {
        'game_state_id': entry.game_state_id,
        'created_at': created_at,
        'season_id': season_id,
        'winner': team_members[win_team],
        'loser': team_members[lose_team],
        'mvp': mvp,
        'map_name': game_state.map.name.lower(),
        'stats': round_stats,
        'last_round': game_state.map.phase == MAP_PHASE_GAMEOVER,
    }

    return new_round, new_player_states


def parse_game_states(entries: Iterable[GameStateEntry],
                      season_ids: {datetime.date: int}) -> RoundsAndPlayers:
    player_states = []
    rounds = []
    max_game_state_id = 0

    for entry in entries:
        if not is_round_end(entry.game_state):
            continue
        roundover_state = parse_roundover_transition(season_ids, entry)
        if roundover_state is not None:
            new_round, new_player_states = roundover_state
            rounds.append(new_round)
            player_states.extend(new_player_states)
            max_game_state_id = max(max_game_state_id, entry.game_state_id)
    return RoundsAndPlayers(rounds, player_states, max_game_state_id)
