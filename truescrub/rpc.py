import datetime
import itertools
import operator
import pathlib
import time
import re
from typing import Tuple, List, Iterable, Set

import grpc
from google.protobuf.timestamp_pb2 import Timestamp
from proto import common_pb2
from proto import diagnostics_service_pb2
from proto import diagnostics_service_pb2_grpc
from proto import highlights_service_pb2
from proto import highlights_service_pb2_grpc
from proto import leaderboard_service_pb2
from proto import leaderboard_service_pb2_grpc
from proto import matchmaking_service_pb2
from proto import matchmaking_service_pb2_grpc
from proto import profile_service_pb2
from proto import profile_service_pb2_grpc
from proto import season_service_pb2
from proto import season_service_pb2_grpc
from proto import config_service_pb2
from proto import config_service_pb2_grpc
from truescrub import achievements, db, envconfig, highlights, models
from truescrub.errors import InvalidArgument, NotFound
from truescrub.interceptors import grpc_db_conn
from truescrub.matchmaking import compute_matches, estimated_skill_range, \
  MAX_PLAYERS_PER_TEAM
from truescrub.models import GameStateSummary, RatedRound
from truescrub.updater.state_loader import state_loader_from_env

MAX_MATCHES = 50
DIAGNOSTICS_GAME_STATE_LIMIT = 100
DIAGNOSTICS_ROUND_LIMIT = 20
TIMEZONE_PATTERN = re.compile(r'([+-])(\d\d):(\d\d)$')


def parse_timezone(tz: str) -> datetime.timezone:
  match = TIMEZONE_PATTERN.match(tz)
  if match is None:
    raise ValueError(f"Invalid timezone {tz}")

  plusminus, hours, minutes = match.groups()
  offset_signum = 1 if plusminus == '+' else -1
  offset = datetime.timedelta(
    hours=offset_signum * int(hours),
    minutes=offset_signum * int(minutes)
  )
  return datetime.timezone(offset=offset)


class ConfigServiceServicer(config_service_pb2_grpc.ConfigServiceServicer):
  def __init__(self):
    stylesheet = envconfig.STYLESHEET
    self.brand_config = config_service_pb2.BrandConfig(
      site_name=envconfig.SITE_NAME,
      stylesheet=pathlib.Path(stylesheet).read_text()
      if stylesheet is not None else '',
      tagline=envconfig.TAGLINE,
    )

  def GetBrandConfig(self, request, context: grpc.ServicerContext):
    return self.brand_config


class SeasonServiceServicer(season_service_pb2_grpc.SeasonServiceServicer):
  def GetAvailableSeasons(self, request, context: grpc.ServicerContext):
    conn = grpc_db_conn.get()
    seasons = db.get_season_range(conn)
    return season_service_pb2.GetAvailableSeasonsResponse(
      available_seasons=seasons
    )


def _get_timezone(request) -> datetime.timezone:
  timezone = request.timezone or "-05:00"
  try:
    return parse_timezone(timezone)
  except ValueError as e:
    raise InvalidArgument(f"Invalid timezone {request.timezone}") from e


def _get_day(request) -> datetime.datetime:
  tz = _get_timezone(request)
  try:
    return datetime.datetime(
      request.date.year, request.date.month, request.date.day, tzinfo=tz
    )
  except ValueError as e:
    raise InvalidArgument("Invalid date") from e


def _make_date(year: int, month: int, day: int) -> common_pb2.Date:
  return common_pb2.Date(year=year, month=month, day=day)


def _date_to_pb2(dt: datetime.date) -> common_pb2.Date:
  return common_pb2.Date(year=dt.year, month=dt.month, day=dt.day)


class HighlightsServiceServicer(
  highlights_service_pb2_grpc.HighlightsServiceServicer):

  def ListMatchDays(self, request, context: grpc.ServicerContext):
    return highlights_service_pb2.ListMatchDaysResponse(
      match_days=[
        _date_to_pb2(day) for day in db.get_match_days(
          grpc_db_conn.get(), _get_timezone(request))
      ])

  def GetDailyHighlights(self, request, context: grpc.ServicerContext):
    try:
      return highlights.get_highlights(
        grpc_db_conn.get(), _get_day(request), request.read_mask)
    except StopIteration as e:
      raise NotFound("No rounds on this date") from e


