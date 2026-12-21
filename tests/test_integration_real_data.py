"""
Integration test using pseudonymized real game data.

Feeds 18 round‑ending game states through the /api/game_state "front door",
synchronously drives the GameStateWriter → Updater pipeline, and asserts
the REST API returns correct leaderboard and highlights responses.
"""
import datetime
import json
import pathlib
import sqlite3
from unittest.mock import MagicMock

import grpc
import pytest

from google.protobuf.field_mask_pb2 import FieldMask
from grpc_reflection.v1alpha import reflection_pb2
from grpc_reflection.v1alpha import reflection_pb2_grpc
from proto import common_pb2
from proto import highlights_service_pb2
from proto import highlights_service_pb2_grpc
from proto import leaderboard_service_pb2
from proto import profile_service_pb2
from proto import profile_service_pb2_grpc
from proto import season_service_pb2
from proto import season_service_pb2_grpc
from truescrub import db, seasoncfg
from truescrub.application import SERVICES, GrpcService, GsiHttpService
from truescrub.interceptors import grpc_db_conn
from truescrub.rpc import HighlightsServiceServicer, LeaderboardServiceServicer
from truescrub.statewriter.state_writer import GameStateWriter
from tests.db_test_utils import set_context_var
from truescrub.updater.recalculate import (
  compute_rounds_and_players, recalculate_ratings, load_seasons,
)
from truescrub.updater.state_loader import DatabaseStateLoader

FIXTURE_PATH = pathlib.Path(__file__).parent / 'real_game_states_fixture.json'
SEASONS_TOML = pathlib.Path(__file__).parent / 'sample_seasons.toml'
SHARED_KEY = 'test-key'


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture()
def integration_env(monkeypatch):
  """Stand up in‑memory game + skill DBs, wire up GameStateWriter/Updater,
  and yield a GsiHttpService that routes through the real pipeline."""

  game_db = sqlite3.connect(':memory:')
  skill_db = sqlite3.connect(':memory:')
  db.initialize_game_db(game_db)
  db.initialize_skill_db(skill_db)

  monkeypatch.setattr(seasoncfg, 'SEASONS_TOML', SEASONS_TOML)
  load_seasons(skill_db)
  skill_db.commit()

  # The Flask teardown handler calls g.conn.close() after every request,
  # which would destroy our shared in‑memory connection.  Return a thin
  # wrapper whose close() is a no‑op.
  class _NonClosingProxy:
    """Delegates everything to the real connection but ignores close()."""

    def __init__(self, conn):
      self._conn = conn

    def close(self):
      pass  # keep the real connection alive

    def __getattr__(self, name):
      return getattr(self._conn, name)

    def __enter__(self):
      self._conn.__enter__()
      return self

    def __exit__(self, exc_type, exc_val, exc_tb):
      return self._conn.__exit__(exc_type, exc_val, exc_tb)

  skill_proxy = _NonClosingProxy(skill_db)

  monkeypatch.setattr('truescrub.db.get_game_db', lambda: game_db)
  monkeypatch.setattr('truescrub.db.get_skill_db',
                      lambda name=None: skill_proxy)

  # Build a real (but synchronous) GameStateWriter.
  # The updater is handled explicitly after posting, so we use a stub that
  # just records the messages the writer sends.
  class _MessageSink:
    """Lightweight sink that collects messages instead of enqueueing them."""

    def __init__(self):
      self.messages = []

    def send_message(self, **msg):
      self.messages.append(msg)

  sink = _MessageSink()
  writer = GameStateWriter(updater=sink)

  import threading
  import time
  service = GsiHttpService(writer, SHARED_KEY, '127.0.0.1', 0)
  server_thread = threading.Thread(target=service.server.serve_forever)
  server_thread.daemon = True
  server_thread.start()
  time.sleep(0.1)

  yield service, game_db, skill_db, writer, sink

  service.stop()
  server_thread.join(timeout=1.0)

  game_db.close()
  skill_db.close()


@pytest.fixture()
def real_game_states():
  """Load the baked‑in pseudonymized fixture."""
  with open(FIXTURE_PATH) as f:
    return json.load(f)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _post_game_states(service, game_states):
  """POST each game state to the front‑door endpoint."""
  import urllib.request
  port = service.server.server_port
  for gs in game_states:
    payload = {**gs, 'auth': {'token': SHARED_KEY}}
    req = urllib.request.Request(
      f'http://127.0.0.1:{port}/api/game_state',
      data=json.dumps(payload).encode('utf-8'),
      headers={'Content-Type': 'application/json'},
      method='POST',
    )
    resp = urllib.request.urlopen(req)
    assert resp.getcode() == 200, f'game_state POST failed: {resp.getcode()}'


