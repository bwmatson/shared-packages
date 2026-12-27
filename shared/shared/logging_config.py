"""One configure_logging() call for every service. Each log line carries the
current X-Correlation-Id, added by a handler filter so it is read per record."""

import logging
import os

try:
    from shared.correlation import get_correlation_id
except ImportError:

    def get_correlation_id() -> str | None:
        return None


class _CorrelationIdFilter(logging.Filter):
    """Stamps the current correlation ID, or "-", onto each record."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.correlation_id = get_correlation_id() or "-"
        return True


def configure_logging(level: str | None = None) -> None:
    """basicConfig with the shared format. `level` defaults to LOG_LEVEL,
    then INFO. force=True so it wins over an earlier configuration."""
    resolved = (level or os.environ.get("LOG_LEVEL", "INFO")).upper()
    handler = logging.StreamHandler()
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s %(name)s [%(correlation_id)s]: %(message)s")
    )
    handler.addFilter(_CorrelationIdFilter())
    logging.basicConfig(level=resolved, handlers=[handler], force=True)


def get_logger(name: str) -> logging.Logger:
    """logging.getLogger, under one import path."""
    return logging.getLogger(name)