def compute_matchmaking(conn, season_id, selected_players) \
    -> Tuple[List[models.Player], Iterable[models.Match]]:
  max_players = MAX_PLAYERS_PER_TEAM * 2
  if len(selected_players) > max_players:
    raise ValueError(
      f'Cannot compute matches for more than {max_players} players')
  players = db.get_all_players(conn) \
    if season_id is None \
    else db.get_season_players(conn, season_id)
  players.sort(key=operator.attrgetter('mmr'), reverse=True)

  if len(selected_players) > 0:
    matches = itertools.islice(compute_matches([
      player for player in players
      if player.player_id in selected_players
    ]), MAX_MATCHES)
  else:
    matches = []

  return players, matches


class MatchmakingServiceServicer(
  matchmaking_service_pb2_grpc.MatchmakingServiceServicer):

  def ComputeMatchmaking(self, request, context: grpc.ServicerContext):

    season_id = request.season_id \
      if request.HasField('season_id') and request.season_id > 0 \
      else None

    conn = grpc_db_conn.get()
    selected_players: Set[int] = set()

    match request.WhichOneof('selection'):
      case 'round_selection':
        selected_players = db.get_players_in_last_round(conn)
        if season_id is None:
          season_id = db.get_last_round_season(conn)
          if season_id is None:
            return matchmaking_service_pb2.ComputeMatchmakingResponse()
      case 'player_selection':
        selected_players = set(request.player_selection.player_ids)

    try:
      players, matches = compute_matchmaking(
        conn, season_id, selected_players)
    except ValueError as e:
      raise InvalidArgument(str(e)) from e

    available_players = [p.to_message() for p in players]
    proposed_matches = [
      matchmaking_service_pb2.Match(
        team1=[p.to_message() for p in match.team1],
        team2=[p.to_message() for p in match.team2],
        quality=match.quality,
        team1_win_probability=match.p_win,
        team2_win_probability=1.0 - match.p_win,
      )
      for match in matches
    ]

    return matchmaking_service_pb2.ComputeMatchmakingResponse(
      available_players=available_players,
      proposed_matches=proposed_matches,
    )


class LeaderboardServiceServicer(
  leaderboard_service_pb2_grpc.LeaderboardServiceServicer):

  def GetLeaderboard(self, request, context: grpc.ServicerContext):
    season_id = request.season_id \
      if request.HasField('season_id') and request.season_id > 0 \
      else None

    conn = grpc_db_conn.get()
    players = db.get_all_players(conn) \
      if season_id is None \
      else db.get_season_players(conn, season_id)
    players.sort(key=operator.attrgetter('mmr'), reverse=True)

    return leaderboard_service_pb2.GetLeaderboardResponse(
      leaderboard=[p.to_message() for p in players]
    )


