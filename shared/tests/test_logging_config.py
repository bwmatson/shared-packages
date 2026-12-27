import logging

from shared.correlation import correlation_scope
from shared.logging_config import _CorrelationIdFilter, get_logger


def _filtered_record() -> logging.LogRecord:
    record = logging.LogRecord(
        name="test", level=logging.INFO, pathname="", lineno=0, msg="hi", args=None, exc_info=None
    )
    _CorrelationIdFilter().filter(record)
    return record


def test_filter_stamps_ambient_correlation_id():
    with correlation_scope("some-id"):
        record = _filtered_record()
    assert record.correlation_id == "some-id"


def test_filter_defaults_to_placeholder_outside_any_scope():
    record = _filtered_record()
    assert record.correlation_id == "-"


def test_get_logger_returns_same_object_as_stdlib_getlogger():
    assert get_logger("shared.test.some.name") is logging.getLogger("shared.test.some.name")
