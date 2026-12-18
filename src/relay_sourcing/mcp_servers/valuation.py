"""valuation-mcp (DESIGN 3.3, ADR-010, SPEC-02 S02-AC-6, S02-AC-20, S02-AC-31): read-only tools
`price_specialist`, `comparables` and `price_classical`. No model is ever given these tools.

Every argument is re-validated inside the handler; failures return a structured error without
internals (no traceback, SQL, path, setting value or secret). stdout is the protocol channel, so
logging goes to stderr. ARCH-05: never imports `ml`, `graph` or `bootstrap`; `main` reads only
`ValuationSettings` (A13.6).
"""

import asyncio
import json
import logging
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from mcp.server import MCPServer
from mcp.types import CallToolResult, TextContent, ToolAnnotations
from pydantic import BaseModel, Field, ValidationError

from relay_sourcing.adapters.factory_specialist import FactorySpecialist, validate_gateway_url
from relay_sourcing.adapters.fakes import FakeSpecialist, HashingEmbedder
from relay_sourcing.adapters.litellm_models import LiteLLMEmbedder
from relay_sourcing.adapters.mcp_valuation import (
    ComparablesArgs,
    PriceArgs,
    ToolError,
    error_payload,
)
from relay_sourcing.adapters.pgvector_comparables import PgvectorComparables, check_index
from relay_sourcing.adapters.postgres.pool import open_pool
from relay_sourcing.adapters.postgres.sold_history import (
    PostgresSoldHistoryStore,
    configure_vector,
)
from relay_sourcing.adapters.postgres.valuation import PostgresStackerStore
from relay_sourcing.adapters.xgb_pricer import (
    ClassicalArtifactError,
    XgbPricer,
    read_latest,
    verify_artifact,
)
from relay_sourcing.config import ValuationSettings
from relay_sourcing.domain.models import (
    V0_EQUAL,
    EmbeddingMismatch,
    EstimatorUnavailable,
    ModelTimeout,
    ModelUnavailable,
    SoldHistoryMeta,
    SpecialistRejected,
    StackerVersion,
    StoreUnavailable,
)
from relay_sourcing.domain.valuation import seeded_specialist_price
from relay_sourcing.ports import ClassicalPricer, Comparables, Embedder, PriceSpecialist

log = logging.getLogger("relay_sourcing.valuation_mcp")

_ANNOTATIONS = ToolAnnotations(read_only_hint=True, open_world_hint=False)
_MESSAGES = {
    "invalid_input": "the arguments are invalid",
    "rejected": "the specialist rejected this offer",
    "unavailable": "the estimator is unavailable",
    "model_unavailable": "the classical model is unavailable",
    "budget_refused": "the run allowance does not permit this call",
}


@dataclass(frozen=True)
class ValuationServerDeps:
    specialist: PriceSpecialist
    comparables: Comparables
    classical: ClassicalPricer
    k_max: int
    now: Callable[[], datetime]


def _error(
    code: str, *, field: str | None = None, reason_code: str | None = None
) -> CallToolResult:
    error = ToolError(
        code=code,
        field=field,
        message=_MESSAGES[code],
        reason_code=reason_code,
    )
    return CallToolResult(
        is_error=True,
        content=[TextContent(type="text", text=error.message)],
        structured_content=error_payload(error),
    )


def _ok(model: BaseModel) -> CallToolResult:
    return CallToolResult(
        content=[TextContent(type="text", text="ok")],
        structured_content=model.model_dump(mode="json"),
    )


def _field_of(exc: ValidationError) -> str:
    first = exc.errors()[0]
    return ".".join(str(part) for part in first["loc"])[:64] or "arguments"


def _unavailable(exc: BaseException) -> CallToolResult:
    if isinstance(exc, EstimatorUnavailable | StoreUnavailable | ModelUnavailable):
        code = "model_unavailable" if exc.reason_code == "model_unavailable" else "unavailable"
        return _error(code, reason_code=exc.reason_code[:64])
    if isinstance(exc, ModelTimeout):
        return _error("unavailable", reason_code="model_timeout")
    return _error("unavailable", reason_code="internal")