class ProfileServiceServicer(profile_service_pb2_grpc.ProfileServiceServicer):

  def GetProfile(self, request, context: grpc.ServicerContext):
    conn = grpc_db_conn.get()

    try:
      player, overall_record = db.get_player_profile(conn, request.player_id)
    except StopIteration as e:
      raise NotFound("No such player") from e

    skills_by_season = db.get_player_skills_by_season(conn, request.player_id)
    season_skills = {}
    for season_id, season_player in skills_by_season.items():
      lower_bound, upper_bound = estimated_skill_range(season_player.skill)
      season_skills[season_id] = profile_service_pb2.SeasonSkill(
        skill=common_pb2.SkillInfo(
          mmr=season_player.mmr,
          mu=season_player.skill.mu,
          sigma=season_player.skill.sigma,
        ),
        lower_bound=lower_bound,
        upper_bound=upper_bound,
      )

    overall_components = db.get_player_round_stat_averages(
      conn, request.player_id)
    overall_rating = profile_service_pb2.RatingComponents(
      mvp_rating=overall_components['average_mvps'],
      kill_rating=overall_components['average_kills'],
      death_rating=overall_components['average_deaths'],
      damage_rating=overall_components['average_damage'],
      kas_rating=overall_components['average_kas'],
      impact_rating=player.impact_rating,
    )

    season_ratings = {}
    for season_id, components in db.get_player_round_stat_averages_by_season(
        conn, request.player_id).items():
      season_ratings[season_id] = profile_service_pb2.RatingComponents(
        mvp_rating=components['average_mvps'],
        kill_rating=components['average_kills'],
        death_rating=components['average_deaths'],
        damage_rating=components['average_damage'],
        kas_rating=components['average_kas'],
        impact_rating=skills_by_season[season_id].impact_rating,
      )

    player_achievements = achievements.get_achievements(conn, request.player_id)
    achievement_progress = [
      profile_service_pb2.AchievementProgress(
        achievement_id=a['id'],
        current_value=a['current']
      )
      for a in player_achievements
    ]

    return profile_service_pb2.GetProfileResponse(
      player=player.to_message(),
      rounds_won=overall_record['rounds_won'],
      rounds_lost=overall_record['rounds_lost'],
      season_skills=season_skills,
      overall_rating=overall_rating,
      season_ratings=season_ratings,
      achievements=achievement_progress,
    )

  def GetSkillHistory(self, request, context: grpc.ServicerContext):
    conn = grpc_db_conn.get()
    timezone = _get_timezone(request)
    season_id = request.season_id if request.HasField(
      'season_id') and request.season_id > 0 else None

    if season_id is None:
      skill_history = db.get_overall_skill_history(
        conn, request.player_id, timezone)
      rating_history = db.get_impact_ratings_by_day(
        conn, request.player_id, timezone)
    else:
      skill_history = db.get_season_skill_history(
        conn, season_id, request.player_id, timezone)
      rating_history = db.get_impact_ratings_by_day(conn, request.player_id,
                                                    timezone, season_id)

    history_points = []
    for date_str, player_history in skill_history.items():
      year, month, day = map(int, date_str.split('-'))
      history_points.append(profile_service_pb2.SkillHistoryPoint(
        date=_make_date(year, month, day),
        skill=common_pb2.SkillInfo(
          mmr=player_history.mmr,
          mu=player_history.skill.mu,
          sigma=player_history.skill.sigma,
        ),
        impact_rating=rating_history.get(date_str)
      ))

    return profile_service_pb2.GetSkillHistoryResponse(history=history_points)

  def GetPlayerRounds(self, request, context: grpc.ServicerContext):
    conn = grpc_db_conn.get()
    rounds = db.get_player_rounds(conn, request.player_id)
    return profile_service_pb2.GetPlayerRoundsResponse(rounds=[
      profile_service_pb2.RoundRecord(
        created_at=_date_to_pb2(
          datetime.datetime.fromisoformat(rnd['created_at']).date()),
        winning_team_names=rnd['winning_team'],
        losing_team_names=rnd['losing_team'])
      for rnd in rounds
    ])

  def GetPlayerTeamRecords(self, request, context: grpc.ServicerContext):
    records = db.get_player_team_records(grpc_db_conn.get(), request.player_id)

    team_records = [
      profile_service_pb2.TeamRecord(
        team_members=rec['team_members'],
        rounds_won=rec['rounds_won'],
        rounds_lost=rec['rounds_lost']
      )
      for rec in records
    ]

    team_records.sort(
      key=lambda r: r.rounds_won + r.rounds_lost,
      reverse=True)

    return profile_service_pb2.GetPlayerTeamRecordsResponse(
      team_records=team_records)


def _timestamp_to_pb2(dt: datetime.datetime) -> Timestamp:
  timestamp = Timestamp()
  timestamp.FromDatetime(dt)
  return timestamp


def _skill_info_to_pb2(mean: float, stdev: float) -> common_pb2.SkillInfo:
  return common_pb2.SkillInfo(
    mmr=float(int(mean - stdev * 2)), mu=mean, sigma=stdev)


def _game_state_summary_to_pb2(summary: GameStateSummary) \
    -> diagnostics_service_pb2.GameStateSummary:
  message = diagnostics_service_pb2.GameStateSummary(
    game_state_id=summary.game_state_id,
    create_time=_timestamp_to_pb2(summary.create_time),
    map_name=summary.map_name or '',
    map_phase=summary.map_phase or '',
    map_round=summary.map_round or 0,
    round_phase=summary.round_phase or '',
    win_team=summary.win_team or '',
    ct_score=summary.ct_score or 0,
    t_score=summary.t_score or 0,
    ends_round=summary.ends_round,
    allplayers_present=summary.allplayers_present,
    ct_player_count=summary.ct_player_count,
    t_player_count=summary.t_player_count,
  )
  if summary.provider_time is not None:
    message.provider_time.CopyFrom(_timestamp_to_pb2(summary.provider_time))
  return message


