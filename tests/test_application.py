import pytest

from truescrub import application
from truescrub.updater.state_loader import STATE_LOADERS


def test_every_backend_has_a_loader_and_a_writer():
  assert list(application.STATE_WRITERS) == list(STATE_LOADERS)


def test_main_rejects_unknown_backend_before_starting(monkeypatch):
  def fail(*args, **kwargs):
    raise AssertionError('main started up despite an unknown backend')

  monkeypatch.setattr(application, 'GAME_STATE_BACKEND', 'bogus')
  monkeypatch.setattr(application, 'Updater', fail)
  monkeypatch.setattr(application.db, 'initialize_dbs', fail)

  with pytest.raises(ValueError, match="'bogus'.*sqlite, riegeli"):
    application.main([])


if __name__ == '__main__':
  raise SystemExit(pytest.main(['-xv', __file__]))
