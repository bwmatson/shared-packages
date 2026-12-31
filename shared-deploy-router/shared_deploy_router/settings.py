"""Centralized env-driven config for this service, via pydantic-settings —
same pattern as every other Python service's settings.py.
"""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Public-facing proxy port — the `kg-svc` identity hermes' orchestrator
    # (LIGHTRAG_BASE_URL=http://kg-svc:9621) already depends on. This router
    # owns it (alias `kg-svc` on both of this project's networks); the real
    # kg-svc-app compose service is a build/run template only.
    kg_svc_proxy_port: int = 9621
    # Admin API (register/promote/status/reap-now) — deploy-blue-green.sh's
    # target. Bound to 127.0.0.1 only in docker-compose.yml; never meant to
    # be reachable from outside the host. The key gating it used to live
    # here as admin_api_key — it's now shared.auth.settings.api_key instead
    # (this container's API_KEY env var, mapped from
    # DEPLOY_ROUTER_ADMIN_API_KEY in docker-compose.yml).
    admin_port: int = 7021

    # docker-socket-proxy sidecar's REST endpoint (Docker Engine API,
    # scoped by that container's own env to allow only container
    # list/stop/delete — see docker-compose.yml). Never the raw
    # /var/run/docker.sock.
    docker_api_base_url: str = "http://docker-socket-proxy:2375"

    # kg-svc's own LightRAG server gates every HTTP route (including its
    # activity-probe path, /documents/pipeline_status) behind this key when
    # set — same shared secret orchestrator already sends as X-API-Key
    # (~/hermes/orchestrator/src/crawl.py). The reaper needs it too, to
    # probe kg-svc backends itself.
    lightrag_api_key: str | None = None

    # How often the reaper loop re-checks each draining backend's activity
    # probe, and how long a backend must report continuously idle before
    # it's actually stopped+removed. 600s (10min) matches the user's own
    # "10 ish minute" idle threshold.
    poll_interval_seconds: int = 20
    drain_grace_seconds: int = 600

    # Generous — LightRAG queries against a cold-starting LLM backend can
    # legitimately run for minutes, so the proxy must not time out a
    # long-running request out from under it (inherited from the a2a copy
    # of this router, where a SendMessage holds one connection open for a
    # whole crawl). None disables httpx2's read timeout entirely.
    proxy_read_timeout_seconds: float | None = None

    log_level: str = "INFO"


settings = Settings()
