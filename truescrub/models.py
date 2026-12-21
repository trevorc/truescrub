import bisect
import datetime
from dataclasses import dataclass, field
from typing import Optional, Dict, FrozenSet, Tuple

import trueskill

from proto import common_pb2
from truescrub.proto.profile_pb2 import SkillGroupConfiguration
from google.protobuf import json_format

__all__ = ['SKILL_MEAN', 'SKILL_STDEV', 'Match', 'Player',
           'SkillHistory', 'RoundRow', 'GameStateSummary',
           'RatedRoundPlayer', 'RatedRound',
           'PlayerRoundStats', 'EvaluatedRound',
           'setup_trueskill']

SKILL_MEAN = 1000.0
SKILL_STDEV = SKILL_MEAN / 4.0
BETA = SKILL_STDEV * 2.0
TAU = SKILL_STDEV / 100.0

SKILL_GROUP_SPACING = SKILL_STDEV * 0.5


def load_skill_groups():
  with open('truescrub/proto/skill_groups.json', 'r') as f:
    config = json_format.Parse(f.read(), SkillGroupConfiguration())
    cutoffs = [sg.lower_bound for sg in config.skill_groups]
    return tuple(cutoffs)


SKILL_GROUP_CUTOFFS = load_skill_groups()


def setup_trueskill():
  # TODO: move away from global env

  trueskill.setup(mu=SKILL_MEAN, sigma=SKILL_STDEV, beta=BETA, tau=TAU,
                  draw_probability=0.0)


def find_skill_group(mmr: float) -> int:
  index = bisect.bisect(SKILL_GROUP_CUTOFFS, mmr)
  return index - 1


@dataclass(slots=True, eq=False)
class Player:
  player_id: int
  steam_name: str
  skill_mean: float = field(repr=False)
  skill_stdev: float = field(repr=False)
  impact_rating: float
  skill: trueskill.Rating = field(init=False, repr=False)
  mmr: int = field(init=False)
  skill_group_index: int = field(init=False, repr=False)

  def __post_init__(self):
    self.player_id = int(self.player_id)
    self.skill = trueskill.Rating(self.skill_mean, self.skill_stdev)
    self.mmr = int(self.skill.mu - self.skill.sigma * 2)
    self.skill_group_index = find_skill_group(self.mmr)

  def __lt__(self, other):
    return self.player_id < other.player_id

  def __eq__(self, other):
    return self.player_id == other.player_id

  def __hash__(self):
    return self.player_id

  def __repr__(self):
    return f'<Player "{self.steam_name}">'

  def to_message(self):
    msg = common_pb2.Player(
      player_id=self.player_id,
      steam_name=self.steam_name,
      skill=common_pb2.SkillInfo(
        mmr=float(self.mmr),
        mu=self.skill.mu,
        sigma=self.skill.sigma,
      ),
    )
    if self.impact_rating is not None:
      msg.impact_rating = self.impact_rating
    return msg


@dataclass(slots=True)
class SkillHistory:
  round_id: int
  player_id: int
  skill: trueskill.Rating


@dataclass(slots=True)
class RoundRow:
  round_id: int
  created_at: datetime.datetime
  season_id: int
  winner: int
  loser: int
  mvp: Optional[int]


@dataclass(frozen=True, slots=True)
class GameStateSummary:
  game_state_id: int
  create_time: datetime.datetime
  provider_time: Optional[datetime.datetime]
  map_name: Optional[str]
  map_phase: Optional[str]
  map_round: Optional[int]
  round_phase: Optional[str]
  win_team: Optional[str]
  ct_score: Optional[int]
  t_score: Optional[int]
  ends_round: bool
  allplayers_present: bool
  ct_player_count: int
  t_player_count: int


@dataclass(frozen=True, slots=True)
class RatedRoundPlayer:
  player_id: int
  steam_name: str
  won: bool
  mvp: bool
  kills: int
  assists: int
  headshots: int
  damage: int
  survived: bool
  skill_mean_before: float
  skill_stdev_before: float
  skill_mean_after: float
  skill_stdev_after: float


@dataclass(frozen=True, slots=True)
class RatedRound:
  round_id: int
  game_state_id: int
  season_id: int
  created_at: datetime.datetime
  map_name: str
  players: Tuple[RatedRoundPlayer, ...]


@dataclass(frozen=True, slots=True)
class PlayerRoundStats:
  kills: int
  headshots: int
  damage: int
  survived: bool
  assists: int


@dataclass(frozen=True, slots=True)
class EvaluatedRound:
  game_state_id: int
  season_id: int
  created_at: datetime.datetime
  map_name: str
  winner_team: FrozenSet[int]
  loser_team: FrozenSet[int]
  mvp: Optional[int]
  stats: Dict[int, PlayerRoundStats]


@dataclass(slots=True)
class Match:
  team1: list
  team2: list
  quality: float
  p_win: float = field(repr=False)
  team1_win_probability: float = field(init=False)
  team2_win_probability: float = field(init=False)

  def __post_init__(self):
    self.team1_win_probability = round(self.p_win, 2)
    self.team2_win_probability = round(1.0 - self.p_win, 2)

  def __eq__(self, other):
    return self.team1 == other.team1 \
      and self.team2 == other.team2
