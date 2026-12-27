"""The async HTTP client for outbound calls: it sends the correlation ID, and
retry_http_call() retries transient failures. Needs the `http` extra."""

import logging
import uuid

import httpx2
from tenacity import (
    RetryCallState,
    before_sleep_log,
    retry,
    retry_if_exception,
    stop_after_delay,
    wait_exponential_jitter,
)

from shared.correlation import HEADER_NAME, get_correlation_id

logger = logging.getLogger("shared.http")


class HTTPAsyncClient(httpx2.AsyncClient):
    """Adds X-Correlation-Id in build_request(), which every request goes
    through. A header the caller set wins."""

    def build_request(self, *args, **kwargs) -> httpx2.Request:
        request = super().build_request(*args, **kwargs)
        request.headers.setdefault(HEADER_NAME, get_correlation_id() or str(uuid.uuid4()))
        return request


DEFAULT_HTTP_MAX_RETRY_SECONDS = 20.0
DEFAULT_HTTP_MIN_WAIT_SECONDS = 1.0
DEFAULT_HTTP_MAX_WAIT_SECONDS = 8.0


def _is_retryable_http_error(exc: BaseException) -> bool:
    """No response at all, or a 5xx. A 4xx would fail the same way again."""
    if isinstance(exc, httpx2.HTTPStatusError):
        return exc.response.status_code >= 500
    return isinstance(exc, httpx2.RequestError)


def _log_and_reraise(retry_state: RetryCallState):
    exc = retry_state.outcome.exception()
    logger.error(
        "HTTP call still failing after %d attempt(s) over %.1fs; giving up: %r",
        retry_state.attempt_number,
        retry_state.seconds_since_start,
        exc,
    )
    raise exc


def retry_http_call(
    max_retry_seconds: float = DEFAULT_HTTP_MAX_RETRY_SECONDS,
    min_wait_seconds: float = DEFAULT_HTTP_MIN_WAIT_SECONDS,
    max_wait_seconds: float = DEFAULT_HTTP_MAX_WAIT_SECONDS,
):
    """Retry one outbound call, sync or async, with jittered exponential
    backoff; once the time is spent, the original exception is raised."""
    return retry(
        stop=stop_after_delay(max_retry_seconds),
        wait=wait_exponential_jitter(initial=min_wait_seconds, max=max_wait_seconds),
        retry=retry_if_exception(_is_retryable_http_error),
        before_sleep=before_sleep_log(logger, logging.WARNING),
        retry_error_callback=_log_and_reraise,
    )
