import sqlite3
import time

import pytest

from truescrub.db import get_game_state_progress, initialize_skill_db, \
  save_game_state_progress


@pytest.fixture
def skill_db():
  connection = sqlite3.connect(':memory:')
  initialize_skill_db(connection)
  yield connection
  connection.close()


def test_no_progress(skill_db):
  assert get_game_state_progress(skill_db) == (0, None)


def test_saved_progress(skill_db):
  save_game_state_progress(skill_db, 42)

  last_processed, updated_at = get_game_state_progress(skill_db)

  assert last_processed == 42
  assert isinstance(updated_at, int)
  assert abs(updated_at - time.time()) < 60


if __name__ == '__main__':
  raise SystemExit(pytest.main(['-xv', __file__]))
