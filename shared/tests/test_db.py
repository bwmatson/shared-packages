import psycopg
import pytest
from shared.db import (
    is_transient_db_error,
    make_postgres_engine,
    postgres_connect_args,
    retry_db_call,
)
from sqlalchemy.exc import IntegrityError, OperationalError


def wrapped(orig: Exception, cls=OperationalError, **kwargs) -> Exception:
    return cls("select 1", None, orig, **kwargs)


@pytest.mark.parametrize(
    "exc",
    [
        psycopg.errors.ConnectionTimeout("connection timeout expired"),
        wrapped(psycopg.errors.ConnectionTimeout("connection timeout expired")),
        wrapped(psycopg.OperationalError("connection refused")),
        wrapped(psycopg.errors.AdminShutdown("terminating")),
        wrapped(psycopg.errors.SerializationFailure("conflict")),
        wrapped(Exception("gone"), connection_invalidated=True),
        ConnectionResetError(),
        TimeoutError(),
    ],
)
def test_a_lost_server_is_worth_another_try(exc: Exception) -> None:
    assert is_transient_db_error(exc)


@pytest.mark.parametrize(
    "exc",
    [
        wrapped(psycopg.errors.UniqueViolation("duplicate"), IntegrityError),
        wrapped(psycopg.errors.DiskFull("full")),
        wrapped(Exception("database is locked")),
        ValueError("bad input"),
        FileNotFoundError(),
    ],
)
def test_other_failures_are_not(exc: Exception) -> None:
    assert not is_transient_db_error(exc)


@pytest.mark.asyncio
async def test_a_transaction_is_run_again_until_it_succeeds() -> None:
    calls = []

    @retry_db_call(min_wait_seconds=0, max_wait_seconds=0)
    async def save() -> str:
        calls.append(1)
        if len(calls) < 3:
            raise ConnectionResetError
        return "saved"

    assert await save() == "saved" and len(calls) == 3


@pytest.mark.asyncio
async def test_the_original_error_is_raised_once_the_time_is_spent() -> None:
    @retry_db_call(max_retry_seconds=0)
    async def save() -> None:
        raise ConnectionResetError("still down")

    with pytest.raises(ConnectionResetError, match="still down"):
        await save()


@pytest.mark.asyncio
async def test_an_engine_notices_a_dead_connection() -> None:
    assert postgres_connect_args()["tcp_user_timeout"] == 20_000
    engine = make_postgres_engine("postgresql+psycopg://u:p@localhost/d")
    assert engine.pool._pre_ping
    await engine.dispose()


@pytest.mark.asyncio
async def test_it_says_that_it_gave_up(caplog: pytest.LogCaptureFixture) -> None:
    @retry_db_call(max_retry_seconds=0)
    async def save() -> None:
        raise ConnectionResetError("still down")

    with pytest.raises(ConnectionResetError):
        await save()

    [record] = [r for r in caplog.records if r.levelname == "ERROR"]
    assert record.name == "shared.db"
    assert record.getMessage().startswith("Database still failing after 1 attempt(s) over ")
