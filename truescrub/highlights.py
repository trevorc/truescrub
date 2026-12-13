import datetime
import itertools
import operator
from google.protobuf.field_mask_pb2 import FieldMask
from google.protobuf.timestamp_pb2 import Timestamp
from typing import List, Tuple, Dict, NamedTuple, Optional

from proto import common_pb2
from proto import highlights_service_pb2
from truescrub.accolades import get_accolades
from truescrub.db import execute_one, execute, COEFFICIENTS_DICT


class PlayerRatingRow(NamedTuple):
  player_id: int
  steam_name: str
  impact_rating: float
  average_kills: float
  average_deaths: float
  average_damage: float
  average_kas: float
  average_assists: float
  rounds_played: int
  total_mvps: Optional[float]
  average_headshots: float


def get_highlights(
    skill_db, day: datetime.datetime,
    read_mask: Optional[FieldMask] = None
) -> highlights_service_pb2.GetDailyHighlightsResponse:
  round_range, rounds_played = get_round_range_for_day(skill_db, day)

  if rounds_played == 0:
    raise StopIteration

  include_accolades = True
  if read_mask is not None and read_mask.paths:
    include_accolades = "players.accolades" in read_mask.paths or "players" in read_mask.paths

  player_ratings = get_player_ratings_between_rounds(skill_db, round_range)
  most_played_maps = get_most_played_maps_between_rounds(
    skill_db, round_range)

  if include_accolades:
    accolades_dict = get_accolades(player_ratings)
    for p in player_ratings:
      if p.player.player_id in accolades_dict:
        p.accolades.append(accolades_dict[p.player.player_id])

  start_ts = Timestamp()
  start_ts.FromDatetime(day)

  end_ts = Timestamp()
  end_ts.FromDatetime(day + datetime.timedelta(days=1))

  time_window = highlights_service_pb2.TimeWindow(
    start_inclusive=start_ts,
    end_exclusive=end_ts
  )

  result = highlights_service_pb2.GetDailyHighlightsResponse(
    time_windows=[time_window],
    rounds_played=rounds_played,
    players=player_ratings,
  )

  for k, v in most_played_maps.items():
    result.most_played_maps[k] = v

  return result


def get_most_played_maps_between_rounds(
    skill_db, round_range: Tuple[int, int]) -> Dict[str, int]:
  return dict(execute(
    skill_db,
    '''
    SELECT map_name
         , COUNT(*) AS round_count
    FROM rounds
             JOIN maps ON rounds.map_id = maps.map_id
    WHERE round_id BETWEEN ? AND ?
    GROUP BY map_name
    ORDER BY round_count DESC
    ''', round_range))


def get_player_ratings_between_rounds(
    skill_db, round_range: Tuple[int, int]
) -> List[highlights_service_pb2.DailyHighlight]:
  rating_details = execute(
    skill_db,
    '''
    WITH components AS (
            SELECT rc.player_id
                 , AVG(rc.kill_rating) AS average_kills
                 , AVG(rc.death_rating) AS average_deaths
                 , AVG(rc.damage_rating) AS average_damage
                 , AVG(rc.kas_rating) AS average_kas
                 , AVG(rc.assists_rating) AS average_assists
                 , COUNT(*) AS rounds_played
                 , SUM(rc.mvp_rating) AS total_mvps
                 , AVG(rs.headshots) AS average_headshots
            FROM rating_components rc
            JOIN round_stats rs ON rc.round_id = rs.round_id AND rc.player_id = rs.player_id
            WHERE rc.round_id BETWEEN :first_round AND :last_round
            GROUP BY rc.player_id
        ), impact_ratings AS (
            SELECT c.player_id
                 , :kill_coeff * c.average_kills
                 + :death_coeff * c.average_deaths
                 + :damage_coeff * c.average_damage
                 + :kas_coeff * c.average_kas
                 + :intercept AS rating
                 , c.*
            FROM components c
        )
    SELECT players.player_id
         , players.steam_name
         , ir.rating
         , ir.average_kills
         , -ir.average_deaths AS average_deaths
         , ir.average_damage
         , ir.average_kas
         , ir.average_assists
         , ir.rounds_played
         , ir.total_mvps
         , ir.average_headshots
    FROM players
    JOIN impact_ratings ir
    ON   players.player_id = ir.player_id
    ''', {
      **COEFFICIENTS_DICT,
      'first_round': round_range[0],
      'last_round': round_range[1]},
  )

  player_ratings = []
  for row in itertools.starmap(PlayerRatingRow, rating_details):
    player_ratings.append(highlights_service_pb2.DailyHighlight(
      player=common_pb2.Player(
        player_id=row.player_id,
        steam_name=row.steam_name,
      ),
      impact_rating=row.impact_rating,
      rating_details=highlights_service_pb2.RatingDetails(
        average_kills=row.average_kills,
        average_deaths=row.average_deaths,
        average_damage=row.average_damage,
        average_assists=row.average_assists,
        total_kills=int(row.average_kills * row.rounds_played),
        total_deaths=int(row.average_deaths * row.rounds_played),
        total_damage=int(row.average_damage * row.rounds_played),
        total_assists=int(row.average_assists * row.rounds_played),
        kdr=(row.average_kills * row.rounds_played) /
            max(1.0, row.average_deaths * row.rounds_played),
        average_headshots=row.average_headshots,
        total_headshots=int(row.average_headshots * row.rounds_played),
      ),
      rounds_played=row.rounds_played,
      mvps=int(row.total_mvps or 0),
    ))

  player_ratings.sort(key=operator.attrgetter('impact_rating'), reverse=True)

  return player_ratings


def get_round_range_for_day(skill_db, day: datetime.datetime) \
    -> Tuple[Tuple[int, int], int]:
  next_day = day + datetime.timedelta(days=1)

  first_round, last_round, round_count = execute_one(
    skill_db,
    '''
    SELECT MIN(round_id)
         , MAX(round_id)
         , COUNT(*)
    FROM rounds
    WHERE created_at BETWEEN ? AND ?
    ''',
    (day, next_day))

  return (first_round, last_round), round_count