def _rated_round_to_pb2(rated_round: RatedRound) \
    -> diagnostics_service_pb2.RatedRound:
  return diagnostics_service_pb2.RatedRound(
    game_state_id=rated_round.game_state_id,
    season_id=rated_round.season_id,
    create_time=_timestamp_to_pb2(rated_round.created_at),
    map_name=rated_round.map_name,
    players=[
      diagnostics_service_pb2.RatedRoundPlayer(
        player_id=player.player_id,
        steam_name=player.steam_name,
        won=player.won,
        mvp=player.mvp,
        kills=player.kills,
        assists=player.assists,
        headshots=player.headshots,
        damage=player.damage,
        survived=player.survived,
        skill_before=_skill_info_to_pb2(
          player.skill_mean_before, player.skill_stdev_before),
        skill_after=_skill_info_to_pb2(
          player.skill_mean_after, player.skill_stdev_after),
      )
      for player in rated_round.players
    ],
  )


class DiagnosticsServiceServicer(
  diagnostics_service_pb2_grpc.DiagnosticsServiceServicer):

  def GetStatus(self, request, context: grpc.ServicerContext):
    response = diagnostics_service_pb2.GetStatusResponse(
      read_time=_timestamp_to_pb2(
        datetime.datetime.now(datetime.timezone.utc)))
    conn = grpc_db_conn.get()

    # Progress is read first: rounds are committed with it, so bounding them
    # by this value keeps the two consistent, and anything the log gains
    # afterwards only makes the backlog look larger, never negative.
    processed, updated_at = db.get_game_state_progress(conn)
    response.updater.last_processed_game_state_id = processed
    if updated_at is not None:
      response.updater.progress_update_time.CopyFrom(
        _timestamp_to_pb2(db.from_unixtime(updated_at)))

    with state_loader_from_env() as loader:
      self._add_game_states(request, response, loader, processed)

    self._add_rounds(request, response, conn, processed)
    return response

  @staticmethod
  def _add_game_states(request, response, loader, processed: int):
    last = loader.fetch_last_summary()
    if last is None:
      response.game_states_reset = request.last_game_state_id > 0
      return

    last_id = last.game_state_id
    response.game_state_log.last_game_state_id = last_id
    response.game_state_log.last_create_time.CopyFrom(
      _timestamp_to_pb2(last.create_time))

    # The client resets when it has fallen more than a page behind, or when
    # it is ahead of a log that no longer reaches its position.
    page_floor = last_id - DIAGNOSTICS_GAME_STATE_LIMIT
    seen = request.last_game_state_id
    response.game_states_reset = seen < page_floor or seen > last_id
    start_id = page_floor + 1 if response.game_states_reset \
      else max(seen, page_floor) + 1
    summaries = list(loader.fetch_summaries(start_id, last_id))
    response.game_states.extend(
      _game_state_summary_to_pb2(summary) for summary in reversed(summaries))

    first_unprocessed = next(
      iter(loader.fetch_summaries(processed + 1, last_id)), None)
    if first_unprocessed is not None:
      response.updater.first_unprocessed_create_time.CopyFrom(
        _timestamp_to_pb2(first_unprocessed.create_time))

  @staticmethod
  def _add_rounds(request, response, conn, processed: int):
    # After a full recalculation the processed id can move backwards; the
    # client's rounds no longer describe this database, so send a fresh page.
    previous_processed = request.last_processed_game_state_id
    went_backwards = processed < previous_processed
    start_id = 1 if went_backwards else previous_processed + 1
    rated_rounds, has_more = db.get_rated_rounds(
      conn, (start_id, processed), DIAGNOSTICS_ROUND_LIMIT)
    response.rounds_reset = went_backwards or has_more
    response.rounds.extend(
      _rated_round_to_pb2(rated_round) for rated_round in rated_rounds)
