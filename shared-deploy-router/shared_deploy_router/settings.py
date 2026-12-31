"""The router's settings. A repository subclasses RouterSettings to set its
admin port and to add what only it needs (its proxy port, a probe's key); each
field is read from the environment variable of the same name.

The admin API's key is not here: it is shared.auth's API_KEY.
"""

from pydantic_settings import BaseSettings, SettingsConfigDict


class RouterSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Admin API (register/promote/status/reap-now), the deploy script's target.
    # Publish it on the loopback address only.
    admin_port: int

    # docker-socket-proxy sidecar's REST endpoint (Docker Engine API, scoped by
    # that container's own env to allow only container list/stop/delete).
    # Never the raw /var/run/docker.sock.
    docker_api_base_url: str = "http://docker-socket-proxy:2375"

    # How often the reaper re-checks each draining backend's activity probe,
    # and how long a backend must report continuously idle before it is
    # stopped and removed.
    poll_interval_seconds: int = 20
    drain_grace_seconds: int = 600

    # None disables the proxy's read timeout: an LLM-backed or long-running
    # request legitimately holds one connection open for minutes to hours.
    proxy_read_timeout_seconds: float | None = None

    log_level: str = "INFO"
