# shared-packages

Code used by more than one of my repositories. Each package is a folder here.

No API models or contracts of our own services live here: they belong to the
repository that owns the route. Models for third-party APIs may.

## `shared`

| Module | What | Extra |
|---|---|---|
| `shared.logging_config` | one logging setup, with the correlation ID on each line | none |
| `shared.correlation` | `X-Correlation-Id` middleware and context | `correlation` |
| `shared.http` | async HTTP client that sends the ID, with a retry decorator | `http` |
| `shared.db` | Postgres engine that notices dead connections, with a retry for transactions | `db-psycopg` or `db-asyncpg` |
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

## Develop

```bash
uv run pytest
uv run pre-commit run --all-files
```
