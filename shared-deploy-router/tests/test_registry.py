"""Backend is a pydantic BaseModel (not a plain dataclass, unlike its
neighbors ServiceConfig/ServiceState which carry non-serializable fields) —
this pins the validation behavior that gives it over a dataclass.
"""

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError
from shared_deploy_router.registry import Backend


def test_backend_rejects_non_datetime_registered_at():
    with pytest.raises(ValidationError):
        Backend(
            name="a2a-app",
            base_url="http://a2a-app:9901",
            activity_url="http://a2a-app:9901/internal/activity",
            role="current",
            registered_at="not-a-datetime",
        )


def test_backend_defaults_draining_and_idle_since_to_none():
    backend = Backend(
        name="a2a-app",
        base_url="http://a2a-app:9901",
        activity_url="http://a2a-app:9901/internal/activity",
        role="current",
        registered_at=datetime.now(UTC),
    )
    assert backend.draining_since is None
    assert backend.idle_since is None
