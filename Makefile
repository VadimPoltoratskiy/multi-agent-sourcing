.PHONY: check integration e2e

# Local compose Postgres (trust auth, 127.0.0.1 only; no password in the URL). Each role URL
# defaults to the passwordless `<group>_login` user that `relay db provision-local` creates, so
# local runs exercise the real per-role grants. Values already in the environment win.
LOCAL_PG := 127.0.0.1:55432/relay
export RELAY_ADMIN_DATABASE_URL ?= postgresql://relay@$(LOCAL_PG)
export RELAY_DATABASE_URL ?= postgresql://relay_app_login@$(LOCAL_PG)
export RELAY_DECIDER_DATABASE_URL ?= postgresql://relay_decider_login@$(LOCAL_PG)
export RELAY_OPS_DATABASE_URL ?= postgresql://relay_ops_login@$(LOCAL_PG)
export RELAY_VALUATION_DATABASE_URL ?= postgresql://relay_valuation_login@$(LOCAL_PG)
export RELAY_TRAIN_DATABASE_URL ?= postgresql://relay_train_login@$(LOCAL_PG)
export RELAY_LEARN_DATABASE_URL ?= postgresql://relay_learn_login@$(LOCAL_PG)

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
	uv run relay db provision-local
	uv run pytest -q -m integration

e2e:
	docker compose up -d --wait
	uv run relay db migrate
	uv run relay db provision-local
	uv run relay synth
	uv run relay train
	uv run relay demo --approve-all
	@if [ -n "$$(find tests/e2e -name 'test_*.py' 2>/dev/null)" ]; then \
		uv run pytest -q -m integration tests/e2e; \
	fi
