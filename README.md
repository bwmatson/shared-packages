# shared-packages

Code used by more than one of my repositories. Each package is a folder here.

No API models or contracts of our own services live here: they belong to the
repository that owns the route. Models for third-party APIs may.

One exception: the admin API request model of `shared-deploy-router`
(`RegisterBackend`) lives here, because the route it belongs to does.

| Package | Module | What |
|---|---|---|
| `shared` | `shared` | utilities for services (below) |
| `shared-deploy-router` | `shared_deploy_router` | blue/green reverse proxy, [its README](shared-deploy-router/README.md) |
| `shared-testing` | `shared_testing` | test helpers, [its README](shared-testing/README.md) |
| `shared-ops` | `shared_ops` | shell scripts that repositories commit a copy of, [its README](shared-ops/README.md) |

## `shared`

| Module | What | Extra |
|---|---|---|
| `shared.logging_config` | one logging setup, with the correlation ID on each line | none |
| `shared.correlation` | `X-Correlation-Id` middleware and context | `correlation` |
| `shared.retry` | the log line and re-raise for a tenacity retry that gave up | `retry` |
| `shared.http` | async HTTP client that sends the ID, with a retry decorator | `http` |
| `shared.db` | Postgres engine that notices dead connections, with a retry for transactions | `db` |
| `shared.otel` | tracer provider from `OTEL_*` variables | `logging` |
| `shared.auth` | static `X-Api-Key` gate, read from `API_KEY` | `auth` |
| `shared.paths` | URL to file path, atomic writes, moving and deleting | none |
| `shared.hashing` | change detection by content hash | none |
| `shared.html` | pretty-printing and link extraction | `file-save`, `html-extract` |

## Using it

Pin a commit:

```toml
[project]
dependencies = ["shared[auth,logging]"]

[tool.uv.sources]
shared = { git = "https://github.com/bwmatson/shared-packages.git", subdirectory = "shared", rev = "<sha>" }
```

The other packages are pinned the same way, each with its own folder as
`subdirectory`. `shared-deploy-router` depends on `shared`, so a repository
that uses both pins them at the same commit.

## Develop

No function may have a cognitive complexity over 10 (complexipy, run by
pre-commit; the limit is in `pyproject.toml`).

```bash
uv run pytest
uv run pre-commit run --all-files
```
