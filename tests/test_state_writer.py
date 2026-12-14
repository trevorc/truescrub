import datetime
import json
import pathlib
import tempfile
import unittest
from unittest.mock import MagicMock

import pytest

from tests.db_test_utils import TestDBManager, MockGameState
from truescrub import db
from truescrub.statewriter import GameStateLog
from truescrub.statewriter.segmented_log import segment_name
from truescrub.statewriter.state_writer import GameStateWriter, \
  RiegeliGameStateWriter

original_get_game_db = db.get_game_db

GAME_STATE_DATA_1 = MockGameState(
  timestamp=datetime.datetime(2023, 1, 1, 12, 0, 0),
  map_name="de_dust2"
)
GAME_STATE_DATA_2 = MockGameState(
  timestamp=datetime.datetime(2023, 1, 1, 12, 5, 0),
  map_name="de_inferno"
)


class TestGameStateWriter(unittest.TestCase):
  def setUp(self):
    self.db_manager = TestDBManager()
    self.updater_mock = MagicMock()
    self.writer = GameStateWriter(self.updater_mock)
    db.get_game_db = MagicMock(return_value=self.db_manager.game_db)

  def tearDown(self):
    db.get_game_db = original_get_game_db
    self.db_manager.close()

  def execute_one(self, query):
    return db.execute_one(self.db_manager.game_db, query)

  def execute(self, query):
    return db.execute(self.db_manager.game_db, query)

  def test_process_messages_inserts_game_states(self):
    game_state_data_1 = GAME_STATE_DATA_1.to_json()
    game_state_data_2 = GAME_STATE_DATA_2.to_json()

    messages = [
      {"game_state": json.dumps(game_state_data_1)},
      {"game_state": json.dumps(game_state_data_2)},
    ]

    self.writer.process_messages(messages)

    [count] = self.execute_one("SELECT COUNT(*) FROM game_state")
    self.assertEqual(count, 2)

    results = list(self.execute(
      "SELECT game_state FROM game_state ORDER BY game_state_id"))
    self.assertEqual(json.loads(results[0][0]), game_state_data_1)
    self.assertEqual(json.loads(results[1][0]), game_state_data_2)


class TestRiegeliGameStateWriter(unittest.TestCase):
  def setUp(self):
    self.log_mock = MagicMock()
    self.updater_mock = MagicMock()
    self.writer = RiegeliGameStateWriter(self.log_mock, self.updater_mock)

  def test_process_messages_writes_to_log_and_sends_update(self):
    game_state_data_1 = GAME_STATE_DATA_1.to_json()
    game_state_data_2 = GAME_STATE_DATA_2.to_json()

    messages = [
      {"game_state": json.dumps(game_state_data_1)},
      {"game_state": json.dumps(game_state_data_2)},
    ]

    mock_writer = MagicMock()
    self.log_mock.writer.return_value.__enter__.return_value = mock_writer
    self.writer.process_messages(messages)

    self.assertEqual(mock_writer.append.call_count, 2)
    self.assertEqual(mock_writer.flush.call_count, 1)

    written_game_states = [call_args[0][0].game_state for call_args in
                           mock_writer.append.call_args_list]

    self.assertEqual(written_game_states[0].map.name,
                     game_state_data_1['map']['name'])
    self.assertEqual(written_game_states[1].map.name,
                     game_state_data_2['map']['name'])

    mock_writer.flush.assert_called_once()

    self.updater_mock.send_message.assert_called_once_with(
      command='process',
      game_state_id=2
    )

  def test_process_no_messages(self):
    self.writer.max_id = 10
    self.writer.process_messages([])
    self.updater_mock.send_message.assert_called_once_with(
      command='process',
      game_state_id=10
    )
    self.log_mock.writer.assert_called_once()
    mock_writer = self.log_mock.writer.return_value.__enter__.return_value
    mock_writer.write_message.assert_not_called()
    mock_writer.flush.assert_called_once()

  def test_process_messages_sends_update_command(self):
    game_state_data = GAME_STATE_DATA_1.to_json()
    messages = [{"game_state": json.dumps(game_state_data)}]

    self.writer.process_messages(messages)

    self.updater_mock.send_message.assert_called_once_with(
      command='process',
      game_state_id=1
    )


class TestRiegeliGameStateWriterRestart(unittest.TestCase):
  def setUp(self):
    self.temp_dir = tempfile.TemporaryDirectory()
    self.log_dir = pathlib.Path(self.temp_dir.name)
    self.messages = [
      {'game_state': json.dumps(GAME_STATE_DATA_1.to_json())},
      {'game_state': json.dumps(GAME_STATE_DATA_2.to_json())},
    ]

  def tearDown(self):
    self.temp_dir.cleanup()

  def test_ids_continue_past_empty_latest_segment(self):
    """A crash between segment rotation and flush leaves an empty latest
    segment; a restarted writer must still continue from the last id."""
    writer = RiegeliGameStateWriter(GameStateLog(self.log_dir), MagicMock())
    writer.process_messages(self.messages)
    (self.log_dir / segment_name(3)).touch()

    updater = MagicMock()
    restarted = RiegeliGameStateWriter(GameStateLog(self.log_dir), updater)
    self.assertEqual(restarted.max_id, 2)
    restarted.process_messages(self.messages)

    updater.send_message.assert_called_once_with(
      command='process', game_state_id=4)
    with GameStateLog(self.log_dir).reader() as reader:
      self.assertEqual(
        [entry.game_state_id for entry in reader.fetch_all()], [1, 2, 3, 4])


if __name__ == '__main__':
  raise SystemExit(pytest.main(["-xv", __file__]))