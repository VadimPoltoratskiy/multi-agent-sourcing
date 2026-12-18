.PHONY: check integration e2e

# Local compose Postgres (trust auth, 127.0.0.1 only; no password in the URL).
export RELAY_ADMIN_DATABASE_URL ?= postgresql://relay@127.0.0.1:55432/relay

check:
	uv sync --locked
	uv run ruff check src tests
	uv run ruff format --check src tests
	uv run mypy src
	uv run lint-imports
	uv run pytest -q -m "not integration and not eval and not live"

integration:
	docker compose up -d --wait
	uv run relay db migrate
	uv run pytest -q -m integration

# Exits 4 until P02 lands (`relay synth` and `relay train` are not implemented yet).
e2e:
	docker compose up -d --wait
	uv run relay db migrate
	uv run relay synth
	uv run relay train
	uv run relay demo --approve-all
	@if [ -n "$$(find tests/e2e -name 'test_*.py' 2>/dev/null)" ]; then \
		uv run pytest -q -m integration tests/e2e; \
	fi
