import json
import threading
import urllib.error
import urllib.request
from unittest.mock import MagicMock

import pytest

from truescrub.application import GsiHttpService


@pytest.fixture
def mock_state_writer():
  return MagicMock()


@pytest.fixture
def gsi_server(mock_state_writer):
  service = GsiHttpService(mock_state_writer, 'test_secret_key', '127.0.0.1', 0)
  server_thread = threading.Thread(target=service.server.serve_forever)
  server_thread.daemon = True
  server_thread.start()

  yield service

  service.stop()
  server_thread.join(timeout=1.0)


def post(gsi_server, body):
  port = gsi_server.server.server_port
  req = urllib.request.Request(f'http://127.0.0.1:{port}/api/game_state',
                               data=json.dumps(body).encode('utf-8'),
                               headers={'Content-Type': 'application/json'},
                               method='POST')
  return urllib.request.urlopen(req)


def post_status(gsi_server, body):
  with pytest.raises(urllib.error.HTTPError) as excinfo:
    post(gsi_server, body)
  return excinfo.value.code


def test_rejects_missing_auth(gsi_server, mock_state_writer):
  assert post_status(gsi_server, {'map': {'name': 'de_dust2'}}) == 403
  mock_state_writer.send_message.assert_not_called()


def test_rejects_wrong_token(gsi_server):
  assert post_status(gsi_server, {
    'auth': {'token': 'wrong_key'},
    'map': {'name': 'de_dust2'},
  }) == 403


@pytest.mark.parametrize('auth', ['test_secret_key', {'token': 7}, None])
def test_rejects_malformed_auth(gsi_server, auth):
  assert post_status(gsi_server, {'auth': auth}) == 403


@pytest.mark.parametrize('body', [[], 'test_secret_key', 7])
def test_rejects_non_object(gsi_server, body):
  assert post_status(gsi_server, body) == 400


def test_accepts_valid_token(gsi_server, mock_state_writer):
  response = post(gsi_server, {
    'auth': {'token': 'test_secret_key'},
    'map': {'name': 'de_dust2'},
  })
  assert response.getcode() == 200

  # Verify the state writer received the json without the auth token
  mock_state_writer.send_message.assert_called_once_with(
    game_state=json.dumps({'map': {'name': 'de_dust2'}})
  )


if __name__ == '__main__':
  raise SystemExit(pytest.main(["-xv", __file__]))
