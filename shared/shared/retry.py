"""What the retry decorators share. Needs the `retry` extra."""

import logging
from collections.abc import Callable
from typing import NoReturn

from tenacity import RetryCallState


def log_and_reraise(logger: logging.Logger, what: str) -> Callable[[RetryCallState], NoReturn]:
    """A tenacity `retry_error_callback`: logs on `logger` that `what` ("HTTP
    call") is still failing, then raises the original exception rather than
    tenacity's RetryError. Without it, running out of retries logs nothing."""

    def _log_and_reraise(retry_state: RetryCallState) -> NoReturn:
        exc = retry_state.outcome.exception()
        logger.error(
            "%s still failing after %d attempt(s) over %.1fs; giving up: %r",
            what,
            retry_state.attempt_number,
            retry_state.seconds_since_start,
            exc,
        )
        raise exc

    return _log_and_reraise
