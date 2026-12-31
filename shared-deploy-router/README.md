# shared-deploy-router

A reverse proxy that owns a service's stable identity, so the containers doing
the work can be replaced without cutting off what they are doing. A repository
keeps its own `main.py`, settings and Dockerfile, and passes in what differs.

## Using it

```python
from shared_deploy_router import RouterSettings, ServiceConfig, run


class Settings(RouterSettings):
    admin_port: int = 9001  # required; each repository sets its own
    app_proxy_port: int = 9000


settings = Settings()


def is_idle(body: dict) -> bool:
    return body.get("active_jobs", 1) == 0


def main() -> None:
    run(
        [
            ServiceConfig(
                name="app",
                proxy_port=settings.app_proxy_port,
                activity_path="/internal/activity",
                is_idle=is_idle,
            )
        ],
        settings,
    )
```

`ServiceConfig.activity_headers` is sent with every activity probe, for a
backend that gates that route.

Settings, each read from the environment variable of the same name (or `.env`):

| Variable | Default |
|---|---|
| `ADMIN_PORT` | none, the subclass sets it |
| `DOCKER_API_BASE_URL` | `http://docker-socket-proxy:2375` |
| `POLL_INTERVAL_SECONDS` | 20 |
| `DRAIN_GRACE_SECONDS` | 600 |
| `PROXY_READ_TIMEOUT_SECONDS` | none (no read timeout) |
| `LOG_LEVEL` | `INFO` |

The admin API's key is `shared.auth`'s `API_KEY`.

### The demotion hook

`run(..., on_demoted=hook)` calls `await hook(demotion)` whenever a current
backend is moved to draining. A `Demotion` has `service_name`, `demoted` and
`current` (both `Backend`), and `cause`: `DemotionCause.REGISTERED` or
`DemotionCause.CANCEL_DRAIN`. A hook that should act only on a new deploy
checks the cause. The admin response does not wait for the hook, and an error
it raises is logged and changes nothing.

## API

**Proxy port, one per service, no auth of its own.** Every method and path goes
to the current backend, with all but the hop-by-hop headers. GET, HEAD, PUT,
DELETE and OPTIONS are retried on a connection failure; POST and PATCH are not.
`text/event-stream` responses are relayed as they arrive, others whole. 503 if
no backend is registered, 502 if it is unreachable.

**Admin port, `X-Api-Key` required.** Publish it on loopback only.

- `GET /admin/services`, `GET /admin/{service}/status`
- `POST /admin/{service}/backends` `{name, base_url}`: the new current backend.
  Sending the current name again updates its URL and demotes nothing, so a
  retry is safe; sending a draining name makes that backend current again
- `POST /admin/{service}/backends/{name}/cancel-drain`: abort a bad deploy
- `POST /admin/{service}/backends/{name}/reap-now`: stop and remove a draining
  backend whatever it is doing
- `GET /health`: no key

## Outbound

- A docker-socket-proxy sidecar (never the raw Docker socket), to stop and
  remove containers. Already stopped or gone counts as done.
- Each backend: proxied traffic, and `GET base_url + activity_path`.

## Reaping

A draining backend is stopped and removed once its activity probe has reported
idle without a break for `DRAIN_GRACE_SECONDS`. A probe that errors, times out
or returns a non-2xx status counts as busy, and any busy reading restarts the
count. The registry is in memory: a restarted router forgets draining backends,
which then wait for an operator.

A name is in a service's registry at most once, and the current backend is
never reaped.

Once a backend's stop has been attempted, by the reaper or `reap-now`, its
container may be stopping or gone even if the call failed. It stays draining,
every sweep retries the stop without probing it, and it cannot be made current:
registering its name or `cancel-drain` answers **409**, as does a registration
that was waiting while the name was stopped. Register a new container instead.
After the stop succeeds the router forgets the name, and does not check that a
container registered under it later is running.
