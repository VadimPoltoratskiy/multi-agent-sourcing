# Relay: multi-agent inventory sourcing

A fixed LangGraph pipeline (trigger, scout, dedup, normalise, value, margin and risk, critic,
rank, approval, learn) finds resale opportunities, values them with an ensemble, and asks a
human to approve every purchase. Nothing is bought without an approval. See
[DESIGN.md](DESIGN.md) for the why and [docs/BLUEPRINT.md](docs/BLUEPRINT.md) for the binding
architecture.

## Quick start

```bash
uv sync --locked              # Python 3.13, exact pins, hashes in uv.lock
make check                    # ruff, mypy, import-linter, unit tests (hermetic)
uv run relay demo --approve-all   # offline run with fakes; one draft PO per approved offer
```

The demo uses fake providers, a console-style approval path and an in-memory checkpointer.
`relay demo --approve-all` refuses real providers.

## Postgres (integration tests, `relay demo --postgres`)

```bash
docker compose up -d --wait   # pgvector/pgvector 17 on 127.0.0.1:55432, trust auth, local only
uv run relay db migrate       # needs RELAY_ADMIN_DATABASE_URL (the Makefile exports a local default)
uv run relay db provision-local   # passwordless <group>_login users; refuses non-local hosts
make integration
```

## Layout

`src/relay_sourcing/{domain,ports.py,graph,adapters,mcp_servers,ml,bootstrap}`, SQL migrations
in `migrations/`, config in `config/`. Import rules are enforced by `uv run lint-imports`.
Copy `.env.example` to a local env file and fill in only what you need; it is never committed.