def _drain_writer(writer):
  """Synchronously drain the writer's message queue.

  Sends the QUEUE_DONE sentinel then runs the queue loop, which calls
  process_messages() for all enqueued game states.  This inserts them
  into the game DB and sends updater messages to the sink.
  """
  writer.stop()
  writer.run()


def _first_round_date(skill_db) -> datetime.date:
  created_at, = db.execute_one(
    skill_db, 'SELECT created_at FROM rounds ORDER BY round_id LIMIT 1')
  return datetime.date.fromisoformat(created_at[:10])


def _run_updater(skill_db, sink):
  """Synchronously drive the updater logic using the messages recorded
  by the writer's sink."""
  game_state_ids = [m['game_state_id'] for m in sink.messages]
  if not game_state_ids:
    return
  max_processed, _ = db.get_game_state_progress(skill_db)
  new_max = max(game_state_ids)
  game_state_range = (max_processed + 1, new_max)

  loader = DatabaseStateLoader()
  with loader as state_loader:
    _, new_rounds = compute_rounds_and_players(
      state_loader, skill_db, game_state_range)
    assert new_rounds is not None, "Expected new_rounds to not be None, failing test"
    recalculate_ratings(skill_db, new_rounds)
    db.save_game_state_progress(skill_db, new_max)
    skill_db.commit()


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

class TestRealDataPipeline:
  """End‑to‑end: POST real game states → process → query REST APIs."""

  def test_leaderboard_populated_after_ingestion(
      self, integration_env, real_game_states):
    client, game_db, skill_db, writer, sink = integration_env

    # 1. Feed every state through the front door.
    _post_game_states(client, real_game_states)

    # 2. Drain the writer queue — this calls process_messages() which
    #    inserts game states into the game DB and sends updater messages.
    _drain_writer(writer)

    # 3. Drive the updater to compute skills.
    _run_updater(skill_db, sink)

    # 4. Query the leaderboard via gRPC servicer.
    with set_context_var(grpc_db_conn, skill_db):
      servicer = LeaderboardServiceServicer()
      request = leaderboard_service_pb2.GetLeaderboardRequest(
        season_id=db.get_last_round_season(skill_db))
      context = MagicMock()
      response = servicer.GetLeaderboard(request, context)

    assert not context.abort.called
    players = response.leaderboard
    assert len(players) >= 2, (
      f'Expected at least 2 players, got {len(players)}')

    # Every player record should have the expected shape.
    for p in players:
      assert p.player_id > 0
      assert p.steam_name != ''
      assert p.skill.mmr != 0
      from truescrub.models import find_skill_group
      assert find_skill_group(p.skill.mmr) >= 0

    # Confirm that pseudonymized names appear.
    names = {p.steam_name for p in players}
    assert len(names & {'Alpha', 'Bravo', 'Charlie', 'Delta',
                        'Echo', 'Foxtrot'}) >= 2

  def test_highlights_returns_player_ratings(
      self, integration_env, real_game_states):
    client, game_db, skill_db, writer, sink = integration_env
    _post_game_states(client, real_game_states)
    _drain_writer(writer)
    _run_updater(skill_db, sink)

    dt = _first_round_date(skill_db)

    servicer = HighlightsServiceServicer()
    req = highlights_service_pb2.GetDailyHighlightsRequest(
      date=common_pb2.Date(year=dt.year, month=dt.month, day=dt.day),
      timezone="+00:00"
    )
    context = MagicMock()
    with set_context_var(grpc_db_conn, skill_db):
        resp = servicer.GetDailyHighlights(req, context)

    assert not context.abort.called
    assert resp.rounds_played >= 1
    assert len(resp.players) >= 1

  def test_highlights_returns_accolades(
      self, integration_env, real_game_states):
    client, game_db, skill_db, writer, sink = integration_env
    _post_game_states(client, real_game_states)
    _drain_writer(writer)
    _run_updater(skill_db, sink)

    dt = _first_round_date(skill_db)

    servicer = HighlightsServiceServicer()
    req = highlights_service_pb2.GetDailyHighlightsRequest(
      date=common_pb2.Date(
        year=dt.year, month=dt.month, day=dt.day),
      timezone="+00:00",
      read_mask=FieldMask(paths=['players.accolades'])
    )
    context = MagicMock()
    
    with set_context_var(grpc_db_conn, skill_db):
        resp = servicer.GetDailyHighlights(req, context)

    assert not context.abort.called

    all_accolades = []
    for player in resp.players:
      all_accolades.extend(player.accolades)

    assert len(all_accolades) >= 1

    first_accolade = all_accolades[0]
    assert first_accolade.name != ""

    accolade_names = {acc.name for acc in all_accolades}
    assert 'Grand Slamma Jamma' in accolade_names
    assert 'Bench Warmer' in accolade_names
    assert 'Cannon Fodder' in accolade_names
    assert 'Wallflower' in accolade_names




