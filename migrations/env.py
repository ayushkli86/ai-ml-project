from __future__ import annotations

from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

from documind.config import get_settings
from documind.db import Base  # imports all mapped tables into metadata

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)