def build_server(deps: ValuationServerDeps) -> MCPServer:
    server = MCPServer("valuation-mcp")

    def parse(model: type[Any], raw: dict[str, Any]) -> Any:
        payload = {k: v for k, v in raw.items() if v is not None}
        return model.model_validate_json(json.dumps(payload, default=str), strict=True)

    async def comparables(
        offer: Any = None,
        k: Any = None,
        allowance: Any = None,
        sold_before: Any = None,
        exclude_ids: Any = None,
    ) -> CallToolResult:
        try:
            args: ComparablesArgs = parse(
                ComparablesArgs,
                {
                    "offer": offer,
                    "k": k,
                    "allowance": allowance,
                    "sold_before": sold_before,
                    "exclude_ids": exclude_ids,
                },
            )
        except ValidationError as exc:
            return _error("invalid_input", field=_field_of(exc))
        except (TypeError, ValueError):
            return _error("invalid_input", field="arguments")
        if args.k > deps.k_max:
            return _error("invalid_input", field="k")
        try:
            result = await deps.comparables.search(
                args.offer,
                args.k,
                args.allowance,
                sold_before=args.sold_before or deps.now(),
                exclude_ids=args.exclude_ids,
            )
        except Exception as exc:
            log.warning("comparables failed type=%s", type(exc).__name__)
            return _unavailable(exc)
        if result.comparables is None:
            return _error("budget_refused", reason_code=result.usage.refused)
        return _ok(result)

    async def price_specialist(offer: Any = None, allowance: Any = None) -> CallToolResult:
        try:
            args: PriceArgs = parse(PriceArgs, {"offer": offer, "allowance": allowance})
        except ValidationError as exc:
            return _error("invalid_input", field=_field_of(exc))
        except (TypeError, ValueError):
            return _error("invalid_input", field="arguments")
        try:
            result = await deps.specialist.price(args.offer, args.allowance)
        except SpecialistRejected as exc:
            return _error("rejected", reason_code=exc.reason_code)
        except Exception as exc:
            log.warning("price_specialist failed type=%s", type(exc).__name__)
            return _unavailable(exc)
        if result.price is None:
            return _error("budget_refused", reason_code=result.usage.refused)
        return _ok(result)

    async def price_classical(offer: Any = None, allowance: Any = None) -> CallToolResult:
        try:
            args: PriceArgs = parse(PriceArgs, {"offer": offer, "allowance": allowance})
        except ValidationError as exc:
            return _error("invalid_input", field=_field_of(exc))
        except (TypeError, ValueError):
            return _error("invalid_input", field="arguments")
        try:
            result = await deps.classical.price(args.offer, args.allowance)
        except Exception as exc:
            log.warning("price_classical failed type=%s", type(exc).__name__)
            return _unavailable(exc)
        if result.price is None:
            return _error("budget_refused", reason_code=result.usage.refused)
        return _ok(result)

    server.add_tool(price_specialist, name="price_specialist", annotations=_ANNOTATIONS)
    server.add_tool(comparables, name="comparables", annotations=_ANNOTATIONS)
    server.add_tool(price_classical, name="price_classical", annotations=_ANNOTATIONS)
    return server


# ---------------------------------------------------------------------------
# Startup (S02-AC-6, S02-AC-31)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class StartupError:
    """Why the server refuses to start; the message names settings, never their values."""

    message: str


def check_factory_settings(settings: Any) -> StartupError | None:
    """Factory provider needs its URL (https, no userinfo), key and secret (S02-AC-31)."""

    if settings.specialist_provider != "factory":
        return None
    if settings.factory_gateway_url is None:
        return StartupError("setting RELAY_FACTORY_GATEWAY_URL is required")
    if settings.factory_proxy_key is None:
        return StartupError("setting RELAY_FACTORY_PROXY_KEY is required")
    if settings.factory_proxy_secret is None:
        return StartupError("setting RELAY_FACTORY_PROXY_SECRET is required")
    try:
        validate_gateway_url(settings.factory_gateway_url)
    except ValueError:
        return StartupError(
            "setting RELAY_FACTORY_GATEWAY_URL must be an https URL without userinfo"
        )
    return None


def expected_embed_model(settings: Any) -> str:
    return "fake/hashing-1536" if settings.model_provider == "fake" else str(settings.embed_model)


