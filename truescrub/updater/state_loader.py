import abc
from typing import Callable, Dict, Optional, Tuple

from google.protobuf.field_mask_pb2 import FieldMask

from truescrub import db
from truescrub.envconfig import DATA_DIR, GAME_STATE_BACKEND
from truescrub.seasoncfg import get_seasons_by_start_date
from truescrub.statewriter import GameStateLog
from truescrub.statewriter.state_parsing import parse_game_state_entry
from truescrub.statewriter.state_writer import LOG_DIR_NAME
from truescrub.updater.state_parser import parse_game_states, RoundsAndPlayers


class StateLoader(abc.ABC):
  @abc.abstractmethod
  def extract_game_states(self, game_state_range: Optional[Tuple[int, int]]):
    pass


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
