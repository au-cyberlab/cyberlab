import logging
import sys
from collections.abc import Iterable
from logging import Handler, LogRecord
from os import environ
from pathlib import Path
from zoneinfo import ZoneInfo

LOGGER = logging.getLogger(__name__)
LOG_LEVEL = environ.get("LOG_LEVEL", "DEBUG")

LogLevels: dict[str, int] = {}
LogLevels["DEBUG"] = logging.DEBUG
LogLevels["INFO"] = logging.INFO
LogLevels["ERROR"] = logging.ERROR
LogLevels["WARNING"] = logging.WARNING

LOGGER_LEVEL = LogLevels[LOG_LEVEL]
LOGGER_OUTPUT_FILE: str = "caldera_agent.log"
LOGGER_HANDLERS: Iterable[Handler] = [
    logging.StreamHandler(stream=sys.stdout),
    logging.FileHandler(filename=LOGGER_OUTPUT_FILE, mode="w"),
]


# Filter out rest.py from logs
class FilterRestPy(logging.Filter):
    def filter(self, record: LogRecord) -> bool:
        return record.filename != "rest.py"


for handler in LOGGER_HANDLERS:
    handler.addFilter(FilterRestPy())
    # handler.addFilter(FilterConnectionPy())

LOGGER_FORMAT: str = "%(asctime)4s |%(levelname)-8s| %(filename)s|%(lineno)5s|%(funcName)40s| %(message)s"
DATE_FORMAT: str = "%y-%m-%d  %H:%M:%S"
logging.basicConfig(
    format=LOGGER_FORMAT,
    datefmt=DATE_FORMAT,
    level=LOGGER_LEVEL,
    handlers=LOGGER_HANDLERS,
)

ZONE_INFO = ZoneInfo(environ.get("TZ", "Australia/Adelaide"))
CALDERA_SERVER = environ.get("CALDERA_SERVER", "http://localhost:8888/weather")
RL_AGENT_URL = environ.get("RL_AGENT_URL", "http://localhost:9001/api/attacker")
ATTACK_LOG_PATH = Path(environ.get("ATTACK_LOG_PATH", "./attack_log.yaml"))
