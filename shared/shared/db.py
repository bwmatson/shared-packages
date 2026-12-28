"""Postgres connections that survive a network blip: engine settings that notice
a dead connection, and a retry for transient failures. Needs the `db` extra
with `db-psycopg` or `db-asyncpg` for the driver.

Retry a whole transaction, never one statement of it, and only one that is safe
to run twice: when the connection drops during a commit, there is no knowing
whether it went through.
"""

import logging
import socket

from sqlalchemy import URL, make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from tenacity import (
    RetryCallState,
    before_sleep_log,
    retry,
    retry_if_exception,
    stop_after_delay,
    wait_exponential_jitter,
)

logger = logging.getLogger("shared.db")

DEFAULT_DB_MAX_RETRY_SECONDS = 30.0
DEFAULT_DB_MIN_WAIT_SECONDS = 0.5
DEFAULT_DB_MAX_WAIT_SECONDS = 8.0
CONNECT_TIMEOUT_SECONDS = 10

# Shutting down or starting up, too many connections, and the two conflicts after
# which Postgres has rolled the transaction back. Class 08 is connection failures.
_TRANSIENT_SQLSTATES = {"57P01", "57P02", "57P03", "53300", "40001", "40P01"}


def is_transient_db_error(exc: BaseException) -> bool:
    """Whether the same transaction may well succeed if run again."""
    if isinstance(exc, DBAPIError):
        if exc.connection_invalidated:
            return True
        return exc.orig is not None and is_transient_db_error(exc.orig)
    if state := getattr(exc, "sqlstate", None):
        return state.startswith("08") or state in _TRANSIENT_SQLSTATES
    if isinstance(exc, ConnectionError | TimeoutError | socket.gaierror):
        return True
    # psycopg reports a connection it could not make with no SQLSTATE at all. Told
    # by name, so that neither driver has to be installed.
    return any(
        cls.__module__.split(".")[0].startswith("psycopg")
        and cls.__name__ in {"OperationalError", "ConnectionTimeout"}
        for cls in type(exc).__mro__
    )


def _log_and_reraise(retry_state: RetryCallState):
    exc = retry_state.outcome.exception()
    logger.error(
        "Database still failing after %d attempt(s) over %.1fs; giving up: %r",
        retry_state.attempt_number,
        retry_state.seconds_since_start,
        exc,
    )
    raise exc


def retry_db_call(
    max_retry_seconds: float = DEFAULT_DB_MAX_RETRY_SECONDS,
    min_wait_seconds: float = DEFAULT_DB_MIN_WAIT_SECONDS,
    max_wait_seconds: float = DEFAULT_DB_MAX_WAIT_SECONDS,
):
    """Retry one whole transaction, sync or async, with jittered exponential
    backoff; once the time is spent, the original exception is raised."""
    return retry(
        stop=stop_after_delay(max_retry_seconds),
        wait=wait_exponential_jitter(initial=min_wait_seconds, max=max_wait_seconds),
        retry=retry_if_exception(is_transient_db_error),
        before_sleep=before_sleep_log(logger, logging.WARNING),
        retry_error_callback=_log_and_reraise,
    )


def postgres_connect_args(driver: str) -> dict:
    """Give up on a server that does not answer, both when connecting and on a
    connection already open."""
    if driver == "asyncpg":
        return {"timeout": CONNECT_TIMEOUT_SECONDS}
    return {
        "connect_timeout": CONNECT_TIMEOUT_SECONDS,
        # Without these a query sent into a lost network waits many minutes.
        "keepalives": 1,
        "keepalives_idle": 10,
        "keepalives_interval": 5,
        "keepalives_count": 3,
        "tcp_user_timeout": 20_000,
    }


def make_postgres_engine(url: str | URL, **kwargs) -> AsyncEngine:
    """An engine that replaces dead pooled connections. `connect_args` given here
    are added to the defaults and win over them."""
    args = postgres_connect_args(make_url(url).get_driver_name())
    args.update(kwargs.pop("connect_args", {}))
    kwargs.setdefault("pool_pre_ping", True)
    return create_async_engine(url, connect_args=args, **kwargs)