@pytest.fixture()
def grpc_channel(tmp_path, monkeypatch):
  """A real gRPC server over an empty skill database.

  Backed by a file rather than ':memory:' so DatabaseInterceptor can open and
  close a genuine connection per RPC, on the worker thread that serves it,
  exactly as it does in production. Sharing one in-memory connection instead
  would need close() neutered and SQLite's thread check disabled.
  """
  skill_db_path = tmp_path / 'skill.db'
  setup_conn = sqlite3.connect(skill_db_path)
  db.initialize_skill_db(setup_conn)
  monkeypatch.setattr(seasoncfg, 'SEASONS_TOML', SEASONS_TOML)
  load_seasons(setup_conn)
  setup_conn.commit()
  setup_conn.close()

  monkeypatch.setattr('truescrub.db.get_skill_db',
                      lambda name=None: sqlite3.connect(skill_db_path))

  service = GrpcService('127.0.0.1', 0)
  service.server.start()
  try:
    with grpc.insecure_channel(f'127.0.0.1:{service.port}') as channel:
      yield channel
  finally:
    service.server.stop(grace=None)


class TestGrpcStatusCodes:
  """Statuses have to survive the interceptor stack.

  Driving a servicer directly, or through a MagicMock context, cannot show
  this: a mock's abort() returns instead of raising, so an interceptor that
  re-aborts with INTERNAL still looks correct.
  """

  def test_invalid_argument_survives(self, grpc_channel):
    stub = highlights_service_pb2_grpc.HighlightsServiceStub(grpc_channel)

    with pytest.raises(grpc.RpcError) as excinfo:
      stub.ListMatchDays(
        highlights_service_pb2.ListMatchDaysRequest(timezone='nonsense'))

    assert excinfo.value.code() == grpc.StatusCode.INVALID_ARGUMENT
    assert 'Invalid timezone nonsense' in excinfo.value.details()

  def test_not_found_survives(self, grpc_channel):
    stub = profile_service_pb2_grpc.ProfileServiceStub(grpc_channel)

    with pytest.raises(grpc.RpcError) as excinfo:
      stub.GetProfile(profile_service_pb2.GetProfileRequest(player_id=99999))

    assert excinfo.value.code() == grpc.StatusCode.NOT_FOUND
    assert 'No such player' in excinfo.value.details()

  def test_unexpected_error_is_internal(self, grpc_channel, monkeypatch):
    """A bug is INTERNAL, and its message stays on the server."""

    def explode(*args, **kwargs):
      raise RuntimeError('connection string with a secret')

    monkeypatch.setattr(db, 'get_season_range', explode)
    stub = season_service_pb2_grpc.SeasonServiceStub(grpc_channel)

    with pytest.raises(grpc.RpcError) as excinfo:
      stub.GetAvailableSeasons(
        season_service_pb2.GetAvailableSeasonsRequest())

    assert excinfo.value.code() == grpc.StatusCode.INTERNAL
    assert 'secret' not in excinfo.value.details()

  def test_successful_rpc_reports_processing_time(self, grpc_channel):
    stub = season_service_pb2_grpc.SeasonServiceStub(grpc_channel)

    _, call = stub.GetAvailableSeasons.with_call(
      season_service_pb2.GetAvailableSeasonsRequest())

    trailers = {m.key: m.value for m in call.trailing_metadata()}
    assert trailers['x-processing-time'].endswith('ms')


class TestGrpcReflection:
  def test_reflection_lists_application_services(self, grpc_channel):
    """grpcurl list must show the application services, not just health."""
    stub = reflection_pb2_grpc.ServerReflectionStub(grpc_channel)

    responses = stub.ServerReflectionInfo(iter([
      reflection_pb2.ServerReflectionRequest(list_services=''),
    ]))
    listed = {
      service.name
      for response in responses
      for service in response.list_services_response.service
    }

    expected = {service.full_name for service in SERVICES}
    assert expected <= listed


if __name__ == '__main__':
  raise SystemExit(pytest.main(['-xvs', __file__]))
