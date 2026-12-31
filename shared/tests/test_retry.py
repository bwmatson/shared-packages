"""The callback that says a retry gave up, then raises what made it give up."""

import logging

import pytest
from shared.retry import log_and_reraise
from tenacity import retry, stop_after_attempt


def test_it_logs_the_verdict_and_raises_the_original(caplog: pytest.LogCaptureFixture) -> None:
    error = KeyError("boom")

    @retry(
        stop=stop_after_attempt(2),
        retry_error_callback=log_and_reraise(logging.getLogger("some.client"), "LLM call"),
    )
    def always_fails() -> None:
        raise error

    with pytest.raises(KeyError) as raised:
        always_fails()

    assert raised.value is error
    [record] = caplog.records
    assert (record.name, record.levelno) == ("some.client", logging.ERROR)
    assert record.getMessage().startswith("LLM call still failing after 2 attempt(s) over ")
    assert record.getMessage().endswith("s; giving up: KeyError('boom')")
