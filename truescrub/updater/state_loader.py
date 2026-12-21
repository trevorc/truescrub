import abc
import collections
import datetime
from typing import Callable, Dict, Iterator, Optional, Tuple

from google.protobuf.field_mask_pb2 import FieldMask

from truescrub import db
from truescrub.envconfig import DATA_DIR, GAME_STATE_BACKEND
from truescrub.models import GameStateSummary
from truescrub.proto.game_state_pb2 import GameStateEntry, TEAM_CT, TEAM_T
from truescrub.seasoncfg import get_seasons_by_start_date
from truescrub.statewriter import GameStateLog, NoSuchRecordException
from truescrub.statewriter.state_parsing import (
  is_round_end, parse_game_state_entry)
from truescrub.statewriter.state_serialization import (
  ROUND_PHASES, TEAMS, MAP_PHASES)
from truescrub.statewriter.state_writer import LOG_DIR_NAME
from truescrub.updater.state_parser import parse_game_states, RoundsAndPlayers


class StateLoader(abc.ABC):
  @abc.abstractmethod
  def extract_game_states(self, game_state_range: Optional[Tuple[int, int]]):
    pass

  @abc.abstractmethod
  def fetch_summaries(self, start_id: int, end_id: int) \
      -> Iterator[GameStateSummary]:
    """Summarizes the states in an inclusive id range, oldest first, lazily."""

  @abc.abstractmethod
  def fetch_last_summary(self) -> Optional[GameStateSummary]:
    """Summarizes the newest state, or returns None if there are none."""


class DatabaseStateLoader(StateLoader):
  def __init__(self, game_db=None):
    self.game_db = game_db or db.get_game_db()

  def __enter__(self):
    return self

  def __exit__(self, exc_type, exc_val, exc_tb):
    self.game_db.close()

  def extract_game_states(self, game_state_range) -> RoundsAndPlayers:
    season_ids = get_seasons_by_start_date()
    entries = (parse_game_state_entry(*row) for row in
               db.get_round_end_game_states(self.game_db, game_state_range))
    return parse_game_states(entries, season_ids)

  def fetch_summaries(self, start_id: int, end_id: int) \
      -> Iterator[GameStateSummary]:
    return db.get_game_state_summaries(self.game_db, (start_id, end_id))

  def fetch_last_summary(self) -> Optional[GameStateSummary]:
    return db.get_last_game_state_summary(self.game_db)


ROUND_END_FIELDS = FieldMask(paths=[
  'game_state_id',
  'game_state.provider.timestamp',
  'game_state.map.name',
  'game_state.map.phase',
  'game_state.round.phase',
  'game_state.round.win_team',
  'game_state.previously.round.phase',
  'game_state.allplayers.*.steam_id',
  'game_state.allplayers.*.name',
  'game_state.allplayers.*.team',
  'game_state.allplayers.*.match_stats.assists',
  'game_state.allplayers.*.match_stats.mvps',
  'game_state.allplayers.*.state.health',
  'game_state.allplayers.*.state.round_kills',
  'game_state.allplayers.*.state.round_killhs',
  'game_state.allplayers.*.state.round_totaldmg',
  'game_state.previously.allplayers.allplayers.*.steam_id',
  'game_state.previously.allplayers.allplayers.*.match_stats.mvps',
])


def _timestamp_to_datetime(timestamp) -> datetime.datetime:
  return datetime.datetime.fromtimestamp(
    timestamp.seconds, tz=datetime.timezone.utc)


def entry_to_summary(entry: GameStateEntry) -> GameStateSummary:
  """Summarizes an entry exactly as db.get_game_state_summaries would.

  proto3 scalars have no presence, so a section's absent fields read as
  defaults. Enum zero values and an empty map name map to None, as an absent
  JSON field does in SQLite. Times are whole seconds, SQLite's resolution.
  """
  game_state = entry.game_state
  map_ = game_state.map if game_state.HasField('map') else None
  round_ = game_state.round if game_state.HasField('round') else None
  team_counts = collections.Counter(
    player.team for player in game_state.allplayers
    if player.name != 'unconnected')

  return GameStateSummary(
    game_state_id=entry.game_state_id,
    create_time=_timestamp_to_datetime(entry.created_at),
    provider_time=_timestamp_to_datetime(game_state.provider.timestamp)
    if game_state.provider.HasField('timestamp') else None,
    map_name=(map_.name or None) if map_ is not None else None,
    map_phase=MAP_PHASES.get(map_.phase) if map_ is not None and map_.phase
    else None,
    map_round=map_.round if map_ is not None else None,
    round_phase=ROUND_PHASES.get(round_.phase)
    if round_ is not None and round_.phase else None,
    win_team=TEAMS[round_.win_team]
    if round_ is not None and 0 <= round_.win_team < len(TEAMS) else None,
    ct_score=map_.team_ct.score
    if map_ is not None and map_.HasField('team_ct') else None,
    t_score=map_.team_t.score
    if map_ is not None and map_.HasField('team_t') else None,
    ends_round=is_round_end(game_state),
    allplayers_present=len(game_state.allplayers) > 0,
    ct_player_count=team_counts[TEAM_CT],
    t_player_count=team_counts[TEAM_T],
  )


class RiegeliStateLoader(StateLoader):
  def __init__(self, state_log: GameStateLog):
    self.log = state_log

  @classmethod
  def from_env(cls) -> StateLoader:
    log_path = DATA_DIR.joinpath(LOG_DIR_NAME)
    return cls(GameStateLog(log_path))

  def __enter__(self):
    return self

  def __exit__(self, exc_type, exc_val, exc_tb):
    pass

  def extract_game_states(self, game_state_range: Optional[Tuple[int, int]]) \
      -> RoundsAndPlayers:
    season_ids = get_seasons_by_start_date()

    with self.log.reader(ROUND_END_FIELDS) as reader:
      start_id = game_state_range[0] if game_state_range else None
      end_id = game_state_range[1] if game_state_range and len(
        game_state_range) > 1 else None

      if end_id is not None:
        entries = reader.fetch(start_id, end_id)
      else:
        entries = reader.fetch_all(start_id)

      return parse_game_states(entries, season_ids)

  def fetch_summaries(self, start_id: int, end_id: int) \
      -> Iterator[GameStateSummary]:
    with self.log.reader() as reader:
      for entry in reader.fetch(start_id, end_id):
        yield entry_to_summary(entry)

  def fetch_last_summary(self) -> Optional[GameStateSummary]:
    with self.log.reader() as reader:
      try:
        return entry_to_summary(reader.fetch_last())
      except NoSuchRecordException:
        return None


STATE_LOADERS: Dict[str, Callable[[], StateLoader]] = {
  'sqlite': DatabaseStateLoader,
  'riegeli': RiegeliStateLoader.from_env,
}


def state_loader_from_env() -> StateLoader:
  """Returns a new loader for the configured game state backend."""
  try:
    state_loader_provider = STATE_LOADERS[GAME_STATE_BACKEND]
  except KeyError:
    raise ValueError(
      f'unknown TRUESCRUB_GAME_STATE_BACKEND {GAME_STATE_BACKEND!r}; '
      f'choose from: {", ".join(STATE_LOADERS)}') from None
  return state_loader_provider()
