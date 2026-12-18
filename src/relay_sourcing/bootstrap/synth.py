"""`relay synth [--replace]` (A12, SPEC-02 S02-AC-1): seeded synthetic sold history.

`run_synth` is the testable core (ports injected); `main` builds settings, the pool and the
embedder. Only bootstrap reads settings (ARCH-06). Prints counts and the hash, never row text.
"""

import argparse
import asyncio
import sys
from collections import Counter
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from relay_sourcing.adapters.fakes import HashingEmbedder
from relay_sourcing.adapters.litellm_models import LiteLLMEmbedder
from relay_sourcing.adapters.postgres.pool import open_pool
from relay_sourcing.adapters.postgres.sold_history import (
    PostgresSoldHistoryStore,
    configure_vector,
)
from relay_sourcing.bootstrap.common import configure_logging, make_clock
from relay_sourcing.config import (
    PolicySettings,
    TrainSettings,
    load_categories,
    load_settings,
)
from relay_sourcing.domain.models import Allowance, SoldHistoryRow, offline_allowance
from relay_sourcing.domain.valuation import embed_text
from relay_sourcing.ml.eval_valuation import (
    DefinitionError,
    HoldoutDefinition,
    load_definition,
)
from relay_sourcing.ml.synth_sold_history import (
    content_hash,
    generate,
    to_sold_history_row,
)
from relay_sourcing.ports import Embedder, SoldHistoryStore

OFFLINE_MAX_TOKENS = 10**12  # only the cost cap binds offline spend (PD14)
BATCH = 500


def build_embedder(policy: PolicySettings, settings: TrainSettings) -> Embedder | None:
    """The embedder for offline commands, or None when a required key is missing."""
    if policy.model_provider == "fake":
        return HashingEmbedder(dims=policy.embed_dims)
    if settings.openai_api_key is None:
        return None
    return LiteLLMEmbedder(
        model=policy.embed_model,
        dims=policy.embed_dims,
        api_key=settings.openai_api_key,
        prices=policy.model_prices,
        timeout_s=policy.model_timeout_s,
        max_attempts=policy.model_max_attempts,
        seed=policy.seed,
    )


async def run_synth(
    store: SoldHistoryStore,
    embedder: Embedder,
    definition: HoldoutDefinition,
    replace: bool,
    allowance: Allowance,
    out: Callable[[str], None],
) -> int:
    seed = definition.synth.seed
    meta = await store.meta()
    if meta.count > 0 and set(meta.seeds) != {seed} and not replace:
        out("synth: the sold history holds another seed; run `relay synth --replace`")
        return 1
    rows = generate(definition)
    digest = content_hash(rows)
    first = True
    for start in range(0, len(rows), BATCH):
        batch = rows[start : start + BATCH]
        texts = [embed_text(r.title, r.brand, r.category, r.condition) for r in batch]
        embedded = await embedder.embed(texts, allowance)
        allowance = allowance.after(embedded.usage)
        if embedded.vectors is None:
            out(f"synth: stopped, the {embedded.usage.refused} allowance was exhausted")
            return 1
        if first and meta.count > 0 and not replace and set(meta.embed_models) != {embedded.model}:
            out("synth: the sold history was embedded with another model; use --replace")
            return 1
        stored: list[SoldHistoryRow] = [
            to_sold_history_row(r, v, embedded.model)
            for r, v in zip(batch, embedded.vectors, strict=True)
        ]
        if replace and first:
            await store.replace(stored)
        else:
            await store.write(stored)
        first = False
    counts = Counter(r.category for r in rows)
    first_day = min(r.sold_at for r in rows).date()
    last_day = max(r.sold_at for r in rows).date()
    out(
        f"synth: {len(rows)} rows, {len(counts)} categories, {first_day}..{last_day}, "
        f"seed {seed}, sha256 {digest.removeprefix('sha256:')}"
    )
    for category in definition.synth.categories:
        out(f"  {category} {counts.get(category, 0)}")
    return 0


def _parse(argv: Sequence[str]) -> argparse.Namespace | None:
    parser = argparse.ArgumentParser(prog="relay synth", add_help=True)
    parser.add_argument("--replace", action="store_true")
    try:
        return parser.parse_args(list(argv))
    except SystemExit:
        return None


def load_holdout(policy: PolicySettings) -> tuple[HoldoutDefinition, str] | str:
    """The validated definition and its hash, or a refusal message without file contents."""
    try:
        raw = Path(policy.holdout_file).read_bytes()
        return load_definition(raw, load_categories(policy.categories_file))
    except (OSError, DefinitionError, ValueError) as exc:
        return f"holdout definition refused ({type(exc).__name__})"


async def _run(args: argparse.Namespace, settings: TrainSettings, policy: PolicySettings) -> int:
    loaded = load_holdout(policy)
    if isinstance(loaded, str):
        print(f"synth: {loaded}", file=sys.stderr)
        return 1
    definition = loaded[0]
    embedder = build_embedder(policy, settings)
    if embedder is None:
        print("synth: setting RELAY_OPENAI_API_KEY is required", file=sys.stderr)
        return 1
    if settings.train_database_url is None:
        print("synth: setting RELAY_TRAIN_DATABASE_URL is required", file=sys.stderr)
        return 1
    pool: Any = await open_pool(
        settings.train_database_url, name="train", configure=configure_vector
    )
    try:
        now = make_clock(policy)()
        allowance = offline_allowance(
            "synth",
            now,
            max_tokens=OFFLINE_MAX_TOKENS,
            max_cost_usd=policy.train_max_cost_usd,
        )
        return await run_synth(
            PostgresSoldHistoryStore(pool), embedder, definition, args.replace, allowance, print
        )
    finally:
        await pool.close()


def main(argv: Sequence[str]) -> int:
    args = _parse(argv)
    if args is None:
        return 2
    policy = load_settings(PolicySettings)
    settings = load_settings(TrainSettings)
    configure_logging(policy.log_level)
    return asyncio.run(_run(args, settings, policy))
