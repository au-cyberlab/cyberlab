from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

from yaml import safe_load

LOG_LEVEL = os.environ.get("LOG_LEVEL", "INFO").upper()
DEFAULT_CONFIG_FILE = Path(__file__).parent.parent / "config.yaml"
CONFIG_FILE = Path(os.environ.get("CONFIG_FILE", DEFAULT_CONFIG_FILE))
CONFIG = safe_load(CONFIG_FILE.read_text())
PORT = int(CONFIG["port"])

LOGGER = logging.getLogger(__name__)

logging.basicConfig(
    format=(
        "%(asctime)s|%(levelname)-8s|%(process)d|%(filename)-20s|"
        "%(lineno)-4d|%(funcName)-24s|%(message)s"
    ),
    datefmt="%y-%m-%d %H:%M:%S",
    level=getattr(logging, LOG_LEVEL, logging.INFO),
    handlers=[logging.StreamHandler(stream=sys.stdout)],
)

LOGGER.info("Loaded power system config from %s", CONFIG_FILE)
