import os
import pathlib

DATA_DIR = pathlib.Path(os.environ.get('TRUESCRUB_DATA_DIR', 'data'))
LOG_LEVEL = os.environ.get('TRUESCRUB_LOG_LEVEL', 'DEBUG')
SHARED_KEY = os.environ.get('TRUESCRUB_KEY', 'afohXaef9ighaeSh')
GAME_STATE_BACKEND = os.environ.get('TRUESCRUB_GAME_STATE_BACKEND', 'sqlite')

SQLITE_TIMEOUT = float(os.environ.get('SQLITE_TIMEOUT', '30'))
SEASONS_TOML = pathlib.Path(
  os.environ.get('TRUESCRUB_SEASONS_TOML', DATA_DIR / 'seasons.toml'))
SEASONS = os.environ.get('TRUESCRUB_SEASONS')
SEGMENT_MAX_BYTES = int(
  os.environ.get('TRUESCRUB_SEGMENT_MAX_BYTES', str(16 * 1024 * 1024)))
SITE_NAME = os.environ.get('TRUESCRUB_SITE_NAME', 'TrueScrub')
STYLESHEET = os.environ.get('TRUESCRUB_STYLESHEET')
TAGLINE = os.environ.get(
  'TRUESCRUB_TAGLINE',
  'The ultimate competitive matchmaking and rating engine. Analyze '
  'performance, discover your true skill, and find perfectly balanced '
  'matches.')