def startup_checks(
    settings: Any,
    meta: SoldHistoryMeta,
    versions: Sequence[StackerVersion],
    artifact_dir: Path,
) -> StartupError | None:
    factory = check_factory_settings(settings)
    if factory is not None:
        return factory
    try:
        check_index(meta, expected_embed_model(settings), settings.embed_dims)
    except EmbeddingMismatch:
        return StartupError(
            "the sold-history index does not match the embedding model or width; run relay synth"
        )
    active = next((v for v in versions if v.status == "active"), None)
    if active is None:
        return StartupError("no active stacker version")
    version = active.classical_model_version
    if active.stacker_version == V0_EQUAL or version is None:
        version = read_latest(artifact_dir)
    if version is None:
        return StartupError("no classical model found; run relay train")
    try:
        verify_artifact(artifact_dir, version, settings.embed_dims)
    except ClassicalArtifactError:
        return StartupError("the classical model artifact is missing or invalid; run relay train")
    return None


def _refuse(error: StartupError) -> int:
    print(f"valuation-mcp: {error.message}", file=sys.stderr)
    return 1


async def _serve(settings: Any) -> int:

    refused = check_factory_settings(settings)
    if refused is not None:
        return _refuse(refused)
    if settings.database_url is None:
        return _refuse(StartupError("setting RELAY_DATABASE_URL is required"))
    embedder: Embedder
    if settings.model_provider == "fake":
        embedder = HashingEmbedder(dims=settings.embed_dims)
    elif settings.openai_api_key is None:
        return _refuse(StartupError("setting RELAY_OPENAI_API_KEY is required"))
    else:
        embedder = LiteLLMEmbedder(
            model=settings.embed_model,
            dims=settings.embed_dims,
            api_key=settings.openai_api_key,
            prices=settings.model_prices,
            timeout_s=settings.model_timeout_s,
            max_attempts=settings.model_max_attempts,
            seed=settings.seed,
        )
    pool = await open_pool(settings.database_url, name="valuation", configure=configure_vector)
    factory: FactorySpecialist | None = None
    try:
        meta = await PostgresSoldHistoryStore(pool).meta()
        versions = await PostgresStackerStore(pool).list_versions()
        problem = startup_checks(settings, meta, versions, Path(settings.artifacts_dir))
        if problem is not None:
            return _refuse(problem)
        active = next(v for v in versions if v.status == "active")
        version = active.classical_model_version
        if active.stacker_version == V0_EQUAL or version is None:
            version = read_latest(Path(settings.artifacts_dir))
        assert version is not None  # noqa: S101 - checked by startup_checks
        try:
            classical = XgbPricer.load(
                Path(settings.artifacts_dir), version, embedder, settings.embed_dims
            )
        except ClassicalArtifactError:
            return _refuse(StartupError("the classical model artifact is missing or invalid"))
        specialist: PriceSpecialist
        if settings.specialist_provider == "factory":
            factory = FactorySpecialist(
                gateway_url=settings.factory_gateway_url,
                proxy_key=settings.factory_proxy_key,
                proxy_secret=settings.factory_proxy_secret,
                timeout_s=settings.factory_timeout_s,
                max_attempts=settings.factory_max_attempts,
            )
            specialist = factory
        else:
            specialist = FakeSpecialist(
                seed=settings.seed, price_fn=seeded_specialist_price(settings.seed)
            )
        fixed = settings.now
        clock: Callable[[], datetime] = (
            (lambda: fixed) if fixed is not None else (lambda: datetime.now(UTC))
        )
        server = build_server(
            ValuationServerDeps(
                specialist=specialist,
                comparables=PgvectorComparables(pool, embedder, settings.embed_dims),
                classical=classical,
                k_max=settings.comparables_k_max,
                now=clock,
            )
        )
        await server.run_stdio_async()
        return 0
    finally:
        if factory is not None:
            await factory.aclose()
        await pool.close()


class ChildValuationSettings(ValuationSettings):
    """`ValuationSettings` whose width also accepts the env string `"1536"`.

    The P00 field is `Literal[1536]`, which rejects the string `child_env` passes; the width is
    checked against the sold-history index and every embedding at run time anyway (S02-AC-6).
    CHANGE REQUEST to PLAN-00: make `embed_dims` an `int` validated to 1536 in `config.py`.
    """

    embed_dims: int = Field(default=1536, ge=1)


def main() -> int:
    # `_env_file=None`: a child never reads a `.env` from its cwd (SEC-SECRET).
    settings = ChildValuationSettings(_env_file=None)
    logging.basicConfig(stream=sys.stderr, level=settings.log_level.upper())
    return asyncio.run(_serve(settings))


if __name__ == "__main__":
    raise SystemExit(main())
