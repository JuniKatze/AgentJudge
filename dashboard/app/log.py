"""Structured logging setup.

A single place to configure leveled, timestamped logging for the dashboard.
Modules get a logger via ``get_logger(__name__)``; ``setup_logging()`` is called
once at startup (server.main). Existing ``print`` calls still work — this just
gives consistent, parseable output for anything routed through logging.
"""

import logging
import sys

_FORMAT = "%(asctime)s %(levelname)-5s %(name)s: %(message)s"
_DATEFMT = "%H:%M:%S"


def setup_logging(level: int = logging.INFO) -> logging.Logger:
    logging.basicConfig(level=level, format=_FORMAT, datefmt=_DATEFMT, stream=sys.stdout)
    return logging.getLogger("supervision")


def get_logger(name: str = "supervision") -> logging.Logger:
    return logging.getLogger(name if name.startswith("supervision") else f"supervision.{name}")
